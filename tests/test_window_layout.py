"""Skydive-window regression: told a size, window becomes exactly that
size, verified by read-back. User: Skydive video size command works,
Jarvis could not even do 50% (2026-12-22).
Run: python3 tests/test_window_layout.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from actions.window_control import arrange_windows, resize_window
from core.brain import reflex_decision
from core.display_pin import Screen
from core.fast_intent import fast_plan
from core.window_layout import (layout_rect, parse_window_command,
                                split_rects, verify_bounds)

SCR = Screen(0, 0, 1512, 982)          # MacBook-ish, even width
ODD = Screen(1512, -200, 1513, 982)    # second display, odd width, offset


def test_parse_banglish_bengali_english_garble():
    cases = {
        "window 50% koro": ("percent", 50),
        "window ta pachash percent koro": ("percent", 50),
        "উইন্ডো ৫০% করো": ("percent", 50),
        "chrome 70 percent koro": ("percent", 70),
        "left half koro": ("half", "left"),
        "bam pashe ordhek rakho": ("half", "left"),
        "dan pashe ordhek dao": ("half", "right"),
        "right third koro": ("third", "right"),
        "fullscreen koro": ("fullscreen", None),
        "puro screen koro": ("fullscreen", None),
        "majhkhane rakho": ("center", 80),
        "window 1200x800 koro": ("exact", (1200, 800)),
        "duto window pasapashi koro": ("split", [50, 50]),
        "duto window 70 30 pasapashi": ("split", [50, 50]),
    }
    for text, (kind, val) in cases.items():
        spec = parse_window_command(text)
        assert spec and spec["kind"] == kind, (text, spec)
        if kind == "percent":
            assert spec["pct"] == val, (text, spec)
        if kind in ("half", "third"):
            assert spec["side"] == val, (text, spec)
        if kind == "exact":
            assert (spec["w"], spec["h"]) == val, (text, spec)
    # Negated / non-window speech must never resize.
    assert parse_window_command("window 50% koro na") is None
    assert parse_window_command("youtube kholo") is None
    assert parse_window_command("subscribe kore dao") is None


def test_exact_geometry_pinned_display():
    assert layout_rect(SCR, {"kind": "half", "side": "left"}) == \
        (0, 25, 756, 957)
    assert layout_rect(SCR, {"kind": "half", "side": "right"}) == \
        (756, 25, 756, 957)
    # Odd width on offset second display: halves sum exactly, no seam gap.
    left = layout_rect(ODD, {"kind": "half", "side": "left"})
    right = layout_rect(ODD, {"kind": "half", "side": "right"})
    assert left[2] + right[2] == 1513 and right[0] == left[0] + left[2]
    assert left[0] == 1512 and left[1] == -200  # pinned display, no menu
    r50 = layout_rect(SCR, {"kind": "percent", "pct": 50, "side": "left"})
    assert r50[2] == 756
    rects = split_rects(ODD, [70, 30])
    assert sum(r[2] for r in rects) == 1513
    assert rects[1][0] == rects[0][0] + rects[0][2]
    assert layout_rect(SCR, {"kind": "fullscreen"}) == (0, 25, 1512, 957)
    ex = layout_rect(SCR, {"kind": "exact", "w": 1200, "h": 800})
    assert ex[2:] == (1200, 800) and ex[0] == (1512 - 1200) // 2


class FakeMac:
    """Fake osascript: windows dict idx->rect; optional clamp (min size)
    or first-call drift to exercise verify->correct."""
    def __init__(self, clamp_w=None, drift_first=0):
        self.wins = {1: (100, 100, 900, 700), 2: (200, 150, 900, 700)}
        self.clamp_w = clamp_w
        self.drift_first = drift_first
        self.calls = 0

    def __call__(self, script):
        import re
        self.calls += 1
        idx = 2 if "window 2" in script else 1
        m = re.search(r"set position of window \d+ to \{(-?\d+), (-?\d+)\}"
                      r".*set size of window \d+ to \{(\d+), (\d+)\}",
                      script, re.S)
        if not m:
            m2 = re.search(r"set bounds of window \d+ to "
                           r"\{(-?\d+), (-?\d+), (-?\d+), (-?\d+)\}", script)
            x1, y1, x2, y2 = map(int, m2.groups())
            x, y, w, h = x1, y1, x2 - x1, y2 - y1
        else:
            x, y, w, h = map(int, m.groups())
        if self.drift_first and self.calls == 1:
            x += self.drift_first
        if self.clamp_w:
            w = max(w, self.clamp_w)
        self.wins[idx] = (x, y, w, h)
        return f"{x},{y},{w},{h}"


def test_resize_verified_and_corrected():
    fake = FakeMac()
    out = resize_window({"kind": "percent", "pct": 50, "side": "left",
                         "app": "Google Chrome"},
                        runner=fake, screen=SCR, sleep=lambda s: None)
    assert out.startswith("Verified"), out
    assert fake.wins[1] == (0, 25, 756, 957)
    # Drift on first set -> correction pass -> verified exact.
    fake = FakeMac(drift_first=40)
    out = resize_window({"kind": "half", "side": "right", "app": ""},
                        runner=fake, screen=SCR, sleep=lambda s: None)
    assert out.startswith("Verified"), out
    assert fake.wins[1] == (756, 25, 756, 957)
    # App minimum size refuses -> honest FAILED, never false done.
    fake = FakeMac(clamp_w=900)
    out = resize_window({"kind": "percent", "pct": 50, "side": "left",
                         "app": ""},
                        runner=fake, screen=SCR, sleep=lambda s: None)
    assert out.startswith("FAILED") and "900" in out, out


def test_arrange_two_windows_verified():
    fake = FakeMac()
    out = arrange_windows({"kind": "split", "app": "Google Chrome",
                           "ratios": [50, 50]},
                          runner=fake, screen=ODD, sleep=lambda s: None)
    assert out.startswith("Verified arrange side by side 50/50"), out
    assert fake.wins[1][2] + fake.wins[2][2] == 1513
    assert fake.wins[2][0] == fake.wins[1][0] + fake.wins[1][2]


def test_fast_plan_and_reflex_own_resize():
    for t in ("window 50% koro", "left half koro", "fullscreen koro",
              "window 1200x800 koro", "duto window pasapashi koro"):
        plan = fast_plan(t)
        assert plan and plan[-1]["args"]["action"] in (
            "resize_window", "arrange_windows"), (t, plan)
        assert plan[-1]["verify"]["text"] == "Verified"
        assert reflex_decision(t)["action"] == "execute_plan", t
    # Compound tail not dropped: open THEN resize.
    plan = fast_plan("youtube khule left half koro")
    assert [s["args"]["action"] for s in plan] == \
        ["go_to", "resize_window"], plan
    plan = fast_plan("youtube kholo tarpor 50% koro")
    assert [s["args"]["action"] for s in plan] == \
        ["go_to", "resize_window"], plan
    assert fast_plan("window 50% koro na") is None


def test_verify_bounds_tolerance():
    assert verify_bounds((0, 25, 756, 957), (0, 25, 756, 957))["ok"]
    assert verify_bounds((2, 25, 754, 957), (0, 25, 756, 957))["ok"]
    assert not verify_bounds((0, 25, 900, 957), (0, 25, 756, 957))["ok"]
    assert not verify_bounds(None, (0, 25, 756, 957))["ok"]


if __name__ == "__main__":
    test_parse_banglish_bengali_english_garble()
    test_exact_geometry_pinned_display()
    test_resize_verified_and_corrected()
    test_arrange_two_windows_verified()
    test_fast_plan_and_reflex_own_resize()
    test_verify_bounds_tolerance()
    print("test_window_layout: 6/6 passed")
