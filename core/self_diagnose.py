"""Self-diagnosis / self-healing (2026-12-23 user criticism).

Jarvis went text-only because macOS audio output had switched to a
Bluetooth device; the user asked repeatedly what was wrong and Jarvis
could not find it. Rule now: when sound/voice/mic "kaj kore na" or
the user asks "ki problem", Jarvis CHECKS ITSELF — current input/
output devices, Bluetooth/default switch, mute/volume, display,
Chrome profile, permissions — reports the cause in Bengali, fixes
what code can fix, and gives ONE step for the rest. Never silent,
never "jani na" without checking.
Pure decision logic here; actions/self_diagnose.py gathers live state.
"""
from __future__ import annotations

import re

_BT = ("bluetooth", "airpods", "buds", "headset", "headphone", "earbuds",
       "wireless", "bt ", "jbl", "sony wh", "beats")
_PROBLEM = re.compile(
    r"(sound|voice|mic|microphone|audio|shobdo|শব্দ|আওয়াজ|awaj|"
    r"shunte|শুনতে|kotha bolcho na|কথা বলছো না).{0,30}"
    r"(na|nai|নাই|না|problem|সমস্যা|kaj kore na|কাজ করে না|asche na|"
    r"আসছে না|hocche na|হচ্ছে না)"
    r"|ki problem|কি সমস্যা|ki hocche|কি হচ্ছে|what'?s wrong|"
    r"nijeke check|নিজেকে চেক|self.?diagnos|diagnose koro|"
    r"problem ta (khujo|ber koro|dekho)", re.I)


def wants_diagnosis(text: str) -> bool:
    return bool(_PROBLEM.search(text or ""))


def is_bluetooth(name: str) -> bool:
    n = f" {(name or '').lower()} "
    return any(b in n for b in _BT)


def diagnose(state: dict) -> dict:
    """state: {output, input, configured_output, configured_input,
    muted, volume (0-100|None), displays, chrome_profiles,
    permissions:{mic,screen,accessibility}} -> findings+fix+report_bn.
    """
    findings, fixes = [], []
    out = str(state.get("output") or "")
    inp = str(state.get("input") or "")
    cfg_out = str(state.get("configured_output") or "")
    if out and is_bluetooth(out):
        findings.append(
            f"Sound output Bluetooth device-e geche: {out}. "
            "Tai speaker-e shobdo asche na, reply text-e dekhacche.")
        fixes.append("guide: macOS menu bar sound icon / System Settings "
                     "> Sound > Output theke Mac speaker select koro, "
                     "ba Bluetooth device-ei shuno.")
    if cfg_out and out and cfg_out.lower() not in out.lower():
        findings.append(
            f"Jarvis-er select kora speaker ({cfg_out}) ekhon default na; "
            f"ekhon output: {out or 'unknown'}. Device switch hoyeche.")
        fixes.append("fix: Jarvis audio device setting-e giye speaker "
                     "abar select koro (session restart hobe).")
    if not out:
        findings.append("Kono audio output device pawa jacche na.")
        fixes.append("guide: speaker/headphone connect kore Jarvis restart dao.")
    if not inp:
        findings.append("Kono microphone input device pawa jacche na.")
        fixes.append("guide: System Settings > Privacy > Microphone-e "
                     "Jarvis/Terminal allow ache kina dekho.")
    elif is_bluetooth(inp):
        findings.append(f"Mic Bluetooth device theke nicche: {inp} "
                        "(quality/latency kom hote pare).")
    if state.get("muted"):
        findings.append("Jarvis/UI mute kora ache.")
        fixes.append("fix: orb/panel theke unmute koro.")
    vol = state.get("volume")
    if vol is not None and vol <= 5:
        findings.append(f"System volume khub kom: {vol}%.")
        fixes.append("fix: volume baraw.")
    perms = state.get("permissions") or {}
    for name, ok in perms.items():
        if ok is False:
            findings.append(f"Permission off: {name}.")
            fixes.append(f"guide: System Settings > Privacy & Security "
                         f"> {name} allow koro.")
    displays = state.get("displays")
    if displays is not None and displays < 1:
        findings.append("Display pawa jacche na.")
    if not findings:
        findings.append(
            f"Sob check korechi: output={out or 'default'}, "
            f"input={inp or 'default'}, mute na, volume thik ache. "
            "Audio path thik mone hocche — ekbar Jarvis restart diye "
            "dekho, tao na hole panel-er SYS line gula amake bolo.")
    report = ("Nije check kore ja pelam:\n- " + "\n- ".join(findings)
              + ("\nKaj:\n- " + "\n- ".join(fixes) if fixes else ""))
    return {"findings": findings, "fixes": fixes, "report_bn": report,
            "bluetooth_output": bool(out and is_bluetooth(out)),
            "device_switched": bool(cfg_out and out
                                    and cfg_out.lower() not in out.lower())}
