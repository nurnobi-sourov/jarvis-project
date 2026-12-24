"""What the desktop operator has learned: recipes that were verified to work.

A recipe is the goal, the app and the steps by control *name*, never by screen
position, so it survives a moved window. Text is kept only when it was part of
the goal; anything else the operator typed could be private and is not stored.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

from core.pc.host import ROOT

PATH = Path(os.environ.get("JARVIS_PC_SKILLS") or ROOT / "memory" / "pc_skills.json")
_MAX = 200
_lock = threading.RLock()
_STOP = set("the a an to of in on for and my me please jarvis koro kore dao ta te er "
            "e i ar and then app apps ektu".split())


def _words(goal: str) -> set[str]:
    return {w for w in re.findall(r"[^\W_]+", goal.lower()) if w not in _STOP}


def _key(goal: str) -> str:
    return " ".join(re.findall(r"[^\W_]+", goal.lower()))


def load() -> list[dict]:
    with _lock:
        try:
            data = json.loads(PATH.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []


def _save(items: list[dict]) -> None:
    items = sorted(items, key=lambda r: r.get("used", 0), reverse=True)[:_MAX]
    tmp = PATH.with_suffix(".tmp")
    PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, PATH)


def exact(goal: str) -> dict | None:
    k = _key(goal)
    return next((r for r in load() if r["key"] == k and r.get("replayable")), None)


def similar(goal: str, count: int = 2) -> list[dict]:
    mine = _words(goal)
    scored = []
    for r in load():
        theirs = _words(r["goal"])
        if mine and theirs:
            score = len(mine & theirs) / len(mine | theirs)
            if score >= 0.4:
                scored.append((score, r))
    return [r for _s, r in sorted(scored, key=lambda x: -x[0])[:count]]


def learn(goal: str, app: str, steps: list[dict], evidence: str = "") -> None:
    """Called only after a run whose end state was verified."""
    kept, replayable = [], bool(evidence)
    for s in steps:
        s = {k: v for k, v in s.items() if k in ("do", "target", "text", "app", "keys",
                                                 "path", "direction", "url", "unnamed") and v not in (None, "", False)}
        said = str(s.get("text") or "").lower()
        numbers = re.findall(r"\d+(?:\.\d+)?", said)
        sum_from_goal = s["do"] == "keypad" and numbers and all(
            re.search(rf"(?<![\d.]){re.escape(n)}(?![\d.]*\d)", goal) for n in numbers)
        if said and said not in goal.lower() and not sum_from_goal:
            s["text"], replayable = "<not stored>", False
        kept.append(s)
    with _lock:
        items = [r for r in load() if r["key"] != _key(goal)]
        items.append({"key": _key(goal), "goal": goal[:300], "app": app, "steps": kept,
                      "evidence": evidence[:120], "replayable": replayable,
                      "fails": 0, "used": time.time()})
        _save(items)


def result(goal: str, worked: bool) -> None:
    """A recipe that stops working twice in a row is forgotten."""
    with _lock:
        items = load()
        for r in items:
            if r["key"] == _key(goal):
                r["used"] = time.time()
                r["fails"] = 0 if worked else r.get("fails", 0) + 1
        _save([r for r in items if r.get("fails", 0) < 2])


def forget(goal: str = "") -> int:
    with _lock:
        items = load()
        left = [r for r in items if goal and r["key"] != _key(goal)]
        _save(left)
        return len(items) - len(left)
