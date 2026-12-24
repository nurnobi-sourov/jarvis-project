"""Verify-before-answer gate (2026-12-23 user feedback).

Jarvis kept answering/claiming done without checking the work
finished. Rule, in code not prompt: a step/task may only be reported
done when a verifier passed against real end-state, or the tool
result itself carries a verified marker. Empty/failed/partial/
unverified-mutating results are NOT done — they trigger repair or an
honest failure report. Speak steps claiming completion without a
verified step behind them are blocked from being marked done.
"""
from __future__ import annotations

import re

_DONE_CLAIM = re.compile(
    r"(hoye\s*geche|হয়ে\s*গেছে|hoise|হইছে|done|finished|complete|"
    r"khulechi|খুলেছি|korechi|করেছি|play\s*korchi|chaliyechi|"
    r"pathiyechi|পাঠিয়েছি|save\s*korechi|bosiyechi)", re.I)
_FAIL_HEAD = ("failed", "error", "could not", "cannot", "can't",
              "not found", "timeout", "unavailable", "blocked")
_PARTIAL = re.compile(r"\b(partial|partly|incomplete|baki|বাকি)\b", re.I)
_VERIFIED_MARK = re.compile(
    r"\b(verified|saved|typed|clicked|selected|found|closed|opened|"
    r"playing|sent)\b", re.I)
_READ_ONLY = {"get_url", "get_text", "list_tabs", "list_profiles",
              "get_state", "screenshot", "verify_page", "inspect_form",
              "dom_snapshot", "search", "web_search", "pc_info"}


def claims_done(text: str) -> bool:
    return bool(_DONE_CLAIM.search(text or ""))


def classify_result(result, tool: str = "", args: dict | None = None,
                    has_verifier: bool = False) -> dict:
    """{done_allowed, reason}. has_verifier=True means a real verifier
    already passed; this gate judges bare tool results."""
    text = str(result or "").strip()
    if has_verifier:
        return {"done_allowed": True, "reason": "verifier passed"}
    if not text:
        return {"done_allowed": False, "reason": "empty result"}
    low = text.lower()
    if low.startswith(("requested, not verified", "[confirmation_pending]",
                       "[working]", "still working", "waiting for the owner")):
        return {"done_allowed": False, "reason": "not verified yet"}
    if low.startswith(_FAIL_HEAD) or "do not claim" in low[:300]:
        return {"done_allowed": False, "reason": "tool reported failure"}
    if _PARTIAL.search(low[:200]):
        return {"done_allowed": False, "reason": "partial result"}
    action = str((args or {}).get("action") or "").lower()
    if action in _READ_ONLY or tool in _READ_ONLY:
        return {"done_allowed": True, "reason": "read-only result"}
    if _VERIFIED_MARK.search(text[:200]):
        return {"done_allowed": True, "reason": "verified marker"}
    if tool != "browser_control" or not action:
        # Non-browser tools carry their own planner verifiers; a bare
        # non-empty, non-failed result is their end-state report.
        return {"done_allowed": True, "reason": "tool result reported"}
    return {"done_allowed": False,
            "reason": "mutating step without verifier or verified marker"}


def speak_done_allowed(text: str, task_has_verified_step: bool) -> dict:
    if claims_done(text) and not task_has_verified_step:
        return {"done_allowed": False,
                "reason": "done claim without verified step"}
    return {"done_allowed": True, "reason": "ok"}
