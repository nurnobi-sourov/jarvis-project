"""pc_operator: hand Jarvis a whole job inside desktop apps."""
from __future__ import annotations

from core.pc import operator, skills


def pc_operator(parameters: dict | None = None, response=None, player=None, speak=None,
                session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "run").lower().strip()
    goal = str(p.get("goal") or "").strip()
    if action in ("run", "start"):
        def log(text):
            if player:
                try:
                    player.write_log(f"[Operator] {text}")
                except Exception:
                    pass

        def finished(text):
            log(text)
            if speak:
                speak(f"[DESKTOP TASK] {text}")
        return operator.start(goal, str(p.get("app") or ""), log, finished,
                              wait=min(60.0, float(p.get("wait") or 6)))
    if action == "status":
        return operator.report()
    if action == "steer":
        return operator.steer(goal)
    if action == "stop":
        return operator.stop()
    if action == "learned":
        items = skills.load()
        return f"{len(items)} learned tasks: " + "; ".join(
            f"{r['goal'][:80]} ({r['app']})" for r in items[:20])
    if action == "forget":
        return f"Verified: forgot {skills.forget(goal)} learned tasks."
    return "Failed: action must be run, status, steer, stop, learned or forget."


TOOL = {
    "name": "pc_operator",
    "description": (
        "An operator that does a WHOLE job inside desktop apps by itself: it looks at the "
        "app, decides, acts, checks the result, and remembers what worked. It has its own "
        "cursor, so the user keeps working meanwhile. Use for any multi-step task in a "
        "desktop app (Notes, TextEdit, Finder, Excel, Settings, Calculator, Explorer...). "
        "For websites use browser_autopilot. For one single action use pc_control. It "
        "stops for the user's confirmation before sending, deleting, paying and the like."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description":
                       "run | status | steer (correct the running job) | stop | learned "
                       "(what it remembers) | forget"},
            "goal": {"type": "STRING", "description":
                     "The full task with every name, text and value the user gave; for "
                     "steer, the correction"},
            "app": {"type": "STRING", "description": "The app to work in, if known"},
        },
        "required": ["action"],
    },
    "handler": pc_operator,
}
