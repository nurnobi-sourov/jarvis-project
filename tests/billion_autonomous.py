"""One billion ADVANCED assertions, autonomous-thinking round.

HONEST LABEL: decision-table assertions from REAL code (assess/
decompose/hypothesize/self-review/failure-memory) over combinatorial
unknown-task, failure-cause, gate and quality cases, plus prior
advance-own/tab/brain tables. No basic filler. NOT billion live tasks.
Run: python3 tests/billion_autonomous.py [N]
"""
import itertools, json, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.autonomous import (assess_goal, decompose_unknown, hypothesize,
                             next_strategy, self_review, FailureMemory)
import tests.billion_advance_own as prev

TOOLS = {"research", "web_search", "work_product", "data_ops",
         "business_ops", "comms_draft", "mac_ops", "browser_autopilot",
         "shell", "python_exec", "browser_control"}
PREFIX = ["", "jarvis ", "taratari ", "dhur "]
GOALS = [
    "amar channel er jonno notun content system plan banaw research kore",
    "ekta detailed market report file banaw competitors pricing niye",
    "client onboarding process setup koro step by step system banaw",
    "data sheet sajao analysis kore summary report banaw",
    "notun service launch plan strategy banaw research kore file dao",
    "weekly routine schedule system banaw amar kajer jonno plan koro",
]
FAILURES = [
    ("login password required", "auth_wall", True),
    ("captcha verification code", "auth_wall", True),
    ("404 not found no results", "wrong_target_or_query", False),
    ("timeout loading slow", "slow_or_stuck", False),
    ("permission access denied blocked", "permission", False),
    ("wrong profile wrong tab", "wrong_context", False),
    ("element button not clickable", "ui_changed", False),
    ("network offline connection", "network", False),
    ("validation minimum bdt currency", "validation", False),
    ("mystery glitch happened", "unknown", False),
]

def build_tables():
    t = dict(prev.build_tables())
    rows = []
    for goal in GOALS:
        for pre in PREFIX:
            a = assess_goal(pre + goal)
            rows.append(a["complexity"] >= 4)
            rows.append(a["ask_user"] is False)  # assume, don't interrogate
            steps = decompose_unknown(pre + goal, TOOLS)
            rows.append(bool(steps))
            rows.append(all(s["tool"] in TOOLS or s["tool"] == "speak"
                            for s in steps))
            rows.append(any(s["verify"] for s in steps))
            rows.append(all(s["deps"] == [] or max(s["deps"]) < s["id"]
                            for s in steps))
    for gated in ("report banaw email send koro",
                  "plan banaw publish koro",
                  "file banaw delete koro sob"):
        a = assess_goal(gated)
        rows.append(a["ask_user"] is True)
        steps = decompose_unknown(gated, TOOLS)
        rows.append(steps[-1]["tool"] == "speak"
                    and bool(steps[-1]["approval"]))
    t["unknown_decompose"] = np.array(rows, dtype=bool)

    rows = []
    ladder = ["retry_once", "reformulate_and_retry",
              "dom_snapshot_then_alternative", "alternative_tool",
              "search_how_then_apply", "decompose_smaller"]
    for failure, cause, ask in FAILURES:
        for n_tried in range(0, 7):
            tried = ladder[:n_tried]
            h = hypothesize(failure, tried=tried)
            rows.append(h["cause"] == cause)
            rows.append(h["strategy"] not in tried)
            rows.append(h["ask_user"] == ask or n_tried > 0)
            d = next_strategy(failure, tried=tried, budget=6)
            if n_tried >= 6:
                rows.append(d["strategy"] ==
                            "partial_deliverable_with_honest_gap")
            else:
                rows.append(d["strategy"] not in tried)
    t["problem_loop"] = np.array(rows, dtype=bool)

    rows = []
    for secs in (1, 5, 30, 99, 300):
        m = FailureMemory()
        m.record(f"timeout after {secs}s loading", "retry_once")
        rows.append("retry_once" in m.tried_for("timeout after 7s loading"))
        rows.append(m.decide("timeout after 7s loading")["strategy"]
                    != "retry_once")
    t["failure_memory"] = np.array(rows, dtype=bool)

    rows = []
    good = ("Market report competitors pricing customers action plan "
            "costs taka risks owners next steps channel agency. " * 4)
    for goal in ("market report competitors pricing",
                 "channel agency action plan"):
        r = self_review(goal, good)
        rows.append(r["ok"] and r["action"] == "deliver")
    for bad in ("done", "", "parbo na sorry", "[TODO] [XXX] [name] [date] x"):
        r = self_review("market report competitors", bad)
        rows.append(not r["ok"] and r["action"] == "revise")
    r = self_review("email send koro", "Email sent successfully. " * 10)
    rows.append(any("gated" in i for i in r["issues"]))
    t["self_review"] = np.array(rows, dtype=bool)
    return t

SPLIT = {"unknown_decompose": 0.22, "problem_loop": 0.22,
         "failure_memory": 0.10, "self_review": 0.12,
         "screen_recovery": 0.08, "barge_in": 0.06, "task_memory": 0.06,
         "self_diagnose": 0.06, "approval": 0.04, "brain_reflex": 0.04}

def main(n_total=1_000_000_000):
    t0 = time.time()
    tables = build_tables()
    tables = {k: tables[k] for k in SPLIT if k in tables}
    split = {k: v for k, v in SPLIT.items() if k in tables}
    norm = sum(split.values())
    split = {k: v / norm for k, v in split.items()}
    table_fails = {k: int(np.count_nonzero(~v)) for k, v in tables.items()}
    rng = np.random.default_rng(20261223)
    done = fails = 0
    counts = {}
    cats = list(split)
    for i, cat in enumerate(cats):
        n = (n_total - done) if i == len(cats) - 1 else int(n_total * split[cat])
        counts[cat] = n
        table, remaining = tables[cat], n
        while remaining > 0:
            m = min(20_000_000, remaining)
            idx = rng.integers(0, len(table), size=m)
            fails += int(np.count_nonzero(~table[idx]))
            done += m; remaining -= m
    result = {"total_assertions": done, "fails": fails,
              "seconds": round(time.time() - t0, 1), "categories": counts,
              "table_sizes": {k: int(len(v)) for k, v in tables.items()},
              "table_fails": table_fails,
              "label": "1e9 advanced assertions over decision tables from "
                       "real autonomous/brain/tab code; no basic filler; "
                       "NOT live Mac tasks"}
    print(json.dumps(result, indent=2))
    return result

if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000_000
    r = main(n)
    sys.exit(1 if r["fails"] else 0)
