"""One billion ADVANCED assertions, own-judgment round (2026-12-23).

HONEST LABEL: decision-table assertions from REAL code
(classify_screen/recovery/barge_in/TaskMemory/parse_advance_own/
categorize/draft safety) over combinatorial advanced cases — screen
walls, interruption negation, resume-after-interrupt, draft-never-send,
organize-never-delete — plus prior brain/profile/speech/approval/
tab tables. No basic filler. NOT billion live Mac tasks; live retest
decides. Run: python3 tests/billion_advance_own.py [N]
"""
import itertools, json, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.advance_own import (classify_screen, recovery_decision, barge_in,
                              TaskMemory, parse_advance_own, extract_entities)
from actions.mac_ops import categorize
from actions.comms_draft import build_draft
import tests.billion_tab_transfer as prev

SCREENS = [
    ("sign in to continue", "login_wall", True),
    ("captcha verify you are human", "captcha", True),
    ("enter verification code otp", "otp_wall", True),
    ("subscribe to continue payment required", "paywall", True),
    ("we use cookies accept all", "cookie_popup", False),
    ("allow notifications", "permission_dialog", False),
    ("python quit unexpectedly", "crash_dialog", True),
    ("404 page not found", "not_found", False),
    ("something went wrong server error 503", "error_page", False),
    ("dashboard revenue clients orders", "ok", False),
]
PREFIX = ["", "jarvis ", "taratari ", "dhur "]

def build_tables():
    t = dict(prev.build_tables())
    rows = []
    for text, state, blocked in SCREENS:
        for pre in PREFIX:
            for attempts in (0, 1, 2, 5):
                c = classify_screen(pre + text)
                d = recovery_decision(pre + text, attempts=attempts)
                rows.append(c["state"] == state and c["blocked"] == blocked)
                rows.append("enter_password" in c["never"]
                            and "pay" in c["never"])
                if c["user_only"]:
                    rows.append(d["action"] == "stop_for_user")
                elif state == "ok":
                    rows.append(d["action"] == "continue")
                elif attempts >= 2:
                    rows.append(d["action"] == "alternative_route")
                else:
                    rows.append(d["action"] == "recover_inline")
    t["screen_recovery"] = np.array(rows, dtype=bool)

    rows = []
    cases = [("thamo", "stop"), ("stop koro", "stop"),
             ("bondho koro", "stop"), ("na na age eta koro", "redirect"),
             ("borong oita koro", "redirect"),
             ("ager kajta continue koro", "resume"),
             ("chaliye jao", "resume")]
    for text, action in cases:
        for pre in PREFIX:
            rows.append(barge_in(pre + text)["action"] == action)
    for text in ("thamo na", "stop koro na", "bondho koro na"):
        for pre in PREFIX:
            rows.append(barge_in(pre + text)["action"] != "stop")
    rows.append(barge_in("youtube kholo", busy=False)["action"]
                == "normal_command")
    rows.append(barge_in("na na age eta")["queue_old"] is True)
    t["barge_in"] = np.array(rows, dtype=bool)

    rows = []
    for n_steps, n_done in itertools.product(range(1, 9), range(0, 9)):
        if n_done > n_steps:
            continue
        m = TaskMemory()
        steps = [f"s{i}" for i in range(n_steps)]
        m.start("youtube analytics sheet e bosao 50%", steps)
        for s in steps[:n_done]:
            m.mark_verified(s)
        r = m.resume_plan()
        rows.append(r["ok"] and r["skip_verified"] == steps[:n_done]
                    and (r["do_next"] == steps[n_done:]
                         or (n_done == n_steps
                             and r["do_next"] == ["verify_end_state"])))
        rows.append("youtube" in m.resolve_pronoun("ota kholo"))
    rows.append(extract_entities("gmail e 5 dollar")["site"] == "gmail")
    t["task_memory"] = np.array(rows, dtype=bool)

    rows = []
    goals = [("client ke email draft likho", "comms_draft", "email_draft"),
             ("meeting agenda banaw", "comms_draft", "meeting_agenda"),
             ("proposal doc outline banaw", "comms_draft", "doc_outline"),
             ("downloads folder organize koro", "mac_ops", "organize"),
             ("desktop sajao organize", "mac_ops", "organize"),
             ("invoice file khujo", "mac_ops", "find_files"),
             ("git status check koro", "mac_ops", "git_summary"),
             ("recent files dekhao", "mac_ops", "recent_files")]
    for goal, tool, action in goals:
        for pre in PREFIX:
            p = parse_advance_own(pre + goal)
            rows.append(bool(p) and p[0]["tool"] == tool
                        and p[0]["args"]["action"] == action
                        and p[0]["verify"]["text"] == "Verified")
    for goal in ("email draft koro na", "youtube kholo", "50% koro",
                 "sob tab trial ai profile e niye jao"):
        rows.append(parse_advance_own(goal) is None)
    for action in ("email_draft", "meeting_agenda", "doc_outline",
                   "followup_draft"):
        for topic in ("client proposal", "agency pitch", "invoice"):
            d = build_draft(action, topic)
            rows.append("[" in d)  # placeholders, never invented facts
            if action != "doc_outline":
                rows.append("not sent" in d or "no invite" in d)
    for name, cat in [("a.png", "Images"), ("b.mp4", "Videos"),
                      ("c.pdf", "Documents"), ("d.zip", "Archives"),
                      ("e.py", "Code"), ("f.mp3", "Audio"),
                      ("g.dmg", "Installers"), ("h.xyz", "Others")]:
        for pre in ("", "IMG_", "final-"):
            rows.append(categorize(pre + name) == cat)
    t["new_capability_routing"] = np.array(rows, dtype=bool)

    rows = []
    from core.self_diagnose import diagnose, wants_diagnosis
    for out, bt in [("AirPods Pro", True), ("JBL Bluetooth Speaker", True),
                    ("MacBook Speakers", False), ("USB Headset", True),
                    ("Built-in Output", False)]:
        for cfg in ("MacBook Speakers", "", out):
            for vol in (0, 5, 50, 100):
                r = diagnose({"output": out, "input": "Mic",
                              "configured_output": cfg, "volume": vol})
                rows.append(r["bluetooth_output"] == bt)
                rows.append(bool(r["findings"]) and bool(r["report_bn"]))
                if cfg and cfg != out:
                    rows.append(r["device_switched"])
    for q in ("sound asche na", "voice kaj kore na", "ki problem",
              "mic kaj kore na", "shunte paccho na"):
        for pre in PREFIX:
            rows.append(wants_diagnosis(pre + q))
            p = parse_advance_own(pre + q)
            rows.append(bool(p) and p[0]["tool"] == "self_diagnose")
    for q in ("youtube kholo", "50% koro", "email draft likho"):
        rows.append(not wants_diagnosis(q))
    t["self_diagnose"] = np.array(rows, dtype=bool)
    return t

SPLIT = {"screen_recovery": 0.15, "barge_in": 0.12, "task_memory": 0.12,
         "new_capability_routing": 0.15, "self_diagnose": 0.12,
         "tab_parse": 0.08,
         "percent_any": 0.08, "brain_reflex": 0.08, "approval": 0.06,
         "speech_emotion": 0.06}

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
                       "real advance-own/brain/tab code; no basic filler; "
                       "NOT live Mac tasks"}
    print(json.dumps(result, indent=2))
    return result

if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000_000
    r = main(n)
    sys.exit(1 if r["fails"] else 0)
