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


class MnemoError(Exception):
    """A rule of the memory was broken, for example a guess trying to replace a confirmed fact."""


def default_db():
    """Where the memory file lives: MNEMO_DB if set, otherwise ~/.mnemo/mnemo.db."""
    return os.environ.get("MNEMO_DB") or str(pathlib.Path.home() / ".mnemo" / "mnemo.db")


def open_default():
    path = pathlib.Path(default_db())
    path.parent.mkdir(parents=True, exist_ok=True)
    return Store(str(path))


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


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path=":memory:", check_same_thread=True):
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
        if SECRET.search(new[0]) or SECRET.search(new[1]):
            raise MnemoError("This looks like a password or key, so it was not saved.")
        self.db.execute("INSERT INTO memory_versions (memory_id, text, description, keywords, changed_at)"
                        " VALUES (?, ?, ?, ?, ?)", (memory_id, m["text"], m["description"], m["keywords"], _now()))
        self.db.execute("UPDATE memories SET text = ?, description = ?, keywords = ? WHERE id = ?", (*new, memory_id))
        self.db.execute("DELETE FROM memories_fts WHERE rowid = ?", (memory_id,))
        self.db.execute("INSERT INTO memories_fts (rowid, text, description, keywords) VALUES (?, ?, ?, ?)",
                        (memory_id, *new))
        self.db.commit()

    def delete(self, memory_id):
        """Only the user deletes. The original record stays."""
        self.get(memory_id)
        self.db.execute("UPDATE memories SET replaced_by = NULL WHERE replaced_by = ?", (memory_id,))
        for sql in ("DELETE FROM memories WHERE id = ?", "DELETE FROM memories_fts WHERE rowid = ?",
                    "DELETE FROM memory_categories WHERE memory_id = ?", "DELETE FROM mutes WHERE memory_id = ?",
                    "DELETE FROM memory_versions WHERE memory_id = ?"):
            self.db.execute(sql, (memory_id,))
        self.db.execute("DELETE FROM links WHERE from_id = ? OR to_id = ?", (memory_id, memory_id))
        self.db.commit()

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

    def recall(self, prompt, *, task="", category=None, limit=5):
        """Pick a few memories worth showing for a prompt, or none.

        A memory must share at least two meaningful words with the prompt (one, if the prompt is
        very short). Replaced and muted memories are never picked. Word matching only, for now.
        """
        terms = []
        for w in re.findall(r"[^\W_]+", prompt.lower()):
            if len(w) >= 3 and w not in STOP and w not in terms:
                terms.append(w)
        terms = terms[:16]
        if not terms:
            return []
        found = {}
        for t in terms:
            rows = self.db.execute(
                "SELECT m.id, bm25(memories_fts) AS score FROM memories_fts JOIN memories m"
                " ON m.id = memories_fts.rowid WHERE memories_fts MATCH ?"
                " AND m.replaced_by IS NULL AND m.true_until IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM mutes x WHERE x.memory_id = m.id AND x.scope IN ('', ?))",
                (f'"{t}"', task))
            for r in rows:
                n, sc = found.get(r["id"], (0, 0.0))
                found[r["id"]] = (n + 1, sc + r["score"])
        needed = 1 if len(terms) <= 2 else 2
        hits = []
        for mid, (n, sc) in found.items():
            if n < needed:
                continue
            m = self.get(mid)
            inside = category is not None and any(c == category or c.startswith(category + "/")
                                                  for c in m["categories"])
            m["matched"], m["score"] = n, sc * (1.5 if inside else 1.0)
            hits.append(m)
        hits.sort(key=lambda m: (-m["matched"], m["score"]))
        return hits[:limit]

    def search(self, query, *, task="", category=None, only_category=False, include_past=False,
               include_muted=False, limit=5):
        """Word search. Replaced and muted memories are left out unless asked for.

        A category moves its memories up the list but hides nothing, unless only_category is set.
        """
        words = re.findall(r"\w+", query)
        if not words:
            return []
        sql = ("SELECT m.id, bm25(memories_fts) AS score FROM memories_fts JOIN memories m"
               " ON m.id = memories_fts.rowid WHERE memories_fts MATCH ?")
        args = [" OR ".join(f'"{w}"' for w in words)]
        if not include_past:
            sql += " AND m.replaced_by IS NULL AND m.true_until IS NULL"
        if not include_muted:
            sql += " AND NOT EXISTS (SELECT 1 FROM mutes x WHERE x.memory_id = m.id AND x.scope IN ('', ?))"
            args.append(task)
        hits = []
        for row in self.db.execute(sql, args):
            m = self.get(row["id"])
            inside = category is not None and any(c == category or c.startswith(category + "/")
                                                  for c in m["categories"])
            if only_category and not inside:
                continue
            m["score"] = row["score"] * (1.5 if inside else 1.0)  # bm25: lower is better
            hits.append(m)
        hits.sort(key=lambda m: m["score"])
        return hits[:limit]
