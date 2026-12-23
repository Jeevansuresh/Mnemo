"""Mnemo's store: every memory lives in one SQLite file. No AI calls happen here."""
import os
import pathlib
import re
import sqlite3
from datetime import datetime, timezone

LINK_KINDS = ("replaces", "because of", "part of", "related to")
STATUSES = ("confirmed", "guessed")
REVIEWS = ("approved", "unreviewed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS categories (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, description TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    keywords TEXT NOT NULL DEFAULT '',
    type TEXT NOT NULL DEFAULT 'fact',
    said_by TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('confirmed', 'guessed')),
    review TEXT NOT NULL CHECK (review IN ('approved', 'unreviewed')),
    record_id INTEGER NOT NULL REFERENCES records(id),
    saved_at TEXT NOT NULL,
    true_from TEXT NOT NULL,
    true_until TEXT,
    replaced_by INTEGER REFERENCES memories(id));
CREATE TABLE IF NOT EXISTS memory_versions (
    id INTEGER PRIMARY KEY, memory_id INTEGER NOT NULL, text TEXT NOT NULL,
    description TEXT NOT NULL, keywords TEXT NOT NULL, changed_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS memory_categories (
    memory_id INTEGER NOT NULL, category_id INTEGER NOT NULL, PRIMARY KEY (memory_id, category_id));
CREATE TABLE IF NOT EXISTS links (
    id INTEGER PRIMARY KEY, from_id INTEGER NOT NULL, to_id INTEGER NOT NULL,
    kind TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE (from_id, to_id, kind));
CREATE TABLE IF NOT EXISTS mutes (
    memory_id INTEGER NOT NULL, scope TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
    PRIMARY KEY (memory_id, scope));
CREATE TABLE IF NOT EXISTS vectors (
    memory_id INTEGER PRIMARY KEY, model TEXT NOT NULL, vec BLOB NOT NULL);
CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    text, description, keywords, tokenize = 'porter unicode61');
"""

# Passwords and keys are never saved.
SECRET = re.compile(
    r"sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\b(password|passwd|passcode|api[ _-]?key|secret|token)\b\s*(is|[:=])\s*\S+", re.I)


# Words too common to say what a prompt is about.
STOP = set("""a about after again all also and any are because been before being but can could did does doing done
for from get give had has have having help her here him his how into its just like make many more most much need
not now off one only other our out over please some such than that the their them then there these they this those
through too under use using very want was were what when where which while who why will with would you your""".split())


# Search by meaning. How alike a prompt and a memory are runs from 0 (unrelated) to 1 (the same).
# The cut-offs were set with evals/recall_eval.py, a small made-up test, so treat them as a starting point.
SIM_ALONE = 0.28      # alike enough to bring a memory up with no shared words
SIM_WITH_WORD = 0.25  # alike enough when the prompt also shares a word with it
SIM_FLOOR = 0.15      # below this, one shared word is a coincidence
SIM_SEARCH = 0.25
SIM_NEAR = 0.78    # this alike and two memories probably say the same thing     # the lowest worth listing in a search


class MnemoError(Exception):
    """A rule of the memory was broken, for example a guess trying to replace a confirmed fact."""


def default_db():
    """Where the memory file lives: MNEMO_DB if set, otherwise ~/.mnemo/mnemo.db."""
    return os.environ.get("MNEMO_DB") or str(pathlib.Path.home() / ".mnemo" / "mnemo.db")


def open_default(meaning=True, check_same_thread=True):
    """Open the user's memory. With meaning=True, search by meaning is switched on if it is set up."""
    path = pathlib.Path(default_db())
    path.parent.mkdir(parents=True, exist_ok=True)
    embedder = None
    if meaning:
        from .embed import load
        embedder = load()
    s = Store(str(path), check_same_thread=check_same_thread, embedder=embedder)
    s.reindex()
    return s


def describe(m, proof=True):
    """One memory as a few plain lines, for showing to an AI or a person."""
    who = "you" if m["said_by"] == "user" else "the AI (worked out, not said)" if m["said_by"] == "ai" else m["said_by"]
    bits = [m["status"], f"said by {who}", m["saved_at"][:10]]
    if m["categories"]:
        bits.append(", ".join(m["categories"]))
    if m["replaced_by"] is not None:
        bits.append(f"REPLACED by #{m['replaced_by']}")
    if m["review"] == "unreviewed":
        bits.append("not reviewed yet")
    out = f"[#{m['id']}] {m['text']} ({'; '.join(bits)})"
    if proof:
        words = " ".join(m["proof_text"].split())
        out += f"\n    original words: \"{words[:300]}\""
    return out


