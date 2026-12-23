"""Minimax round (2026-12-23): live-path guards for the four live failures.

Covers, as pure/deterministic logic:
  1. profile identity verification (tri-state: match / mismatch / unknown)
  2. honest claim wording - "Verified" only on a positive read-back
  3. asked-A / did-B tool-call blocking
  4. verify-before-claim evidence gate
  5. serious-register (tone) gate
  6. honest repair cycle (admit -> diagnose -> repair -> re-verify)

SIMULATED, not macOS-tested: no real Chrome, no real profile, no real
Gemini session is involved here. The macOS AppleScript paths are asserted
by source inspection only - they need the user's Mac to exercise.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import answer_relevance as ar
from core import profile_verify as pv
from core import repair as rp
from core import tone_guard as tg
from core import tool_relevance as tr
from core.verify_gate import classify_result, speak_done_allowed, claims_done


PROFILE = {
    "dir": "Profile 3",
    "name": "trial ai",
    "gaia": "trial ai",
    "shortcut": "trial ai",
    "email": "trial@example.com",
    "display": "trial ai",
}


# -- 1. profile identity: tri-state, unreadable is NOT a match ------------
def test_profile_identity_match_mismatch_unknown():
    assert pv.classify_front("trial ai", PROFILE)["state"] == "match"
    assert pv.classify_front("trial ai - trial@example.com",
                             PROFILE)["state"] == "match"
    assert pv.classify_front("Md Nurnobi", PROFILE)["state"] == "mismatch"
    # THE BUG: an unreadable front-window identity used to count as a match.
    assert pv.classify_front("", PROFILE)["state"] == "unknown"
    assert pv.is_verified("", PROFILE) is False
    assert pv.is_verified("trial ai", PROFILE) is True
    # Ambiguous subset ("trial") must not be treated as the same profile.
    assert pv.classify_front("trial", PROFILE)["state"] == "mismatch"


def test_profile_claim_wording_is_honest():
    ok = pv.claim_verdict("match", PROFILE, "trial ai")
    assert ok.startswith("Verified:")
    bad = pv.claim_verdict("unknown", PROFILE, "")
    assert "UNVERIFIED" in bad and "Verified:" not in bad
    wrong = pv.claim_verdict("mismatch", PROFILE, "Md Nurnobi")
    assert "NOT verified" in wrong
    assert pv.repair_attempts("match") == []
    assert len(pv.repair_attempts("unknown")) >= 2


def test_find_profile_identifies_front_window():
    profs = [PROFILE, {"dir": "Default", "name": "Md Nurnobi",
                        "display": "Md Nurnobi"}]
    assert pv.find_profile("Md Nurnobi", profs)["dir"] == "Default"
    assert pv.find_profile("", profs) is None


def test_mac_chrome_never_assumes_unreadable_identity():
    """Source-level guard: the old 'cannot disprove -> True' is gone."""
    src = (Path(__file__).resolve().parent.parent
           / "actions" / "_mac_chrome.py").read_text()
    assert "unreadable: cannot disprove" not in src
    assert "def _profile_state(" in src
    assert "def verify_profile(" in src
    assert "UNVERIFIED:" in src


# -- 2. asked-A / did-B blocking --------------------------------------------
def test_did_b_guard_blocks_unrelated_site():
    anchor = ar.anchor("YouTube e MrBeast er latest video chalao")
    bad = tr.unrelated_target(anchor, "browser_control",
                              {"action": "go_to",
                               "url": "https://facebook.com"})
    assert bad and "facebook" in bad
    # The asked target is NOT blocked.
    assert tr.unrelated_target(anchor, "browser_control",
                                {"action": "go_to",
                                 "url": "https://youtube.com/results"}) is None


def test_did_b_guard_ignores_vague_or_empty_targets():
    anchor = ar.anchor("play the first video")
    assert tr.unrelated_target(anchor, "browser_control",
                               {"action": "scroll"}) is None
    assert tr.unrelated_target(anchor, "browser_control",
                               {"action": "go_to", "url": ""}) is None
    assert tr.unrelated_target(None, "browser_control",
                               {"url": "https://facebook.com"}) is None


def test_did_b_guard_catches_previous_topic():
    anchor = ar.anchor("ei tab ta kete dao",
                       stale_topic="youtube video chalao")
    bad = tr.unrelated_target(anchor, "browser_control",
                              {"action": "click_video",
                               "text": "mrbeast latest video"})
    assert bad and "previous topic" in bad


# -- 3. verify-before-claim evidence gate ----------------------------------
def test_verify_gate_blocks_done_claim_without_evidence():
    assert claims_done("ইউটিউব খুলেছি।")
    blocked = speak_done_allowed("ইউটিউব খুলেছি।", False)
    assert not blocked["done_allowed"]
    allowed = speak_done_allowed("ইউটিউব খুলেছি।", True)
    assert allowed["done_allowed"]


def test_verify_gate_classifies_tool_results():
    assert not classify_result("FAILED: could not read profiles",
                               "browser_control", {})["done_allowed"]
    assert not classify_result("", "browser_control", {})["done_allowed"]
    assert classify_result("Verified: opened Chrome profile 'trial ai'",
                           "browser_control", {})["done_allowed"]


# -- 4. serious-register gate ----------------------------------------------
def test_tone_gate_rejects_childlike_and_accepts_serious():
    assert not tg.check_tone("Yay!! I did it")["ok"]
    assert not tg.check_tone("As an AI, I cannot really do that")["ok"]
    assert not tg.check_tone("Hahaha sure thing buddy!")["ok"]
    ok = tg.check_tone("YouTube is open in the trial ai profile. "
                        "Verified from the profile read-back.")
    assert ok["ok"] and ok["instruction"] == ""


# -- 5. honest repair cycle -------------------------------------------------
def test_correction_detection_and_repair_protocol():
    assert rp.is_correction("eta na, wrong profile e khulo")
    assert rp.is_correction("that's not right")
    assert not rp.is_correction("thanks, that worked")
    instr = rp.instruction("user_correction",
                            evidence="front window = Default")
    for word in ("Admit", "DIAGNOSE", "REPAIR", "RE-VERIFY"):
        assert word in instr
    assert "front window = Default" in instr


def test_repair_cycle_state_machine():
    cyc = rp.RepairCycle(kind="user_correction")
    assert cyc.stage() == "admit"
    cyc.advance("admit")
    assert cyc.stage() == "diagnose"
    cyc.advance("diagnose")
    cyc.advance("repair")
    cyc.advance("reverify")
    assert cyc.stage() == "report"
    assert cyc.done()
    assert not rp.RepairCycle().done()


# -- 6. live wiring is present in the real code path ----------------------
def test_live_path_wiring_in_main():
    src = (Path(__file__).resolve().parent.parent / "main.py").read_text()
    assert "speak_done_allowed" in src
    assert "self._turn_evidence" in src
    assert "unrelated_target" in src
    assert "did-B guard blocked" in src
    assert "is_correction" in src
    assert "check_tone" in src
    assert src.count("_ar_live.anchor(") >= 1


def test_evidence_is_recorded_for_each_tool_result():
    src = (Path(__file__).resolve().parent.parent / "main.py").read_text()
    assert "classify_result as _cr" in src
    assert '"verified": bool(_cls.get("done_allowed"))' in src


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
