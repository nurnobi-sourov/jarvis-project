"""activity: what Jarvis did, when, and how it ended. Read from the journal."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from core import journal, solver, when

_SELF = {"activity", "recall_memory", "save_memory"}
_BAD = ("failed", "could not", "error", "blocked", "not sent", "not done", "not undone", "not verified",
        "requested, not verified", "unknown", "cannot", "timed out", "tool '")


def _day(text: str) -> date:
    """today, yesterday, monday (the last one) or YYYY-MM-DD."""
    t, today = (text or "today").strip().lower(), date.today()
    if t in ("today", "aj", "ajke", "আজ", "আজকে"):
        return today
    if t in ("yesterday", "gotokal", "kal", "গতকাল", "কাল"):       # looking back, not ahead
        return today - timedelta(days=1)
    name = when._WORDS.get(when._n(t), t)
    if name in when.DAYS:
        return today - timedelta(days=(today.weekday() - when.DAYS.index(name)) % 7 or 7)
    return date.fromisoformat(t)


def ended(result: str) -> str:
    """ok | failed | open, from what the tool said about itself."""
    low = (result or "").strip().lower()
    if not low:
        return "open"
    if low.startswith("verified"):
        return "ok"
    if low.startswith(("[working]", "[confirmation_pending]")) or "waiting for" in low[:80]:
        return "open"
    return "failed" if any(low.startswith(b) or b in low[:60] for b in _BAD) else "ok"


def _args(args: dict) -> str:
    return ", ".join(f"{k}={str(v)[:60]}" for k, v in (args or {}).items() if v not in ("", None))


def rows(day: date) -> list[dict]:
    if journal._DIR is None:
        return []
    try:
        lines = (journal._DIR / f"{day.isoformat()}.jsonl").read_text("utf-8").splitlines()
    except OSError:
        return []
    out, open_ = [], {}
    for text in lines:
        try:
            r = json.loads(text)
            at = datetime.fromisoformat(r["ts"]).astimezone()
        except (ValueError, KeyError, TypeError):
            continue
        event, tool = r.get("event"), r.get("tool") or r.get("verb") or ""
        if event == "voice_tool_call" and tool not in _SELF:
            row = {"at": at, "tool": tool, "args": journal.hide(r.get("args") or {}), "result": ""}
            out.append(row)
            open_.setdefault(tool, []).append(row)
        elif event == "voice_tool_result" and open_.get(tool):
            open_[tool].pop(0)["result"] = str(r.get("result") or "")
        elif event in ("step_done", "step_error", "step_timeout", "step_verify_fail"):
            bad = "" if event == "step_done" else "Failed: "
            out.append({"at": at, "tool": tool, "args": journal.hide(r.get("args") or {}),
                        "result": bad + str(r.get("result") or r.get("error") or event)})
        elif event == "notify":
            continue
    return out


def activity(parameters: dict | None = None, response=None, player=None,
             session_memory=None) -> str:
    p = parameters or {}
    try:
        day = _day(str(p.get("day") or ""))
    except ValueError:
        return "Failed: give the day as today, yesterday, a weekday or YYYY-MM-DD."
    everything = str(p.get("all")).lower() == "true"
    only = str(p.get("only") or "").lower()
    words = str(p.get("words") or "").lower().split()
    got = rows(day)
    if not got:
        return f"The journal has nothing for {day}. That means nothing was recorded, not that " \
               "nothing happened."
    shown = []
    for r in got:
        r["end"] = ended(r["result"])
        looked = r["end"] == "ok" and solver._looks(r["tool"], r["args"])
        if (looked and not everything and not words) or (only and r["end"] != only):
            continue
        if words and not all(w in f"{r['tool']} {r['args']} {r['result']}".lower() for w in words):
            continue
        shown.append(r)
    count = {k: sum(ended(r["result"]) == k for r in got) for k in ("ok", "failed", "open")}
    head = (f"{day:%A %d %B}: {len(got)} actions, {count['ok']} went through, {count['failed']} "
            f"failed, {count['open']} without a known end.")
    if len(got) > len(shown):
        head += f" Shown: {min(len(shown), 40)}" + ("" if everything or words or only else
                                                    " (only looking things up is left out)") + "."
    mark = {"ok": "ok", "failed": "FAILED", "open": "NO KNOWN END"}
    return head + "\n" + "\n".join(
        f"{r['at']:%H:%M} {r['tool']} ({_args(r['args'])}) [{mark[r['end']]}] "
        f"{' '.join(r['result'].split())[:140]}" for r in shown[-40:])


TOOL = {
    "name": "activity",
    "description": (
        "The record of what YOU did: every tool, its values, and how it ended, failures "
        "included. Use it for 'what did you do today?', 'did you really send it?', 'why did you "
        "do that?', 'what failed?', and to repeat something 'like you did on Monday'. Answer "
        "from this record, not from memory."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "day": {"type": "STRING", "description": "today (default), yesterday, a weekday, or "
                                                     "YYYY-MM-DD"},
            "words": {"type": "STRING", "description": "Only entries with these words"},
            "only": {"type": "STRING", "description": "failed | open | ok"},
            "all": {"type": "BOOLEAN", "description": "Also searches and other looking up"},
        },
        "required": [],
    },
    "handler": activity,
}