def _plain(text):
    """Text with case, spacing and end punctuation ignored, for spotting an exact repeat."""
    return " ".join(text.lower().split()).rstrip(".!? ")


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path=":memory:", check_same_thread=True, embedder=None):
        """embedder: optional, adds search by meaning (see embed.py). Without it, search is by words."""
        self.embedder = embedder
        self.db = sqlite3.connect(path, check_same_thread=check_same_thread)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # ---- records and categories ----
    def add_record(self, source, text, when=None):
        """Keep the original words. Records are never edited."""
        cur = self.db.execute("INSERT INTO records (source, text, created_at) VALUES (?, ?, ?)",
                              (source, text, when or _now()))
        self.db.commit()
        return cur.lastrowid

    def add_category(self, path, description=""):
        """Only the user adds categories. The path can nest: shop/marketing."""
        path = path.strip().strip("/")
        if not path:
            raise MnemoError("A category needs a name.")
        parts = [x.strip() for x in path.split("/")]
        if not all(parts):
            raise MnemoError("A category name cannot have an empty part.")
        path = "/".join(parts)
        for i in range(1, len(parts)):  # the ones above it are made too
            self.db.execute("INSERT OR IGNORE INTO categories (path) VALUES (?)", ("/".join(parts[:i]),))
        self.db.execute("INSERT OR IGNORE INTO categories (path, description) VALUES (?, ?)",
                        (path, description))
        self.db.commit()
        return self._category_id(path)

    def _category_id(self, path):
        row = self.db.execute("SELECT id FROM categories WHERE path = ?", (path,)).fetchone()
        if row is None:
            raise MnemoError(f"There is no category called '{path}'. Only the user can add one.")
        return row["id"]

    def categories(self):
        """Every category, with how many memories are filed directly in it."""
        return [dict(r) for r in self.db.execute(
            "SELECT c.path, c.description, COUNT(mc.memory_id) AS count FROM categories c"
            " LEFT JOIN memory_categories mc ON mc.category_id = c.id GROUP BY c.id ORDER BY c.path")]

    def rename_category(self, old, new):
        """Rename or move a category. The ones inside it move too. Memories are not touched."""
        new = new.strip().strip("/")
        self._category_id(old)
        if not new:
            raise MnemoError("A category needs a name.")
        if new == old:
            return
        if new.startswith(old + "/"):
            raise MnemoError("A category cannot be moved inside itself.")
        rows = self.db.execute("SELECT id, path FROM categories WHERE path = ? OR substr(path, 1, ?) = ?",
                               (old, len(old) + 1, old + "/")).fetchall()
        targets = {r["id"]: new + r["path"][len(old):] for r in rows}
        taken = {r["path"] for r in self.db.execute("SELECT path FROM categories")} - {r["path"] for r in rows}
        clash = taken & set(targets.values())
        if clash:
            raise MnemoError(f"There is already a category called '{sorted(clash)[0]}'.")
        for cid, path in targets.items():
            self.db.execute("UPDATE categories SET path = ? WHERE id = ?", (path, cid))
        self.db.commit()

    def delete_category(self, path):
        """Remove a category and the ones inside it. Its memories stay, and may become 'Not sorted'."""
        self._category_id(path)
        ids = [r["id"] for r in self.db.execute(
            "SELECT id FROM categories WHERE path = ? OR substr(path, 1, ?) = ?", (path, len(path) + 1, path + "/"))]
        for cid in ids:
            self.db.execute("DELETE FROM memory_categories WHERE category_id = ?", (cid,))
            self.db.execute("DELETE FROM categories WHERE id = ?", (cid,))
        self.db.commit()

    def set_categories(self, memory_id, paths):
        """Re-file a memory. Only its labels change, never its text."""
        ids = [self._category_id(p) for p in paths]
        self.db.execute("DELETE FROM memory_categories WHERE memory_id = ?", (memory_id,))
        self.db.executemany("INSERT INTO memory_categories VALUES (?, ?)", [(memory_id, i) for i in ids])
        self.db.commit()

    # ---- saving and changing ----
    def save(self, text, record_id, said_by, status, *, type="fact", description="", keywords="",
             categories=(), replaces=None, review="approved", when=None):
        if status not in STATUSES or review not in REVIEWS:
            raise MnemoError("Status must be confirmed or guessed; review must be approved or unreviewed.")
        if SECRET.search(text) or SECRET.search(description):
            raise MnemoError("This looks like a password or key, so it was not saved.")
        if self.db.execute("SELECT 1 FROM records WHERE id = ?", (record_id,)).fetchone() is None:
            raise MnemoError("Every memory needs proof: the record it came from.")
        old = self.get(replaces) if replaces is not None else None
        if old is not None:
            if old["replaced_by"] is not None:
                raise MnemoError("That memory was already replaced.")
            if old["status"] == "confirmed" and status != "confirmed":
                raise MnemoError("A guess cannot replace something that was confirmed.")
            if _plain(old["text"]) == _plain(text):
                raise MnemoError(f"Nothing changed: that is the same text as #{old['id']}. To fix only the"
                                 " wording, description or keywords, edit the memory instead.")
            # A replacement stays filed where the old one was.
            categories = list(dict.fromkeys([*categories, *old["categories"]]))
        for row in self.db.execute("SELECT id, text FROM memories WHERE replaced_by IS NULL AND true_until IS NULL"):
            if _plain(row["text"]) == _plain(text) and (old is None or row["id"] != old["id"]):
                raise MnemoError(f"That is already saved as #{row['id']}.")
        category_ids = [self._category_id(p) for p in categories]
        when = when or _now()
        cur = self.db.execute(
            "INSERT INTO memories (text, description, keywords, type, said_by, status, review, record_id,"
            " saved_at, true_from) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (text, description, keywords, type, said_by, status, review, record_id, when, when))
        new_id = cur.lastrowid
        self.db.execute("INSERT INTO memories_fts (rowid, text, description, keywords) VALUES (?, ?, ?, ?)",
                        (new_id, text, description, keywords))
        self.db.executemany("INSERT INTO memory_categories VALUES (?, ?)", [(new_id, c) for c in category_ids])
        self._embed(new_id, text, description, keywords)
        if old is not None:
            # The old memory is kept as history, not erased.
            self.db.execute("UPDATE memories SET true_until = ?, replaced_by = ? WHERE id = ?",
                            (when, new_id, old["id"]))
            self.db.execute("INSERT INTO links (from_id, to_id, kind, created_at) VALUES (?, ?, 'replaces', ?)",
                            (new_id, old["id"], when))
        self.db.commit()
        return new_id

    def confirm(self, memory_id):
        """The user says yes: a guess becomes confirmed, and an unreviewed memory becomes approved."""
        self.get(memory_id)
        self.db.execute("UPDATE memories SET status = 'confirmed', review = 'approved' WHERE id = ?", (memory_id,))
        self.db.commit()

    def edit(self, memory_id, *, text=None, description=None, keywords=None):
        """A user edit. The earlier version is kept so the edit can be undone."""
        m = self.get(memory_id)
        new = (text if text is not None else m["text"],
               description if description is not None else m["description"],
               keywords if keywords is not None else m["keywords"])
        if new == (m["text"], m["description"], m["keywords"]):
            raise MnemoError("Nothing changed.")
        if not new[0].strip():
            raise MnemoError("A memory cannot be empty.")
        if SECRET.search(new[0]) or SECRET.search(new[1]):
            raise MnemoError("This looks like a password or key, so it was not saved.")
        self.db.execute("INSERT INTO memory_versions (memory_id, text, description, keywords, changed_at)"
                        " VALUES (?, ?, ?, ?, ?)", (memory_id, m["text"], m["description"], m["keywords"], _now()))
        self.db.execute("UPDATE memories SET text = ?, description = ?, keywords = ? WHERE id = ?", (*new, memory_id))
        self.db.execute("DELETE FROM memories_fts WHERE rowid = ?", (memory_id,))
        self.db.execute("INSERT INTO memories_fts (rowid, text, description, keywords) VALUES (?, ?, ?, ?)",
                        (memory_id, *new))
        self._embed(memory_id, *new)
        self.db.commit()

    def delete(self, memory_id):
        """Only the user deletes. The original record stays."""
        self.get(memory_id)
        # Whatever this memory replaced is current again.
        self.db.execute("UPDATE memories SET replaced_by = NULL, true_until = NULL WHERE replaced_by = ?", (memory_id,))
        for sql in ("DELETE FROM memories WHERE id = ?", "DELETE FROM memories_fts WHERE rowid = ?",
                    "DELETE FROM memory_categories WHERE memory_id = ?", "DELETE FROM mutes WHERE memory_id = ?",
                    "DELETE FROM memory_versions WHERE memory_id = ?", "DELETE FROM vectors WHERE memory_id = ?"):
            self.db.execute(sql, (memory_id,))
        self.db.execute("DELETE FROM links WHERE from_id = ? OR to_id = ?", (memory_id, memory_id))
        self.db.commit()

    # ---- search by meaning ----
    def _embed(self, memory_id, text, description, keywords):
        if self.embedder is None:
            self.db.execute("DELETE FROM vectors WHERE memory_id = ?", (memory_id,))  # stale once the text changes
            return
        # The description and keywords carry other words for the same idea, which is what makes a
        # differently-worded question land on this memory.
        vec = self.embedder.encode([". ".join(x for x in (text, description, keywords) if x)])[0]
        self.db.execute("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?)", (memory_id, self.embedder.name, vec.tobytes()))

    def reindex(self):
        """Prepare every memory that is not yet ready for search by meaning. Returns how many were done."""
        if self.embedder is None:
            return 0
        rows = self.db.execute(
            "SELECT m.id, m.text, m.description, m.keywords FROM memories m LEFT JOIN vectors v"
            " ON v.memory_id = m.id AND v.model = ? WHERE v.memory_id IS NULL", (self.embedder.name,)).fetchall()
        for r in rows:
            self._embed(r["id"], r["text"], r["description"], r["keywords"])
        self.db.commit()
        return len(rows)

    def _alike(self, text, where="", args=()):
        """How alike the text is to each memory that passes the filter: {memory id: 0 to 1}."""
        if self.embedder is None:
            return {}
        rows = self.db.execute("SELECT m.id, v.vec FROM vectors v JOIN memories m ON m.id = v.memory_id"
                               " WHERE v.model = ?" + where, (self.embedder.name, *args)).fetchall()
        if not rows:
            return {}
        import numpy as np
        matrix = np.frombuffer(b"".join(r["vec"] for r in rows), dtype=np.float32).reshape(len(rows), -1)
        scores = matrix @ self.embedder.encode([text])[0]
        return {r["id"]: float(sc) for r, sc in zip(rows, scores)}

    def similar(self, memory_id, limit=3):
        """Current memories that probably say the same thing as this one: [(memory, how alike)]."""
        m = self.get(memory_id)
        alike = self._alike(m["text"], " AND m.replaced_by IS NULL AND m.true_until IS NULL AND m.id != ?", (memory_id,))
        near = sorted(((v, k) for k, v in alike.items() if v >= SIM_NEAR), reverse=True)[:limit]
        return [(self.get(k), round(v, 2)) for v, k in near]

    # ---- links and mutes ----
    def link(self, from_id, to_id, kind):
        if kind not in LINK_KINDS:
            raise MnemoError(f"A link must say what kind it is: {', '.join(LINK_KINDS)}.")
        if from_id == to_id:
            raise MnemoError("A memory cannot link to itself.")
        self.get(from_id), self.get(to_id)
        self.db.execute("INSERT OR IGNORE INTO links (from_id, to_id, kind, created_at) VALUES (?, ?, ?, ?)",
                        (from_id, to_id, kind, _now()))
        self.db.commit()

    def mute(self, memory_id, scope=""):
        """'Don't bring this up.' An empty scope means everywhere; otherwise one kind of task."""
        self.get(memory_id)
        self.db.execute("INSERT OR IGNORE INTO mutes VALUES (?, ?, ?)", (memory_id, scope, _now()))
        self.db.commit()

    def unmute(self, memory_id, scope=""):
        self.db.execute("DELETE FROM mutes WHERE memory_id = ? AND scope = ?", (memory_id, scope))
        self.db.commit()

    # ---- reading ----
    def get(self, memory_id):
        """Everything about one memory, including its proof, categories, links, mutes and history."""
        row = self.db.execute(
            "SELECT m.*, r.source AS proof_source, r.text AS proof_text, r.created_at AS proof_date"
            " FROM memories m JOIN records r ON r.id = m.record_id WHERE m.id = ?", (memory_id,)).fetchone()
        if row is None:
            raise MnemoError(f"There is no memory {memory_id}.")
        m = dict(row)
        q = self.db.execute
        m["categories"] = [r[0] for r in q(
            "SELECT c.path FROM categories c JOIN memory_categories mc ON mc.category_id = c.id"
            " WHERE mc.memory_id = ? ORDER BY c.path", (memory_id,))]
        m["links"] = [dict(r) for r in q(
            "SELECT kind, to_id AS other, 'out' AS direction FROM links WHERE from_id = ?"
            " UNION ALL SELECT kind, from_id, 'in' FROM links WHERE to_id = ?", (memory_id, memory_id))]
        m["muted_for"] = [r[0] for r in q("SELECT scope FROM mutes WHERE memory_id = ?", (memory_id,))]
        m["versions"] = [dict(r) for r in q(
            "SELECT text, description, keywords, changed_at FROM memory_versions WHERE memory_id = ? ORDER BY id",
            (memory_id,))]
        return m

    def all_memories(self):
        """Every memory, newest first, including replaced and muted ones."""
        return [self.get(r["id"]) for r in self.db.execute("SELECT id FROM memories ORDER BY saved_at DESC, id DESC")]

    _CURRENT = (" AND m.replaced_by IS NULL AND m.true_until IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM mutes x WHERE x.memory_id = m.id AND x.scope IN ('', ?))")

    def recall(self, prompt, *, task="", category=None, limit=5):
        """Pick a few memories worth showing for a prompt, or none.

        By words: a memory must share at least two meaningful words with the prompt (one, if the
        prompt is very short). By meaning, when an embedder is set: it must be clearly alike, or
        somewhat alike and share a word. Replaced and muted memories are never picked.
        """
        terms = []
        for w in re.findall(r"[^\W_]+", prompt.lower()):
            if len(w) >= 3 and w not in STOP and w not in terms:
                terms.append(w)
        terms = terms[:16]
        words = {}
        for t in terms:
            for r in self.db.execute("SELECT m.id FROM memories_fts JOIN memories m ON m.id = memories_fts.rowid"
                                     " WHERE memories_fts MATCH ?" + self._CURRENT, (f'"{t}"', task)):
                words[r["id"]] = words.get(r["id"], 0) + 1
        alike = self._alike(prompt, self._CURRENT, (task,)) if prompt.strip() else {}
        needed = 1 if len(terms) <= 2 else 2
        hits = []
        for mid in set(words) | set(alike):
            n, sim = words.get(mid, 0), alike.get(mid, 0.0)
            by_words = n >= needed and (n >= 2 or self.embedder is None or mid not in alike or sim >= SIM_FLOOR)
            if not (by_words or sim >= SIM_ALONE or (n >= 1 and sim >= SIM_WITH_WORD)):
                continue
            m = self.get(mid)
            inside = category is not None and any(c == category or c.startswith(category + "/")
                                                  for c in m["categories"])
            m["matched"], m["alike"] = n, round(sim, 3)
            m["score"] = (sim + 0.12 * min(n, 4) if self.embedder else float(n)) * (1.25 if inside else 1.0)
            hits.append(m)
        hits.sort(key=lambda m: (-m["score"], -m["id"]))
        return hits[:limit]

    def search(self, query, *, task="", category=None, only_category=False, include_past=False,
               include_muted=False, limit=5):
        """Word search. Replaced and muted memories are left out unless asked for.

        A category moves its memories up the list but hides nothing, unless only_category is set.
        """
        words = re.findall(r"\w+", query)
        if not words:
            return []
        where, args = "", []
        if not include_past:
            where += " AND m.replaced_by IS NULL AND m.true_until IS NULL"
        if not include_muted:
            where += " AND NOT EXISTS (SELECT 1 FROM mutes x WHERE x.memory_id = m.id AND x.scope IN ('', ?))"
            args.append(task)
        by_words = [r["id"] for r in self.db.execute(
            "SELECT m.id FROM memories_fts JOIN memories m ON m.id = memories_fts.rowid"
            " WHERE memories_fts MATCH ?" + where + " ORDER BY bm25(memories_fts)",
            [" OR ".join(f'"{w}"' for w in words), *args])]
        alike = {k: v for k, v in self._alike(query, where, args).items() if v >= SIM_SEARCH}
        by_meaning = sorted(alike, key=lambda k: -alike[k])
        # Merge the two lists by position (reciprocal rank fusion), so neither kind of score has to match the other.
        score = {}
        for ranked in (by_words, by_meaning):
            for pos, mid in enumerate(ranked):
                score[mid] = score.get(mid, 0.0) + 1.0 / (60 + pos)
        hits = []
        for mid, sc in score.items():
            m = self.get(mid)
            inside = category is not None and any(c == category or c.startswith(category + "/")
                                                  for c in m["categories"])
            if only_category and not inside:
                continue
            m["score"], m["alike"] = sc * (1.5 if inside else 1.0), round(alike.get(mid, 0.0), 3)
            hits.append(m)
        # What is true now comes before what was replaced.
        hits.sort(key=lambda m: (m["replaced_by"] is not None or m["true_until"] is not None, -m["score"], -m["id"]))
        return hits[:limit]
