"""Audit 2026-12-24 top-5 regression tests.

Each test is an audit example that reproduced BEFORE the fix.
Unit/simulated only: these prove code paths, not live Mac behaviour.
"""
import asyncio
import pathlib
import tempfile

from core.approval import approval_decision, classify, live_gate_reason
from core.fast_intent import fast_plan
from core.guard_budget import CorrectionBudget
from core.orchestrator import classify_goal, decompose, to_plan_steps
from core.verify_gate import classify_result
from core.voice_tools import select_voice_declarations

TOOLS = {"browser_control", "open_app", "web_search"}


# 1. Approval truly wired -------------------------------------------------
def test_approval_survives_orchestrator_to_plan_steps():
    steps = to_plan_steps(decompose("business banaw ar publish koro"))
    gated = [s for s in steps if s.get("approval")]
    assert gated, "approval checkpoint lost its gate again"
    assert gated[-1]["tool"] == "speak"


def test_approval_persisted_and_resumable(tmp_path=None):
    from core import planner, tasks
    d = tempfile.mkdtemp()
    tasks.connect(pathlib.Path(d) / "t.db")
    steps = planner._validate({"plan": [
        {"id": 1, "verb": "draft it", "tool": "speak",
         "args": {"text": "draft"}, "deps": []},
        {"id": 2, "verb": "publish it", "tool": "social_media",
         "args": {"action": "publish"}, "deps": [1]},
    ]}, {"social_media"})
    assert steps[1]["approval"], "gated step not auto-marked"
    tid = planner.commit_plan("publish test", steps)
    rows = tasks.task_steps(tid)
    assert rows[1]["approval"] and not rows[1]["approved"]
    tasks.set_step_status(rows[1]["id"], "awaiting_user")
    tasks.set_task_status(tid, "awaiting_user")
    released = tasks.approve_awaiting()
    assert len(released) == 1
    row = tasks.get_step(rows[1]["id"])
    assert row["approved"] == 1 and row["status"] == "planned"
    assert tasks.get_task(tid)["status"] == "running"


def test_worker_gate_stops_then_runs_after_approve():
    from core import tasks
    from core.worker import TaskWorker
    d = tempfile.mkdtemp()
    tasks.connect(pathlib.Path(d) / "t.db")
    tid = tasks.create_task("send email")
    sid = tasks.add_step(tid, 1, "send it", "send_message",
                         {"text": "hi"}, approval="send a message")
    ran = []

    async def dispatch(tool, args):
        ran.append(tool)
        return "Verified: sent read-back"

    w = TaskWorker(dispatch)
    step = tasks.get_step(sid)
    asyncio.run(w._run_step(step))
    assert ran == [], "gated step ran without approval"
    assert tasks.get_step(sid)["status"] == "awaiting_user"
    assert tasks.get_task(tid)["status"] == "awaiting_user"
    tasks.approve_awaiting()
    asyncio.run(w._run_step(tasks.get_step(sid)))
    assert ran == ["send_message"]
    assert tasks.get_step(sid)["status"] == "done"


def test_live_gate_categories():
    assert live_gate_reason("browser_autopilot",
                            {"goal": "publish the campaign now"})
    assert not live_gate_reason(
        "browser_autopilot",
        {"goal": "draft campaign, stop before Publish"})
    assert not live_gate_reason("browser_control",
                                {"action": "go_to"}, "facebook kholo")
    assert live_gate_reason("send_message", {"text": "hi"})
    assert classify("browser_autopilot", {"action": "run"}).level > 1
    assert classify("pc_operator", {}).level > 1
    assert approval_decision("approve koro") == "approve"
    assert approval_decision("ha") == ""
    assert approval_decision("approve koro na") == "reject"


# 2. Guard budget ----------------------------------------------------------
def test_one_coalesced_correction_and_no_retrigger():
    b = CorrectionBudget()
    b.collect("relevance", "answer A not B")
    b.collect("verify", "not verified")
    b.collect("tone", "calm register")
    out = b.flush("turn-1")
    assert out and "answer A" in out and "not verified" in out
    assert b.flush("turn-1") is None  # budget spent
    assert b.is_correction_reply() is True   # exempt once
    assert b.is_correction_reply() is False


