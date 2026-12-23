"""Mnemo's dashboard: a web page on this computer that shows what is in the memory.

Run:  python -m mnemo.dashboard          (your memory)
      python -m mnemo.dashboard --demo   (made-up memories, nothing saved)
"""
import argparse
import json
import os
import pathlib
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlparse

from .store import MnemoError, Store

PAGE = pathlib.Path(__file__).with_name("dashboard.html")


def default_db():
    return os.environ.get("MNEMO_DB") or str(pathlib.Path.home() / ".mnemo" / "mnemo.db")


def demo_store():
    """Made-up memories, kept only while the program runs."""
    s = Store(check_same_thread=False)
    for c in ("shop/marketing", "shop/tech", "college"):
        s.add_category(c)

    def add(day, said, text, **kw):
        when = f"2026-12-{day:02d}T10:00:00+00:00"
        rec = s.add_record("claude-code", said, when)
        kw.setdefault("said_by", "user")
        kw.setdefault("status", "confirmed")
        return s.save(text, rec, when=when, **kw)

    editor = add(2, "btw sam knows a really good video editor", "Sam knows a good video editor")
    posts = add(10, "(noticed over three chats: posts were chosen each time)", "Posts work best for the shop",
                said_by="ai", status="guessed", categories=["shop/marketing"])
    inbox = add(12, "support inbox is drowning, mostly password resets", "Support inbox is overloaded",
                categories=["shop/tech"])
    login = add(15, "ok let's drop passwords, email links only", "Login uses email links, not passwords",
                type="decision", categories=["shop/tech"])
    views = add(20, "reels got like 3x the views of posts last month", "Reels got 3x the views of posts last month",
                categories=["shop/marketing"])
    reels = add(23, "we're going with reels from now on, not posts", "The shop will focus on reels, not posts",
                type="decision", categories=["shop/marketing"], replaces=posts)
    add(21, "(asked twice for shorter drafts)", "The user prefers short writing", said_by="ai", status="guessed")
    add(18, "pasted: exam timetable", "The database systems exam is on 14 January", categories=["college"],
        review="unreviewed")
    s.link(login, inbox, "because of")
    s.link(reels, views, "because of")
    s.link(reels, editor, "related to")
    return s


def make_handler(store):
    def text_of(d, key):
        value = d.get(key)
        if not isinstance(value, str):
            raise MnemoError(f"'{key}' is missing.")
        return value

    def mem_id(d):
        if not isinstance(d.get("id"), int):
            raise MnemoError("'id' is missing.")
        return d["id"]

    def set_categories(d):
        paths = d.get("paths")
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            raise MnemoError("'paths' must be a list of category names.")
        store.set_categories(mem_id(d), paths)

    actions = {
        "/api/category/add": lambda d: store.add_category(text_of(d, "path"), d.get("description") or ""),
        "/api/category/rename": lambda d: store.rename_category(text_of(d, "old"), text_of(d, "new")),
        "/api/category/delete": lambda d: store.delete_category(text_of(d, "path")),
        "/api/memory/edit": lambda d: store.edit(mem_id(d), text=text_of(d, "text")),
        "/api/memory/confirm": lambda d: store.confirm(mem_id(d)),
        "/api/memory/mute": lambda d: store.mute(mem_id(d), d.get("scope") or ""),
        "/api/memory/unmute": lambda d: store.unmute(mem_id(d), d.get("scope") or ""),
        "/api/memory/delete": lambda d: store.delete(mem_id(d)),
        "/api/memory/categories": set_categories,
    }

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, body, ctype="application/json; charset=utf-8"):
            data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _hosts(self):
            port = self.server.server_address[1]
            return {f"127.0.0.1:{port}", f"localhost:{port}"}

        def _from_this_computer(self):
            """Only this page, opened on this computer, may talk to the memory."""
            return self.headers.get("Host", "") in self._hosts()

        def do_GET(self):
            if not self._from_this_computer():
                return self._send(403, {"error": "Not allowed."})
            url = urlparse(self.path)
            if url.path == "/":
                return self._send(200, PAGE.read_bytes(), "text/html; charset=utf-8")
            if url.path == "/api/state":
                return self._send(200, {"categories": store.categories(), "memories": store.all_memories()})
            if url.path == "/api/search":
                q = parse_qs(url.query).get("q", [""])[0]
                hits = store.search(q, include_past=True, include_muted=True, limit=200)
                return self._send(200, {"ids": [m["id"] for m in hits]})
            self._send(404, {"error": "Not found."})

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                length = -1
            if not 0 <= length <= 1_000_000:
                self.close_connection = True
                return self._send(413, {"error": "That is too large."})
            body = self.rfile.read(length)  # read it before answering, so a refusal arrives cleanly
            origin = self.headers.get("Origin")
            if (not self._from_this_computer()
                    or (origin is not None and origin not in {"http://" + h for h in self._hosts()})
                    or self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json"):
                return self._send(403, {"error": "Not allowed."})
            action = actions.get(urlparse(self.path).path)
            if action is None:
                return self._send(404, {"error": "Not found."})
            try:
                data = json.loads(body or b"{}")
                if not isinstance(data, dict):
                    raise MnemoError("Expected a JSON object.")
                action(data)
            except (MnemoError, ValueError) as e:
                return self._send(400, {"error": str(e)})
            self._send(200, {"ok": True})

    return Handler


def make_server(store, port=8765):
    return HTTPServer(("127.0.0.1", port), make_handler(store))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Open Mnemo's dashboard on this computer.")
    ap.add_argument("--db", default=None, help="the memory file (default: MNEMO_DB, or ~/.mnemo/mnemo.db)")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--demo", action="store_true", help="show made-up memories; nothing is saved")
    args = ap.parse_args(argv)
    if args.demo:
        store, where = demo_store(), "made-up demo memories"
    else:
        path = pathlib.Path(args.db or default_db())
        path.parent.mkdir(parents=True, exist_ok=True)
        store, where = Store(str(path), check_same_thread=False), str(path)
    server = make_server(store, args.port)
    print(f"Mnemo dashboard: http://127.0.0.1:{args.port}  ({where})", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
