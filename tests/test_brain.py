"""24-bag regression: basic live failures as state-machine scenarios.

Video: question loop x4, garbled Honey Singh search -> No results,
wrong gaming video, repeat done-claims, tab->tap garble, frustrated
user not read. Each test reproduces that scenario shape.
Run: python3 -m pytest tests/test_brain.py -q  (or plain python3)
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.brain import (QuestionLoopBreaker, clean_search_query,
                        detect_emotion, diagnostics_line,
                        no_results_retry_queries, reflex_decision,
                        repair_command)


def test_emotion_frustrated():
    for t in ("hello hello shunte paccho", "dhur birokto lagche",
              "ki korcho tumi, koybar bolbo", "আরে ধুর, বিরক্ত লাগছি"):
        e = detect_emotion(t)
        assert e["frustrated"], t
    assert detect_emotion("bhalo hoise, dhonnobad")["primary"] == "happy"
    assert detect_emotion("youtube kholo")["primary"] == "neutral"


def test_garbled_query_cleaned():
    assert clean_search_query("yo yoyo honey singer") == "Yo Yo Honey Singh"
    assert clean_search_query("MrBeast sobcheye") == "MrBeast"
    assert clean_search_query("Yo Yo Honey Singh er popular") == \
        "Yo Yo Honey Singh"


def test_no_results_recovery():
    r = no_results_retry_queries("yo yoyo honey singer popular")
    assert r and r[0] == "Yo Yo Honey Singh"
    assert "yo yoyo honey singer popular" not in r


def test_tap_now_is_tab_close():
    assert repair_command("Tap now") == "tab bondho koro"
    d = reflex_decision("Tap now")
    assert d["action"] == "execute_plan" and "tab bondho" in d["goal"]


def test_basic_commands_execute_by_code():
    for cmd in ("trial ai profile e YouTube kholo",
                "MrBeast er sobcheye popular video ta chalao",
                "Yo Yo Honey Singh er popular video ta play kore dao",
                "yo yoyo honey singer popular video play koro",
                "tab bondho koro", "video pause koro"):
        d = reflex_decision(cmd)
        assert d["action"] == "execute_plan", (cmd, d)


def test_background_ignored_during_media():
    d = reflex_decision("subscribe kore dao, like diye dao",
                        media_playing=True)
    assert d["action"] == "ignore", d
    d = reflex_decision("video pause koro", media_playing=True)
    assert d["action"] == "execute_plan", d


def test_frustrated_status_retries_last_goal():
    d = reflex_decision("hello hello shunte paccho na?",
                        last_goal="Yo Yo Honey Singh er popular video "
                                  "ta play kore dao")
    assert d["action"] == "execute_plan", d
    assert d["reason"] == "frustrated_retry", d


def test_question_loop_breaker():
    b = QuestionLoopBreaker()
    assert b.note_assistant("Apni ki ki korte chan seta bolun") is False
    # Second similar clarifying question = loop, act instead.
    assert b.note_assistant("Apni ki korte chan bolun") is True


def test_conversation_not_executed():
    d = reflex_decision("kemon acho")
    assert d["action"] == "none", d


def test_diagnostics_line():
    d = reflex_decision("youtube kholo")
    line = diagnostics_line("youtube kholo", d)
    assert "BRAIN" in line and "action=" in line and "emotion=" in line


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items())
           if k.startswith("test_")]
    for fn in fns:
        fn()
        print("PASS", fn.__name__)
    print(f"{len(fns)}/{len(fns)} brain tests passed")
