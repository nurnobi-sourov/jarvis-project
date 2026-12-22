"""25-bag regression: trial ai heard as Child AI/Jal.A/Advertisers,
profile-not-found question stall, duplicate tabs, two-profile 50/50,
'my god' frustration read as neutral.
Run: python3 tests/test_25bag.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core.brain import (canonical_profile, detect_emotion,
                        repair_command, wants_two_profile_split)
from core.fast_intent import fast_plan


def test_trial_ai_garbles():
    for t in ("Child AI profile e YouTube kholo",
              "Jal.A profile YouTube open karo to",
              "advertisers profile e youtube kholo",
              "child profile youtube kholo"):
        plan = fast_plan(t)
        assert plan, t
        profs = [s["args"].get("profile") for s in plan]
        assert "trial ai" in profs, (t, plan)
    assert canonical_profile("Child AI Profile") == "trial ai"
    assert canonical_profile("ns nasim") == "ns nasim"
    assert "trial ai" in repair_command("advertisers profile youtube")


def test_two_profile_split():
    assert wants_two_profile_split("duto profile pasapashi 50% display")
    plan = fast_plan("duto profile pasapashi 50% display set koro")
    assert plan and plan[0]["args"]["action"] == "arrange_profiles"


def test_my_god_frustrated():
    assert detect_emotion("my god")["frustrated"]
    assert detect_emotion("oh god, abar bhul")["frustrated"]


if __name__ == "__main__":
    test_trial_ai_garbles()
    test_two_profile_split()
    test_my_god_frustrated()
    print("test_25bag: 3/3 passed")
