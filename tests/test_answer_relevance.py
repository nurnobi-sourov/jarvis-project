import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.answer_relevance import (anchor, check_answer, is_correction,
                                   CorrectionMemory)

def test_a_answered_delivers():
    a = anchor("nvidia stock price koto ekhon?")
    assert check_answer(a, "Nvidia stock price ekhon $141.44")["deliver"]

def test_b_answer_blocked():
    a = anchor("nvidia stock price koto ekhon?",
               stale_topic="youtube e mrbeast video chalao")
    v = check_answer(a, "MrBeast video youtube e chaliye diyechi, "
                        "ekhon dekho moja lagbe")
    assert not v["deliver"] and "stale_topic_answered_not_latest" in v["reasons"]

def test_why_needs_reason():
    a = anchor("sound asche na keno?")
    assert not check_answer(a, "Sound niye chinta koro na, sob thik ache ekhon")["deliver"]
    assert check_answer(a, "Sound asche na karon output bluetooth e geche")["deliver"]

def test_status_needs_state():
    a = anchor("kajta ki obostha update ki?")
    assert check_answer(a, "Kaj cholche, test push hoye geche")["deliver"]
    assert not check_answer(a, "Tumi chaile onno kichu korte pari ekhon bolo")["deliver"]

def test_first_communication_no_context():
    a = anchor("amar channel grow korte chai")
    assert a["first_communication_ok"]
    assert check_answer(a, "Channel grow korte analytics dekhe content plan banacchi")["deliver"]

def test_number_changed_blocked():
    a = anchor("window 30% koro")
    v = check_answer(a, "Window 50% kore diyechi verified bounds shoho ekhon")
    assert not v["deliver"] and "user_number_changed" in v["reasons"]

def test_correction_memory_bans_repeat():
    m = CorrectionMemory()
    ask = "sound asche na keno?"
    wrong = "Youtube video chaliye diyechi ekhon dekho"
    m.learn(ask, wrong)
    assert m.is_banned_repeat(ask, wrong)
    assert not m.guard(anchor(ask), wrong)["deliver"]
    assert is_correction("na na ami bolsi sound er kotha, bhul bolcho")

def test_generic_filler_blocked():
    a = anchor("budget koto dile valo hobe?")
    assert not check_answer(a, "How can I help you today bolun ki lagbe")["deliver"]

if __name__ == "__main__":
    for n, f in sorted(list(globals().items())):
        if n.startswith("test_"):
            f(); print("PASS", n)
    print("ALL PASS")
