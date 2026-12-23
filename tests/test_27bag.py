"""27-bag regressions: hearing garble, named 70/30 split, apology bans."""
import pathlib, sys
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from core.brain import repair_command, QuestionLoopBreaker
from core.intent_notify import understand_intent
from core.answer_relevance import anchor, check_answer
from core.window_layout import parse_window_command
from core.fast_intent import fast_plan
from core.display_pin import Screen
from actions.window_control import arrange_named
ROOT = pathlib.Path(__file__).resolve().parent.parent

def test_italian_garble_is_bengali_greeting():
    assert repair_command("Chiamo la suora") == "ki obostha tumar"
    assert understand_intent("Chiamo la suora")["domain"] == "conversation"

def test_foreign_blame_and_retry_ask_banned():
    v = check_answer(anchor("ki obostha tumar"),
                     "দুঃখিত, আমি ইতালিয়ান বুঝতে পারি না। আবার চেষ্টা করব?")
    assert not v["deliver"]
    assert "foreign_language_blame_for_garble" in v["reasons"]
    assert "asks_permission_to_retry" in v["reasons"]

def test_driver_excuse_banned():
    v = check_answer(anchor("screen ta kapche keno"),
                     "Display driver update kore dekhben?")
    assert "invented_display_excuse" in v["reasons"]

def test_named_split_both_orders_spoken():
    a = parse_window_command("chrome 70% jarvis 30% rakho")
    assert a["kind"] == "split_named" and a["ratios"] == [70, 30]
    assert a["targets"] == ["Google Chrome", "JARVIS"]
    b = parse_window_command("jarvis panel 30 percent chrome 70 percent")
    assert b["ratios"] == [30, 70] and b["targets"][0] == "JARVIS"
    c = parse_window_command("chrome sottor parsent jarvis trish parsent rakho")
    assert c["ratios"] == [70, 30]

def test_named_split_fast_plan_atomic():
    plan = fast_plan("chrome 70% jarvis 30% rakho")
    assert plan and len(plan) == 1
    assert plan[0]["args"]["targets"] == ["Google Chrome", "JARVIS"]
    assert plan[0]["args"]["ratios"] == [70, 30]

def test_arrange_named_verified_both():
    out = arrange_named(
        {"ratios": [70, 30], "targets": ["Google Chrome", "JARVIS"]},
        runner=lambda s: "0,25,1058,957",
        screen=Screen(0, 0, 1512, 982, "x"),
        own_handler=lambda r: (r[0], r[1], r[2], r[3]),
        sleep=lambda s: None)
    assert out.startswith("Verified arrange"), out

def test_apology_loop_breaker_covers_retry():
    b = QuestionLoopBreaker()
    assert not b.note_assistant("Dukkhito, abar chesta korbo?", now=0)
    assert b.note_assistant("Dukkhito, abar chesta korbo?", now=5)

def test_transcription_pin_and_own_window_wired():
    main = (ROOT / "main.py").read_text()
    assert 'language_codes=["bn-BD", "en-US"]' in main
    assert "custom_vocabulary" in main
    assert "register_own_window_handler" in main
    ui = (ROOT / "ui.py").read_text()
    assert "request_window_rect" in ui
    assert "_MIN_W,     _MIN_H     = 420, 520" in ui
    mac = (ROOT / "actions/_mac_chrome.py").read_text()
    assert "tabs {before}->{after}" in mac

def test_word_order_and_italian_profile():
    for g in ("facebook kholo notun tab e trial ai profile e",
              "notun tab e trial ai profile e facebook kholo",
              "italian profile e notun tab e facebook kholo"):
        a = fast_plan(g)[0]["args"]
        assert a["profile"] == "trial ai" and a["new_tab"] is True, (g, a)

def test_bengali_greeting_variants():
    for g in ("কি অবস্থা তোমার", "হ্যালো জারভিস", "ki obostha tomar"):
        assert understand_intent(g)["domain"] == "conversation", g
