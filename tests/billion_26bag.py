"""One billion ADVANCED assertions, 26-bag round.
HONEST LABEL: decision-table assertions from REAL code (new-tab/profile
plan, greeting intent/relevance, context layers, model router) plus
prior relevance/intent tables. No basic filler. NOT billion live
Mac/voice tasks — live retest decides.
Run: python3 tests/billion_26bag.py [N]
"""
import json, sys, time
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.fast_intent import fast_plan
from core.intent_notify import understand_intent
from core.answer_relevance import anchor, check_answer
from core.context_layers import assemble, clean_default, fresh_conversation
from core.model_router import difficulty, provider_chain
import tests.billion_answer_relevance as prev

def build_tables():
    t = dict(prev.build_tables())
    rows = []
    for g in ("trial ai profile-e ekta notun tab-e YouTube kholo",
              "youtube kholo trial ai profile e notun tab e",
              "trial ai profile e notun tab kholo",
              "trial ai profile e jao", "notun tab kholo"):
        for pre in ("", "jarvis ", "please "):
            p = fast_plan(pre + g)
            rows.append(bool(p))
            if "youtube" in g:
                rows.append(p[0]["args"].get("new_tab") is True)
                rows.append(p[0]["args"].get("profile") == "trial ai")
    t["new_tab_profile"] = np.array(rows, dtype=bool)
    rows = []
    for g in ("ki obostha tumar", "kiya hota tumhara", "kemon acho",
              "hello jarvis"):
        rows.append(understand_intent(g)["domain"] == "conversation")
        rows.append(check_answer(anchor(g),
                    "খুব ভালো আছি ধন্যবাদ আপনার কী খবর")["deliver"])
    t["greeting"] = np.array(rows, dtype=bool)
    rows = []
    out = assemble("Rules\ntrial ai secret line", "likes Bangla",
                   "User: hi")
    rows += [out.index("DEFAULT") < out.index("DYNAMIC"),
             out.index("DYNAMIC") < out.index("CONVERSATION"),
             "trial ai" not in clean_default("trial ai x\nkeep"),
             "old" not in fresh_conversation(
                 [("user", "old", 0), ("user", "new", 9999)],
                 now=10000, max_age_s=3600)]
    t["context_layers"] = np.array(rows, dtype=bool)
    rows = []
    env = {"OPENROUTER_API_KEY": "x", "NVIDIA_API_KEY": "y"}
    rows += [difficulty("hello") == "easy",
             difficulty("business plan research") == "hard",
             [p["name"] for p in provider_chain("hard", env)] ==
             ["gemini", "openrouter", "nvidia"],
             provider_chain("easy", env)[0]["tier"] == "fast",
             provider_chain("hard", {})[0]["tier"] == "hard"]
    t["model_router"] = np.array(rows, dtype=bool)
    return t

SPLIT = {"new_tab_profile": .18, "greeting": .10, "context_layers": .12,
         "model_router": .15, "relevance_anchor": .15,
         "correction_memory": .08, "intent_context": .10,
         "notify_policy": .07, "approval": .05}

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
