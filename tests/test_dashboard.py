import json
import threading
import unittest
import urllib.error
import urllib.request

from mnemo.dashboard import demo_store, make_server


class DashboardTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = demo_store()
        cls.server = make_server(cls.store, 0)
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def call(self, path, body=None, headers=None):
        h = {"Content-Type": "application/json"} if body is not None else {}
        h.update(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                raw = r.read()
                return r.status, json.loads(raw) if "json" in r.headers["Content-Type"] else raw
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def state(self):
        return self.call("/api/state")[1]

    def test_page_and_state_load(self):
        code, page = self.call("/")
        self.assertEqual(code, 200)
        self.assertIn(b"<title>Mnemo</title>", page)
        s = self.state()
        self.assertEqual(len(s["memories"]), 8)
        self.assertIn("shop/marketing", [c["path"] for c in s["categories"]])
        reels = next(m for m in s["memories"] if m["text"].startswith("The shop will focus"))
        self.assertEqual(reels["proof_text"], "we're going with reels from now on, not posts")
        self.assertEqual(sorted(l["kind"] for l in reels["links"]), ["because of", "related to", "replaces"])

    def test_search(self):
        ids = self.call("/api/search?q=reels")[1]["ids"]
        texts = [m["text"] for m in self.state()["memories"] if m["id"] in ids]
        self.assertEqual(len(texts), 2)

    def test_edit_confirm_mute_and_refile(self):
        m = next(x for x in self.state()["memories"] if x["text"] == "The user prefers short writing")
        self.assertEqual(self.call("/api/memory/confirm", {"id": m["id"]})[0], 200)
        self.assertEqual(self.call("/api/memory/edit", {"id": m["id"], "text": "The user prefers short emails"})[0], 200)
        self.assertEqual(self.call("/api/memory/mute", {"id": m["id"]})[0], 200)
        self.assertEqual(self.call("/api/memory/categories", {"id": m["id"], "paths": ["college"]})[0], 200)
        got = next(x for x in self.state()["memories"] if x["id"] == m["id"])
        self.assertEqual((got["status"], got["text"], got["muted_for"], got["categories"]),
                         ("confirmed", "The user prefers short emails", [""], ["college"]))
        self.assertEqual(got["versions"][0]["text"], "The user prefers short writing")

    def test_errors_are_explained(self):
        code, body = self.call("/api/memory/categories", {"id": 1, "paths": ["nope"]})
        self.assertEqual(code, 400)
        self.assertIn("no category", body["error"])
        self.assertEqual(self.call("/api/memory/edit", {"id": 1, "text": "password: hunter2"})[0], 400)
        self.assertEqual(self.call("/api/memory/edit", {"id": "1", "text": "x"})[0], 400)
        self.assertEqual(self.call("/api/nothing", {})[0], 404)

    def test_other_websites_cannot_change_the_memory(self):
        before = len(self.state()["memories"])
        self.assertEqual(self.call("/api/memory/delete", {"id": 1}, {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.call("/api/memory/delete", {"id": 1}, {"Content-Type": "text/plain"})[0], 403)
        self.assertEqual(self.call("/api/memory/delete", {"id": 1}, {"Host": "evil.example"})[0], 403)
        self.assertEqual(self.call("/api/state", headers={"Host": "evil.example"})[0], 403)
        self.assertEqual(len(self.state()["memories"]), before)

    def test_category_add_rename_remove(self):
        self.assertEqual(self.call("/api/category/add", {"path": "studio/acq"})[0], 200)
        self.assertEqual(self.call("/api/category/rename", {"old": "studio", "new": "nx"})[0], 200)
        paths = [c["path"] for c in self.state()["categories"]]
        self.assertIn("nx/acq", paths)
        self.assertEqual(self.call("/api/category/delete", {"path": "nx"})[0], 200)
        self.assertFalse([p for p in (c["path"] for c in self.state()["categories"]) if p.startswith("nx")])


if __name__ == "__main__":
    unittest.main()
