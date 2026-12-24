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
# Audit 2026-12-24 P0-7: a bare verb in the tool's own claim ("Clicked",
# "Typed", "Opened") is NOT verification — "Clicked, opened wrong
# profile, video not playing" used to pass as done. Only an explicit
# read-back marker counts: "Verified: ...", "COMPLETED & VERIFIED",
# or a saved file path that can be checked.
_VERIFIED_MARK = re.compile(
    r"(verified\s*[:—-]|completed\s*&\s*verified|"
    r"saved\s*[:—-]\s*\S|verified\s+arranged|verified\s+howar)",
    re.I)
_FAIL_ANYWHERE = re.compile(
    r"\b(wrong profile|not playing|not typed|not clicked|not opened|"
    r"not verified|unverified|did not|do not claim|verification failed|"
    r"login wall|checkpoint)\b", re.I)
_MUTATING_TOOLS = {
    "send_message", "social_media", "email_manager", "payment",
    "browser_autopilot", "computer_control", "pc_operator",
    "file_controller", "shell", "python_exec", "business_ops",
    "work_product", "comms_draft", "data_ops", "mac_ops",
}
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
    if _FAIL_ANYWHERE.search(low[:400]):
        return {"done_allowed": False,
                "reason": "result reports wrong/unverified state"}
    action = str((args or {}).get("action") or "").lower()
    if action in _READ_ONLY or tool in _READ_ONLY:
        return {"done_allowed": True, "reason": "read-only result"}
    if _VERIFIED_MARK.search(text[:300]):
        return {"done_allowed": True, "reason": "verified read-back marker"}
    if tool in _MUTATING_TOOLS:
        return {"done_allowed": False,
                "reason": "mutating tool without verified read-back"}
    if tool != "browser_control" or not action:
        # Read/report tools: a bare non-empty, non-failed result is
        # their end-state report.
        return {"done_allowed": True, "reason": "tool result reported"}
    return {"done_allowed": False,
            "reason": "mutating step without verifier or verified marker"}


def speak_done_allowed(text: str, task_has_verified_step: bool) -> dict:
    if claims_done(text) and not task_has_verified_step:
        return {"done_allowed": False,
                "reason": "done claim without verified step"}
    return {"done_allowed": True, "reason": "ok"}
