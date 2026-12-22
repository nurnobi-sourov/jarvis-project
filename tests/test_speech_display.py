"""23-bag round tests: speech gate, display pin, quiet rules.
Run: python3 -m pytest tests/test_speech_display.py  (or plain python3)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import display_pin as dp
from core import speech_gate as sg

# ── Speech gate: addressed ───────────────────────────────────────────────────
def test_banglish_command_addressed():
    for t in ("trial ai profile e YouTube kholo", "MrBeast search koro",
              "prothom video ta chalao", "sound ta on koro",
              "ChatGPT te jao", "Meta Ads Manager kholo",
              "ইউটিউব খোলো", "ভিডিওটা চালাও", "Jarvis, facebook kholo",
              "kemon acho", "Nvidia share price koto"):
        r = sg.classify(t)
        assert r["addressed"], (t, r)

def test_stop_always_addressed_even_during_media():
    for t in ("stop", "thamo", "video pause koro", "বন্ধ করো", "mute koro"):
        r = sg.classify(t, media_playing=True)
        assert r["addressed"], (t, r)

def test_command_during_media_addressed():
    for t in ("Jarvis sound ta baraw", "prothom video ta chalao",
              "volume komao", "skip koro"):
        r = sg.classify(t, media_playing=True)
        assert r["addressed"], (t, r)

# ── Speech gate: background ──────────────────────────────────────────────────
def test_video_narration_during_media_ignored():
    for t in ("Above 120 IQ understands you, high IQ can be isolating",
              "Last to leave the circle wins five hundred thousand dollars",
              "Subscribe and comment below, welcome back to the video",
              "He said he was going to build the biggest tower ever",
              "In this video we recreated video games in real life"):
        r = sg.classify(t, media_playing=True)
        assert not r["addressed"], (t, r)

def test_own_echo_ignored():
    said = "Trial AI profile e YouTube khulechi, screen e dekhte pacchi"
    r = sg.classify("trial ai profile e youtube khulechi screen e dekhte pacchi",
                    recent_jarvis_speech=said)
    assert not r["addressed"] and r["reason"] == "own_echo"

def test_long_english_monologue_ignored():
    t = ("and then they went to the store and bought everything "
         "that was on the shelf yesterday afternoon together")
    r = sg.classify(t)
    assert not r["addressed"], r

def test_media_guard_state():
    sg.clear_media_playing()
    assert not sg.media_playing()
    sg.set_media_playing(60)
    assert sg.media_playing()
    sg.clear_media_playing()
    assert not sg.media_playing()

# ── Quiet rules ──────────────────────────────────────────────────────────────
def test_step_narration_dropped():
    for t in ("MrBeast likhe search korechi, notun tab khulechi",
              "Screen-e YouTube dekhte pacchi. Porer ki korte chao?",
              "Verified, khulechi", "play korchi ekhoni"):
        assert not sg.should_speak_progress(t), t

def test_terminal_and_approval_spoken():
    assert sg.should_speak_progress("Task #7 done", terminal=True)
    assert sg.should_speak_progress("Publish korbo? approval dao", approval=True)
    assert sg.should_speak_progress("Report saved, verified", verified=True)

def test_done_claim_needs_verification():
    assert not sg.done_claim_allowed(False)
    assert sg.done_claim_allowed(True)
    assert sg.is_done_claim("kaj shesh, hoye geche")
    assert not sg.is_done_claim("kaj cholche")

# ── Display pin geometry ─────────────────────────────────────────────────────
L = dp.Screen(-1920, 0, 1920, 1080, "left")
R = dp.Screen(0, 0, 2560, 1440, "main")
TOP = dp.Screen(0, -1080, 1920, 1080, "top")

def test_screen_for_point():
    assert dp.screen_for_point([L, R], -100, 100) is L
    assert dp.screen_for_point([L, R], 100, 100) is R
    assert dp.screen_for_point([R, TOP], 100, -500) is TOP
    assert dp.screen_for_point([], 0, 0) is None
    # gap point -> nearest, never None
    assert dp.screen_for_point([L, R], 5000, 5000) is R

def test_window_needs_move():
    assert dp.window_needs_move(R, -1800, 100, 1200, 800)       # on left
    assert not dp.window_needs_move(R, 100, 100, 1200, 800)     # on main
    assert not dp.window_needs_move(L, -1800, 100, 1200, 800)   # pinned left

def test_clamp_rect_inside_pinned():
    x, y, w, h = dp.clamp_rect_to_screen(R, -1800, 100, 1200, 800)
    assert R.x <= x and x + w <= R.right and R.y <= y and y + h <= R.bottom
    x, y, w, h = dp.clamp_rect_to_screen(L, 500, 100, 1200, 800)
    assert L.x <= x and x + w <= L.right
    # oversized window shrinks to fit
    x, y, w, h = dp.clamp_rect_to_screen(L, 0, 0, 4000, 3000)
    assert w <= L.w and h <= L.h

def test_clamp_point():
    assert dp.clamp_point_to_screen(R, -500, 9999)[0] >= R.x
    assert dp.clamp_point_to_screen(R, -500, 9999)[1] < R.bottom

def test_registry_icon_drag_repins():
    dp.reset_for_tests()
    dp.set_screens([L, R])
    assert dp.set_icon_position(1200, 20) is R
    assert dp.pinned_screen() is R
    assert dp.set_icon_position(-900, 20) is L   # dragged to left display
    assert dp.pinned_screen() is L
    dp.reset_for_tests()

def test_bounds_roundtrip_and_script():
    assert dp.parse_bounds("100, 50, 1300, 850") == (100, 50, 1200, 800)
    assert dp.parse_bounds("") is None
    assert dp.parse_bounds("garbage") is None
    s = dp.applescript_set_bounds("Google Chrome", 40, 40, 1200, 800)
    assert "set bounds of front window to {40, 40, 1240, 840}" in s
    assert 'tell application "Google Chrome"' in s


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"{len(fns)}/{len(fns)} passed")
