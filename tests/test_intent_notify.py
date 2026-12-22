"""Intent/context + completion notification (2026-12-23 round)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.intent_notify import (
    understand_intent, extract_conditions, gather_plan,
    check_plan_matches_intent, expectation_check, PreferenceMemory,
    AssumptionLedger, decide_notification, compose_message,
    NotificationLedger)

def test_real_goal_not_literal():
    i = understand_intent("channel ta grow korte chai")
    assert i["domain"] == "channel_growth" and "grow" in i["real_goal"]
    assert i["ask_user"] is False and i["assumptions"]

def test_profile_not_file_ops():
    i = understand_intent("trial ai profile e youtube kholo")
    assert i["domain"] == "browser_task"
    assert i["conditions"]["profile"] == "trial ai"

def test_conditions_and_negated_gate():
    c = extract_conditions("$5 budget, publish koro na, english e dao")
    assert c["budget_usd"] == 5 and c["do_not_publish"]
    i = understand_intent("report banaw publish koro na")
    assert i["gate"] is None and "draft only" in str(i["expectations"])

def test_clarify_only_gated_missing():
    assert understand_intent("eta delete koro")["ask_user"] is True
    assert understand_intent("budget set koro")["ask_user"] is True
    assert understand_intent(
        "budget $5 set koro campaign er jonno")["ask_user"] is False
    assert understand_intent("valo kore sajao")["ask_user"] is False

def test_no_context_gathers():
    i = understand_intent("notun ekta project setup koro")
    assert i["plan_hint"] == "gather_then_produce"
    steps = gather_plan(i)
    assert any("research" in s for s in steps)
    assert any("assumption" in s for s in steps)

def test_context_carried():
    ctx = {"recent_goal": "grow channel", "recent_domain":
           "channel_growth", "conditions": {"language": "bangla"}}
    i = understand_intent("aro valo koro", ctx)
    assert i["domain"] == "channel_growth" and i["context_used"]
    assert i["conditions"]["language"] == "bangla"

def test_drift_guard():
    i = understand_intent("channel grow korte chai")
    assert check_plan_matches_intent(["open youtube"], i)["drift"]
    assert check_plan_matches_intent(
        ["youtube analytics report", "content calendar plan"], i)["ok"]

def test_expectation_partial():
    r = expectation_check(["draft only, nothing sent/published"],
                          "Email sent successfully")
    assert r["verdict"] == "partial" and r["unmet"]

def test_preference_and_ledger():
    p = PreferenceMemory(); p.learn("na, english e dao")
    assert p.apply({})["language"] == "english"
    assert p.apply({"language": "bangla"})["language"] == "bangla"
    led = AssumptionLedger(); led.record("draft first")
    assert "Dhore niyechi" in led.report_line()

def test_notify_policy():
    assert not decide_notification("started", expected_seconds=5)["notify"]
    assert decide_notification("started", expected_seconds=120)["notify"]
    d = decide_notification("success", verified=False)
    assert d["event"] == "partial" and d["notify"]
    assert decide_notification("success", verified=True)["event"] == "success"
    assert decide_notification("failure")["notify"]
    assert decide_notification("permission_needed")["notify"]
    assert not decide_notification(
        "progress", milestone_pct=50, seconds_since_last=10)["notify"]
    assert not decide_notification(
        "progress", milestone_pct=50, media_playing=True)["notify"]
    assert decide_notification(
        "progress", milestone_pct=50, seconds_since_last=120)["notify"]

def test_compose_honest():
    m = compose_message("success", goal="report", verified=False,
                        cause="verify hoyni")
    assert "Angshik" in m and "Hoye geche" not in m
    m = compose_message("success", goal="report", verified=True,
                        result="saved ~/JarvisWork/r.md")
    assert "verified" in m and "JarvisWork" in m
    m = compose_message("failure", goal="campaign", cause="login wall",
                        next_step="login korlei continue")
    assert "Karon" in m and "Next" in m

def test_ledger_terminal_once_and_reminder():
    led = NotificationLedger()
    assert led.decide(1, "success", verified=True)["notify"]
    assert not led.decide(1, "success", verified=True,
                          detail="again")["notify"]
    assert not led.permission_reminder_due(2, 100)
    assert led.permission_reminder_due(2, 400)
    assert not led.permission_reminder_due(2, 900)

if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
    print("ALL PASS")
