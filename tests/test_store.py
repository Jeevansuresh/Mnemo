import unittest

from mnemo import MnemoError, Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.s = Store()
        self.s.add_category("shop/marketing")
        self.s.add_category("shop/tech")
        self.rec = self.s.add_record("claude-code", "we're going with reels from now on")

    def save(self, text, **kw):
        kw.setdefault("said_by", "user")
        kw.setdefault("status", "confirmed")
        return self.s.save(text, self.rec, **kw)

    def test_memory_keeps_its_proof(self):
        m = self.s.get(self.save("The shop will focus on reels"))
        self.assertEqual(m["proof_text"], "we're going with reels from now on")
        self.assertEqual(m["proof_source"], "claude-code")

    def test_no_memory_without_a_record(self):
        with self.assertRaises(MnemoError):
            self.s.save("No proof", 999, said_by="user", status="confirmed")

    def test_replacing_keeps_the_old_one_as_history(self):
        old = self.save("Posts work best", said_by="ai", status="guessed")
        new = self.save("Reels work best", replaces=old)
        o = self.s.get(old)
        self.assertEqual(o["replaced_by"], new)
        self.assertIsNotNone(o["true_until"])
        self.assertIn({"kind": "replaces", "other": old, "direction": "out"}, self.s.get(new)["links"])
        self.assertEqual([m["id"] for m in self.s.search("work best")], [new])
        self.assertEqual({m["id"] for m in self.s.search("work best", include_past=True)}, {old, new})

    def test_a_guess_cannot_replace_a_confirmed_fact(self):
        old = self.save("Reels work best")
        with self.assertRaises(MnemoError):
            self.save("Posts work best", said_by="ai", status="guessed", replaces=old)
        self.assertIsNone(self.s.get(old)["replaced_by"])
        self.assertEqual(len(self.s.search("posts")), 0)

    def test_confirm_turns_a_guess_into_a_fact(self):
        g = self.save("The user prefers short writing", said_by="ai", status="guessed")
        self.s.confirm(g)
        self.assertEqual(self.s.get(g)["status"], "confirmed")

    def test_secrets_are_refused(self):
        for text in ("the admin password is hunter2", "use key sk-abcdefghijklmnop1234", "API_KEY=abc123"):
            with self.assertRaises(MnemoError):
                self.save(text)
        self.save("We should rotate the password policy every quarter")

    def test_unknown_category_is_refused(self):
        with self.assertRaises(MnemoError):
            self.save("Something", categories=["made-up"])

    def test_one_memory_in_many_categories_and_refiling(self):
        m = self.save("Launch video needs the new login flow", categories=["shop/marketing", "shop/tech"])
        self.assertEqual(self.s.get(m)["categories"], ["shop/marketing", "shop/tech"])
        self.s.set_categories(m, ["shop/tech"])
        got = self.s.get(m)
        self.assertEqual(got["categories"], ["shop/tech"])
        self.assertEqual(got["text"], "Launch video needs the new login flow")

    def test_links_need_a_known_kind(self):
        a, b = self.save("Login uses email links"), self.save("Support inbox is overloaded")
        with self.assertRaises(MnemoError):
            self.s.link(a, b, "similar")
        self.s.link(a, b, "because of")
        self.assertIn({"kind": "because of", "other": a, "direction": "in"}, self.s.get(b)["links"])

    def test_mute_for_one_task_or_everywhere(self):
        m = self.save("Sam knows a good video editor")
        self.s.mute(m, "content planning")
        self.assertEqual(self.s.search("video editor", task="content planning"), [])
        self.assertEqual(len(self.s.search("video editor", task="hiring")), 1)
        self.s.mute(m)
        self.assertEqual(self.s.search("video editor", task="hiring"), [])
        self.assertEqual(len(self.s.search("video editor", include_muted=True)), 1)
        self.s.unmute(m)
        self.s.unmute(m, "content planning")
        self.assertEqual(len(self.s.search("video editor")), 1)

    def test_replacement_stays_in_the_old_category(self):
        old = self.save("Posts work best", categories=["shop/marketing"])
        new = self.save("Reels work best", replaces=old)
        self.assertEqual(self.s.get(new)["categories"], ["shop/marketing"])
        both = self.save("Reels and stories work best", replaces=new, categories=["shop/tech"])
        self.assertEqual(sorted(self.s.get(both)["categories"]), ["shop/marketing", "shop/tech"])

    def test_same_text_is_not_saved_twice(self):
        old = self.save("Reels work best.")
        with self.assertRaises(MnemoError):
            self.save("reels  work best", replaces=old)      # a replacement that changes nothing
        with self.assertRaises(MnemoError):
            self.save("Reels work best")                     # a plain repeat
        self.assertIsNone(self.s.get(old)["replaced_by"])
        new = self.save("Stories work best", replaces=old)
        self.save("Reels work best", replaces=new)           # going back to an old fact is a real change

    def test_edit_that_changes_nothing_is_refused(self):
        m = self.save("Reels work best")
        with self.assertRaises(MnemoError):
            self.s.edit(m, text="Reels work best")
        with self.assertRaises(MnemoError):
            self.s.edit(m, text="  ")
        self.assertEqual(self.s.get(m)["versions"], [])

    def test_search_puts_current_before_replaced(self):
        old = self.save("Posts get the most views for the shop")
        new = self.save("Reels beat posts", replaces=old)
        hits = self.s.search("posts views shop", include_past=True)
        self.assertEqual([h["id"] for h in hits], [new, old])

    def test_deleting_a_replacement_brings_the_old_one_back(self):
        old = self.save("Posts get the most views for the shop")
        new = self.save("Reels beat posts", replaces=old)
        self.s.delete(new)
        m = self.s.get(old)
        self.assertEqual((m["replaced_by"], m["true_until"], m["links"]), (None, None, []))
        self.assertEqual([h["id"] for h in self.s.search("posts views shop")], [old])

    def test_edit_keeps_the_earlier_version(self):
        m = self.save("Launch is in March")
        self.s.edit(m, text="Launch is in April")
        got = self.s.get(m)
        self.assertEqual(got["text"], "Launch is in April")
        self.assertEqual(got["versions"][0]["text"], "Launch is in March")
        self.assertEqual(len(self.s.search("April")), 1)
        self.assertEqual(self.s.search("March"), [])

    def test_category_ranks_but_does_not_hide(self):
        a = self.save("Budget for reels is small", categories=["shop/marketing"])
        b = self.save("Budget for servers is small", categories=["shop/tech"])
        self.assertEqual([m["id"] for m in self.s.search("budget small", category="shop/tech")], [b, a])
        self.assertEqual([m["id"] for m in self.s.search("budget small", category="shop")][:2].__len__(), 2)
        only = self.s.search("budget small", category="shop/tech", only_category=True)
        self.assertEqual([m["id"] for m in only], [b])

    def test_delete_removes_the_memory_but_not_the_record(self):
        m = self.save("Temporary note")
        self.s.delete(m)
        self.assertEqual(self.s.search("temporary"), [])
        with self.assertRaises(MnemoError):
            self.s.get(m)
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM records").fetchone()[0], 1)

    def test_search_handles_odd_input_and_word_forms(self):
        self.save("Project Kite uses Postgres")
        self.assertEqual(self.s.search('"" AND ( *'), [])
        self.assertEqual(len(self.s.search("using postgres?")), 1)
        self.assertEqual(self.s.search("database"), [])  # word search alone misses meaning

    def test_rename_category_moves_the_ones_inside(self):
        m = self.save("Reels budget", categories=["shop/marketing"])
        self.s.rename_category("shop", "mm")
        self.assertEqual([c["path"] for c in self.s.categories()], ["mm", "mm/marketing", "mm/tech"])
        self.s.rename_category("mm", "monkey")
        self.assertEqual([c["path"] for c in self.s.categories()], ["monkey", "monkey/marketing", "monkey/tech"])
        self.assertEqual(self.s.get(m)["categories"], ["monkey/marketing"])
        with self.assertRaises(MnemoError):
            self.s.rename_category("monkey/tech", "monkey/marketing")
        with self.assertRaises(MnemoError):
            self.s.rename_category("monkey", "monkey/inner")

    def test_delete_category_keeps_its_memories(self):
        m = self.save("Reels budget", categories=["shop/marketing"])
        self.s.add_category("shops")
        self.s.delete_category("shop")
        self.assertEqual([c["path"] for c in self.s.categories()], ["shops"])
        self.assertEqual(self.s.get(m)["categories"], [])
        self.assertEqual([x["id"] for x in self.s.all_memories()], [m])

    def test_recall_picks_related_memories_or_none(self):
        reels = self.save("The shop will focus on reels, not posts", categories=["shop/marketing"])
        self.save("Login uses email links, not passwords", categories=["shop/tech"])
        got = self.s.recall("Plan next week's reels and posts for the shop")
        self.assertEqual([m["id"] for m in got], [reels])
        self.assertEqual(self.s.recall("What is the capital of France?"), [])
        self.assertEqual(self.s.recall("Can you help me with this please"), [])
        self.assertEqual(self.s.recall("write the shop newsletter"), [])  # one shared word is not enough

    def test_recall_skips_replaced_and_muted(self):
        old = self.save("Posts work best for the shop", said_by="ai", status="guessed")
        new = self.save("Reels work best for the shop", replaces=old)
        self.assertEqual([m["id"] for m in self.s.recall("what works best for the shop?")], [new])
        self.s.mute(new, "planning")
        self.assertEqual(self.s.recall("what works best for the shop?", task="planning"), [])
        self.assertEqual(len(self.s.recall("what works best for the shop?")), 1)


if __name__ == "__main__":
    unittest.main()
