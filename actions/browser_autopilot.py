"""browser_autopilot: hand Jarvis a whole job in the browser.

The work itself is in core/web: a checklist from the owner's command, real
input through the browser, a check of every point, and the owner's yes before
anything is sent, bought, posted or deleted. Works on macOS, Windows and Linux.
"""
from __future__ import annotations

from typing import Any

from core.web import agent, link


def is_autopilot_running() -> bool:
    return agent.busy()


def stop_autopilot() -> str:
    return agent.stop()


def steer_autopilot(instruction: str) -> str:
    """'' when there is no task to add this to."""
    return agent.steer(instruction)


def _voice(speak: Any):
    """How a result is handed to the live voice."""
    def tell(text: str) -> None:
        if speak is None or not text:
            return
        if text.startswith("Verified:"):
            order = ("Browser task COMPLETED & VERIFIED. Report ONLY what was verified, in one or two short, "
                     "natural sentences in the user's language; give the answer itself if one was asked for")
        elif text.startswith("NEEDS_INPUT:"):
            order = ("Browser task PAUSED, not complete. Say briefly what the user has to do or tell you, and "
                     "nothing more. When they have told you, call browser_autopilot(action='steer', "
                     "instruction=<their answer>): the task goes on from where it stands")
        elif text.startswith("Stopped: you said no"):
            order = "The user declined this step. Accept it in a few words; do not try another way"
        else:
            order = ("Browser task NOT complete or NOT confirmed. Never claim it is done. Say honestly in one or "
                     "two sentences what is done, what is open and why. action='steer' continues it")
        speak(f"[INTERNAL] {order}. Never say 'অটোমেশন' or 'অটোপাইলট'. RESULT: {text}")
    return tell


def _start(p: dict, player: Any, speak: Any, sync: bool = False) -> str:
    tell = _voice(speak)

    def log(text: str) -> None:
        if player:
            try:
                player.write_log(f"[Browser] {text}")
            except Exception:
                pass
        if text.startswith("NEEDS_INPUT:"):
            tell(text)
        elif "press Allow" in text:
            tell(f"NEEDS_INPUT: {text}")

    def finished(text: str) -> None:
        log(text) if not text.startswith("NEEDS_INPUT:") else None
        tell(text)
    goal = next((str(p[k]).strip() for k in ("goal", "task", "description", "instruction") if p.get(k)), "")
    where = str(p.get("where") or "auto").lower().strip()
    got = agent.start(goal, log, finished, wait=1800 if sync else min(60.0, float(p.get("wait") or 2)),
                      browser=str(p.get("browser") or ""), where=where if where in ("mine", "own") else "auto",
                      steps=int(p.get("max_steps") or agent.MAX_STEPS))
    return got


def run_autopilot(goal: str, browser: str = "chrome", max_steps: int = agent.MAX_STEPS, player: Any = None,
                  speak: Any = None, **_old: Any) -> str:
    """Do it now and return the result."""
    return _start({"goal": goal, "browser": browser, "max_steps": max_steps}, player, speak, sync=True)


def start_autopilot(goal: str, browser: str = "chrome", max_steps: int = agent.MAX_STEPS, player: Any = None,
                    speak: Any = None, restart: bool = False) -> str:
    return _start({"goal": goal, "browser": browser, "max_steps": max_steps}, player, speak)


def browser_autopilot(parameters: dict | None = None, response: Any = None, player: Any = None,
                      speak: Any = None, session_memory: Any = None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "run").lower().strip()
    if action == "stop":
        return stop_autopilot()
    if action == "status":
        return agent.report()
    if action in ("steer", "continue"):
        note = str(p.get("instruction") or p.get("goal") or p.get("task") or "").strip()
        done = steer_autopilot(note)
        if done or not note:
            return done or "There is no browser task to go on with."
        return _start({**p, "goal": note}, player, speak)
    if action == "setup":
        problem = link.engine_problem()
        name = link.pick(str(p.get("browser") or ""))
        if problem or not name:
            return f"Failed: {problem or 'no Chromium-type browser is installed'}."
        live = link.current(name)
        return (f"Engine ready with {name}. " + (
            f"Connected to {'your own' if live.kind == 'owner' else 'my own'} {name} window. " if live else "") + (
            f"Your {name} is shared: I work in it once you press Allow." if link.owner_ready(name) else
            f"I work in my own {name} window, where sign-ins stay after you made them once. "
            f"Better still, {link.how_to_share(name)}."))
    if action in ("run", "start", "start_flow", "execute"):
        return _start(p, player, speak, sync=bool(p.get("sync")))
    return f"Unknown browser_autopilot action: {action}. Use run, steer, stop, status or setup."


TOOL = {
    "name": "browser_autopilot",
    "description": (
        "Does a WHOLE job on any website by itself, on macOS, Windows and Linux: finds the site, reads "
        "pages (frames, tables, PDFs), fills forms, picks from lists, calendars and suggestions, "
        "filters, compares, uploads, downloads, works across tabs, and answers questions from what it "
        "read. It keeps a checklist of everything the user asked and proves each point before saying "
        "done. It asks the user on screen before it sends, buys, posts, submits or deletes, and hands "
        "sign-ins, codes and CAPTCHAs to the user, then goes on by itself. Use it for every task of "
        "more than one step in a web page: orders, bookings, forms, Gmail, Facebook, Ads Manager, "
        "dashboards, research on a given site. Returns at once; the result is told to you later. When "
        "calling it say ONLY 2-4 natural words naming the action (e.g. 'কবিতা অ্যাকাউন্ট খুলছি।'), never "
        "'অটোমেশন' or 'অটোপাইলট'."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description":
                       "run (a new task; replaces a running one) | steer (add to, correct or answer the "
                       "current task, also after NEEDS_INPUT) | status | stop | setup (which browser is "
                       "used and how to share the user's own)"},
            "goal": {"type": "STRING", "description":
                     "The user's full command with EVERY detail they gave: names, numbers, dates, limits, "
                     "order, file paths, sites. Leave nothing out and add nothing they did not say"},
            "instruction": {"type": "STRING", "description": "For steer: the user's addition or answer"},
            "browser": {"type": "STRING", "description": "chrome, edge, brave, ... only if the user named one"},
            "where": {"type": "STRING", "description":
                      "auto (default) | mine (the user's own browser window) | own (Jarvis's window)"},
            "max_steps": {"type": "INTEGER", "description": "Most steps, default 80, at most 150"},
        },
        "required": ["action"],
    },
    "handler": browser_autopilot,
}
