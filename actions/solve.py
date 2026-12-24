"""solve: hand Jarvis a problem, not a command."""
from __future__ import annotations

from core import solver


def solve(parameters: dict | None = None, response=None, player=None, speak=None,
          session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "start").lower().strip()
    problem = str(p.get("problem") or "").strip()

    def log(text):
        if player:
            try:
                player.write_log(f"[Solver] {text}")
            except Exception:
                pass

    def finished(text):
        log(text)
        if speak:
            speak(f"[SOLVED TASK] {text}")
    wait = min(60.0, float(p.get("wait") or 8))
    if action in ("start", "run"):
        return solver.start(problem, log, finished, wait)
    if action in ("answer", "continue"):
        return solver.add(problem or "Continue where you stopped.", log, finished, wait)
    if action == "status":
        return solver.report()
    if action == "stop":
        return solver.stop()
    return "Failed: action must be start, answer, status or stop."


TOOL = {
    "name": "solve",
    "description": (
        "Jarvis's own problem solver, for anything without one obvious tool and for every "
        "'how do I', 'why does this not work', 'find out', 'make me', 'fix' request. It works "
        "like a person: understands the need, plans, searches the web, reads pages, writes "
        "and runs code safely, uses files, apps, the phone and every other tool, learns from "
        "errors, tries another way, checks the result and leaves finished files in "
        "~/JarvisWork. Before telling the user something cannot be done, call this."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description":
                       "start | answer (reply to its question, correct it, or continue "
                       "earlier work) | status | stop"},
            "problem": {"type": "STRING", "description":
                        "The whole problem in the user's words with every detail, name, path "
                        "and error text; for answer, what the user said"},
        },
        "required": ["action"],
    },
    "handler": solve,
}
