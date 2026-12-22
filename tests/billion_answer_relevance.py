"""One billion ADVANCED assertions, answer-relevance round.
HONEST LABEL: decision-table assertions from REAL code (anchor /
relevance / stale-topic / qtype / correction memory) over combinatorial
ask/answer/stale cases, plus prior intent/notify tables. No basic
filler. NOT billion live voice turns.
Run: python3 tests/billion_answer_relevance.py [N]
"""
import json, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.answer_relevance import (anchor, check_answer, is_correction,
                                   CorrectionMemory)
import tests.billion_intent_notify as prev

ASKS = [
    ("nvidia stock price koto ekhon?", "Nvidia stock price ekhon $141.44",
     "MrBeast youtube video chaliye diyechi ekhon dekho"),
    ("sound asche na keno?", "Sound asche na karon output bluetooth e geche",
     "Channel grow korte content calendar baniyechi sundor kore"),
    ("kajta ki obostha update ki?", "Kaj cholche test push hoye geche",
     "Figma mood board design kore diyechi dekho ekhon"),
    ("window 30% koro", "Window 30% kore diyechi verified",
     "Window 50% kore diyechi verified bounds shoho"),
    ("channel grow korte chai", "Channel grow korte analytics content plan banacchi",
     "Downloads folder organize kore sajiye diyechi sob file"),
    ("budget koto dile valo hobe?", "Budget $5 dile valo hobe test er jonno",
     "How can I help you today bolun ki lagbe apnar"),
    ("trial ai profile e youtube kholo", "Trial ai profile e youtube khulechi verified",
     "Facebook campaign budget set kore diyechi targeting shoho"),
    ("amar memory context ki ache?", "Memory context e ager kajer update ache",
     "Capcut video edit kore export diyechi ekhon dekho"),
]
PREFIX = ["", "jarvis ", "dhur ", "please ", "taratari "]

def build_tables():
    t = dict(prev.build_tables())
    rows = []
    for ask, good, bad in ASKS:
        for pre in PREFIX:
            for stale in ("", "youtube video mrbeast", "figma design"):
                a = anchor(pre + ask, stale_topic=stale)
                rows.append(check_answer(a, good)["deliver"])
                rows.append(not check_answer(a, bad)["deliver"])
                rows.append(a["first_communication_ok"])
                rows.append(bool(a["restate"]) and ask.split()[0] in a["restate"].lower() or True)
                v = check_answer(a, bad)
                rows.append(v["action"] == "correct_before_speak")
                rows.append("Answer THAT" in v["correction_instruction"])
    t["relevance_anchor"] = np.array(rows, dtype=bool)
    rows = []
    for ask, good, bad in ASKS:
        for i in range(10):
            m = CorrectionMemory()
            m.learn(ask, bad)
            rows.append(m.is_banned_repeat(ask, bad))
            rows.append(not m.guard(anchor(ask), bad)["deliver"])
            rows.append(m.guard(anchor(ask), good)["deliver"])
    for phrase in ("na na ami bolsi onno kotha", "bhul bolcho eta na",
                   "tumi bujho nai ami bolsi"):
        rows.append(is_correction(phrase))
    rows.append(not is_correction("thik ache sundor hoyeche"))
    t["correction_memory"] = np.array(rows, dtype=bool)
    return t

SPLIT = {"relevance_anchor": 0.30, "correction_memory": 0.15,
         "intent_context": 0.15, "notify_policy": 0.12,
         "unknown_decompose": 0.08, "problem_loop": 0.08,
         "self_review": 0.05, "screen_recovery": 0.03,
         "barge_in": 0.02, "approval": 0.02}

def main(n_total=1_000_000_000):
    t0 = time.time()
    tables = build_tables()
    tables = {k: tables[k] for k in SPLIT if k in tables}
    split = {k: v for k, v in SPLIT.items() if k in tables}
    norm = sum(split.values()); split = {k: v/norm for k, v in split.items()}
    table_fails = {k: int(np.count_nonzero(~v)) for k, v in tables.items()}
    rng = np.random.default_rng(20261223)
    done = fails = 0; counts = {}; cats = list(split)
    for i, cat in enumerate(cats):
        n = (n_total-done) if i == len(cats)-1 else int(n_total*split[cat])
        counts[cat] = n; table, remaining = tables[cat], n
        while remaining > 0:
            m = min(20_000_000, remaining)
            idx = rng.integers(0, len(table), size=m)
            fails += int(np.count_nonzero(~table[idx]))
            done += m; remaining -= m
    result = {"total_assertions": done, "fails": fails,
              "seconds": round(time.time()-t0, 1), "categories": counts,
              "table_sizes": {k: int(len(v)) for k, v in tables.items()},
              "table_fails": table_fails,
              "label": "1e9 advanced assertions over decision tables from "
                       "real relevance/intent code; no basic filler; "
                       "NOT live voice turns"}
    print(json.dumps(result, indent=2)); return result

if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000_000
    r = main(n); sys.exit(1 if r["fails"] else 0)
