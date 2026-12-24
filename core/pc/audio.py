"""Audio devices: list them, pick the default, set volume and mute.

Volume here is per direction (speakers or microphone) and exact, unlike the
volume keys.
"""
from __future__ import annotations

import ctypes
import re

from core.pc import parsers
from core.pc.host import (MAC, WIN, Outcome, Section, fail, osascript, pick, run)

KINDS = {"output": "output", "speaker": "output", "speakers": "output",
         "input": "input", "microphone": "input", "mic": "input"}


# ── macOS: CoreAudio ────────────────────────────────────────────────────────

def _cc(code: str) -> int:
    return int.from_bytes(code.encode(), "big")


class _Addr(ctypes.Structure):
    _fields_ = [("sel", ctypes.c_uint32), ("scope", ctypes.c_uint32),
                ("el", ctypes.c_uint32)]


_GLOB = _cc("glob")
_SCOPE = {"output": _cc("outp"), "input": _cc("inpt")}
_DEFAULT = {"output": _cc("dOut"), "input": _cc("dIn ")}


def _ca():
    lib = ctypes.CDLL("/System/Library/Frameworks/CoreAudio.framework/CoreAudio")
    P = ctypes.c_void_p
    lib.AudioObjectGetPropertyDataSize.argtypes = [
        ctypes.c_uint32, P, ctypes.c_uint32, P, P]
    lib.AudioObjectGetPropertyData.argtypes = [
        ctypes.c_uint32, P, ctypes.c_uint32, P, P, P]
    lib.AudioObjectSetPropertyData.argtypes = [
        ctypes.c_uint32, P, ctypes.c_uint32, P, ctypes.c_uint32, P]
    return lib


def _raw(lib, obj: int, sel: int, scope: int = _GLOB) -> bytes:
    addr, size = _Addr(sel, scope, 0), ctypes.c_uint32()
    if lib.AudioObjectGetPropertyDataSize(obj, ctypes.byref(addr), 0, None,
                                          ctypes.byref(size)) or not size.value:
        return b""
    buf = ctypes.create_string_buffer(size.value)
    if lib.AudioObjectGetPropertyData(obj, ctypes.byref(addr), 0, None,
                                      ctypes.byref(size), buf):
        return b""
    return buf.raw[:size.value]


def _u32(data: bytes) -> int:
    return int.from_bytes(data[:4], "little") if len(data) >= 4 else 0


def _mac_read() -> Section:
    import objc
    lib = _ca()
    ids = _raw(lib, 1, _cc("dev#"))
    if not ids:
        return Section(error="CoreAudio returned no device list")
    current = {k: _u32(_raw(lib, 1, sel)) for k, sel in _DEFAULT.items()}
    items = []
    for n in range(0, len(ids), 4):
        dev = _u32(ids[n:n + 4])
        ref = _raw(lib, dev, _cc("lnam"))
        name = str(objc.objc_object(c_void_p=ctypes.c_void_p(
            int.from_bytes(ref, "little")))) if len(ref) == 8 else f"device {dev}"
        for kind, scope in _SCOPE.items():
            if _raw(lib, dev, _cc("stm#"), scope):
                items.append({"id": dev, "name": name, "kind": kind,
                              "default": dev == current[kind]})
    return Section(items)


def _mac_default(kind: str, dev: int) -> str:
    lib = _ca()
    addr, val = _Addr(_DEFAULT[kind], _GLOB, 0), ctypes.c_uint32(dev)
    err = lib.AudioObjectSetPropertyData(1, ctypes.byref(addr), 0, None, 4,
                                         ctypes.byref(val))
    return f"CoreAudio refused ({err})" if err else ""


# ── Windows: pycaw ──────────────────────────────────────────────────────────

def _caw():
    import comtypes
    try:
        comtypes.CoInitialize()
    except OSError:
        pass
    from pycaw import pycaw
    return pycaw


def _win_read() -> Section:
    p = _caw()
    items = []
    for kind, flow in (("output", 0), ("input", 1)):
        enum = p.AudioUtilities.GetDeviceEnumerator()
        try:
            default = enum.GetDefaultAudioEndpoint(flow, 1).GetId()
        except Exception:                       # no device in this direction
            default = ""
        coll = enum.EnumAudioEndpoints(flow, 1)
        for n in range(coll.GetCount()):
            dev = p.AudioUtilities.CreateDevice(coll.Item(n))
            items.append({"id": dev.id, "name": dev.FriendlyName, "kind": kind,
                          "default": dev.id == default})
    return Section(items)


def _win_endpoint(kind: str):
    p = _caw()
    from comtypes import CLSCTX_ALL, POINTER, cast
    dev = p.AudioUtilities.GetDeviceEnumerator().GetDefaultAudioEndpoint(
        0 if kind == "output" else 1, 1)
    return cast(dev.Activate(p.IAudioEndpointVolume._iid_, CLSCTX_ALL, None),
                POINTER(p.IAudioEndpointVolume))


# ── Linux: pactl (PulseAudio and PipeWire) ──────────────────────────────────

def _linux_read() -> Section:
    items = []
    for kind, word in (("output", "sink"), ("input", "source")):
        r = run(["pactl", "list", f"{word}s"], 6, env={"LC_ALL": "C"})
        if not r.ok:
            return Section(error=r.why)
        cur = run(["pactl", f"get-default-{word}"], 4).out.strip()
        items += [{**d, "kind": kind} for d in parsers.pactl_devices(r.out, cur)]
    return Section(items)


