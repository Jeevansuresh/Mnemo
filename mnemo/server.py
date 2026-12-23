"""Mnemo's MCP server: how an AI app reads and writes the memory.

Run:  python -m mnemo.server      (talks over stdin and stdout, as MCP clients expect)
"""
from mcp.server.mcpserver import MCPServer

from .store import LINK_KINDS, MnemoError, describe, open_default

INSTRUCTIONS = """Mnemo is the user's own long-term memory. It holds facts, decisions and preferences from their past work, each with the original words it came from.

USING MEMORIES
- Relevant memories may be added to a prompt automatically under "Mnemo memories". You can also call search_memories.
- Whenever a memory shaped your answer, end the answer with a line "Memories used:" listing each one as #id and its text. If none did, say nothing.
- A "confirmed" memory is something the user said. A "guessed" memory is only an AI's guess: treat it as a hint and say it is a guess.
- If a memory seems wrong or out of date, tell the user. Do not quietly ignore it.
- If the user says not to bring something up, call mute_memory.

SAVING MEMORIES
- Never call save_memory without the user's yes. First show what you would save, exactly as it would be stored: the text, type, categories, said by, status, and what it replaces. Then wait.
- Propose saving in one batch at a natural end of the work, or when asked. A clear decision can be proposed straight away.
- One fact per memory, in one plain sentence that makes sense on its own. Split a decision and a task into two.
- Worth saving: decisions and their reasons, preferences, facts about people and projects, promises, things that changed. Not worth saving: small talk, anything obvious from the code, one-off details.
- status is "confirmed" only for what the user actually said. Anything you worked out yourself is "guessed", with said_by "ai".
- original_words must be the user's real words, copied, not rewritten.
- If the fact itself changed, pass the old memory's id as replaces. The old one is kept as history, and the new one stays in its categories. A guess cannot replace a confirmed memory.
- If only the wording, description or keywords need fixing and the fact is the same, use edit_memory, not replaces. Show the new wording and wait for a yes first.
- Before proposing, compare with the memories you were shown. Do not propose a fact that is already saved, and do not repeat one fact across two new memories.
- Keep to what the user said. Do not turn their words into something more specific ("50 50 directors" is not "50% of the shares"); if it is unclear, ask.
- Use only categories from list_categories. If none fits, leave categories empty and you may suggest a new one; only the user can add it, in the dashboard.
- Always fill in description (one line of context: which project, why it matters) and keywords (other words someone might use for the same thing, such as "short videos" for reels). They are how the memory gets found later by a differently worded question.
- Never save passwords, keys or tokens.
"""

server = MCPServer("mnemo", instructions=INSTRUCTIONS, version="0.1.0")
_store = None


def store():
    global _store
    if _store is None:
        _store = open_default()
    return _store


def _safe(fn):
    try:
        return fn()
    except MnemoError as e:
        return f"Not done: {e}"


@server.tool()
async def search_memories(query: str, task: str = "", category: str = "", include_past: bool = False) -> str:
    """Search the user's memory by words. Returns matching memories with their ids and original words.

    task: a few words for the kind of work being done (for example "content planning"); memories the
    user muted for that kind of task are left out. category: ranks memories in that category higher.
    include_past: also return facts that were later replaced (use for questions about the past).
    """
    hits = store().search(query, task=task, category=category or None, include_past=include_past, limit=8)
    if not hits:
        return "No memories match."
    return "\n".join(describe(m) for m in hits)


@server.tool()
async def get_memory(memory_id: int) -> str:
    """Everything about one memory: its original words, links, and earlier wordings."""
    def run():
        m = store().get(memory_id)
        lines = [describe(m)]
        for l in m["links"]:
            arrow = f"{l['kind']} #{l['other']}" if l["direction"] == "out" else f"#{l['other']} {l['kind']} this"
            lines.append(f"    link: {arrow}")
        for v in m["versions"]:
            lines.append(f"    earlier wording ({v['changed_at'][:10]}): {v['text']}")
        if m["muted_for"]:
            lines.append("    muted for: " + ", ".join(s or "everything" for s in m["muted_for"]))
        return "\n".join(lines)
    return _safe(run)


@server.tool()
async def list_categories() -> str:
    """The categories the user has set up. Memories may only be filed into these."""
    cats = store().categories()
    if not cats:
        return "The user has not set up any categories yet. Save with no categories."
    return "\n".join(f"{c['path']} ({c['count']})" for c in cats)


@server.tool()
async def save_memory(text: str, original_words: str, said_by: str = "user", status: str = "confirmed",
                type: str = "fact", categories: list[str] | None = None, replaces: int | None = None,
                description: str = "", keywords: str = "") -> str:
    """Save one memory. Only call this after the user has seen the proposal and said yes.

    text: the fact, in one plain sentence. original_words: the user's exact words it came from.
    said_by: "user", "ai", or a person's name. status: "confirmed" (the user said it) or "guessed".
    type: fact, decision, preference, event or task. categories: from list_categories only.
    replaces: id of the memory this one supersedes. description: one line of context (always give one).
    keywords: other words for the same idea, comma separated (always give some).
    """
    def run():
        s = store()
        rec = s.add_record("claude-code", original_words)
        mid = s.save(text, rec, said_by=said_by, status=status, type=type, description=description,
                     keywords=keywords, categories=categories or [], replaces=replaces)
        out = "Saved.\n" + describe(s.get(mid))
        near = s.similar(mid)
        if near:
            out += ("\nThis is very close to a memory that is already saved. Tell the user, and if they say the"
                    " same thing offer to keep one:\n" + "\n".join(describe(m, proof=False) for m, _ in near))
        return out
    return _safe(run)


@server.tool()
async def edit_memory(memory_id: int, text: str = "", description: str = "", keywords: str = "") -> str:
    """Fix the wording, description or keywords of a memory whose fact has not changed. Only after the user's yes.

    Leave a field empty to keep it as it is. The earlier wording is kept. If the fact itself changed,
    use save_memory with replaces instead.
    """
    def run():
        s = store()
        s.edit(memory_id, text=text or None, description=description or None, keywords=keywords or None)
        return "Edited.\n" + describe(s.get(memory_id))
    return _safe(run)


@server.tool()
async def confirm_memory(memory_id: int) -> str:
    """Turn a guessed memory into a confirmed one. Only after the user has said it is right."""
    return _safe(lambda: (store().confirm(memory_id), "Confirmed.\n" + describe(store().get(memory_id)))[1])


@server.tool()
async def mute_memory(memory_id: int, task: str = "") -> str:
    """Stop bringing a memory up, when the user asks. task: the kind of work to mute it for; empty means always.

    The memory stays saved. The user can unmute it in the dashboard.
    """
    return _safe(lambda: (store().mute(memory_id, task),
                          f"Muted #{memory_id} for {task or 'everything'}.")[1])


@server.tool()
async def link_memories(from_id: int, to_id: int, kind: str) -> str:
    """Link two memories that are really related. kind is one of: replaces, because of, part of, related to.

    Read it as a sentence: <from> is because of <to>; <from> is part of <to>.
    """
    return _safe(lambda: (store().link(from_id, to_id, kind), f"Linked #{from_id} {kind} #{to_id}.")[1])


def main():
    server.run("stdio")


if __name__ == "__main__":
    main()
