# Mnemo

A personal memory layer for AI assistants. One memory that sits outside any single model.

- Every memory is one fact, linked to the original text it came from.
- Each one records who said it and whether it is confirmed or a guess.
- A changed fact replaces the old one, and the old one is kept as history.
- You approve what is saved, see what is used, and can mute anything.

## Status

Early. The store and the dashboard work. Nothing saves memories automatically yet.

| Part | State |
|---|---|
| Store: save, replace, link, mute, edit, word search | Built and tested |
| Dashboard: organised view, all memories, map | Built and tested |
| Search by meaning | Not built |
| Sorter: turns chats into memories using AI | Not built |
| MCP server and Claude Code hooks | Not built |

## Try the dashboard

Needs Python 3.11 or later. There is nothing to install.

```
python run_dashboard.py --demo
```

Then open http://127.0.0.1:8765. `--demo` shows made-up memories and saves nothing.

Without `--demo` it opens your own memory file, which is `~/.mnemo/mnemo.db` unless you set `MNEMO_DB` or pass `--db`. That file is empty until the sorter and the Claude Code connection are built.

The dashboard only listens on this computer, and it refuses requests that come from other websites.

## Run the tests

```
python -m unittest discover -s tests -t .
```
