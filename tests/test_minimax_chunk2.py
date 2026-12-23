"""Minimax round chunk 2: worker approval gate, model router, garble repair.

SIMULATED where it says so: no real Chrome, no real Mac, no real Gemini
session and no real payment provider is involved. The macOS-only and
network-only paths are asserted by source inspection only.
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import garble
from core import model_router
from core.approval import classify, gate_reason
from core.planner import _validate


# -- worker approval gate ----------------------------------------------------
def test_worker_honours_plan_step_approval():
    src = (Path(__file__).resolve().parent.parent
           / "core" / "worker.py").read_text()
    assert 'step.get("approval")' in src
    assert "awaiting_user" in src
    assert "needs your approval" in src


def test_approval_classifier_marks_irreversible_actions():
    assert classify("payment", {}).level == 3
    assert classify("send_message", {}).level == 3
    assert classify("email_manager", {"action": "send"}).level == 3
    assert classify("file_controller", {"action": "delete"}).level == 3
    assert classify("browser_control", {"action": "go_to"}).level == 1
    assert gate_reason("payment", {})
    assert not gate_reason("browser_control", {"action": "go_to"})


# -- model router is actually wired -----------------------------------------
def test_model_router_is_used_by_the_planner():
    planner = (Path(__file__).resolve().parent.parent
               / "core" / "planner.py").read_text()
    assert "call_json" in planner
    assert "model_router" in planner


def test_router_json_uses_gemini_first_and_parses_dict():
    model_router._cooldown.clear()   # no provider parked by an earlier test
    calls = []

    def fake(prompt, tier):
        calls.append(tier)
        return {"plan": []}

    out, provider = model_router.call_json(
        "make a report", goal="make a report about market size",
        gemini_call=fake)
    assert out == {"plan": []}
    assert provider == "gemini"
    assert calls  # the chain really ran


def test_router_json_falls_back_when_gemini_raises():
    model_router._cooldown.clear()
    def boom(prompt, tier):
        raise RuntimeError("429 rate limited")

    out, provider = model_router.call_json(
        "x", goal="business strategy report for a client campaign",
        gemini_call=boom)
    # No external provider configured -> honest None, not a fake plan.
    assert out is None
    assert provider.startswith("none")


def test_router_difficulty_levels():
    assert model_router.difficulty("hello") == "easy"
    assert model_router.difficulty("write a business report") == "hard"
    assert model_router.difficulty("anything", recovery=True) == "hard"


# -- Bengali / Banglish garble repair ---------------------------------------
def test_garble_repairs_profile_and_site_names():
    assert "trial ai" in garble.repair("child ai profile e youtube kholo")
    assert "youtube" in garble.repair("yotub kholo")
    assert "facebook" in garble.repair("facebok kholo")
    assert "gmail" in garble.repair("gimel kholo")


def test_garble_repairs_verbs():
    assert "korechi" in garble.repair("youtube korechi")
    assert "chalao" in garble.repair("video chalao")
    assert "bondho" in garble.repair("tab bondho")


def test_garble_detects_foreign_garbled_utterances():
    assert garble.is_garbled("chiamo la suora")
    assert garble.is_garbled("italy")
    assert not garble.is_garbled("youtube kholo")


def test_garble_wired_into_live_path():
    src = (Path(__file__).resolve().parent.parent / "main.py").read_text()
    assert "from core import garble as _gar" in src
    assert "_gar.repair(" in src
    assert "TRANSCRIPTION repaired" in src


# -- planner validation keeps the approval field ----------------------------
def test_plan_steps_carry_approval_reason():
    steps = _validate({"plan": [{"id": 1, "verb": "publish the post",
                                 "tool": "social_media",
                                 "args": {"action": "publish",
                                          "platform": "facebook"},
                                 "approval": "publish/post publicly"}]},
                      {"social_media"})
    assert steps[0]["approval"] == "publish/post publicly"


if __name__ == "__main__":
    for name, fn in sorted(dict(globals()).items()):
        if name.startswith("test_"):
            fn(); print("PASS", name)
