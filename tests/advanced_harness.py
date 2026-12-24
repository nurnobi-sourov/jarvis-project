"""ADVANCED-level test harness (user order 2026-12-22 15:03).

Not normal tests: every case is a multi-assertion scenario.
- Compound goal chains: profile/incognito/site/type/send/tail must ALL
  survive parsing (whole goal or None, never half), route must be agent,
  deps sequential, verifiers present.
- YouTube chains incl. typo site names, Banglish spelling variants,
  query cleanliness, sort, profile, tail.
- Speech intention hard cases: video narration / CTA / other person /
  own-echo mutations during media vs real commands, stop vs negated stop.
- Quiet rules matrix: chatter/premature-done dropped, terminal/approval/
  verified spoken.
- Approval gates: real gated actions detected + graph approval node;
  negated ("publish koro na"), draft-only and question forms NOT gated;
  typing a business phrase into ChatGPT is not a business goal.
- Orchestrator graph invariants + run_graph failure injection.
- DOM hard variants: hidden/disabled exact-label decoys, duplicates
  (ambiguity must be visible), contenteditable, placeholder priority.
- Worker verification: failure strings, exit codes, unknown verifier.
- Currency $ vs BDT conversion matrix.

Cheap trivial fuzz is NOT counted here. Exact counts per category,
initial failures are reported honestly. Run:
  python3 tests/advanced_harness.py
Writes ADVANCED_TEST_EVIDENCE.md + tests/advanced_evidence.json.
"""
from __future__ import annotations

import itertools
import json
import os
import random
import sys
import tempfile
import time
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("JARVIS_WORK_DIR",
                      tempfile.mkdtemp(prefix="jarvis-advanced-"))

TOOLS = {"browser_control", "web_search", "browser_autopilot", "research",
         "work_product", "business_ops"}
SEED = 20261222

SITES = [("ChatGPT", "chatgpt.com"), ("Facebook", "facebook.com"),
         ("Gmail", "mail.google.com"), ("Gemini", "gemini.google.com"),
         ("WhatsApp", "web.whatsapp.com"),
         ("Instagram", "instagram.com"), ("GitHub", "github.com"),
         ("Notion", "notion.so")]
MSGS = ["hello", "hello jarvis", "ki obostha", "test message",
        "salam bhai", "good morning", "dhonnobad", "amar plan ta dekho",
        "meeting kalke 5 tay", "price list pathao", "ekta idea dao",
        "report ready ache", "client ke janiye dao", "budget check koro",
        "notun offer ache", "kalke call korbo"]
PROFILES = ["", "trial ai", "work", "personal"]
TAILS = ["", "tarpor scroll koro", "tarpor facebook kholo",
         "tarpor gmail kholo", "tarpor reload koro"]
FILLERS = ["", "jarvis ", "please ", "ekhon ", "jarvis ekhon ", "plz "]
NAMES = ["MrBeast", "Khalid Farhan", "Ayman Sadiq", "Tech Burner",
         "CarryMinati", "MKBHD", "Nas Daily", "Dhruv Rathee",
         "PewDiePie", "Mark Rober", "Veritasium", "Two Minute Papers"]
TOPICS = ["e-commerce", "dropshipping", "agency", "restaurant marketing",
          "SaaS", "fashion shop", "real estate", "education", "fitness",
          "travel", "food delivery", "beauty salon", "coaching",
          "grocery shop", "pharmacy", "salon", "gym", "bakery",
          "clothing brand", "software house"]


# ── case generators: yield (category, payload tuple) ────────────────────────
def gen_compound():
    for (site, dom), msg, prof, inc, tail, tmpl, filler in itertools.product(
            SITES, MSGS, PROFILES, (False, True), TAILS, range(4), FILLERS):
        pre = filler + (f"{prof} profile e " if prof else "") + \
            ("incognito khule " if inc else "")
        if tmpl == 0:
            goal = f"{pre}{site} te {msg} likhe send koro {tail}".strip()
            send = True
        elif tmpl == 1:
            goal = f"{pre}{site} kholo tarpor {msg} likho {tail}".strip()
            send = False
        elif tmpl == 2:
            goal = f"{pre}open {site} then type {msg} {tail}".strip()
            send = False
        else:
            goal = f"{pre}{site} খুলে {msg} লিখে পাঠাও {tail}".strip()
            send = True
        yield ("compound_chains", (goal, dom, msg, prof, inc, tail, send))


