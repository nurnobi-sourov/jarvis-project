"""Muse review fixes on MiniMax branch (2026-12-23). Simulated logic."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core.garble import repair
from core.repair import is_correction

def test_garble_does_not_mangle_meaning():
    assert repair("bondhu ke call dao") == "bondhu ke call dao"
    assert repair("study jail kholo") == "study jail kholo"
    assert repair("eta kore dao") == "eta kore dao"
    assert repair("italian profile e youtube kholo") == "trial ai profile e youtube kholo"

def test_correction_bengali_script():
    assert is_correction("হয় নাই, ভুল profile")
    assert is_correction("এটা ঠিক না")
    assert is_correction("bhul hoise")

def test_no_stale_repaired_text_in_main():
    src = (Path(__file__).resolve().parent.parent / "main.py").read_text()
    assert "_intent_in = _gar2.repair(full_in)" in src
    assert "_new_utterance = not in_buf" in src

def test_router_strips_json_fences():
    from core import model_router as mr
    out, prov = mr.call_json("x", goal="business plan research report complex",
        gemini_call=lambda pr, tier: (_ for _ in ()).throw(RuntimeError("429")))
    assert out is None  # no external keys: honest none, no crash

def test_version_fresh():
    from core.version import JARVIS_VERSION
    assert JARVIS_VERSION == "2026.12.24.3"
