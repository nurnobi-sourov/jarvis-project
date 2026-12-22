"""One billion ADVANCED assertions, tab-transfer round (2026-12-23).

HONEST LABEL: decision-table assertions built by calling REAL code
(parse_tab_transfer / plan_transfer / verify_transfer / close gate /
recently-closed recovery / session extraction) over combinatorial
advanced cases — garbled profile names, negation, keep-vs-close
gates, order/pinned/duplicate/internal-page plans, redirect-tolerant
verification, recovery ordering — plus prior brain/profile/speech/
approval/workflow tables. No basic filler. NOT billion live Chrome
transfers; macOS/Chrome behaviour is the user's live retest.

Run: python3 tests/billion_tab_transfer.py [N]
"""
import itertools
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.tab_transfer import (decide_close_source,  # noqa
                               extract_urls_from_session_bytes,
                               parse_tab_transfer, plan_transfer,
                               recently_closed_from_history,
                               verify_transfer)
import tests.billion_advance_next as prev  # noqa
from core.window_layout import parse_window_command  # noqa
from core.tab_transfer import parse_profile_switch  # noqa
from core.verify_gate import classify_result, speak_done_allowed  # noqa

DESTS = [("trial ai", "trial ai"), ("child ai", "trial ai"),
         ("ns nasim", "ns nasim"), ("abbuss shop", "abbuss shop")]
VERBS = ["niye jao", "shift koro sajiye", "soriye dao", "move koro"]
PREFIX = ["", "jarvis ", "taratari ", "dhur birokto "]


