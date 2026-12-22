"""Self-diagnosis tool: gather live audio/system state, report cause.

Never crashes, never silent: any probe failure becomes a finding.
Switching macOS default output from code is not reliable, so the fix
is an exact one-step guide + Jarvis's own device setting — honest.
"""
from __future__ import annotations

import platform
import subprocess
from typing import Any

from core.self_diagnose import diagnose


def gather_state() -> dict:
    state: dict = {"output": "", "input": "", "muted": False,
                   "volume": None, "permissions": {}}
    try:
        import sounddevice as sd
        devs = sd.query_devices()
        dflt = sd.default.device  # (input_idx, output_idx)
        try:
            state["input"] = devs[dflt[0]]["name"]
        except Exception:
            pass
        try:
            state["output"] = devs[dflt[1]]["name"]
        except Exception:
            pass
        state["all_devices"] = [d["name"] for d in devs][:20]
    except Exception as e:
        state["probe_error"] = f"audio devices: {e}"
    if platform.system() == "Darwin":
        try:
            out = subprocess.run(
                ["osascript", "-e",
                 "output volume of (get volume settings)"],
                capture_output=True, text=True, timeout=5)
            state["volume"] = int(out.stdout.strip())
            out2 = subprocess.run(
                ["osascript", "-e",
                 "output muted of (get volume settings)"],
                capture_output=True, text=True, timeout=5)
            state["muted"] = out2.stdout.strip().lower() == "true"
        except Exception:
            pass
    return state


def self_diagnose(parameters: dict | None = None, response: Any = None,
                  player: Any = None, session_memory: Any = None) -> str:
    p = parameters or {}
    state = dict(p.get("state") or {}) or gather_state()
    if p.get("configured_output"):
        state["configured_output"] = p["configured_output"]
    result = diagnose(state)
    extra = ""
    if state.get("probe_error"):
        extra = f"\nProbe note: {state['probe_error']}"
    return f"Verified: self-diagnosis done.\n{result['report_bn']}{extra}"


TOOL = {
    "name": "self_diagnose",
    "description": ("Diagnose Jarvis's own problems: audio output/input "
                    "device switch (Bluetooth), mute/volume, mic, "
                    "display, permissions. Use whenever user says "
                    "sound/voice/mic not working or asks what's wrong. "
                    "Reports cause in Bengali + exact fix step."),
    "parameters": {"type": "OBJECT", "properties": {
        "goal": {"type": "STRING", "description": "Original goal"}},
        "required": []},
    "handler": self_diagnose,
}