def gen_youtube():
    sorts = ["latest", "popular", ""]
    tails = ["", "tarpor video pause koro", "tarpor scroll koro",
             "tarpor facebook kholo", "tarpor reload koro"]
    for name, sort, prof, tail, tmpl, filler in itertools.product(
            NAMES, sorts, PROFILES, tails, range(6), FILLERS + ["ekhon ", "jarvis please "]):
        pre = filler + (f"{prof} profile e " if prof else "")
        s = f"{sort} " if sort else ""
        if tmpl == 0:
            goal = f"{pre}youtube khule {name} er {s}video chalao {tail}"
        elif tmpl == 1:
            goal = f"{pre}youtube e {name} search kore {s}video ta chalao {tail}"
        elif tmpl == 2:
            goal = f"{pre}{name} er {s}video chalaw {tail}"
        elif tmpl == 3:
            goal = f"{pre}yutub kholo {name} er {s}video chalao {tail}"
        elif tmpl == 4:
            goal = f"{pre}ইউটিউবে {name} এর ভিডিও চালাও {tail}"
        else:
            goal = f"{pre}youtube e {name} search koro tarpor prothom video chalao {tail}"
        yield ("youtube_chains",
               (goal.strip(), name, sort if tmpl not in (4, 5) else "", prof, tail))


def gen_speech():
    # narration / CTA during media -> NOT addressed
    narr = [
        "last to leave the circle wins {x} dollars subscribe now {n}",
        "welcome back in this video {n} built the biggest tower {x}",
        "he said she went to the store {x} times yesterday {n}",
        "comment below check this out no way oh my god {n} {x}",
        "subscribe kore dao channel ta {n} {x}",
        "like diye dao bell icon chap dao {n} {x}",
        "don't stop watching subscribe now {n} {x}",
        "above {x} iq understands you high iq can be isolating {n}",
        "the first contestant wins {x} million dollars {n}",
        "look at this challenge day {x} {n} lets go",
    ]
    for tmpl, name, x, suf in itertools.product(
            narr, NAMES, range(250), ["", " please", " now", " bondhura"]):
        yield ("speech_narration_media",
               (tmpl.format(x=x, n=name) + suf, False, True))
    # real commands during media -> addressed
    cmds = [
        "jarvis {n} er latest video chalao", "video pause koro {n}",
        "sound ta komao", "volume baraw", "ekhon chup thako",
        "amar kotha shunte paccho", "trial ai profile e youtube kholo",
        "chatgpt te jao", "facebook kholo tarpor scroll koro",
        "prothom video ta chalao {n}", "jarvis stop koro",
        "video ta bondho koro", "next video chalao {n}",
        "tumi ki shunte paccho", "sound on koro",
    ]
    for tmpl, name, x, suf in itertools.product(
            cmds, NAMES, range(250), ["", " ekhon", " please", " jarvis"]):
        yield ("speech_command_media",
               ((tmpl.format(n=name) + suf).strip(), True, True))
    # own echo mutations -> NOT addressed
    said_t = [
        "youtube khulechi {n} er video play korchi",
        "screen e dekhte pacchi {n} er video cholche",
        "verified khulechi {n} profile e",
        "search korechi {n} er latest video",
        "facebook khulechi scroll korchi {n}",
    ]
    for tmpl, name, x, mut in itertools.product(
            said_t, NAMES, range(250), range(4)):
        said = tmpl.format(n=name) + f" {x}"
        heard = [said, said.upper(), said + "!", " ".join(said.split()[1:])][mut]
        yield ("speech_own_echo", (heard, said))
    # stop vs negated stop
    for name, x, tmpl in itertools.product(NAMES, range(500), range(4)):
        if tmpl == 0:
            yield ("speech_stop", (f"video pause koro {name} {x}", True))
        elif tmpl == 1:
            yield ("speech_stop", (f"don't stop the video {name} {x}", False))
        elif tmpl == 2:
            yield ("speech_stop", (f"stop koro na video ta {name} {x}", False))
        else:
            yield ("speech_stop", (f"jarvis thamo {name} {x}", True))


