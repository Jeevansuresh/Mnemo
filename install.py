"""Connects Mnemo to Claude Code, or disconnects it.

  python install.py --project <folder>     connect for one project folder
  python install.py --user                 connect for every project (edits ~/.claude/settings.json)
  add --remove to disconnect, --db <file> to use a memory file other than ~/.mnemo/mnemo.db

Run it with the Python that has the 'mcp' package installed; that Python is the one Claude Code will use.
"""
import argparse
import json
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
EVENTS = ("UserPromptSubmit", "SessionStart")
TOOLS = ["mcp__mnemo__search_memories", "mcp__mnemo__get_memory", "mcp__mnemo__list_categories"]


def _load(path):
    return json.loads(path.read_text("utf-8")) if path.exists() else {}


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", "utf-8")


def _is_ours(group):
    return any("run_hook.py" in " ".join(h.get("args") or []) and "mnemo" in " ".join(h.get("args") or []).lower()
               for h in group.get("hooks", []))


def set_hooks(settings_path, db, remove):
    """Add or remove Mnemo's two hooks and its read-only tool permissions. Everything else is left alone."""
    data = _load(settings_path)
    hooks = data.setdefault("hooks", {})
    extra = ["--db", db] if db else []
    for event in EVENTS:
        groups = [g for g in hooks.get(event, []) if not _is_ours(g)]
        if not remove:
            groups.append({"hooks": [{"type": "command", "command": sys.executable,
                                      "args": [str(HERE / "run_hook.py"), *extra], "timeout": 10}]})
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    if not hooks:
        data.pop("hooks")
    # Reading memories needs no prompt each time. Saving and muting still ask.
    allow = [t for t in data.get("permissions", {}).get("allow", []) if t not in TOOLS]
    if not remove:
        allow += TOOLS
    if allow:
        data.setdefault("permissions", {})["allow"] = allow
    elif "permissions" in data:
        data["permissions"].pop("allow", None)
        if not data["permissions"]:
            data.pop("permissions")
    _write(settings_path, data)


def server_entry(db):
    return {"command": sys.executable, "args": [str(HERE / "run_server.py"), *(["--db", db] if db else [])]}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Connect Mnemo to Claude Code.")
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--project", metavar="FOLDER")
    where.add_argument("--user", action="store_true")
    ap.add_argument("--db", default=None)
    ap.add_argument("--remove", action="store_true")
    a = ap.parse_args(argv)
    if a.project:
        folder = pathlib.Path(a.project).resolve()
        set_hooks(folder / ".claude" / "settings.json", a.db, a.remove)
        mcp_path = folder / ".mcp.json"
        data = _load(mcp_path)
        servers = data.setdefault("mcpServers", {})
        servers.pop("mnemo", None)
        if not a.remove:
            servers["mnemo"] = server_entry(a.db)
        _write(mcp_path, data)
        print(("Disconnected Mnemo from " if a.remove else "Connected Mnemo to ") + str(folder))
        if not a.remove:
            print("Start Claude Code in that folder and approve the 'mnemo' server when it asks.")
    else:
        set_hooks(pathlib.Path.home() / ".claude" / "settings.json", a.db, a.remove)
        subprocess.run(["claude", "mcp", "remove", "mnemo", "-s", "user"], capture_output=True)
        if not a.remove:
            e = server_entry(a.db)
            subprocess.run(["claude", "mcp", "add", "-s", "user", "mnemo", "--", e["command"], *e["args"]], check=True)
        print("Disconnected Mnemo from Claude Code." if a.remove else "Connected Mnemo to Claude Code for every project.")


if __name__ == "__main__":
    main()
