"""Advance-next round: in-page workflows, data ops, synthesis gate,
orchestrator checkpoint/salvage/latency."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("JARVIS_WORK_DIR", tempfile.mkdtemp())

from core.inpage_workflows import (classify_workflow, rows_to_tsv,
                                   verify_grid, workflow_plan)
from core.synthesis import audit_research, executive_pack
from core.orchestrator import (GraphResult, checkpoint, decompose,
                               latency_budget, resume_graph, salvage_report)
from actions.data_ops import aggregate, clean_rows, data_ops, parse_table


def test_workflow_classify_and_gate():
    assert classify_workflow("google sheet e data bosao") == "sheets_data"
    assert classify_workflow("figma mood board") == "figma_moodboard"
    assert classify_workflow("chatgpt te figma likhe send koro") is None
    plan = workflow_plan("capcut video edit koro publish koro")
    assert plan[-1]["tool"] == "speak" and plan[-1]["approval"]
    assert all("publish" not in s["verb"].lower() or
               s["tool"] == "speak" for s in plan)
    plan2 = workflow_plan("capcut video edit koro publish koro na")
    assert all(not s.get("approval") for s in plan2)


def test_workflow_steps_have_verify_recovery():
    for goal in ("sheet e data bosao", "figma mood board banaw",
                 "form fill koro", "youtube analytics report",
                 "table theke data tulo"):
        plan = workflow_plan(goal, rows=[["a"], ["1"]])
        assert plan and len(plan) >= 2, goal
        for s in plan:
            assert s["verify"] is not None or s["tool"] == "speak"
            assert "recovery" in s


def test_grid_verify_currency():
    assert verify_grid([["5.00"]], [["5"]])["ok"]
    assert not verify_grid([["$5"]], [["৳5"]])["ok"]
    assert rows_to_tsv([["a\tb", 'c"d']]) == '"a\tb"\t"c""d"'


def test_data_ops():
    rows = parse_table("| name | val |\n|---|---|\n| x | 10 |\n| x | 10 |")
    cleaned, rep = clean_rows(rows)
    assert rep["dupes"] == 1 and len(cleaned) == 2
    agg = aggregate([["g", "v"], ["x", "10"], ["x", "5"]])
    assert agg[1] == ["x", 2, 15.0, 7.5]
    out = data_ops({"action": "clean_csv", "title": "t",
                    "text": "a,b\n1,2\n1,2\n"})
    assert "Saved" in out and "dupes_removed=1" in out
    assert data_ops({"action": "clean_csv", "text": ""}).startswith("FAILED")


def test_synthesis_gate():
    body = ("- Market grew 20% in 2025 for ecommerce sellers (source: 1)\n"
            "- Market grew 35% in 2025 for ecommerce sellers (source: 2)\n")
    a = audit_research(body)
    assert a["contradictions"] and not a["ok"]
    assert "DRAFT" in executive_pack("T", body)
    good = "- Sales rose 20% in 2025 for online shops (source: 1)\n" \
           "- Delivery time fell 2 days for Dhaka orders (source: 2)\n"
    assert audit_research(good)["ok"]


def test_checkpoint_salvage_latency():
    graph = decompose("amar agency business dar koraw client outreach koro")
    res = GraphResult(done=[1, 2], failed=[3], blocked_approval=[])
    ck = checkpoint(graph, res, "goal")
    resumed = resume_graph(graph, ck)
    assert all(s.id not in (1, 2) for s in resumed)
    assert "PARTIAL" in salvage_report(graph, res)
    b = latency_budget("amar agency business dar koraw")
    assert b["total_s"] == 600 and b["step_deadline_s"] == 240
    assert latency_budget("youtube kholo")["total_s"] == 20
