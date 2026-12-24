"""Regression for the 2026-12-24 live voice test.

Scenario (user watched the real screen, ground truth via messages):
trial ai profile -> new tab -> YouTube -> MrBeast search -> first
title/channel -> Facebook in a NEW tab -> both tabs must survive ->
lost tab must be recovered, not apologised for.

These tests drive the trust-layer logic with recorded browser state
(simulated state, real logic). The Mac/Chrome read-back itself is
only provable on the user's machine — see handback notes.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from core.trust import (TaskLedger, archive_stale_ledger, profile_verdict,
                        recovery_plan, speech_decision, verify_search,
                        verify_tabs_preserved)

YT = {"id": "101", "window": 1, "title": "MrBeast - YouTube",
      "url": "https://www.youtube.com/results?search_query=MrBeast"}
FB = {"id": "102", "window": 1, "title": "Facebook",
      "url": "https://www.facebook.com/"}


# ── A. One mouth ────────────────────────────────────────────────────

def test_narration_never_speaks():
    for line in [
        "কাজ শুরু হয়েছে, ধাপে ধাপে আপনাকে জানানো হবে",
        "worker ধাপে জানিয়ে দেবে, অপেক্ষা করুন",
        "দুঃখিত, আবার চেষ্টা করছি",
        "আমি পুরোপুরি প্রস্তুত ছিলাম না",
        "verify করছি, একটু অপেক্ষা করুন",
        "kaj shuru hoyeche, dhape janano hobe",
        "পরে কথা হবে",
    ]:
        assert speech_decision(line)["speak"] is False, line


def test_stale_session_never_announced():
    line = "আগের session-এ কিছু কাজ বাকি ছিল, করব নাকি বাতিল করে দেব?"
    assert speech_decision(line)["speak"] is False


def test_approval_only_for_risk():
    assert speech_decision(
        "Facebook খুলতে approval দিন")["speak"] is False
    assert speech_decision(
        "Video publish করতে approval লাগবে")["speak"] is True
    assert speech_decision(
        "client-কে message send করতে approval লাগবে")["speak"] is True


def test_verified_result_and_blocked_speak_once():
    assert speech_decision(
        "Verified: new tab at facebook.com; tabs 1->2, all previous kept",
        verified=True)["speak"] is True
    assert speech_decision(
        "Blocked: profile identity unreadable")["speak"] is True
    # Unverified progress stays silent (status opposite to reality).
    assert speech_decision("YouTube tab চলে এসেছে")["speak"] is False


# ── B. Proof before done ────────────────────────────────────────────

def test_facebook_new_tab_must_keep_youtube_tab():
    ok = verify_tabs_preserved([YT], [YT, FB],
                               new_url_contains="facebook.com")
    assert ok["ok"], ok
    # The exact live failure: Facebook opened, YouTube tab gone.
    lost = verify_tabs_preserved([YT], [FB],
                                 new_url_contains="facebook.com")
    assert not lost["ok"] and lost["lost"] == [YT]


def test_recovery_before_apology():
    assert recovery_plan([YT], 0) == ["reopen_closed_tab"]
    assert recovery_plan([YT], 1) == [f"open_new_tab:{YT['url']}"]
    assert recovery_plan([YT], 2) == ["report_blocked"]


def test_search_must_match_query_exactly():
    # Live failure: box held "Jarvis", results read as MrBeast's.
    bad = verify_search("MrBeast", search_box_text="Jarvis",
                        result_url="https://www.youtube.com/results"
                                   "?search_query=Jarvis")
    assert not bad["ok"]
    good = verify_search("MrBeast", search_box_text="MrBeast",
                         result_url=YT["url"])
    assert good["ok"], good
    unverified = verify_search("MrBeast")
    assert not unverified["ok"]


def test_unknown_profile_is_never_success():
    assert profile_verdict("match")["ok"] is True
    assert profile_verdict("mismatch")["ok"] is False
    assert profile_verdict("unknown")["ok"] is False


# ── C/F. Ledger: evidence, checkpoint, stale archive ────────────────

def test_ledger_requires_evidence_and_survives_restart(tmp_path):
    path = str(tmp_path / "ledger.json")
    led = TaskLedger("trial ai: YouTube MrBeast + Facebook tab",
                     profile="trial ai", path=path)
    i = led.add_step("switch profile", "front profile reads trial ai")
    j = led.add_step("facebook new tab", "both tabs present by id")
    assert led.complete_step(i, "")["ok"] is False      # no evidence
    assert led.complete_step(i, "Verified: front='trial ai'")["ok"]
    led.fail_step(j, "youtube tab lost")
    assert led.steps[j]["status"] == "retry"            # recover first
    led.complete_step(j, "tabs 1->2, ids 101+102 present")
    again = TaskLedger.load(path)                       # checkpoint
    assert again is not None
    assert "2/2 steps verified" in again.report()


def test_stale_ledger_archived_silently(tmp_path):
    path = str(tmp_path / "ledger.json")
    TaskLedger("old task", path=path).add_step("x", "y")
    assert archive_stale_ledger(path) is True
    assert not os.path.exists(path)
    assert archive_stale_ledger(path) is False
