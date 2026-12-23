# Mnemo

A personal memory layer for AI assistants. One memory that sits outside any single model.

- Every memory is one fact, linked to the original text it came from.
- Each one records who said it and whether it is confirmed or a guess.
- A changed fact replaces the old one, and the old one is kept as history.
- You approve what is saved, see what is used, and can mute anything.

## Status

Early, but usable with Claude Code.

| Part | State |
|---|---|
| Store: save, replace, link, mute, edit, word search | Built and tested |
| Dashboard: organised view, all memories, map | Built and tested |
| Claude Code connection: MCP server, auto-recall hook, installer | Built and tested |
| Search by meaning, with a small model that runs on your computer | Built and tested |
| Bulk import of pasted text, mail, other chats | Not built |
| Other AI apps | Not built |

## Set up

Needs Python 3.11 or later.

```
pip install -r requirements.txt
```

Then download the model for search by meaning, once (about 90 MB, kept in `~/.mnemo/models`):

```
python -m mnemo.embed --download
```

Both steps are optional for the store and dashboard. Without the model, Mnemo searches by words only.

## Connect it to Claude Code

For one project folder:

```
python install.py --project path/to/your/project
```

For every project:

```
python install.py --user
```

Add `--remove` to disconnect. The installer only adds and removes its own entries.

What it sets up:

- **Auto-recall.** Before Claude answers, a hook looks for memories related to your prompt and hands Claude a few, or none. Claude lists the ones it used under "Memories used".
- **Tools.** Claude can search the memory, and can save, confirm, mute and link memories.
- **You approve saves.** Claude is told to show exactly what it would save and wait for your yes. Claude Code also asks permission before each save. Searching does not ask.

Your memory lives in `~/.mnemo/mnemo.db` unless you set `MNEMO_DB` or pass `--db`.

## How memories are found

Two searches run together and their results are merged:

- **By words.** Good for exact names and rare terms.
- **By meaning.** A small model (all-MiniLM-L6-v2) turns each memory into numbers, so "which database do we use?" finds "Project Kite uses Postgres". It runs on your computer, and no memory text is sent anywhere.

Each memory is indexed with its description and keywords, which is why Claude is asked to write both when saving. Replaced and muted memories are left out either way.

`python evals/recall_eval.py` measures this on made-up data. On 24 questions worded to share no key word with their memory, word search found 0 and the combined search found 20. Of 20 unrelated prompts, 3 brought something up. It is a small test, so treat the numbers as a rough guide.

## Open the dashboard

```
python run_dashboard.py
```

Then open http://127.0.0.1:8765. Add `--demo` to see made-up memories without touching your own.

The dashboard only listens on this computer, and it refuses requests that come from other websites.

## Run the tests

```
python -m unittest discover -s tests -t .
```
