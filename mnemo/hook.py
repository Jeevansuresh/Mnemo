"""Auto-recall for Claude Code. Claude Code runs this as a hook and passes the event on stdin.

On each prompt it looks for related memories and hands them to Claude before it answers.
It stays silent if anything goes wrong, and falls back to word search if search by meaning is not set up.
"""
import json
import os
import sys

LIMIT = 9000  # characters; Claude Code caps added context at about 10,000


def context_for(event, store):
    from .store import describe
    name = event.get("hook_event_name")
    if name == "UserPromptSubmit":
        hits = store.recall(event.get("prompt") or "")
        if not hits:
            return ""
        lines = ["Mnemo memories that may relate to this prompt (the user's own long-term memory):"]
        lines += [describe(m) for m in hits]
        lines.append('If any of these shaped your answer, end with a line "Memories used:" listing each as #id and '
                     'its text. Ignore the ones that do not apply. A "guessed" memory is only a hint.')
        return "\n".join(lines)
    if name == "SessionStart":
        n = store.db.execute("SELECT COUNT(*) FROM memories WHERE replaced_by IS NULL").fetchone()[0]
        cats = ", ".join(c["path"] for c in store.categories()) or "none yet"
        return (f"Mnemo, the user's long-term memory, is connected: {n} current memories. Categories: {cats}. "
                "Related memories are added to prompts automatically. Before saving anything with save_memory, "
                "show the user exactly what would be saved and wait for a yes.")
    return ""


def main():
    try:
        from .store import Store, default_db
        event = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "{}")
        path = default_db()
        if not os.path.exists(path):
            return
        store = Store(path)
        if event.get("hook_event_name") == "UserPromptSubmit" and store.db.execute(
                "SELECT 1 FROM memories LIMIT 1").fetchone():
            from .embed import load
            store.embedder = load()  # search by meaning, if it is set up; otherwise words only
            store.reindex()  # prepares any memory saved before search by meaning was set up
        text = context_for(event, store)[:LIMIT]
        if text:
            out = {"hookSpecificOutput": {"hookEventName": event.get("hook_event_name"), "additionalContext": text}}
            sys.stdout.buffer.write(json.dumps(out).encode("utf-8"))
    except Exception:
        pass  # a memory problem must never block the user's prompt


if __name__ == "__main__":
    main()