# 3. Keyword hijack + negation ---------------------------------------------
def test_keyword_hijack_examples():
    assert classify_goal("amar client er website kholo") == "simple"
    assert classify_goal("campaign ta bondho koro") == "simple"
    assert classify_goal("report ta kholo") == "simple"
    assert classify_goal("business chalaw") == "business"
    assert classify_goal("report banaw") == "report"
    assert classify_goal("campaign banaw daily 5 dollar") == "campaign"


def test_negation_never_fast_paths_opposite():
    for g in ("facebook kholo na", "tab close koro na",
              "youtube e gan chalao na", "ফেসবুক খোলো না"):
        assert fast_plan(g, TOOLS) is None, g


def test_tail_completeness():
    plan = fast_plan("facebook kholo ar gmail kholo", TOOLS)
    urls = [s["args"].get("url", "") for s in plan]
    assert any("facebook" in u for u in urls)
    assert any("mail.google" in u for u in urls)
    assert fast_plan("facebook khule amar profile e click koro",
                     TOOLS) is None


# 4. Voice tool filter -------------------------------------------------------
def test_voice_filter_core_only():
    decls = [{"name": f"tool_{i}"} for i in range(80)] + [
        {"name": n} for n in ("agent", "browser_control",
                              "browser_autopilot", "web_search",
                              "screen_process", "save_memory",
                              "recall_memory", "system_status",
                              "open_app", "research")]
    picked = select_voice_declarations(decls)
    names = [d["name"] for d in picked]
    assert len(picked) <= 32
    assert "agent" in names and "browser_control" in names
    assert not any(n.startswith("tool_") for n in names)


def test_prompt_single_routing_authority_and_schema():
    prompt = pathlib.Path("core/prompt.txt").read_text()
    assert "ROUTING — SINGLE AUTHORITY" in prompt
    assert "EVERY browser task with more than one step" not in prompt
    schema = pathlib.Path("actions/browser_control.py").read_text()
    for token in ("transfer_tabs", "verify_profile", "arrange_profiles",
                  "resize_window", '"source"', '"scope"',
                  '"close_source"'):
        assert token in schema


# 5. Honest verification -----------------------------------------------------
def test_verify_gate_rejects_theatre():
    bad = classify_result(
        "Clicked, opened wrong profile, video not playing",
        "browser_control", {"action": "click"})
    assert not bad["done_allowed"]
    assert not classify_result("Clicked: Submit", "browser_control",
                               {"action": "click"})["done_allowed"]
    assert not classify_result("Not Typed", "browser_control",
                               {"action": "type"})["done_allowed"]
    assert not classify_result("", "browser_control",
                               {"action": "go_to"})["done_allowed"]
    assert classify_result("Verified: opened Chrome profile 'trial ai'",
                           "browser_control",
                           {"action": "open_profile"})["done_allowed"]


def test_worker_verify_negation_and_host():
    from core.worker import _looks_failed, _verify
    assert _looks_failed("Clicked, opened wrong profile, video not playing")
    ok, _ = _verify({"kind": "result_contains", "text": "Typed"},
                    "Not Typed", "browser_control", {"action": "type"})
    assert not ok


def test_empty_result_never_done():
    for fp in ("main.py", "core/action_loader.py"):
        assert 'or "Done."' not in pathlib.Path(fp).read_text()


def test_ready_steps_no_starvation():
    from core import tasks
    d = tempfile.mkdtemp()
    tasks.connect(pathlib.Path(d) / "t.db")
    tid = tasks.create_task("starve test")
    blocker = tasks.add_step(tid, 1, "blocker", "speak", {})
    for i in range(2, 6):
        tasks.add_step(tid, i, f"blocked {i}", "speak", {},
                       deps=[blocker])
    free = tasks.add_step(tid, 6, "free", "speak", {})
    ready_ids = [s["id"] for s in tasks.ready_steps(limit=2)]
    assert free in ready_ids or blocker in ready_ids
    assert len(ready_ids) == 2
