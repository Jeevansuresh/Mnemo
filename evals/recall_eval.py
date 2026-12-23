"""Measures recall: how often the right memory comes up for a question worded differently,
and how often unrelated prompts bring up anything. Made-up data.

Run:  python evals/recall_eval.py            (uses the cut-offs in store.py)
      python evals/recall_eval.py --grid     (tries a range of cut-offs)
"""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from mnemo import Store, store as store_module  # noqa: E402
from mnemo.embed import load  # noqa: E402

PAIRS = [  # (memory, a question about it that avoids its key words)
    ("Project Kite uses Postgres", "which database does Kite run on?"),
    ("Login uses email links, not passwords", "how do people sign in to the app?"),
    ("The shop will focus on reels, not posts", "what kind of short videos are we prioritising for social media?"),
    ("Sam knows a good video editor", "who could cut our footage?"),
    ("The support inbox is overloaded", "are customer help requests piling up?"),
    ("The user prefers short writing", "should I keep my drafts brief?"),
    ("The database systems exam is on 14 January", "when is my DBMS test?"),
    ("The client hates the colour blue", "what shade should I avoid in their designs?"),
    ("Invoices are sent on the first Monday of each month", "when do we bill customers?"),
    ("The API rate limit is 100 requests per minute", "how fast can I call the endpoint before getting throttled?"),
    ("Priya handles the acquisition paperwork", "who is doing the legal documents for the buyout?"),
    ("We deploy to production only on Thursdays", "what day do releases go live?"),
    ("The landing page converts at 3 percent", "what share of visitors sign up from the homepage?"),
    ("Standup is at 10am on weekdays", "what time is the daily team meeting?"),
    ("The mobile app is written in Flutter", "what framework is the phone client built with?"),
    ("Budget for ads is 500 dollars a month", "how much can we spend on paid promotion?"),
    ("The founder is allergic to peanuts", "any food restrictions for the team dinner?"),
    ("Refunds are allowed within 14 days", "how long can a buyer return an order?"),
    ("The cache was removed because it served stale prices", "why don't we store computed results any more?"),
    ("The logo should be green", "what is our brand colour?"),
    ("Use Python for prototypes", "which language for a quick proof of concept?"),
    ("The office wifi password policy is to rotate monthly", "how often are network credentials changed?"),
    ("Customer interviews happen every Friday", "when do we talk to users?"),
    ("The newsletter goes to 2,000 subscribers", "how big is our mailing list?"),
]
EXTRA = [  # more memories, so the right one has competition
    "The intern starts on 3 February", "Server costs doubled in November", "The pitch deck needs a pricing slide",
    "Arjun is the contact at the printing vendor", "Dark mode shipped in version 2.3", "The team offsite is in Goa",
    "Tests must pass before merging", "The onboarding email has a broken link", "Quarterly review is due in March",
    "The warehouse closes at 6pm", "Use the staging server for demos", "The podcast episode is 40 minutes long",
    "Analytics moved from Mixpanel to PostHog", "The college project is due on 20 April", "Payroll runs on the 28th",
    "The competitor raised their prices by 10 percent",
]
NOISE = [  # prompts that should bring up nothing
    "What is the capital of France?", "write a haiku about autumn", "fix the typo in this sentence",
    "explain how photosynthesis works", "convert 5 miles to kilometres", "what does this regex do",
    "thanks, that looks good", "can you make it a bit longer", "tell me a joke about cats", "what's 17 times 23",
    "rename this variable to something clearer", "why is the sky blue?", "summarise the plot of Hamlet",
    "how do I reverse a list in JavaScript?", "ok go ahead", "translate good morning into Spanish",
    "what year did the first moon landing happen?", "run the tests again", "explain what a binary tree is",
    "format this as a table",
]


def build(embedder):
    s = Store(embedder=embedder)
    rec = s.add_record("eval", "made-up data")
    ids = [s.save(m, rec, said_by="user", status="confirmed") for m, _ in PAIRS]
    for m in EXTRA:
        s.save(m, rec, said_by="user", status="confirmed")
    return s, ids


def measure(s, ids):
    found = first = shown = 0
    for (_, q), mid in zip(PAIRS, ids):
        got = [m["id"] for m in s.recall(q)]
        found += mid in got
        first += bool(got) and got[0] == mid
        shown += len(got)
    noisy = sum(bool(s.recall(q)) for q in NOISE)
    return found, first, shown / len(PAIRS), noisy


def main():
    n = len(PAIRS)
    s, ids = build(None)
    f, t, avg, noisy = measure(s, ids)
    print(f"words only        : right memory found {f}/{n}, on top {t}/{n}, shown per question {avg:.1f}, "
          f"unrelated prompts that brought something up {noisy}/{len(NOISE)}")
    emb = load()
    if emb is None:
        print("search by meaning is not set up; run: python -m mnemo.embed --download")
        return
    s, ids = build(emb)
    if "--grid" in sys.argv:
        for alone in (0.35, 0.38, 0.40, 0.42, 0.45, 0.50):
            for with_word in (0.20, 0.25, 0.30):
                store_module.SIM_ALONE, store_module.SIM_WITH_WORD = alone, with_word
                f, t, avg, noisy = measure(s, ids)
                print(f"alone {alone:.2f} with-word {with_word:.2f}: found {f}/{n}, on top {t}/{n}, "
                      f"shown {avg:.1f}, noise {noisy}/{len(NOISE)}")
    else:
        f, t, avg, noisy = measure(s, ids)
        print(f"words and meaning : right memory found {f}/{n}, on top {t}/{n}, shown per question {avg:.1f}, "
              f"unrelated prompts that brought something up {noisy}/{len(NOISE)}")


if __name__ == "__main__":
    main()
