"""Honest repair: the user says "wrong" -> admit, diagnose, repair, re-verify.

Live failure (2026-12-23): Jarvis got it wrong (wrong Chrome profile), the
user said so, and the assistant deflected instead of fixing it. This
module is the code-side protocol for the repair turn:

    1. admit once  — no apology loop, no excuse, no invented cause
    2. diagnose    — read the ACTUAL state with a tool
    3. repair      — do the thing again, correctly
    4. re-verify   — read the state back
    5. report      — verified facts only; say what stays unverified

It also marks the previous claim as unproven, so the verify-before-answer
gate cannot let the old "done" stand after the user has said it was wrong.
"""
from __future__ import annotations

import re

_CORRECTION = re.compile(
    r"\b(wrong|not that|that'?s not|incorrect|eta na|e to na|"
    r"wrong profile|wrong tab|wrong window|misleading|not correct|"
    r"didn'?t work|hoyni|hoy nai|kore na|thik na|galat|bhul)\b"
    r"|হয়\s*নাই|হয়নি|ভুল|ঠিক\s*না|এটা\s*না|হচ্ছে\s*না", re.I)

_STAGES = ("admit", "diagnose", "repair", "reverify")


def is_correction(text: str) -> bool:
    """True when the user is telling Jarvis the last answer was wrong."""
    return bool(_CORRECTION.search((text or "").lower()))


def instruction(kind: str = "general", evidence: str = "") -> str:
    """The internal instruction for the model during the repair turn."""
    seen = (evidence or "").strip()
    return (
        "The user says you are WRONG. Do this in the next turns, in order. "
        "(1) Admit it once, in one clause — no apology loop, no excuse, no "
        "invented cause, no blaming the user's words. "
        "(2) DIAGNOSE with a tool: read the ACTUAL state now (list_profiles / "
        "get_state / list_tabs / get_url — whichever matches the last action) "
        "and state what the state really is. "
        "(3) REPAIR: do it again, correctly. "
        "(4) RE-VERIFY: read the state back after the repair. "
        "(5) REPORT only verified facts, and name anything still unverified. "
        "Never say 'done' before step 4."
        + (f" Last observed: {seen[:200]}." if seen else ""))


class RepairCycle:
    """State machine for one repair episode."""

    def __init__(self, kind: str = "general", evidence: str = ""):
        self.kind = kind
        self.evidence = evidence
        self.admitted = False
        self.diagnosed = False
        self.repaired = False
        self.reverified = False

    def stage(self) -> str:
        if not self.admitted:
            return "admit"
        if not self.diagnosed:
            return "diagnose"
        if not self.repaired:
            return "repair"
        if not self.reverified:
            return "reverify"
        return "report"

    def advance(self, stage: str) -> None:
        stage = str(stage or "").lower()
        if stage in ("admit", "admitted"):
            self.admitted = True
        elif stage in ("diagnose", "diagnosed"):
            self.diagnosed = True
        elif stage in ("repair", "repaired"):
            self.repaired = True
        elif stage in ("reverify", "reverified", "verify", "verified"):
            self.reverified = True

    def done(self) -> bool:
        return self.admitted and self.diagnosed and self.repaired \
            and self.reverified

    def summary(self) -> str:
        return (f"repair[{self.kind}] stage={self.stage()} "
                f"admitted={self.admitted} diagnosed={self.diagnosed} "
                f"repaired={self.repaired} reverified={self.reverified}")
