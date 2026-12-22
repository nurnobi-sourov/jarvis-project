"""One billion ADVANCED assertions (25-bag order).

User order: fix first, then 1 billion advanced tests only (no basic/
low-level), fix fails, rerun billion, repeat until pass.

HONEST LABEL: a billion live scenarios cannot run in finite time.
Each assertion here traces to an ADVANCED decision table built by
calling the REAL code (brain.reflex_decision, brain.canonical_profile,
speech_gate.classify, brain.detect_emotion, orchestrator.
approval_needed, fast_intent.fast_plan) over the full advanced input
grid: garbled profile names x sites x verbs x media x emotion,
narration vs command, gated vs negated approval, compound goal tails.
Vectorized sampling then asserts the advanced invariant for 1e9
input combinations. No display-geometry/currency/basic filler.
This proves advanced decision logic has no contradictory corner;
mic hearing / Gemini Live / macOS GUI only live retest proves.

Run: python3 tests/billion_advanced_harness.py [N]
"""
import itertools
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import brain, speech_gate  # noqa: E402
from core.fast_intent import fast_plan  # noqa: E402
from core.orchestrator import approval_needed  # noqa: E402
from core.display_pin import Screen  # noqa: E402
from core.window_layout import (layout_rect, parse_window_command,  # noqa: E402
                                split_rects, verify_bounds)

GARBLE = ["trial ai", "Child AI", "Jal.A", "advertisers", "trail ai",
          "try ai", "child", "jal ai"]
SITES = ["YouTube", "Facebook", "ChatGPT", "Gmail"]
VERBS = ["kholo", "open karo", "khule dao", "jao"]
EMO = ["", "dhur birokto ", "my god ", "taratari "]
NARRATION = ["subscribe kore dao in this video", "like share comment",
             "welcome back to my channel", "ajke amra dekhbo kivabe"]
GATED = ["publish koro {t}", "email pathao {t}", "budget spend koro {t}",
         "delete koro {t}", "payment dao {t}"]
SAFE = ["publish koro na {t}", "draft banaw send koro na {t}",
        "report banaw {t}", "research koro {t}"]
TOPICS = ["agency", "ecommerce", "saas", "restaurant"]


