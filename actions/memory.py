"""memory: search, correct and erase what Jarvis remembers."""
from __future__ import annotations

from datetime import datetime, timedelta

from core import confirm
from memory import archive, learn
from memory import memory_manager as mm


def _date(text: str) -> str:
    text = (text or "today").strip().lower()
    back = {"today": 0, "yesterday": 1}.get(text)
    if back is not None:
        return (datetime.now() - timedelta(days=back)).strftime("%Y-%m-%d")
    return datetime.strptime(text, "%Y-%m-%d").strftime("%Y-%m-%d")


def memory(parameters: dict | None = None, response=None, player=None,
           session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "search").lower().strip()
    query = " ".join(str(p.get("query") or "").split())
    if action == "search":
        return mm.search_memory(query, 12)
    if action == "day":
        try:
            date = _date(p.get("date"))
        except ValueError:
            return "Failed: give the date as YYYY-MM-DD, today or yesterday."
        rows = archive.day(date)
        return f"{date}: nothing was said." if not rows else f"{date}:\n" + "\n".join(
            f"{r['when'][11:]} {r['who']}: {r['text'][:220]}" for r in rows)
    if action == "learn":
        keys = learn.learn_now()
        return f"Verified: filed {', '.join(keys)}." if keys else "Nothing new to file."
    if action == "status":
        facts = [f for f in mm._all_facts(mm.load_memory()) if f[0] != "sessions"]
        s = archive.stats()
        return (f"{len(facts)} facts and {s['turns']} conversation turns"
                + (f" since {s['since']}" if s["since"] else "") + ".")
    if action == "forget":
        if len(query) < 3:
            return "Failed: say which word or phrase to forget."
        hit = archive.names(query)
        facts = [f"{k.replace('_', ' ')}: {v[:80]}" for c, k, v in
                 mm._all_facts(mm.load_memory()) if hit.search(v)
                 or hit.search(k.replace("_", " "))]

        def erase() -> str:
            count, open_ = mm.forget_words(query)
            if not open_:
                return "Failed: the memory is locked right now, nothing was forgotten."
            turns = archive.forget(query)
            return f"Verified: forgot {count} facts and {turns} conversation turns."
        return confirm.request(
            key=f"forget:{query}", title=f"Forget everything about \"{query[:60]}\"",
            detail="Every past message with these words, and these facts:\n"
                   + ("\n".join(facts[:60]) or "(none)") + "\nThis cannot be undone.", run=erase)
    return "Failed: action must be search, day, learn, status or forget."


TOOL = {
    "name": "memory",
    "description": (
        "Jarvis's long-term memory: every fact and every past conversation. Use 'search' "
        "when the user refers to anything from before (a person, a plan, 'the thing I told "
        "you', 'last week'), and always before saying you do not remember. 'day' lists what "
        "was said on a date. 'forget' erases a topic after an on-screen yes."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "search | day | status | learn (file new facts now) | "
                                      "forget"},
            "query": {"type": "STRING", "description": "Words, a name or a topic, in any "
                                                       "language or spelling"},
            "date": {"type": "STRING", "description": "For day: YYYY-MM-DD, today, yesterday"},
        },
        "required": ["action"],
    },
    "handler": memory,
}