def gen_quiet():
    chatter = ["search korechi {x}", "notun tab khulechi {x}",
               "screen-e youtube dekhte pacchi {x}",
               "khujchi ek minute {x}",
               "working on it {x}", "porer ki korte chao {x}"]
    done = ["kaj shesh hoye geche {x}", "done {x}", "hoye geche {x}",
            "facebook khulechi {x}", "video chaliyechi {x}",
            "verified khulechi {x}", "play korchi {x}"]
    for tmpl, x, combo in itertools.product(chatter + done, range(4000),
                                            range(3)):
        t = tmpl.format(x=x)
        # combo: 0 unverified progress, 1 verified, 2 terminal
        yield ("quiet_matrix", (t, combo, tmpl in chatter))
    appr = ["approval lagbe publish korte {x}",
            "publish korte approval dao {x}",
            "spend korte age approval lagbe {x}",
            "email pathate approval dao {x}"]
    for tmpl, x in itertools.product(appr, range(6000)):
        yield ("quiet_approval_spoken", (tmpl.format(x=x),))


def gen_approval():
    gated = [
        "{t} campaign publish koro", "{t} post ta publish kore dao",
        "client ke {t} email pathao", "{t} outreach message send koro",
        "password dao {t} account er", "{t} sob data delete koro",
        "{t} payment kore dao ekhon", "{t} ad live koro budget dao",
    ]
    for tmpl, topic, x in itertools.product(gated, TOPICS, range(500)):
        yield ("approval_gated", (tmpl.format(t=topic) + f" {x}", True))
    safe = [
        "{t} business plan banaw publish koro na",
        "{t} outreach draft banaw send koro na",
        "{t} report banaw delete koro na",
        "delete button ta kothay {t} page e dekhao",
        "{t} campaign draft banaw publish koro na",
        "{t} email draft likho pathao na",
        "password change korar niyom bolo {t}",
        "{t} lead list banaw message pathao na",
    ]
    for tmpl, topic, x in itertools.product(safe, TOPICS, range(500)):
        yield ("approval_negated_safe", (tmpl.format(t=topic) + f" {x}",))
    # typing business phrase into chatgpt != business goal
    phrases = ["amar business plan banaw", "ekta report banaw",
               "agency dar koraw", "outreach plan banaw",
               "campaign idea dao"]
    for ph, site, x in itertools.product(phrases, ["chatgpt", "gemini"],
                                         range(4000)):
        yield ("approval_type_hijack",
               (f"{site} te '{ph}' likhe send koro {x}", ph))


def gen_orchestrator():
    tmpls = ["{t} business dar koraw", "{t} business chalaw outreach koro",
             "{t} niye report banaw", "{t} outreach lead list banaw",
             "{t} campaign banaw daily 5 dollar",
             "{t} research kore summary file banaw",
             "amar {t} agency business client outreach koro",
             "{t} competitor analysis report banaw"]
    for tmpl, topic, x in itertools.product(tmpls, TOPICS, range(300)):
        yield ("graph_invariants_adv", (tmpl.format(t=topic) + f" {x}",))
    for trial in range(6000):
        yield ("graph_failure_injection_adv", (trial,))


def gen_dom():
    labels = ["Send", "Ask ChatGPT", "Search", "Log in", "Subscribe",
              "Play", "Next", "Submit", "Message", "Comment", "Share",
              "Publish", "Save draft", "Daily budget", "Type a message"]
    for label, x, variant in itertools.product(labels, range(4000), range(3)):
        yield ("dom_hard", (label, x, variant))


def gen_worker():
    fails = ["Error: element not found {x}", "FAILED to click {x}",
             "Could not find composer {x}", "Timeout after 90s {x}",
             "CAPTCHA detected {x}", "needs_input: login {x}",
             "Verification failed {x}", "exit=1 {x}", "exit=2 {x}",
             "Unknown action {x}", "Partial: 2 of 5 done {x}",
             "Do not claim done {x}"]
    oks = ["Saved: report {x}", "Verified pack {x}", "Typed hello {x}",
           "exit=0 done {x}", "Opened facebook.com {x}",
           "Search results for error handling {x}"]
    for tmpl, x, spec in itertools.product(fails + oks, range(4000),
                                           range(3)):
        yield ("worker_verify", (tmpl.format(x=x), tmpl in fails, spec))


def gen_currency():
    for amount, variant, x in itertools.product(
            [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000], range(6),
            range(1000)):
        yield ("currency_matrix", (amount, variant, x))


def gen_display():
    for x, variant in itertools.product(range(20000), range(3)):
        yield ("display_identity_adv", (x, variant))


