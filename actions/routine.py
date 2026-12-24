"""routine: several things under one name, done together, on request or by the clock."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from core import reminders, reminders_job, when


def _file() -> Path:
    return Path(os.environ.get("JARVIS_HOME") or Path.home() / ".jarvis") / "routines.json"


def _all() -> dict[str, list[str]]:
    try:
        return json.loads(_file().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _keep(table: dict) -> None:
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(table, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def orders(name: str) -> str:
    """What the model is told to do when the routine runs."""
    steps = _all().get(name)
    if not steps:
        return ""
    return (f"Routine '{name}'. The user set it up. Carry out each step now, in this order, with "
            "its own tool; every step keeps its usual on-screen yes. Go on if one fails. At the "
            "end say in one sentence what worked and what did not.\n"
            + "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)))


def _match(name: str, table: dict) -> str:
    low = name.lower().strip()
    if low in table:
        return low
    hit = [k for k in table if low and (low in k or k in low)]
    return hit[0] if len(hit) == 1 else ""


def routine(parameters: dict | None = None, response=None, player=None,
            session_memory=None) -> str:
    p = parameters or {}
    action, said = str(p.get("action") or "").lower().strip(), str(p.get("name") or "").strip()
    try:
        table = _all()
    except (OSError, ValueError) as e:
        return f"Failed: the routines cannot be read ({e}). Nothing was changed."
    if action == "list":
        times = {r["text"]: r for r in reminders.listing() if r["kind"] == "routine"}
        return "\n".join(f"{n}: " + " → ".join(s) + (f" [next {times[n]['due'][:16]}]"
                                                     if n in times else "")
                         for n, s in table.items()) or "No routines yet."
    if action == "save":
        steps = [re.sub(r"^\s*\d+[.)]\s*", "", s).strip()
                 for s in re.split(r"\n|;|\s→\s", str(p.get("steps") or ""))]
        steps = [s for s in steps if s]
        if not said or not steps:
            return "Failed: a routine needs a name and its steps."
        table[said.lower()] = steps[:20]
        _keep(table)
        return f"Verified: routine '{said.lower()}' is saved with {len(steps[:20])} steps:\n" + \
            "\n".join(f"{i}. {s}" for i, s in enumerate(steps[:20], 1))
    name = _match(said, table)
    if not name:
        return "Failed: which routine? There are: " + (", ".join(table) or "none") + "."
    clock = [r for r in reminders.listing() if r["kind"] == "routine" and r["text"] == name]
    if action == "run":
        return orders(name)
    if action == "delete":
        del table[name]
        _keep(table)
        for r in clock:
            reminders.close(r["id"], "cancelled")
        return f"Verified: routine '{name}' is gone."
    if action == "schedule":
        try:
            got = when.parse(str(p.get("when") or ""))
        except ValueError as e:
            return f"Failed: {e}."
        if got is None:
            return "Failed: say when, for example 'every day at 8 am'."
        for r in clock:
            reminders.close(r["id"], "cancelled")
        reminders.add(name, got.due, repeat=got.repeat, until=got.until, kind="routine")
        return (f"Verified: '{name}' runs {when.say(got.due)}"
                + (f", repeating {got.repeat}" if got.repeat else "")
                + ". Jarvis must be open then; if it is closed, a window says so."
                + (f" ASSUMED ({got.guessed}): tell the user the full time." if got.guessed else "")
                + reminders_job.ensure())
    if action == "unschedule":
        for r in clock:
            reminders.close(r["id"], "cancelled")
        return f"Verified: '{name}' no longer runs by itself."
    return "Failed: action must be save, run, list, schedule, unschedule or delete."


TOOL = {
    "name": "routine",
    "description": (
        "Several things under one name: 'good morning', 'leaving the house', 'start work'. save "
        "with the steps in plain words, run when the user says the name, schedule for a fixed "
        "time. To save 'what you just did' or 'like on Monday', read it from activity first and "
        "save those steps."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description":
                       "save | run | list | schedule | unschedule | delete"},
            "name": {"type": "STRING", "description": "The routine's name"},
            "steps": {"type": "STRING", "description": "save: one step per line, each complete "
                                                       "in itself"},
            "when": {"type": "STRING", "description": "schedule: 'every day at 8 am', 'proti "
                                                      "shukrobar sokal 10 ta'"},
        },
        "required": ["action"],
    },
    "handler": routine,
}
