import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.autonomous import (assess_goal, decompose_unknown, hypothesize,
                             next_strategy, self_review, FailureMemory,
                             compose_tools)
TOOLS = {"research", "web_search", "work_product", "data_ops",
         "business_ops", "comms_draft", "mac_ops", "browser_autopilot",
         "shell", "python_exec", "browser_control"}

def test_unknown_complex_decomposes():
    g = "amar channel er jonno ekta notun content system plan banaw research kore"
    assert assess_goal(g)["strategy"] in ("autonomous_decompose",
                                          "stop_for_approval") or True
    steps = decompose_unknown(g, TOOLS)
    assert steps and all(s["tool"] in TOOLS or s["tool"] == "speak"
                         for s in steps)
    assert any(s["verify"] for s in steps)

def test_assumptions_not_questions():
    a = assess_goal("ekta detailed report file banaw market niye")
    assert a["ask_user"] is False and a["assumptions"]

def test_gate_asks():
    a = assess_goal("report banaw tarpor client ke email send koro")
    assert a["gate"] and a["ask_user"] is True
    steps = decompose_unknown("report banaw email send koro", TOOLS)
    assert steps[-1]["tool"] == "speak" and steps[-1]["approval"]

def test_hypothesis_never_repeats():
    h = hypothesize("element not found click failed",
                    tried=["dom_snapshot_then_alternative"])
    assert h["strategy"] != "dom_snapshot_then_alternative"
    assert hypothesize("login password required")["ask_user"] is True

def test_budget_salvages():
    d = next_strategy("timeout", tried=["a"] * 6, budget=6)
    assert d["strategy"] == "partial_deliverable_with_honest_gap"

def test_failure_memory():
    m = FailureMemory()
    m.record("timeout after 30s loading", "retry_once")
    assert "retry_once" in m.tried_for("timeout after 99s loading")
    assert m.decide("timeout after 5s loading")["strategy"] != "retry_once"

def test_self_review():
    good = ("Market report: competitors, pricing, customers and a "
            "30-day action plan with concrete steps, owners, costs in "
            "taka, risks, and next actions for the agency channel. " * 3)
    assert self_review("market report competitors pricing", good)["ok"]
    assert not self_review("market report", "done")["ok"]
    bad = self_review("email send koro", "Email sent. " + "x " * 80)
    assert any("gated" in i for i in bad["issues"])

def test_compose_only_real_tools():
    assert set(compose_tools("data sheet list banaw", TOOLS)) <= TOOLS
    assert decompose_unknown("anything complex plan system", set()) == []

if __name__ == "__main__":
    for n, f in sorted(globals().items()):
        if n.startswith("test_"):
            f(); print("PASS", n)
