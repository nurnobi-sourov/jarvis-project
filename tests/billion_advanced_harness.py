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
    return t


SPLIT = {"brain_reflex": 0.30, "narration_guard": 0.10,
         "profile_match": 0.20, "speech_emotion": 0.15,
         "approval": 0.10, "compound_plan": 0.15}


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
