import asyncio
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

from mnemo import Store

ROOT = pathlib.Path(__file__).resolve().parents[1]

try:
    import mcp  # noqa: F401
    HAVE_MCP = True
except ImportError:
    HAVE_MCP = False


class ConnectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = pathlib.Path(self.tmp.name)
        self.db = str(self.dir / "memory.db")
        s = Store(self.db)
        s.add_category("shop/marketing")
        rec = s.add_record("claude-code", "we're going with reels from now on, not posts")
        self.reels = s.save("The shop will focus on reels, not posts", rec, said_by="user", status="confirmed",
                            type="decision", categories=["shop/marketing"])
        s.db.close()

    def tearDown(self):
        self.tmp.cleanup()

    def hook(self, event, db=None):
        r = subprocess.run([sys.executable, str(ROOT / "run_hook.py"), "--db", db or self.db],
                           input=json.dumps(event).encode(), capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.decode("utf-8")

    def test_hook_adds_related_memories_to_a_prompt(self):
        out = json.loads(self.hook({"hook_event_name": "UserPromptSubmit",
                                    "prompt": "Plan next week's reels and posts for the shop"}))
        ctx = out["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn(f"[#{self.reels}] The shop will focus on reels, not posts", ctx)
        self.assertIn("we're going with reels from now on", ctx)
        self.assertIn("Memories used:", ctx)

    def test_hook_says_nothing_when_nothing_relates(self):
        self.assertEqual(self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "What is the capital of France?"}), "")

    def test_hook_never_breaks_a_prompt(self):
        missing = str(self.dir / "none.db")
        self.assertEqual(self.hook({"hook_event_name": "UserPromptSubmit", "prompt": "reels posts shop"}, missing), "")
        self.assertFalse(os.path.exists(missing))
        r = subprocess.run([sys.executable, str(ROOT / "run_hook.py"), "--db", self.db], input=b"not json",
                           capture_output=True, timeout=30)
        self.assertEqual((r.returncode, r.stdout), (0, b""))

    def test_hook_session_start_reports_the_memory(self):
        out = json.loads(self.hook({"hook_event_name": "SessionStart", "source": "startup"}))
        self.assertIn("1 current memories", out["hookSpecificOutput"]["additionalContext"])
        self.assertIn("shop/marketing", out["hookSpecificOutput"]["additionalContext"])

    @unittest.skipUnless(HAVE_MCP, "needs the mcp package")
    def test_server_tools_over_mcp(self):
        from mcp import Client
        from mcp.client.stdio import StdioServerParameters

        async def run():
            params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "run_server.py"), "--db", self.db])
            async with Client(params) as c:
                names = sorted(t.name for t in (await c.list_tools()).tools)

                async def call(name, **args):
                    r = await c.call_tool(name, args)
                    assert r.content, (name, r)
                    return r.content[0].text
                found = await call("search_memories", query="reels")
                refused = await call("save_memory", text="Posts are best", original_words="(a guess)", said_by="ai",
                                     status="guessed", replaces=self.reels)
                secret = await call("save_memory", text="The admin password is hunter2", original_words="pw hunter2")
                saved = await call("save_memory", text="Reels go out on Tuesdays and Fridays",
                                   original_words="let's post reels tue and fri", type="decision",
                                   categories=["shop/marketing"], keywords="schedule calendar")
                badcat = await call("save_memory", text="Something", original_words="something", categories=["nope"])
                muted = await call("mute_memory", memory_id=self.reels, task="content planning")
                cats = await call("list_categories")
                edited = await call("edit_memory", memory_id=self.reels, text="The shop focuses on reels, not posts")
                detail = await call("get_memory", memory_id=self.reels)
                same = await call("save_memory", text="Reels only", original_words="reels only", replaces=self.reels)
                again = await call("save_memory", text="reels only", original_words="reels only")
                return names, c.instructions, found, refused, secret, saved, badcat, muted, cats, edited, detail, same, again
        (names, instructions, found, refused, secret, saved, badcat, muted, cats, edited, detail, same,
         again) = asyncio.run(run())
        self.assertEqual(names, ["confirm_memory", "edit_memory", "get_memory", "link_memories", "list_categories",
                                 "mute_memory", "save_memory", "search_memories"])
        self.assertTrue(edited.startswith("Edited."), edited)
        self.assertIn("earlier wording", detail)
        self.assertIn("shop/marketing", same)          # the replacement kept the old category
        self.assertIn("already saved", again)
        self.assertIn("Never call save_memory without the user's yes", instructions)
        self.assertLess(len(instructions), 4096)
        self.assertIn("The shop will focus on reels", found)
        self.assertIn("A guess cannot replace", refused)
        self.assertIn("password or key", secret)
        self.assertTrue(saved.startswith("Saved."), saved)
        self.assertIn("no category", badcat)
        self.assertIn("Muted", muted)
        self.assertIn("shop/marketing (2)", cats)
        s = Store(self.db)
        try:
            self.assertEqual(len(s.all_memories()), 3)
            found = [m["text"] for m in s.recall("plan the reels schedule for the shop", task="content planning")]
            self.assertEqual(found[0], "Reels go out on Tuesdays and Fridays")
            self.assertNotIn("The shop focuses on reels, not posts", found)   # replaced, so it stays out
        finally:
            s.db.close()

    def test_installer_adds_and_removes_only_its_own_entries(self):
        proj = self.dir / "proj"
        (proj / ".claude").mkdir(parents=True)
        settings = proj / ".claude" / "settings.json"
        other = {"hooks": [{"type": "command", "command": "echo hi"}]}
        settings.write_text(json.dumps({"model": "x", "hooks": {"UserPromptSubmit": [other]},
                                        "permissions": {"allow": ["Bash(ls *)"]}}), "utf-8")
        (proj / ".mcp.json").write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}}), "utf-8")

        def install(*extra):
            subprocess.run([sys.executable, str(ROOT / "install.py"), "--project", str(proj), *extra],
                           check=True, capture_output=True, timeout=30)
        install("--db", self.db)
        install("--db", self.db)  # twice must not duplicate
        d = json.loads(settings.read_text("utf-8"))
        self.assertEqual(len(d["hooks"]["UserPromptSubmit"]), 2)
        self.assertEqual(len(d["hooks"]["SessionStart"]), 1)
        h = d["hooks"]["SessionStart"][0]["hooks"][0]
        self.assertEqual(h["args"][-2:], ["--db", self.db])
        self.assertIn("mcp__mnemo__search_memories", d["permissions"]["allow"])
        self.assertNotIn("mcp__mnemo__save_memory", d["permissions"]["allow"])
        m = json.loads((proj / ".mcp.json").read_text("utf-8"))
        self.assertEqual(sorted(m["mcpServers"]), ["mnemo", "other"])
        # the hook command the installer wrote really works
        r = subprocess.run([h["command"], *h["args"]], capture_output=True, timeout=30,
                           input=json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": "reels posts shop"}).encode())
        self.assertIn(b"focus on reels", r.stdout)
        install("--remove")
        d = json.loads(settings.read_text("utf-8"))
        self.assertEqual(d, {"model": "x", "hooks": {"UserPromptSubmit": [other]}, "permissions": {"allow": ["Bash(ls *)"]}})
        self.assertEqual(json.loads((proj / ".mcp.json").read_text("utf-8")), {"mcpServers": {"other": {"command": "x"}}})


if __name__ == "__main__":
    unittest.main()
