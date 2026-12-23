"""Voice-path regression (2026-12-23 text-only replies).

Guards the three fixes: interrupted flag auto-expires, plugin_say
never injects mid-speech, reflex does not inject 'stay silent',
playback stream reopens on write failure, prompt says speak aloud.
Source-level asserts (main.py needs Qt/audio to import) + logic sim.
"""
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MAIN = (ROOT / "main.py").read_text()
PROMPT = (ROOT / "core/prompt.txt").read_text()


def test_interrupted_expires():
    assert "_interrupted_at" in MAIN
    assert "> 1.5" in MAIN and "interrupted flag expired" in MAIN
    # Logic sim: discard only within 1.5s of interrupt.
    def plays(interrupted, age):
        return not (interrupted and age <= 1.5)
    assert not plays(True, 0.2)
    assert plays(True, 2.0)      # new reply audio must play
    assert plays(False, 0.0)


def test_plugin_say_not_mid_speech():
    assert "note held while speaking" in MAIN
    assert "(quiet) {instruction" not in MAIN  # 26-bag no raw leak
    assert "threading.Timer(2.5, self.plugin_say" in MAIN


def test_reflex_no_stay_silent_inject():
    assert "Stay silent until the verified" not in MAIN
    assert "voice stays live" in MAIN


def test_playback_reopens():
    assert "reopening default output" in MAIN
    assert "response_modalities=[\"AUDIO\"]" in MAIN


def test_prompt_voice_rule():
    assert "ALWAYS SPEAK THE REPLY" in PROMPT
    assert "never text-only" in PROMPT



def test_self_diagnose_bluetooth():
    import sys
    sys.path.insert(0, str(ROOT))
    from core.self_diagnose import diagnose, wants_diagnosis
    from core.advance_own import parse_advance_own
    r = diagnose({"output": "AirPods Pro", "input": "MacBook Mic",
                  "configured_output": "MacBook Speakers", "volume": 60})
    assert r["bluetooth_output"] and r["device_switched"]
    assert "Bluetooth" in r["report_bn"]
    assert diagnose({"output": "MacBook Speakers", "input": "Mic",
                     "volume": 0})["findings"]
    for q in ("sound asche na", "voice kaj kore na", "ki problem hocche",
              "mic kaj kore na", "shunte paccho na keno"):
        assert wants_diagnosis(q), q
        assert parse_advance_own(q)[0]["tool"] == "self_diagnose", q
    assert not wants_diagnosis("youtube kholo")

if __name__ == "__main__":
    for n, f in sorted(globals().items()):
        if n.startswith("test_"):
            f(); print("PASS", n)
    print("ALL PASS")