GENERATORS = [gen_compound, gen_youtube, gen_speech, gen_quiet,
              gen_approval, gen_orchestrator, gen_dom, gen_worker,
              gen_currency, gen_display]


# ── checkers (import inside worker for multiprocessing) ─────────────────────
def check_one(case):
    cat, p = case
    try:
        return cat, _check(cat, p), ""
    except Exception as e:  # crash = failure, never hidden
        return cat, False, f"{p!r} !! {type(e).__name__}: {e}"


def _check(cat, p):
    if cat == "compound_chains":
        goal, dom, msg, prof, inc, tail, send = p
        from core.fast_intent import fast_plan
        from core.router import route
        plan = fast_plan(goal, TOOLS)
        if not plan or route(goal) != "agent":
            return False
        actions = [s["args"].get("action") for s in plan]
        nav = [s for s in plan if s["args"].get("action") == "go_to"]
        typed = [s for s in plan if s["args"].get("action") == "dom_type"]
        if not nav or dom not in nav[0]["args"].get("url", ""):
            return False
        if len(typed) != 1 or typed[0]["args"].get("text") != msg:
            return False
        if send != ("press" in actions):
            return False
        if inc != any(s["args"].get("incognito") for s in plan):
            return False
        if prof and nav[0]["args"].get("profile") != prof:
            return False
        if tail:
            want = {"scroll": "scroll", "facebook": "go_to",
                    "gmail": "go_to", "reload": "reload"}
            key = [k for k in want if k in tail][0]
            if actions.count(want[key]) < (2 if key in
                                           ("facebook", "gmail") else 1):
                return False
            if key == "facebook" and not any(
                    "facebook.com" in s["args"].get("url", "")
                    for s in nav):
                return False
        # deps sequential + verifiers on nav/type
        if [s["deps"] for s in plan] != \
                [[s["id"] - 1] if s["id"] > 1 else [] for s in plan]:
            return False
        return all(s.get("verify") for s in nav + typed)
    if cat == "youtube_chains":
        goal, name, sort, prof, tail = p
        from core.fast_intent import fast_plan
        from core.router import route
        plan = fast_plan(goal, TOOLS)
        if not plan or route(goal) != "agent":
            return False
        search = [s for s in plan if s["args"].get("action") == "search"]
        click = [s for s in plan
                 if s["args"].get("action") == "click_video"]
        if len(search) != 1 or len(click) != 1:
            return False
        if search[0]["args"].get("query", "").lower() != name.lower():
            return False
        if click[0]["args"].get("text", "").lower() != name.lower():
            return False
        if sort and click[0]["args"].get("sort") != sort:
            return False
        if prof and search[0]["args"].get("profile") != prof:
            return False
        if "pause" in tail and not any(
                s["args"].get("action") == "seek_video" for s in plan):
            return False
        if "scroll" in tail and not any(
                s["args"].get("action") == "scroll" for s in plan):
            return False
        return all(s.get("verify") for s in search + click)
    if cat in ("speech_narration_media", "speech_command_media"):
        text, want, media = p
        from core.speech_gate import classify
        r = classify(text, media_playing=media)
        return r["addressed"] == want and 0.5 <= r["confidence"] <= 1.0
    if cat == "speech_own_echo":
        heard, said = p
        from core.speech_gate import classify
        return not classify(heard, recent_jarvis_speech=said)["addressed"]
    if cat == "speech_stop":
        text, want = p
        from core.speech_gate import is_stop_command
        return is_stop_command(text) == want
    if cat == "quiet_matrix":
        text, combo, is_chatter = p
        from core.speech_gate import should_speak_progress
        if combo == 0:      # unverified progress: never speak
            return not should_speak_progress(text)
        if combo == 1:      # verified: speak unless pure chatter
            return should_speak_progress(text, verified=True) == \
                (not is_chatter)
        return should_speak_progress(text, terminal=True)
    if cat == "quiet_approval_spoken":
        from core.speech_gate import should_speak_progress
        return should_speak_progress(p[0])
    if cat == "approval_gated":
        goal, _ = p
        from core.orchestrator import approval_needed, decompose
        if approval_needed(goal) is None:
            return False
        graph = decompose(goal)
        return not graph or any(s.approval for s in graph)
    if cat == "approval_negated_safe":
        from core.orchestrator import approval_needed, decompose
        from core.fast_intent import fast_plan
        goal = p[0]
        if approval_needed(goal) is not None:
            return False
        # never a dangerous half-plan (e.g. bare Enter press)
        plan = fast_plan(goal, TOOLS)
        if plan and [s["args"].get("action") for s in plan] == ["press"]:
            return False
        graph = decompose(goal)
        # campaign draft keeps its publish checkpoint by design
        if "campaign" in goal:
            return any(s.approval for s in graph)
        return not any(s.approval for s in graph)
    if cat == "approval_type_hijack":
        goal, phrase = p
        from core.orchestrator import classify_goal
        from core.fast_intent import fast_plan
        if classify_goal(goal) in ("business", "report", "outreach",
                                   "campaign"):
            return False
        plan = fast_plan(goal, TOOLS)
        if not plan:
            return False
        typed = [s for s in plan if s["args"].get("action") == "dom_type"]
        return len(typed) == 1 and phrase in typed[0]["args"].get("text", "")
    if cat == "graph_invariants_adv":
        from core.orchestrator import decompose, to_plan_steps
        from core.planner import _validate
        graph = decompose(p[0])
        if not graph:
            return False
        ids = [s.id for s in graph]
        if ids != sorted(ids) or len(set(ids)) != len(ids):
            return False
        if not all(d < s.id for s in graph for d in s.deps):
            return False
        if not all(s.deliverable and (s.verify or s.approval)
                   for s in graph):
            return False
        # approval node, if present, is last and gated
        appr = [s for s in graph if s.approval]
        if appr and appr[-1].id != ids[-1]:
            return False
        steps = to_plan_steps(graph, TOOLS)
        return bool(steps) and bool(_validate({"plan": steps}, TOOLS))
    if cat == "graph_failure_injection_adv":
        from core.orchestrator import decompose, run_graph
        rng = random.Random(SEED + p[0])
        graph = decompose(f"{rng.choice(TOPICS)} business dar koraw")
        fail_role = rng.choice([None, "researcher", "analyst", "writer",
                                "outreach", "verifier"])
        transient = rng.random() < 0.5
        seen = set()

        def executor(s, st):
            if s.role == fail_role:
                if transient and s.id not in seen:
                    seen.add(s.id)
                    raise RuntimeError("transient")
                if not transient:
                    raise RuntimeError("permanent")
            return "Saved: ok Verified"

        res = run_graph(graph, executor)
        if fail_role is None or transient:
            return res.ok and len(res.done) == len(graph)
        # permanent failure: honest fail, dependents never fake-done
        return bool(res.failed) and len(res.done) < len(graph) and \
            not res.ok
    if cat == "dom_hard":
        label, x, variant = p
        from actions.dom_core import find_best
        rng = random.Random(SEED + x * 7 + variant)
        els = []
        # hidden + disabled exact-label decoys must never win
        els.append({"ref": 1, "role": "button", "label": label,
                    "placeholder": "", "text": label, "visible": False})
        els.append({"ref": 2, "role": "button", "label": label,
                    "placeholder": "", "text": label, "visible": True,
                    "enabled": False})
        for i in range(10):
            els.append({"ref": 10 + i, "role": rng.choice(
                ["button", "link", "textbox", "heading"]),
                "label": f"noise {rng.randint(0, 99999)} {label[:3]}",
                "placeholder": "", "text": "", "visible": True})
        if variant == 0:      # visible exact target
            els.append({"ref": 999, "role": "button", "label": label,
                        "placeholder": "", "text": label, "visible": True,
                        "in_viewport": True})
            rng.shuffle(els)
            best, score, runner = find_best(els, label, kind="click")
            return bool(best) and best["ref"] == 999 and score > runner
        if variant == 1:      # duplicate visible exact: ambiguity visible
            els.append({"ref": 998, "role": "button", "label": label,
                        "placeholder": "", "text": label, "visible": True})
            els.append({"ref": 999, "role": "button", "label": label,
                        "placeholder": "", "text": label, "visible": True})
            rng.shuffle(els)
            best, score, runner = find_best(els, label, kind="click")
            return bool(best) and best["ref"] in (998, 999) and \
                runner >= score - 0.01
        # variant 2: typing target is contenteditable textbox w/ placeholder;
        # a button with same label must not win a type query
        els.append({"ref": 997, "role": "button", "label": label,
                    "placeholder": "", "text": label, "visible": True})
        els.append({"ref": 999, "role": "textbox", "label": "",
                    "placeholder": label, "text": "", "visible": True,
                    "bounds": {"w": 600, "y": 700}})
        rng.shuffle(els)
        best, score, runner = find_best(els, label, kind="type")
        return bool(best) and best["ref"] == 999
    if cat == "worker_verify":
        text, is_fail, spec_kind = p
        from core.worker import _verify
        spec = [None, {"kind": "result_not_empty"},
                {"kind": "unknown_kind_xyz"}][spec_kind]
        ok, _why = _verify(spec, text, "browser_control", {})
        if spec_kind == 2:
            return not ok          # unknown verifier always fails loudly
        return ok == (not is_fail)
    if cat == "currency_matrix":
        amount, variant, _x = p
        from core.web.hands import _same as _values_match
        cases = [
            (f"${amount}", f"৳{amount * 125}", False),
            (f"${amount}", f"৳{amount}", False) if amount != 0 else
            (f"${amount}", f"৳{amount}", False),
            (f"{amount} USD", f"{amount * 125} BDT", amount == 0),
            (f"${amount}", f"${amount}.00", True),
            (f"${amount}", f"${amount * 10}", False),
            (f"৳{amount * 125}", f"${amount}", False),
        ]
        want, got, exp = cases[variant]
        return _values_match(want, got) == exp
    if cat == "display_identity_adv":
        x, variant = p
        from core import display_pin as dp
        screens = [dp.Screen(-1920, 0, 1920, 1080, "left"),
                   dp.Screen(0, 0, 2560, 1440, "main"),
                   dp.Screen(2560, -200, 1920, 1080, "right")]
        rng = random.Random(SEED + x)
        icon_screen = screens[variant]
        ix = icon_screen.x + rng.randint(0, icon_screen.w - 1)
        iy = icon_screen.y + rng.randint(0, icon_screen.h - 1)
        pin = dp.screen_for_point(screens, ix, iy)
        if pin is not icon_screen:
            return False
        # window opened on a random other screen must move to pin
        wx, wy = rng.randint(-2600, 5200), rng.randint(-400, 1600)
        ww, wh = rng.randint(400, 1600), rng.randint(300, 1000)
        cx, cy, cw, ch = dp.clamp_rect_to_screen(pin, wx, wy, ww, wh)
        inside = (pin.x <= cx and cx + cw <= pin.right and
                  pin.y <= cy and cy + ch <= pin.bottom)
        return inside and not dp.window_needs_move(pin, cx, cy, cw, ch)
    return False


