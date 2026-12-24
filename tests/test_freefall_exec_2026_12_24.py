"""Freefall-pattern execution layer tests (2026-12-24).

Unit/simulated only: proves grammar/instant/streaming/decider/clock/
compact-prompt code paths, NOT live Mac speed or hearing.
"""
import os
import pathlib
import time

from core.freefall_exec import (VERBS, LatencyClock, StreamingDispatcher,
                                compact_prompt, decide, grammar_to_steps,
                                instant_command, parse_command_line)

TOOLS = {"browser_control", "open_app", "web_search"}


def test_grammar_is_small():
    assert len(VERBS) == 15


def test_instant_exact_bengali_banglish_english():
    assert instant_command("scroll down")["verb"] == "scroll"
    assert instant_command("niche scroll koro")["verb"] == "scroll"
    assert instant_command("নিচে স্ক্রল করো")["verb"] == "scroll"
    assert instant_command("next tab")["target"] == "next tab"
    assert instant_command("porer tab")["verb"] == "switch"
    assert instant_command("youtube kholo")["target"] == "youtube"
    assert instant_command("ইউটিউব খোলো")["target"] == "youtube"
    assert instant_command("jarvis, facebook kholo")["target"] == "facebook"


def test_instant_never_hijacks_audit_examples():
    # Audit examples: negation / compound / keyword must fall to model.
    assert instant_command("facebook kholo na") is None
    assert instant_command("facebook ar gmail kholo") is None
    assert instant_command("amar client er website kholo") is None
    assert instant_command("campaign ta bondho koro") is None
    assert instant_command("tab close koro na") is None
    assert instant_command("youtube e mrbeast search koro") is None


def test_instant_is_fast():
    t0 = time.perf_counter()
    for _ in range(1000):
        instant_command("niche scroll koro")
    assert (time.perf_counter() - t0) / 1000 < 0.001  # <1ms each


def test_grammar_steps_preserve_profile_identity():
    steps = grammar_to_steps(
        ["open youtube profile=trial_ai new_tab=1", "scroll down"], TOOLS)
    assert steps[0]["args"]["profile"] == "trial ai"
    assert steps[0]["args"]["new_tab"] is True
    assert steps[0]["verify"]["kind"] == "url_contains"
    assert steps[1]["deps"] == [1]


def test_grammar_whole_or_none_and_cap():
    assert grammar_to_steps(["open youtube", "frobnicate x"], TOOLS) is None
    assert grammar_to_steps(["scroll down"] * 7, TOOLS) is None
    assert grammar_to_steps(["search cats"], {"browser_control"}) is None


def test_streaming_dispatch_line_by_line_and_cap():
    ran = []
    d = StreamingDispatcher(ran.append)
    assert d.feed("scroll do") == 0          # incomplete line waits
    assert d.feed("wn\nopen youtube\n") == 2  # both dispatch as complete
    assert [c["verb"] for c in ran] == ["scroll", "open"]
    d2 = StreamingDispatcher(lambda c: None)
    d2.feed("\n".join(["scroll down"] * 9) + "\n")
    assert d2.executed == 6 and d2.overflow == 3


def test_streaming_failure_flags_fallback():
    def boom(_):
        raise RuntimeError("x")
    d = StreamingDispatcher(boom)
    assert d.feed("scroll down\n") == 0 and d.failed


def test_decider_split():
    d = decide("next tab")
    assert d["instant"] is not None and not d["needs_planner"]
    d = decide("publish kore dao " + "x" * 300)
    assert d["risky"] and d["tier"] == "hard"
    assert decide("facebook kholo na")["instant"] is None


def test_latency_clock_line():
    c = LatencyClock()
    c.mark("hear"); c.mark("decide"); c.mark("act")
    line = c.line()
    assert line.startswith("LATENCY hear=") and "total=" in line


def test_compact_prompt_cuts_but_keeps_rules():
    prompt = pathlib.Path("core/prompt.txt").read_text(encoding="utf-8")
    compact = compact_prompt(prompt)
    assert len(compact) < len(prompt) * 0.75
    for keep in ("[LANGUAGE]", "[ROUTING", "trial_ai", "kholo na",
                 "approval", "[27-BAG HARD RULES]"):
        assert keep in compact, keep


def test_flag_off_restores_old_path(monkeypatch=None):
    os.environ["JARVIS_FREEFALL_EXEC"] = "0"
    try:
        assert instant_command("scroll down") is None
        assert compact_prompt("[BROWSER_AGENT]x[TASK_LIFECYCLE]") == \
            "[BROWSER_AGENT]x[TASK_LIFECYCLE]"
    finally:
        del os.environ["JARVIS_FREEFALL_EXEC"]


def test_planner_instant_plan_no_llm():
    from core.planner import plan_goal
    decls = [{"name": n} for n in TOOLS]
    steps = plan_goal("next tab", decls)
    assert steps[0]["tool"] == "browser_control"
    assert steps[0]["args"]["action"] == "next_tab"
    steps = plan_goal("open youtube profile=trial_ai\nscroll down", decls)
    assert len(steps) == 2 and steps[0]["args"]["profile"] == "trial ai"


def test_brain_reflex_instant_reason():
    from core.brain import reflex_decision
    d = reflex_decision("next tab")
    assert d["action"] == "execute_plan"
    assert d["reason"] == "freefall_instant"
    d = reflex_decision("facebook kholo na")
    assert d.get("reason") != "freefall_instant"