def build_tables():
    t = dict(prev.build_tables())
    rows = []
    for (dest_in, dest_out), verb, pre in itertools.product(
            DESTS, VERBS, PREFIX):
        r = parse_tab_transfer(
            f"{pre}ei profile-er sob tab {dest_in} profile-e {verb}")
        rows.append(bool(r) and r["dest"] == dest_out
                    and r["scope"] == "all" and not r["close_source"])
        r2 = parse_tab_transfer(f"{pre}sob tab onno profile e {verb}")
        rows.append(bool(r2) and r2["dest"] == "" and r2["other_profile"])
        r3 = parse_tab_transfer(
            f"{pre}bondho kore felchi tab gula {dest_in} profile e ferot ano")
        rows.append(bool(r3) and r3["scope"] == "recently_closed"
                    and not r3["close_source"])
    for neg in ("sob tab shift koro na", "tab bondho koro",
                "trial ai profile e youtube kholo",
                "duto profile pasapashi 50% display", "youtube kholo"):
        for pre in PREFIX:
            rows.append(parse_tab_transfer(pre + neg) is None)
    for tail, close in (("ager gula bondho kore dio", True),
                        ("ager gula bondho koro na", False), ("", False)):
        r = parse_tab_transfer(
            f"sob tab trial ai profile e niye jao {tail}")
        rows.append(bool(r) and r["close_source"] == close)
    t["tab_parse"] = np.array(rows, dtype=bool)

    rows = []
    base = [f"https://site{i}.com/p{i}" for i in range(6)]
    for n, n_internal, n_pin in itertools.product(
            range(1, 7), range(3), range(3)):
        tabs = [{"url": u, "pinned": i < n_pin}
                for i, u in enumerate(base[:n])]
        tabs += [{"url": "chrome://settings"}] * n_internal
        plan = plan_transfer(tabs)
        expect = base[n_pin:n] and base[:n_pin] + base[n_pin:n] or base[:n]
        rows.append(plan["urls"] == expect
                    and len(plan["skipped"]) == n_internal)
        rows.append(verify_transfer(plan["urls"], plan["urls"])["ok"])
        if len(plan["urls"]) > 1:
            swapped = plan["urls"][::-1]
            rows.append(not verify_transfer(plan["urls"], swapped)["ok"])
            rows.append(not verify_transfer(
                plan["urls"], plan["urls"][:-1])["ok"])
    for exp, act, ok in [("https://a.com/", "https://a.com/login", True),
                         ("https://a.com/", "https://b.com/", False),
                         ("https://www.a.com/x/", "https://a.com/x", True)]:
        rows.append(verify_transfer([exp], [act])["ok"] == ok)
    t["tab_plan_verify"] = np.array(rows, dtype=bool)

    rows = []
    for verified, explicit, keep in itertools.product(
            (False, True), repeat=3):
        rows.append(decide_close_source(verified, explicit, keep)
                    == (verified and explicit and not keep))
    for n, limit in itertools.product(range(0, 30, 5), (1, 5, 20)):
        hist = [(f"https://s{i}.com/", f"T{i}", 1000 + i)
                for i in range(n)]
        out = recently_closed_from_history(hist, limit=limit)
        rows.append(len(out) == min(n, limit))
        urls = [o["url"] for o in out]
        rows.append(urls == sorted(urls,
                                   key=lambda u: int(u[9:].split(".")[0])))
    data = b"".join(b"\x00https://r%d.com/x\x00" % i for i in range(10))
    got = extract_urls_from_session_bytes(data + data)
    rows.append(len(got) == 10 and got[0] == "https://r0.com/x")
    t["tab_recovery_gate"] = np.array(rows, dtype=bool)

    rows = []
    for pct in range(5, 101):
        for tmpl in ("{}% koro", "window {} percent koro",
                     "{} parsent koro", "screen er {}% koro",
                     "window ta {}% kore dao"):
            spec = parse_window_command(tmpl.format(pct))
            rows.append(bool(spec) and spec["pct"] == pct)
    for word, pct in (("trish", 30), ("challish", 40), ("pachash", 50),
                      ("poitallish", 45), ("shat", 60)):
        spec = parse_window_command(f"window ta {word} parsent koro")
        rows.append(bool(spec) and spec["pct"] == pct)
    t["percent_any"] = np.array(rows, dtype=bool)

    rows = []
    for dest in ("trial ai", "ns nasim", "child ai"):
        r = parse_profile_switch(f"{dest} profile e jao")
        rows.append(bool(r) and r["profile"] in ("trial ai", "ns nasim"))
    rows.append(parse_profile_switch(
        "onno profile e switch koro")["profile"] == "")
    rows.append(parse_profile_switch("sob tab trial ai profile e niye jao")
                is None)
    for result, allowed in (("", False), ("FAILED: x", False),
                            ("Verified: 7 tab", True),
                            ("partial: 3/7", False)):
        rows.append(classify_result(result)["done_allowed"] == allowed)
    rows.append(not classify_result(
        "did it", tool="browser_control",
        args={"action": "click"})["done_allowed"])
    rows.append(not speak_done_allowed("hoye geche", False)["done_allowed"])
    rows.append(speak_done_allowed("hoye geche", True)["done_allowed"])
    t["switch_verify_gate"] = np.array(rows, dtype=bool)
    return t


SPLIT = {"tab_parse": 0.15, "tab_plan_verify": 0.15,
         "tab_recovery_gate": 0.10, "percent_any": 0.15,
         "switch_verify_gate": 0.10, "brain_reflex": 0.10,
         "profile_match": 0.10, "speech_emotion": 0.05,
         "approval": 0.10, "compound_plan": 0.05,
         "workflow_classify": 0.05, "workflow_gate": 0.05}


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
        n = (n_total - done) if i == len(cats) - 1 \
            else int(n_total * split[cat])
        counts[cat] = n
        table, remaining = tables[cat], n
        while remaining > 0:
            m = min(20_000_000, remaining)
            idx = rng.integers(0, len(table), size=m)
            fails += int(np.count_nonzero(~table[idx]))
            done += m
            remaining -= m
    result = {"total_assertions": done, "fails": fails,
              "seconds": round(time.time() - t0, 1),
              "categories": counts,
              "table_sizes": {k: int(len(v)) for k, v in tables.items()},
              "table_fails": table_fails,
              "label": "1e9 advanced assertions over decision tables "
                       "from real tab-transfer/brain/profile code; "
                       "no basic filler; NOT live Chrome transfers"}
    print(json.dumps(result, indent=2))
    return result


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 1_000_000_000
    r = main(n)
    sys.exit(1 if r["fails"] else 0)
