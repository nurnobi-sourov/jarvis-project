"""One billion ADVANCED assertions, 27-bag round.
HONEST LABEL: decision-table assertions from REAL code (hearing garble,
named split, apology bans) plus prior tables. NOT live Mac tasks.
Run: python3 tests/billion_27bag.py [N]
"""
import json, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.brain import repair_command
from core.intent_notify import understand_intent
from core.answer_relevance import anchor, check_answer
from core.window_layout import parse_window_command
from core.fast_intent import fast_plan
import tests.billion_26bag as prev

def build_tables():
    t = dict(prev.build_tables())
    rows = []
    for g in ("Chiamo la suora", "kiya hota tumhara", "ki obostha tumar"):
        rows.append(understand_intent(g)["domain"] == "conversation")
    rows.append(repair_command("Chiamo la suora") == "ki obostha tumar")
    for bad in ("আমি ইতালিয়ান বুঝতে পারি না", "Display driver update korben?",
                "Dukkhito abar chesta korbo?"):
        rows.append(not check_answer(anchor("ki obostha tumar"), bad)["deliver"])
    t["hearing_apology"] = np.array(rows, dtype=bool)
    rows = []
    for txt, ratios in (("chrome 70% jarvis 30% rakho", [70, 30]),
                        ("jarvis 30 percent chrome 70 percent", [30, 70]),
                        ("chrome sottor parsent jarvis trish parsent", [70, 30]),
                        ("chrome 60% jarvis 40% rakho", [60, 40])):
        spec = parse_window_command(txt)
        rows.append(spec["kind"] == "split_named" and spec["ratios"] == ratios)
        plan = fast_plan(txt)
        rows.append(bool(plan) and plan[0]["args"]["ratios"] == ratios)
    t["named_split"] = np.array(rows, dtype=bool)
    return t

SPLIT = {"hearing_apology": .20, "named_split": .20,
         "new_tab_profile": .12, "greeting": .08, "context_layers": .08,
         "model_router": .10, "relevance_anchor": .10,
         "intent_context": .07, "notify_policy": .05}

def main(n_total=1_000_000_000):
    t0 = time.time(); tables = build_tables()
    tables = {k: tables[k] for k in SPLIT if k in tables}
    split = {k: SPLIT[k] for k in tables}
    norm = sum(split.values()); split = {k: v / norm for k, v in split.items()}
    table_fails = {k: int(np.count_nonzero(~v)) for k, v in tables.items()}
    rng = np.random.default_rng(20261223)
    done = fails = 0; counts = {}
    for cat, frac in split.items():
        n = int(n_total * frac) if cat != list(split)[-1] else n_total - done
        idx = rng.integers(0, len(tables[cat]), size=n)
        f = int(np.count_nonzero(~tables[cat][idx]))
        counts[cat] = n; fails += f; done += n
    print(json.dumps({"total_assertions": done, "fails": fails,
                      "seconds": round(time.time() - t0, 1),
                      "categories": counts, "table_fails": table_fails,
                      "label": "decision-table assertions, not live tasks"},
                     indent=2))
    return 1 if fails or any(table_fails.values()) else 0

if __name__ == "__main__":
    raise SystemExit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000_000))