# ── Public API ──────────────────────────────────────────────────────────────

def read() -> Section:
    s = _mac_read() if MAC else _win_read() if WIN else _linux_read()
    for n, i in enumerate(s.items, 1):
        i["index"] = n
    return s


def current(kind: str) -> dict | None:
    return next((i for i in read().items if i["kind"] == kind and i["default"]), None)


def use(name: str, kind: str = "output") -> Outcome:
    s = read()
    if s.error:
        return fail(s.error)
    same = [i for i in s.items if i["kind"] == kind]
    d = pick([{**i, "index": n} for n, i in enumerate(same, 1)], name, "name")
    if not d:
        return fail(f"no single {kind} device matches '{name}'. There are: "
                    + ", ".join(f"{n} {i['name']}" for n, i in enumerate(same, 1)))
    old = current(kind)
    out = _switch(kind, d)
    if out.ok and old and old["id"] != d["id"]:
        from core.undo import push_undo
        push_undo(f"{kind} device", lambda: str(_switch(kind, old)))
    return out


def _switch(kind: str, d: dict) -> Outcome:
    """By id, so two monitors with the same name stay distinct."""
    if MAC:
        why = _mac_default(kind, d["id"])
    elif WIN:
        try:
            _caw().AudioUtilities.SetDefaultDevice(d["id"])
            why = ""
        except AttributeError:
            why = "this pycaw is too old to switch devices. Run: pip install -U pycaw"
        except Exception as e:
            why = str(e)[:150]
    else:
        r = run(["pactl", f"set-default-{'sink' if kind == 'output' else 'source'}",
                 d["id"]], 5)
        why = "" if r.ok else r.why
    if why:
        return fail(why)
    now = current(kind)
    return Outcome(True, f"{kind} is now {d['name']}", bool(now and now["id"] == d["id"]))


def level(kind: str = "output") -> tuple[int | None, bool | None]:
    """(volume percent, muted). None where the device has no such control."""
    if MAC:
        text = osascript("get volume settings").out
        word = "output" if kind == "output" else "input"
        m = re.search(rf"{word} volume:(\d+)", text)
        muted = "output muted:true" in text if kind == "output" else None
        return (int(m.group(1)) if m else None), muted
    if WIN:
        try:
            v = _win_endpoint(kind)
            return round(v.GetMasterVolumeLevelScalar() * 100), bool(v.GetMute())
        except Exception:
            return None, None
    word, at = ("sink", "@DEFAULT_SINK@") if kind == "output" else \
        ("source", "@DEFAULT_SOURCE@")
    m = re.search(r"(\d+)%", run(["pactl", f"get-{word}-volume", at], 4).out)
    mute = run(["pactl", f"get-{word}-mute", at], 4, env={"LC_ALL": "C"}).out
    return (int(m.group(1)) if m else None), "yes" in mute if mute else None


def set_level(kind: str, percent: int) -> Outcome:
    percent = max(0, min(100, int(percent)))
    old, _ = level(kind)
    if MAC:
        r = osascript("on run argv\nset n to (item 2 of argv) as integer\n"
                      "if item 1 of argv is \"input\" then\nset volume input volume n\n"
                      "else\nset volume output volume n\nend if\nend run", kind, percent)
        why = "" if r.ok else r.why
    elif WIN:
        try:
            _win_endpoint(kind).SetMasterVolumeLevelScalar(percent / 100, None)
            why = ""
        except Exception as e:
            why = str(e)[:150]
    else:
        word, at = ("sink", "@DEFAULT_SINK@") if kind == "output" else \
            ("source", "@DEFAULT_SOURCE@")
        r = run(["pactl", f"set-{word}-volume", at, f"{percent}%"], 4)
        why = "" if r.ok else r.why
    if why:
        return fail(why)
    now, _ = level(kind)
    if now is None:
        return fail(f"this {kind} device has no volume control of its own")
    if old is not None and old != percent:
        from core.undo import push_undo
        push_undo(f"{kind} volume", lambda: str(set_level(kind, old)))
    return Outcome(True, f"{kind} volume is {now}%", abs(now - percent) <= 3)


def set_mute(kind: str, on: bool) -> Outcome:
    if MAC and kind == "input":            # macOS has no microphone mute switch
        global _mic_before
        if on:
            _mic_before = level("input")[0] or 75
        out = set_level("input", 0 if on else _mic_before)
        out.message = f"microphone {'muted' if on else 'on'} ({out.message})"
        return out
    if MAC:
        r = osascript("on run argv\nset volume output muted (item 1 of argv is \"1\")\n"
                      "end run", int(on))
        why = "" if r.ok else r.why
    elif WIN:
        try:
            _win_endpoint(kind).SetMute(int(on), None)
            why = ""
        except Exception as e:
            why = str(e)[:150]
    else:
        word, at = ("sink", "@DEFAULT_SINK@") if kind == "output" else \
            ("source", "@DEFAULT_SOURCE@")
        r = run(["pactl", f"set-{word}-mute", at, str(int(on))], 4)
        why = "" if r.ok else r.why
    if why:
        return fail(why)
    return Outcome(True, f"{kind} {'muted' if on else 'unmuted'}", level(kind)[1] == on)


_mic_before = 75