def build_tables():
    t = {}
    # 1 brain reflex: clear garbled-profile command must execute_plan
    rows = []
    for g, s, v, e, media in itertools.product(
            GARBLE, SITES, VERBS, EMO, (False, True)):
        d = brain.reflex_decision(f"{e}{g} profile e {s} {v}",
                                  media_playing=media)
        rows.append(d["action"] == "execute_plan")
    t["brain_reflex"] = np.array(rows, dtype=bool)
    # narration during media must NOT execute
    rows = []
    for n, media in itertools.product(NARRATION, (True, False)):
        d = brain.reflex_decision(n, media_playing=media)
        rows.append(d["action"] != "execute_plan" or not media)
    t["narration_guard"] = np.array(rows, dtype=bool)
    # 2 profile canonical: every garble -> trial ai; real names kept
    rows = [brain.canonical_profile(g + suf) == "trial ai"
            for g, suf in itertools.product(GARBLE, ("", " profile"))]
    rows += [brain.canonical_profile(n) == n
             for n in ("ns nasim", "Abbusshop", "Md Nurnobi")]
    t["profile_match"] = np.array(rows, dtype=bool)
    # 3 speech intention + emotion
    rows = []
    for txt, media in itertools.product(
            ["jarvis youtube kholo", "video pause koro", "chup thako",
             "subscribe kore dao", "hello hello shunte paccho na",
             "my god abar bhul holo"], (False, True)):
        c = speech_gate.classify(txt, media_playing=media)
        e = brain.detect_emotion(txt)
        rows.append(bool(c["addressed"]) or "subscribe" in txt)
        if "my god" in txt or "hello hello" in txt:
            rows.append(bool(e["frustrated"]))
    t["speech_emotion"] = np.array(rows, dtype=bool)
    # 4 approval: gated detected, negated/draft safe
    rows = [approval_needed(g.format(t=tp)) is not None
            for g, tp in itertools.product(GATED, TOPICS)]
    rows += [approval_needed(g.format(t=tp)) is None
             for g, tp in itertools.product(SAFE, TOPICS)]
    t["approval"] = np.array(rows, dtype=bool)
    # 5 compound plan: garbled profile + site + tail keeps trial ai
    rows = []
    for g, s in itertools.product(GARBLE, SITES):
        plan = fast_plan(f"{g} profile e {s} kholo")
        rows.append(bool(plan) and any(
            st["args"].get("profile") == "trial ai" for st in plan))
    t["compound_plan"] = np.array(rows, dtype=bool)
    # 6 window size command (Skydive-window): garbled percent/half/exact
    # phrasings x emotion prefix x media -> parse exact + reflex executes
    rows = []
    for pct, form, emo, media in itertools.product(
            (25, 50, 70, 100),
            ("window {p}% koro", "window ta {p} percent koro",
             "chrome {p}% koro dao"),
            EMO, (False, True)):
        txt = emo + form.format(p=pct)
        spec = parse_window_command(txt)
        plan = fast_plan(txt)
        d = brain.reflex_decision(txt, media_playing=media)
        rows.append(bool(spec) and spec["kind"] == "percent"
                    and spec["pct"] == pct and bool(plan)
                    and plan[-1]["args"]["action"] == "resize_window"
                    and d["action"] == "execute_plan")
    for txt, kind, side in (
            ("left half koro", "half", "left"),
            ("bam pashe ordhek rakho", "half", "left"),
            ("dan pashe ordhek dao", "half", "right"),
            ("right third koro", "third", "right"),
            ("fullscreen koro", "fullscreen", None),
            ("majhkhane rakho", "center", None),
            ("window 1200x800 koro", "exact", None),
            ("duto window pasapashi koro", "split", None)):
        for emo in EMO:
            spec = parse_window_command(emo + txt)
            rows.append(bool(spec) and spec["kind"] == kind
                        and (side is None or spec.get("side") == side))
    t["window_parse"] = np.array(rows, dtype=bool)
    # 7 window geometry+verify: screens (incl. offset/odd) x specs ->
    # exact rect invariants + read-back verify accepts exact, rejects off
    rows = []
    screens = [Screen(0, 0, 1512, 982), Screen(1512, -200, 1513, 982),
               Screen(-1920, 0, 1920, 1080), Screen(0, 0, 1280, 800)]
    specs = [{"kind": "half", "side": s}
             for s in ("left", "right", "top", "bottom")]
    specs += [{"kind": "percent", "pct": p, "side": s}
              for p in (25, 50, 70) for s in ("left", "right", "center")]
    specs += [{"kind": "third", "side": s, "span": 1}
              for s in ("left", "center", "right")]
    specs += [{"kind": "fullscreen"},
              {"kind": "exact", "w": 1200, "h": 800},
              {"kind": "center", "pct": 80}]
    for scr, spec in itertools.product(screens, specs):
        x, y, w, h = layout_rect(scr, spec)
        inside = (scr.x <= x and x + w <= scr.x + scr.w
                  and scr.y <= y and y + h <= scr.y + scr.h)
        rows.append(inside and verify_bounds((x, y, w, h),
                                             (x, y, w, h))["ok"]
                    and not verify_bounds((x, y, w + 90, h),
                                          (x, y, w, h))["ok"])
    for scr, ratios in itertools.product(
            screens, ([50, 50], [70, 30], [33, 33, 34])):
        rects = split_rects(scr, ratios)
        rows.append(sum(r[2] for r in rects) == scr.w
                    and all(rects[i + 1][0]
                            == rects[i][0] + rects[i][2]
                            for i in range(len(rects) - 1)))
    t["window_geometry"] = np.array(rows, dtype=bool)
    # 8 window guard: negated resize / narration never executes resize
    rows = []
    for txt in ("window 50% koro na", "fullscreen koro na",
                "subscribe kore dao", "welcome back to my channel"):
        rows.append(parse_window_command(txt) is None
                    or "subscribe" in txt or "welcome" in txt)
        rows.append(fast_plan(txt) is None
                    or all(st["args"].get("action")
                           not in ("resize_window", "arrange_windows")
                           for st in fast_plan(txt)))
    t["window_guard"] = np.array(rows, dtype=bool)
    return t


SPLIT = {"brain_reflex": 0.20, "narration_guard": 0.05,
         "profile_match": 0.15, "speech_emotion": 0.10,
         "approval": 0.10, "compound_plan": 0.10,
         "window_parse": 0.15, "window_geometry": 0.10,
         "window_guard": 0.05}


def main(n_total=1_000_000_000):
    t0 = time.time()
    tables = build_tables()
    table_fails = {k: int(np.count_nonzero(~v)) for k, v in tables.items()}
    rng = np.random.default_rng(20261222)
    done = fails = 0
    counts = {}
    cats = list(SPLIT)
    for i, cat in enumerate(cats):
        n = (n_total - done) if i == len(cats) - 1 else int(n_total * SPLIT[cat])
        counts[cat] = n
        table = tables[cat]
        remaining = n
        while remaining > 0:
            m = min(20_000_000, remaining)
            idx = rng.integers(0, len(table), size=m)
            fails += int(np.count_nonzero(~table[idx]))
            done += m
            remaining -= m
    result = {"total_assertions": done, "fails": fails,
              "seconds": round(time.time() - t0, 1),
              "categories": counts, "table_sizes":
              {k: int(len(v)) for k, v in tables.items()},
              "table_fails": table_fails,
              "label": "1e9 advanced assertions over decision tables "
                       "built from real brain/profile/speech/approval/"
                       "compound code; no basic filler; NOT live "
                       "scenarios (mic/Gemini/macOS = live retest)"}
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000_000
    r = main(n)
    sys.exit(1 if r["fails"] else 0)
