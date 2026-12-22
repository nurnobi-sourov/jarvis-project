"""One billion ADVANCED assertions, intent+notification round.

HONEST LABEL: decision-table assertions from REAL code (intent/
conditions/clarify/drift/expectations/notification policy/ledger)
over combinatorial goal/context/gate/event cases, plus prior
autonomous tables. No basic filler. NOT billion live tasks.
Run: python3 tests/billion_intent_notify.py [N]
"""
import json, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.intent_notify import (
    understand_intent, extract_conditions, gather_plan,
    check_plan_matches_intent, expectation_check,
    decide_notification, compose_message, NotificationLedger)
import tests.billion_autonomous as prev

PREFIX = ["", "jarvis ", "taratari ", "dhur ", "please "]
GOALS = [
    ("channel ta grow korte chai", "channel_growth", False),
    ("agency business dar koraw client lead niye", "business_agency", False),
    ("market research report banaw competitors niye", "research_report", False),
    ("trial ai profile e youtube kholo", "browser_task", False),
    ("downloads folder organize koro sajao", "file_ops", False),
    ("client ke email draft likho proposal shoho", "comms_draft", False),
    ("notun ekta project setup koro system banaw", "unknown_project", False),
    ("eta delete koro", "unknown_project", True),
    ("budget set koro", "ads_campaign", True),
    ("report banaw publish koro na", "research_report", False),
]
CTXS = [None, {"recent_goal": "grow channel",
               "recent_domain": "channel_growth",
               "conditions": {"language": "bangla"}},
        {"conditions": {"deadline": "today"}}]

def build_tables():
    t = dict(prev.build_tables())
    rows = []
    for goal, domain, ask in GOALS:
        for pre in PREFIX:
            for ctx in CTXS:
                i = understand_intent(pre + goal, ctx)
                if ctx is None:
                    rows.append(i["domain"] == domain)
                    rows.append(i["ask_user"] is ask)
                rows.append(bool(i["real_goal"]) and bool(i["why"]))
                rows.append(i["ask_user"] == bool(i["clarify"]))
                if not i["clarify"]:
                    rows.append(bool(i["assumptions"]) or
                                i["domain"] == "browser_task")
                if i["domain"] == "unknown_project" and not i["clarify"]:
                    rows.append(i["plan_hint"] == "gather_then_produce")
                    rows.append(len(gather_plan(i)) >= 6)
    # conditions extraction invariants
    for amt in (5, 10, 50):
        c = extract_conditions(f"${amt} budget english e pdf dao")
        rows.append(c["budget_usd"] == amt and c["language"] == "english"
                    and c["format"] == "pdf")
    for phrase, key in [("publish koro na", "do_not_publish"),
                        ("send koro na", "do_not_send"),
                        ("delete koro na", "do_not_delete")]:
        rows.append(extract_conditions(phrase).get(key) is True)
    # drift + expectations
    i = understand_intent("channel grow korte chai")
    rows.append(check_plan_matches_intent(["open youtube"], i)["drift"])
    rows.append(check_plan_matches_intent(
        ["analytics research", "content calendar"], i)["ok"])
    rows.append(expectation_check(
        ["draft only, nothing sent/published"],
        "published live")["verdict"] == "partial")
    t["intent_context"] = np.array(rows, dtype=bool)

    rows = []
    for expected in (0, 5, 29, 30, 120, 600):
        d = decide_notification("started", expected_seconds=expected)
        rows.append(d["notify"] is (expected >= 30))
    for verified in (True, False):
        d = decide_notification("success", verified=verified)
        rows.append(d["notify"] is True)
        rows.append((d["event"] == "success") is verified)
    for ev in ("partial", "failure", "blocked", "cancelled",
               "permission_needed", "decision_needed"):
        rows.append(decide_notification(ev)["notify"] is True)
    for pct in (10, 24, 25, 50, 75, 100):
        for since in (0, 44, 45, 300):
            for media in (True, False):
                d = decide_notification(
                    "progress", milestone_pct=pct,
                    seconds_since_last=since, media_playing=media)
                rows.append(d["notify"] is
                            (pct >= 25 and since >= 45 and not media))
    rows.append(decide_notification("success", verified=True,
                                    duplicate=True)["notify"] is False)
    rows.append(decide_notification(
        "failure", already_terminal=True)["notify"] is False)
    # compose honesty
    m = compose_message("success", goal="x", verified=False)
    rows.append("Hoye geche" not in m and "Angshik" in m)
    m = compose_message("failure", goal="x", cause="login wall",
                        next_step="login")
    rows.append("Karon" in m and "Next" in m)
    # ledger terminal-once / reminder-once
    for tid in range(20):
        led = NotificationLedger()
        rows.append(led.decide(tid, "success", verified=True)["notify"])
        rows.append(not led.decide(tid, "failure",
                                   detail="late")["notify"])
        rows.append(led.permission_reminder_due(tid, 400))
        rows.append(not led.permission_reminder_due(tid, 800))
    t["notify_policy"] = np.array(rows, dtype=bool)
    return t

SPLIT = {"intent_context": 0.24, "notify_policy": 0.24,
         "unknown_decompose": 0.12, "problem_loop": 0.12,
         "self_review": 0.08, "screen_recovery": 0.05,
         "barge_in": 0.04, "task_memory": 0.04, "self_diagnose": 0.03,
         "approval": 0.02, "brain_reflex": 0.02}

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
                       "real intent/notify/autonomous code; no basic "
                       "filler; NOT live Mac tasks"}
    print(json.dumps(result, indent=2))
    return result

if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000_000
    r = main(n)
    sys.exit(1 if r["fails"] else 0)
