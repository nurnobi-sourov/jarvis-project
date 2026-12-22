"""Orchestrator/router/work-product/business tests (22-bag maturity bar)."""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("JARVIS_WORK_DIR",
                      tempfile.mkdtemp(prefix="jarvis-work-test-"))

from core.orchestrator import (approval_needed, classify_goal, decompose,
                               run_graph, to_plan_steps)
from core.router import force_agent, route
from core.planner import _validate

TOOLS = {"browser_control", "web_search", "browser_autopilot", "research",
         "work_product", "business_ops"}


def test_router_forces_compound_and_long_horizon():
    assert force_agent("Incognito khule ChatGPT te hello likhe send koro")
    assert force_agent("amar business dar koraw client outreach koro")
    assert force_agent("ekta report banaw e-commerce niye")
    assert force_agent("Facebook kholo tarpor scroll koro")
    assert not force_agent("hello jarvis kemon acho")
    assert not force_agent("Nvidia share price koto")
    assert not force_agent("pause koro")
    assert route("Facebook kholo") == "agent"  # 22-bag: known-site open via fast plan, no model improvisation


def test_business_graph_has_subagents_and_no_send():
    g = decompose("amar ekta business dar koraw, client outreach koro")
    roles = {s.role for s in g}
    assert {"researcher", "analyst", "writer", "outreach", "verifier"} <= roles
    assert all(s.deliverable for s in g)
    assert not any("send" in s.tool for s in g)
    steps = to_plan_steps(g, TOOLS)
    assert steps and _validate({"plan": steps}, TOOLS)


def test_approval_gate_blocks_publish_and_send():
    assert approval_needed("campaign publish koro")
    assert approval_needed("outreach email pathao")
    g = decompose("business dar koraw ar outreach email pathao")
    assert g[-1].role == "approval" and g[-1].approval
    res = run_graph(g, lambda s, st: "Saved: x Verified")
    assert res.blocked_approval == [g[-1].id]
    assert not res.failed


def test_run_graph_parallel_recovery_and_honest_failure():
    g = decompose("business dar koraw")
    calls = {"n": 0}

    def flaky(s, st):
        calls["n"] += 1
        if s.role == "analyst" and not st.get("retry"):
            raise RuntimeError("boom")
        return "Saved: ok Verified"

    res = run_graph(g, flaky)
    assert res.ok and len(res.done) == len(g)

    def dead(s, st):
        if s.role == "researcher":
            raise RuntimeError("no network")
        return "Saved: ok Verified"

    res2 = run_graph(g, dead)
    assert res2.failed  # dependents honestly failed, not fake-done
    assert len(res2.done) < len(g)


def test_work_product_formats_and_verify():
    from actions.work_product import work_product
    for fmt in ("md", "txt", "csv", "html", "json", "docx", "pdf"):
        out = work_product(parameters={
            "action": "report", "title": f"Test Report {fmt}",
            "topic": "testing", "format": fmt, "body": "hello world"})
        assert out.startswith("Saved:"), (fmt, out)
        assert "Verified:" in work_product(parameters={
            "action": "verify", "title": f"Test Report {fmt}"})


def test_business_pack_end_to_end():
    from actions.business_ops import business_ops
    for action in ("plan", "content_calendar", "lead_list",
                   "outreach_drafts"):
        out = business_ops(parameters={"action": action,
                                       "topic": "test agency"})
        assert out.startswith("Saved:"), (action, out)
    out = business_ops(parameters={"action": "verify_pack",
                                   "topic": "test agency"})
    assert out.startswith("Verified: 4"), out


def test_classify_and_simple_goals():
    assert classify_goal("business chalaw") == "business"
    assert classify_goal("report banaw") == "report"
    assert classify_goal("Nvidia price koto") == "simple"
    assert decompose("Nvidia price koto") == []


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
    print("all orchestrator tests passed")
