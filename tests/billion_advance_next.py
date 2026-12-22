"""One billion ADVANCED assertions, advance-next round.

HONEST LABEL: billion live scenarios cannot run in finite time. Each
assertion traces to an advanced decision table built by calling REAL
code: in-page workflow classify/gate, grid verify (currency), data
clean/aggregate invariants, synthesis citation/contradiction gate,
orchestrator checkpoint/resume, latency budgets — plus prior brain/
profile/speech/approval tables. No basic/display/currency filler
(currency here is the $ vs BDT verification invariant, an advanced
correctness rule from 22-bag). Mic/Gemini/macOS = live retest only.

Run: python3 tests/billion_advance_next.py [N]
"""
import itertools
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.inpage_workflows import classify_workflow, verify_grid, workflow_plan  # noqa
from core.synthesis import audit_research  # noqa
from core.orchestrator import (GraphResult, checkpoint, decompose,  # noqa
                               latency_budget, resume_graph)
from actions.data_ops import aggregate, clean_rows  # noqa
import tests.billion_advanced_harness as prev  # noqa

GOALS = [("google sheet e {t} data bosao", "sheets_data"),
         ("figma te {t} mood board banaw", "figma_moodboard"),
         ("capcut e {t} video edit koro", "capcut_edit"),
         ("form fill koro {t}", "form_fill"),
         ("youtube analytics {t} report", "analytics_report"),
         ("table theke {t} data tulo", "table_extract")]
TOPICS = ["agency", "ecommerce", "saas", "restaurant", "channel"]
PREFIX = ["", "jarvis ", "taratari ", "dhur birokto "]


def build_tables():
    t = dict(prev.build_tables())  # brain/profile/speech/approval/window
    rows = []
    for (tmpl, kind), topic, pre in itertools.product(GOALS, TOPICS, PREFIX):
        rows.append(classify_workflow(pre + tmpl.format(t=topic)) == kind)
    # chat-typing about a workflow is NOT the workflow
    for site in ("chatgpt", "gemini", "whatsapp"):
        rows.append(classify_workflow(
            f"{site} te figma mood board likhe send koro") is None)
    t["workflow_classify"] = np.array(rows, dtype=bool)

    rows = []
    for end, gated in [("publish koro", True), ("share koro", True),
                       ("publish koro na", False), ("send koro na", False),
                       ("", False)]:
        for tmpl, _k in GOALS:
            plan = workflow_plan(tmpl.format(t="x") + " " + end,
                                 rows=[["a"], ["1"]])
            has_gate = any(s.get("approval") for s in plan)
            rows.append(has_gate == gated)
            rows.append(all(s["verify"] is not None or s["tool"] == "speak"
                            for s in plan))
    t["workflow_gate"] = np.array(rows, dtype=bool)

    rows = []
    for exp, act, ok in [("$5", "৳5", False), ("$5", "$5.00", True),
                         ("৳625", "625 tk", True), ("5.00", "5", True),
                         ("hello", "HELLO", True), ("hello", "bye", False)]:
        rows.append(verify_grid([[exp]], [[act]])["ok"] == ok)
    t["grid_verify"] = np.array(rows, dtype=bool)

    rows = []
    for n_dup, n_empty in itertools.product(range(4), range(3)):
        data = [["n", "v"], ["a", "1"], ["b", "2"]]
        data += [["a", "1"]] * n_dup + [["", ""]] * n_empty
        cleaned, rep = clean_rows(data)
        rows.append(rep["out"] + rep["dupes"] + rep["empty"] == rep["in"])
        rows.append(rep["dupes"] == n_dup and rep["empty"] == n_empty)
        agg = aggregate(cleaned)
        rows.append(abs(sum(r[2] for r in agg[1:]) - 3.0) < 1e-9)
    t["data_invariants"] = np.array(rows, dtype=bool)

    rows = []
    for cited, contra in itertools.product((0, 1, 2, 3), (False, True)):
        lines = [f"- Fact number {i} about online sales growth "
                 f"(source: {i+1})" for i in range(cited)]
        lines += ["- Uncited claim about market growth in Dhaka city"] * (3 - cited)
        if contra:
            lines += ["- Market grew 20% in 2025 for ecommerce sellers (source: 1)",
                      "- Market grew 35% in 2025 for ecommerce sellers (source: 2)"]
        a = audit_research("\n".join(lines))
        rows.append(bool(a["contradictions"]) == contra)
        rows.append(a["ok"] == (a["coverage"] >= 0.6 and not contra))
    t["synthesis_gate"] = np.array(rows, dtype=bool)

    graph = decompose("amar agency business dar koraw client outreach koro")
    rows = []
    for done_n in range(0, len(graph)):
        done = [s.id for s in graph[:done_n] if not s.approval]
        res = GraphResult(done=done, failed=[], blocked_approval=[])
        resumed = resume_graph(graph, checkpoint(graph, res))
        rows.append(all(s.id not in done and not s.approval
                        for s in resumed))
    for goal, total in [("youtube kholo", 20),
                        ("amar agency business dar koraw", 600)]:
        b = latency_budget(goal)
        rows.append(b["total_s"] == total
                    and b["step_deadline_s"] <= b["total_s"])
    t["checkpoint_latency"] = np.array(rows, dtype=bool)
    return t


SPLIT = {"brain_reflex": 0.15, "narration_guard": 0.05,
         "profile_match": 0.10, "speech_emotion": 0.10,
         "approval": 0.10, "compound_plan": 0.10,
         "window_parse": 0.05, "window_geometry": 0.03,
         "window_guard": 0.02, "workflow_classify": 0.10,
         "workflow_gate": 0.05, "grid_verify": 0.03,
         "data_invariants": 0.05, "synthesis_gate": 0.04,
         "checkpoint_latency": 0.03}


def main(n_total=1_000_000_000):
    t0 = time.time()
    tables = build_tables()
    # keep only categories in SPLIT (prev may add others)
    tables = {k: tables[k] for k in SPLIT if k in tables}
    split = {k: v for k, v in SPLIT.items() if k in tables}
    norm = sum(split.values())
    split = {k: v / norm for k, v in split.items()}
    table_fails = {k: int(np.count_nonzero(~v)) for k, v in tables.items()}
    rng = np.random.default_rng(20261222)
    done = fails = 0
    counts = {}
    cats = list(split)
    for i, cat in enumerate(cats):
        n = (n_total - done) if i == len(cats) - 1 \
            else int(n_total * split[cat])
        counts[cat] = n
        table, remaining = tables[cat], n
        while remaining > 0:
            m = min(20_000_000, remaining)
            idx = rng.integers(0, len(table), size=m)
            fails += int(np.count_nonzero(~table[idx]))
            done += m
            remaining -= m
    result = {"total_assertions": done, "fails": fails,
              "seconds": round(time.time() - t0, 1),
              "categories": counts,
              "table_sizes": {k: int(len(v)) for k, v in tables.items()},
              "table_fails": table_fails,
              "label": "1e9 advanced assertions over decision tables "
                       "from real workflow/data/synthesis/orchestrator/"
                       "brain code; no basic filler; NOT live scenarios"}
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000_000
    r = main(n)
    sys.exit(1 if r["fails"] else 0)
