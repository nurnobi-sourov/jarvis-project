"""Turns conversation into lasting facts without waiting to be asked.

save_memory only runs when the voice model thinks of it, which it often does
not. After every few exchanges this reads the new turns once and files what is
worth keeping. Known keys are shown to the model so a changed fact updates its
old entry instead of standing next to it.
"""
from __future__ import annotations

import re
import threading
import time

from memory import memory_manager as mm

EVERY = 6                                # user turns between two passes
_CATEGORIES = {"identity", "preferences", "projects", "relationships", "wishes", "notes"}
# Never written down, whatever the model says.
_SECRET = re.compile(
    r"pass(word|code|phrase)|\bpin\b|\botp\b|cvv|api.?key|token|secret|card.?n|"
    r"\b(?:\d[ -]?){13,19}\b|\bsk-\w|AIza\w|পাসওয়ার্ড|পিন", re.I)

_PROMPT = """Read this conversation between a user and their assistant JARVIS and extract \
what will still matter weeks from now.

ALREADY KNOWN (category/key: value):
{known}

CONVERSATION:
{talk}

Keep only what the USER stated about themselves, their people, work, projects, devices, \
tastes, routines, plans, decisions, and how they want JARVIS to behave (corrections count \
double). Skip commands, small talk, search results, things JARVIS said, guesses, and \
anything from a video or web page. Never keep passwords, codes, card or account numbers.
If a known fact changed, reuse its exact category and key. Write values in English, but \
keep names as spoken.
Reply with JSON: {{"facts": [{{"category": "identity|preferences|projects|relationships|\
wishes|notes", "key": "short_snake_case", "value": "one short sentence"}}], \
"unfinished": "what the user still wants done, or empty"}}"""

_lock = threading.Lock()
_count = 0
_last_ts = time.time()


def store(got: dict | None) -> list[str]:
    """File an extraction. Returns the keys that were written."""
    if not isinstance(got, dict):
        return []
    update: dict = {}
    for f in (got.get("facts") or [])[:15]:
        if not isinstance(f, dict):
            continue
        cat = str(f.get("category") or "notes").lower().strip()
        key = re.sub(r"\W+", "_", str(f.get("key") or "").lower()).strip("_")[:60]
        value = " ".join(str(f.get("value") or "").split())[:300]
        if not key or len(value) < 2 or _SECRET.search(f"{key.replace('_', ' ')} {value}"):
            continue
        update.setdefault(cat if cat in _CATEGORIES else "notes", {})[key] = {"value": value}
    left = " ".join(str(got.get("unfinished") or "").split())[:300]
    if left and not _SECRET.search(left):
        update.setdefault("notes", {})["unfinished_task"] = {"value": left}
    elif "unfinished" in got:
        mm.forget("unfinished_task")     # it was finished or dropped
    if update:
        mm.update_memory(update)
    return [f"{c}/{k}" for c, items in update.items() for k in items]


def learn_now(ask=None) -> list[str]:
    """One pass over the turns since the last one."""
    global _last_ts
    with _lock:
        turns = [t for t in mm.load_recent_turns() if float(t.get("ts") or 0) > _last_ts]
        if not any(t["role"] == "user" for t in turns):
            return []
        known = "\n".join(f"{c}/{k}: {v[:120]}" for c, k, v in
                          mm._all_facts(mm.load_memory()) if c in _CATEGORIES)[:5000]
        talk = "\n".join(("USER: " if t["role"] == "user" else "JARVIS: ") + t["text"]
                         for t in turns)[-9000:]
        prompt = _PROMPT.format(known=known or "(nothing yet)", talk=talk)
        if ask is None:
            from core.model_router import call_json
            got, _who = call_json(prompt, "", timeout_s=30)
        else:
            got = ask(prompt)
        if not isinstance(got, dict):
            return []                    # no model right now; these turns stay due
        _last_ts = float(turns[-1]["ts"])
        return store(got)


def note_user_turn() -> None:
    """Called once per user turn. Starts a pass in the background when due."""
    global _count
    _count += 1
    if _count >= EVERY:
        _count = 0
        threading.Thread(target=_quiet, daemon=True, name="memory-learn").start()


def _quiet() -> None:
    try:
        keys = learn_now()
        if keys:
            print(f"[Memory] learned from conversation: {', '.join(keys)}")
    except Exception as e:
        print(f"[Memory] ⚠️ learning pass: {type(e).__name__}: {e}")
