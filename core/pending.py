"""Some tools answer before they are finished: "[WORKING] ..." while a job runs
in the background, or "[CONFIRMATION_PENDING] ..." while the user is asked.
Neither is a result. Whoever has to judge the result waits here for the real one.
"""
from __future__ import annotations

import time
from typing import Callable

from core import confirm

DECLINED = "Declined: the user said NO to this step. Do not try it another way."
UNANSWERED = "Declined: the user did not answer the question on screen."


def is_pending(text) -> bool:
    text = str(text or "")
    return text.startswith("[WORKING]") or "[CONFIRMATION_PENDING]" in text[:200]


def _job(tool: str):
    if tool in ("pc_operator", "phone"):
        from core.pc import operator
        return operator
    if tool == "browser_autopilot":
        from core.web import agent
        return agent
    if tool == "solve":
        from core import solver
        return solver
    if tool == "backup":
        from actions import backup
        return backup
    return None


def settle(tool: str, text: str, halted: Callable[[], object] = lambda: False,
           limit: float = 1900.0) -> str:
    """Block until `text` has become a result."""
    text = str(text or "")
    if "[CONFIRMATION_PENDING]" in text[:200]:
        got = confirm.outcome(confirm.ticket())
        text = {"declined": DECLINED, "expired": UNANSWERED}.get(got, got)
    if not text.startswith(("[WORKING]", "Still working", "WAITING")):
        return text
    job, until = _job(tool), time.monotonic() + limit
    if job is None:
        return text
    while time.monotonic() < until and not halted():
        text = job.report()
        if text.startswith("WAITING"):
            asked = confirm.ticket()
            if asked is None or asked.settled.is_set() and asked.outcome in (
                    "declined", "expired"):
                time.sleep(0.5)              # the job closes itself on a no
                text = job.report()
                return UNANSWERED if text.startswith("WAITING") else text
        elif not text.startswith("Still working"):
            break
        time.sleep(0.5)
    return text