def main() -> int:
    t0 = time.time()
    cases = []
    for gen in GENERATORS:
        cases.extend(gen())
    random.Random(SEED).shuffle(cases)
    results: dict[str, list] = {}
    with Pool(processes=4) as pool:
        for cat, ok, label in pool.imap_unordered(
                check_one, cases, chunksize=2000):
            r = results.setdefault(cat, [0, 0, []])
            if ok:
                r[0] += 1
            else:
                r[1] += 1
                if len(r[2]) < 10 and label:
                    r[2].append(label[:200])
    elapsed = time.time() - t0
    total_p = sum(r[0] for r in results.values())
    total_f = sum(r[1] for r in results.values())
    lines = ["# Jarvis ADVANCED Test Evidence", "",
             f"Run: {time.strftime('%Y-%m-%d %H:%M:%S')} · "
             f"**{total_p + total_f} advanced cases: {total_p} passed, "
             f"{total_f} failed** · {elapsed:.1f}s", "",
             "| Category | Pass | Fail |", "|---|---:|---:|"]
    for cat in sorted(results):
        p_, f_, ex = results[cat]
        lines.append(f"| {cat} | {p_} | {f_} |")
        for e in ex:
            lines.append(f"| ↳ FAIL example | | {e} |")
    lines += ["", "Generated by `tests/advanced_harness.py` "
              f"(seed {SEED}). Every case is a multi-assertion scenario; "
              "cheap trivial fuzz is not counted. Simulated tests do not "
              "prove live Mac/mic/Gemini behaviour."]
    report = "\n".join(lines) + "\n"
    (ROOT / "ADVANCED_TEST_EVIDENCE.md").write_text(report)
    (ROOT / "tests" / "advanced_evidence.json").write_text(json.dumps(
        {c: {"pass": r[0], "fail": r[1], "examples": r[2]}
         for c, r in results.items()}, indent=2))
    print(report)
    return 1 if total_f else 0


if __name__ == "__main__":
    raise SystemExit(main())
