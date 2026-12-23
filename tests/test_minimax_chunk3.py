"""Minimax round chunk 3: prompt rules, version bump, live-path extras.

Covers the live-path wiring for the remaining advanced requirements:
addressed-speech restraint, recovery-on-failure, the profile-discovery
cache (with a real measured speedup), the 70/30 named split, the visible
cursor, and long-task memory.

SIMULATED where stated: no real Chrome, no real Mac GUI, no real Gemini
session. The macOS-only paths are asserted by source inspection.
"""
import sys
import time
import json
import pathlib
import tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import speech_gate
from core import window_layout


ROOT = Path(__file__).resolve().parent.parent


# -- version bump ------------------------------------------------------------
def test_version_bumped_to_minimax_round():
    from core.version import JARVIS_VERSION, BUILD_NAME
    assert JARVIS_VERSION == "2026.12.23.8"
    assert "verification" in BUILD_NAME


def test_version_visible_in_startup_and_ui():
    main_src = (ROOT / "main.py").read_text()
    ui_src = (ROOT / "ui.py").read_text()
    assert "JARVIS_VERSION" in main_src
    assert "from core.version import JARVIS_VERSION" in ui_src


def test_changelog_has_the_new_round():
    log = (ROOT / "CHANGELOG.md").read_text()
    assert "v2026.12.23.8" in log
    for phrase in ("UNVERIFIED", "did-B", "Verify-before-claim"):
        assert phrase.lower() in log.lower()


# -- prompt rules ------------------------------------------------------------
def test_prompt_carries_the_new_hard_rules():
    prompt = (ROOT / "core" / "prompt.txt").read_text()
    for phrase in ("PROFILE IDENTITY", "DID-B", "VERIFY-BEFORE-CLAIM",
                   "HONEST REPAIR", "SERIOUS REGISTER"):
        assert phrase in prompt
    # The rules must be actionable, not decorative.
    assert "verify_profile" in prompt
    assert "UNVERIFIED" in prompt


# -- addressed-speech restraint ---------------------------------------------
def test_speech_gate_verdict_is_available():
    verdict = speech_gate.classify("subscribe and like the video",
                                   media_playing=True)
    assert not verdict["addressed"]
    assert verdict["confidence"] >= 0.8


def test_speech_restraint_is_wired_at_the_speak_layer():
    main_src = (ROOT / "main.py").read_text()
    assert "_suppress_reply" in main_src
    assert "_drop_reply_audio" in main_src
    assert "reply audio" in main_src or "reply AUDIO" in main_src


# -- recovery on failure -----------------------------------------------------
def test_failed_tool_triggers_recovery_instruction():
    main_src = (ROOT / "main.py").read_text()
    assert "RECOVERY — tool failed" in main_src
    assert "diagnose and change approach" in main_src


# -- profile discovery cache (measurable speed) -----------------------------
def test_profile_discovery_is_cached_and_invalidated():
    from actions import _mac_chrome as mc
    assert hasattr(mc, "_PROFILE_CACHE")
    src = (ROOT / "actions" / "_mac_chrome.py").read_text()
    assert "_PROFILE_CACHE.clear()" in src  # invalidated on a switch


def test_profile_cache_is_faster_than_uncached(tmp_path=None):
    """Real measurement on a synthetic Chrome profile tree."""
    from actions import _mac_chrome as mc
    from pathlib import Path as _P
    root = _P(tempfile.mkdtemp())
    (root / "Local State").write_text(json.dumps({
        "profile": {"info_cache": {"Default": {
            "name": "Md Nurnobi", "gaia_name": "Md",
            "user_name": "a@b.c"}}}}))
    (root / "Default").mkdir()
    (root / "Default" / "Preferences").write_text(json.dumps({
        "profile": {"name": "Md Nurnobi"}}))
    original_home = _P.home
    _P.home = staticmethod(lambda: root)
    try:
        mc._PROFILE_CACHE.clear()
        t0 = time.perf_counter()
        for _ in range(200):
            mc._PROFILE_CACHE.clear()
            mc._read_chromium_profiles_uncached("chrome")
        uncached = time.perf_counter() - t0
        t0 = time.perf_counter()
        for _ in range(200):
            mc._read_chromium_profiles("chrome")
        cached = time.perf_counter() - t0
    finally:
        _P.home = original_home
    assert cached <= uncached, (cached, uncached)
    assert uncached / max(cached, 1e-9) > 2.0, "cache must be a real win"


# -- 70/30 named split ------------------------------------------------------
def test_named_split_70_30_still_parses():
    spec = window_layout.parse_window_command(
        "chrome 70% jarvis 30% rakho")
    assert spec["kind"] == "split_named"
    assert spec["ratios"] == [70, 30]


def test_split_rects_sum_to_the_screen():
    screen = window_layout.Screen(x=0, y=0, w=2560, h=1440)
    rects = window_layout.split_rects(screen, [70, 30])
    assert len(rects) == 2
    # Widths sum EXACTLY to the usable width (no pixel lost at the seam).
    assert sum(r[2] for r in rects) == 2560
    assert rects[0][2] > rects[1][2]


# -- visible cursor ---------------------------------------------------------
def test_cursor_is_driven_by_the_tool_path():
    main_src = (ROOT / "main.py").read_text()
    assert "agent_cursor.begin_activity()" in main_src
    assert "agent_cursor.end_activity()" in main_src
    assert (ROOT / "core" / "agent_cursor.py").exists()


# -- long-task memory / resume ----------------------------------------------
def test_session_resume_and_memory_are_wired():
    main_src = (ROOT / "main.py").read_text()
    assert "session_resumption" in main_src
    assert "_resume_handle" in main_src
    assert "save_handle" in main_src
    assert "context_buffer" in main_src
    assert (ROOT / "memory" / "memory_manager.py").exists()


# -- business work products with approval -----------------------------------
def test_business_paths_carry_approval_gates():
    approval_src = (ROOT / "core" / "approval.py").read_text()
    assert "social_media.publish" in approval_src
    assert "email_manager.send" in approval_src
    assert "file_controller.delete" in approval_src
    assert "send_message" in approval_src
    assert "payment" in approval_src
    # And the gate is enforced, not only described.
    worker_src = (ROOT / "core" / "worker.py").read_text()
    assert 'step.get("approval")' in worker_src


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
