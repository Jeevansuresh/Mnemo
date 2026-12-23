import unittest

from mnemo import Store
from mnemo import embed

try:
    import numpy as np
except ImportError:
    np = None

GROUPS = [{"postgres", "database", "sql"}, {"login", "sign", "password", "email"}, {"reels", "videos", "posts"},
          {"france", "capital", "paris"}]


class FakeEmbedder:
    """Stands in for the model: words in the same group count as the same idea."""
    name = "fake"

    def encode(self, texts):
        rows = []
        for t in texts:
            words = set(t.lower().replace("?", " ").replace(",", " ").split())
            v = np.array([float(bool(words & g)) for g in GROUPS] + [0.01], dtype=np.float32)
            rows.append(v / np.linalg.norm(v))
        return np.stack(rows)


@unittest.skipIf(np is None, "needs numpy")
class MeaningTest(unittest.TestCase):
    def setUp(self):
        self.s = Store(embedder=FakeEmbedder())
        self.rec = self.s.add_record("test", "original words")

    def save(self, text, **kw):
        return self.s.save(text, self.rec, said_by=kw.pop("said_by", "user"), status=kw.pop("status", "confirmed"), **kw)

    def test_finds_a_memory_that_shares_no_words(self):
        kite = self.save("Project Kite uses Postgres")
        self.save("Login uses email links")
        self.assertEqual([m["id"] for m in self.s.recall("which database is it?")], [kite])
        self.assertEqual([m["id"] for m in self.s.search("database")], [kite])
        self.assertEqual(self.s.recall("what is the capital of France?"), [])

    def test_without_the_model_it_falls_back_to_words(self):
        plain = Store()
        rec = plain.add_record("test", "x")
        plain.save("Project Kite uses Postgres", rec, said_by="user", status="confirmed")
        self.assertEqual(plain.recall("which database is it?"), [])
        self.assertEqual(len(plain.recall("Kite Postgres")), 1)

    def test_similar_spots_a_memory_that_says_the_same_thing(self):
        kite = self.save("Project Kite uses Postgres")
        other = self.save("Login uses email links")
        twin = self.save("Kite runs on a sql database")
        self.assertEqual([m["id"] for m, _ in self.s.similar(twin)], [kite])
        self.assertEqual(self.s.similar(other), [])
        self.save("Kite moved to another sql system", replaces=kite)
        self.assertNotIn(kite, [m["id"] for m, _ in self.s.similar(twin)])   # replaced ones do not count

    def test_replaced_and_muted_memories_stay_out(self):
        old = self.save("We use the MySQL database", said_by="ai", status="guessed")
        new = self.save("We use Postgres", replaces=old)
        self.assertEqual([m["id"] for m in self.s.recall("which sql system?")], [new])
        self.assertEqual({m["id"] for m in self.s.search("sql", include_past=True)}, {old, new})
        self.s.mute(new)
        self.assertEqual(self.s.recall("which sql system?"), [])

    def test_edit_and_delete_keep_the_index_in_step(self):
        m = self.save("Project Kite uses Postgres")
        self.s.edit(m, text="Project Kite makes short videos")
        self.assertEqual(self.s.recall("which database is it?"), [])
        self.assertEqual([x["id"] for x in self.s.recall("any reels planned?")], [m])
        self.s.delete(m)
        self.assertEqual(self.s.db.execute("SELECT COUNT(*) FROM vectors").fetchone()[0], 0)

    def test_reindex_prepares_memories_saved_without_the_model(self):
        self.s.embedder = None
        m = self.save("Project Kite uses Postgres")
        self.assertEqual(self.s.recall("which database is it?"), [])
        self.s.embedder = FakeEmbedder()
        self.assertEqual(self.s.reindex(), 1)
        self.assertEqual(self.s.reindex(), 0)
        self.assertEqual([x["id"] for x in self.s.recall("which database is it?")], [m])

    def test_an_edit_without_the_model_drops_the_stale_entry(self):
        m = self.save("Project Kite uses Postgres")
        self.s.embedder = None
        self.s.edit(m, text="Project Kite makes short videos")
        self.s.embedder = FakeEmbedder()
        self.assertEqual(self.s.recall("which database is it?"), [])
        self.s.reindex()
        self.assertEqual(len(self.s.recall("any reels planned?")), 1)

    @unittest.skipUnless(embed.load() is not None, "the real model is not downloaded")
    def test_the_real_model(self):
        s = Store(embedder=embed.load())
        rec = s.add_record("test", "x")
        kite = s.save("Project Kite uses Postgres", rec, said_by="user", status="confirmed")
        login = s.save("Login uses email links, not passwords", rec, said_by="user", status="confirmed")
        self.assertEqual(s.recall("which database does Kite run on?")[0]["id"], kite)
        self.assertEqual(s.recall("how do people sign in to the app?")[0]["id"], login)
        self.assertEqual(s.recall("What is the capital of France?"), [])
        v = embed.load().encode(["a", "b"])
        self.assertEqual(v.shape, (2, embed.DIM))


if __name__ == "__main__":
    unittest.main()
