"""Displays: read, resolution, main, mirror, arrange, rotate.

Only modes the display itself reports are ever applied, and every change is
read back before it is called verified.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path

from core.pc import parsers
from core.pc.host import (MAC, WIN, Outcome, Section, fail, have, pick, ps_json,
                          run)


def _finish(items: list[dict]) -> list[dict]:
    """Number displays (main first, then left to right) and say where they sit."""
    items.sort(key=lambda d: (not d.get("main"), d["x"], d["y"]))
    main = next((d for d in items if d.get("main")), items[0] if items else None)
    for n, d in enumerate(items, 1):
        d["index"] = n
        if d is main or not main:
            continue
        if d["x"] + d["width"] <= main["x"]:
            d["position"] = "left of main"
        elif d["x"] >= main["x"] + main["width"]:
            d["position"] = "right of main"
        elif d["y"] + d["height"] <= main["y"]:
            d["position"] = "above main"
        elif d["y"] >= main["y"] + main["height"]:
            d["position"] = "below main"
    return items


def _inches(mm_w: float, mm_h: float) -> float:
    return round((mm_w ** 2 + mm_h ** 2) ** 0.5 / 25.4, 1) if mm_w and mm_h else 0


# ── macOS ───────────────────────────────────────────────────────────────────

def _mac_read() -> Section:
    import Quartz as Q
    err, ids, _n = Q.CGGetOnlineDisplayList(32, None, None)
    if err:
        return Section(error=f"CGGetOnlineDisplayList returned {err}")
    names = {}
    try:
        from AppKit import NSScreen
        for s in NSScreen.screens():
            names[int(s.deviceDescription()["NSScreenNumber"])] = str(s.localizedName())
    except Exception:
        pass
    items = []
    for d in ids or ():
        b, mode = Q.CGDisplayBounds(d), Q.CGDisplayCopyDisplayMode(d)
        size = Q.CGDisplayScreenSize(d)
        items.append({
            "id": int(d), "name": names.get(int(d)) or f"Display {d}",
            "width": int(b.size.width), "height": int(b.size.height),
            "x": int(b.origin.x), "y": int(b.origin.y),
            "hz": round(Q.CGDisplayModeGetRefreshRate(mode), 2) if mode else 0,
            "main": bool(Q.CGDisplayIsMain(d)), "active": bool(Q.CGDisplayIsActive(d)),
            "built_in": bool(Q.CGDisplayIsBuiltin(d)),
            "mirrored": bool(Q.CGDisplayIsInMirrorSet(d)),
            "rotation": int(Q.CGDisplayRotation(d)),
            "inches": _inches(size.width, size.height)})
    return Section(_finish(items))


def _mac_modes(d: dict) -> list[tuple]:
    import Quartz as Q
    opts = {Q.kCGDisplayShowDuplicateLowResolutionModes: True}
    out = {}
    for m in Q.CGDisplayCopyAllDisplayModes(d["id"], opts) or ():
        if Q.CGDisplayModeIsUsableForDesktopGUI(m):
            key = (Q.CGDisplayModeGetWidth(m), Q.CGDisplayModeGetHeight(m),
                   round(Q.CGDisplayModeGetRefreshRate(m), 2))
            old = out.get(key)          # prefer the sharp (HiDPI) variant
            if old is None or Q.CGDisplayModeGetPixelWidth(m) > \
                    Q.CGDisplayModeGetPixelWidth(old):
                out[key] = m
    return [(*k, m) for k, m in out.items()]


def _mac_apply(change) -> str:
    import Quartz as Q
    err, cfg = Q.CGBeginDisplayConfiguration(None)
    if err:
        return f"could not start a display change ({err})"
    err = change(Q, cfg)
    if err:
        Q.CGCancelDisplayConfiguration(cfg)
        return f"macOS rejected the change ({err})"
    err = Q.CGCompleteDisplayConfiguration(cfg, Q.kCGConfigurePermanently)
    return f"macOS rejected the change ({err})" if err else ""


# ── Windows ─────────────────────────────────────────────────────────────────

def _win_types():
    import ctypes as c
    from ctypes import wintypes as w

    class DEVMODE(c.Structure):
        _fields_ = [
            ("dmDeviceName", w.WCHAR * 32), ("dmSpecVersion", w.WORD),
            ("dmDriverVersion", w.WORD), ("dmSize", w.WORD),
            ("dmDriverExtra", w.WORD), ("dmFields", w.DWORD),
            ("dmPositionX", w.LONG), ("dmPositionY", w.LONG),
            ("dmDisplayOrientation", w.DWORD), ("dmDisplayFixedOutput", w.DWORD),
            ("dmColor", w.SHORT), ("dmDuplex", w.SHORT), ("dmYResolution", w.SHORT),
            ("dmTTOption", w.SHORT), ("dmCollate", w.SHORT),
            ("dmFormName", w.WCHAR * 32), ("dmLogPixels", w.WORD),
            ("dmBitsPerPel", w.DWORD), ("dmPelsWidth", w.DWORD),
            ("dmPelsHeight", w.DWORD), ("dmDisplayFlags", w.DWORD),
            ("dmDisplayFrequency", w.DWORD), ("dmICMMethod", w.DWORD),
            ("dmICMIntent", w.DWORD), ("dmMediaType", w.DWORD),
            ("dmDitherType", w.DWORD), ("dmReserved1", w.DWORD),
            ("dmReserved2", w.DWORD), ("dmPanningWidth", w.DWORD),
            ("dmPanningHeight", w.DWORD)]

    class DISPLAY_DEVICE(c.Structure):
        _fields_ = [("cb", w.DWORD), ("DeviceName", w.WCHAR * 32),
                    ("DeviceString", w.WCHAR * 128), ("StateFlags", w.DWORD),
                    ("DeviceID", w.WCHAR * 128), ("DeviceKey", w.WCHAR * 128)]
    return c, c.WinDLL("user32", use_last_error=True), DEVMODE, DISPLAY_DEVICE


_WIN_MONITORS = r"""
$r = Get-CimInstance -Namespace root\wmi -ClassName WmiMonitorID | ForEach-Object {
  @{ id = $_.InstanceName; week = $_.WeekOfManufacture; year = $_.YearOfManufacture;
     name = -join ($_.UserFriendlyName | Where-Object { $_ } | ForEach-Object { [char]$_ }) } }
ConvertTo-Json -Compress -InputObject @($r)
"""


def _monitor_key(text: str) -> str:
    """`\\\\?\\DISPLAY#BNQ78E9#4&1&0&UID2#{guid}` and `DISPLAY\\BNQ78E9\\4&1&0&UID2_0`
    name the same monitor."""
    m = re.search(r"DISPLAY[#\\]([^#\\]+)[#\\]([^#\\{]+)", text or "", re.I)
    return f"{m.group(1)}|{re.sub(r'_[0-9]+$', '', m.group(2))}".lower() if m else ""


def _win_read() -> Section:
    c, user32, DEVMODE, DISPLAY_DEVICE = _win_types()
    rows, _err = ps_json(_WIN_MONITORS)
    names = {_monitor_key(r.get("id")): r.get("name") for r in rows}
    items, n = [], 0
    while True:
        dev = DISPLAY_DEVICE()
        dev.cb = c.sizeof(dev)
        if not user32.EnumDisplayDevicesW(None, n, c.byref(dev), 0):
            break
        n += 1
        if not dev.StateFlags & 1:                          # attached to desktop
            continue
        dm = DEVMODE()
        dm.dmSize = c.sizeof(dm)
        if not user32.EnumDisplaySettingsExW(dev.DeviceName, -1, c.byref(dm), 0):
            continue
        k = 0
        while True:                 # one adapter output can drive mirrored monitors
            mon = DISPLAY_DEVICE()
            mon.cb = c.sizeof(mon)
            if not user32.EnumDisplayDevicesW(dev.DeviceName, k, c.byref(mon), 1):
                break
            k += 1
            if not mon.StateFlags & 1:
                continue
            items.append({
                "id": dev.DeviceName, "monitor": mon.DeviceID,
                "name": names.get(_monitor_key(mon.DeviceID)) or mon.DeviceString,
                "width": dm.dmPelsWidth, "height": dm.dmPelsHeight,
                "x": dm.dmPositionX, "y": dm.dmPositionY,
                "hz": float(dm.dmDisplayFrequency), "main": bool(dev.StateFlags & 4),
                "active": True, "mirrored": False,
                "rotation": dm.dmDisplayOrientation * 90, "built_in": False})
    for d in items:
        d["mirrored"] = sum(o["id"] == d["id"] for o in items) > 1
    return Section(_finish(items))


def _win_modes(d: dict) -> list[tuple]:
    c, user32, DEVMODE, _ = _win_types()
    out, n = set(), 0
    while True:
        dm = DEVMODE()
        dm.dmSize = c.sizeof(dm)
        if not user32.EnumDisplaySettingsExW(d["id"], n, c.byref(dm), 0):
            return [(*k, None) for k in out]
        out.add((dm.dmPelsWidth, dm.dmPelsHeight, float(dm.dmDisplayFrequency)))
        n += 1


def _win_change(name: str, flags: int = 1, **fields) -> str:
    """Validate with CDS_TEST, then apply. `flags` 1 = save to the registry."""
    c, user32, DEVMODE, _ = _win_types()
    dm = DEVMODE()
    dm.dmSize = c.sizeof(dm)
    if not user32.EnumDisplaySettingsExW(name, -1, c.byref(dm), 0):
        return "the display's current mode is unreadable"
    bits = {"dmPelsWidth": 0x80000, "dmPelsHeight": 0x100000,
            "dmDisplayFrequency": 0x400000, "dmPositionX": 0x20, "dmPositionY": 0x20,
            "dmDisplayOrientation": 0x80}
    dm.dmFields = 0
    for k, v in fields.items():
        setattr(dm, k, int(v))
        dm.dmFields |= bits[k]
    if not flags & 0x10000000:
        rc = user32.ChangeDisplaySettingsExW(name, c.byref(dm), None, 2, None)
        if rc:
            return f"Windows rejected the change ({rc})"
    rc = user32.ChangeDisplaySettingsExW(name, c.byref(dm), None, flags, None)
    return "" if rc == 0 else "a restart is needed" if rc == 1 else \
        f"Windows rejected the change ({rc})"


# ── Linux ───────────────────────────────────────────────────────────────────

def linux_backend() -> str:
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" or \
            os.environ.get("WAYLAND_DISPLAY"):
        if os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and have("hyprctl"):
            return "hyprctl"
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
        if "kde" in desktop and have("kscreen-doctor"):
            return "kscreen-doctor"
        if "gnome" in desktop:
            return "gdctl" if have("gdctl") else "drm"
        return "wlr-randr" if have("wlr-randr") else "drm"
    return "xrandr" if have("xrandr") else "drm"


def parse_wlr(data: list) -> list[dict]:
    out = []
    for o in data:
        cur = next((m for m in o.get("modes", []) if m.get("current")), {})
        pos = o.get("position") or {}
        scale = o.get("scale") or 1
        out.append({"id": o["name"], "name": o.get("model") or o["name"],
                    "width": round(cur.get("width", 0) / scale),
                    "height": round(cur.get("height", 0) / scale),
                    "x": pos.get("x", 0), "y": pos.get("y", 0),
                    "hz": round(cur.get("refresh", 0), 2), "main": False,
                    "active": bool(o.get("enabled")),
                    "built_in": o["name"].lower().startswith("edp"),
                    "modes": [(m["width"], m["height"], round(m["refresh"], 2))
                              for m in o.get("modes", [])]})
    return out


def parse_kscreen(data: dict) -> list[dict]:
    out = []
    for o in data.get("outputs", []):
        if not o.get("connected"):
            continue
        modes = {m["id"]: m for m in o.get("modes", [])}
        cur = modes.get(o.get("currentModeId"), {})
        size, pos = cur.get("size", {}), o.get("pos") or {}
        out.append({"id": o["name"], "name": o["name"],
                    "width": size.get("width", 0), "height": size.get("height", 0),
                    "x": pos.get("x", 0), "y": pos.get("y", 0),
                    "hz": round(cur.get("refreshRate", 0), 2),
                    "main": o.get("priority") == 1, "active": bool(o.get("enabled")),
                    "built_in": o["name"].lower().startswith("edp"),
                    "modes": [(m["size"]["width"], m["size"]["height"],
                               round(m["refreshRate"], 2)) for m in modes.values()]})
    return out


def parse_hypr(data: list) -> list[dict]:
    out = []
    for o in data:
        modes = [(int(a), int(b), float(c)) for a, b, c in re.findall(
            r"(\d+)x(\d+)@([\d.]+)", " ".join(o.get("availableModes", [])))]
        out.append({"id": o["name"], "name": o.get("model") or o["name"],
                    "width": o["width"], "height": o["height"], "x": o["x"], "y": o["y"],
                    "hz": round(o["refreshRate"], 2), "main": False,
                    "active": not o.get("disabled"),
                    "built_in": o["name"].lower().startswith("edp"), "modes": modes})
    return out


def drm(base: Path = Path("/sys/class/drm")) -> list[dict]:
    """Kernel view: right about how many and which, silent about position."""
    out = []
    for c in sorted(base.glob("card*-*")):
        try:
            if (c / "status").read_text().strip() != "connected":
                continue
            info = parsers.edid((c / "edid").read_bytes())
            first = (c / "modes").read_text().split()
        except OSError:
            continue
        w, h = map(int, re.match(r"(\d+)x(\d+)", first[0]).groups()) if first else (0, 0)
        port = c.name.split("-", 1)[1]
        cm = info.get("cm", (0, 0))
        out.append({"id": port, "name": info.get("name") or port, "width": w, "height": h,
                    "x": 0, "y": 0, "hz": 0, "main": False, "active": True,
                    "built_in": port.lower().startswith(("edp", "lvds", "dsi")),
                    "inches": _inches(cm[0] * 10, cm[1] * 10), "modes": []})
    return out


def _linux_read() -> Section:
    backend = linux_backend()
    items: list[dict] = []
    why = ""
    if backend == "xrandr":
        r = run(["xrandr", "--query"], 8)
        items, why = parsers.xrandr(r.out), "" if r.ok else r.why
    elif backend in ("wlr-randr", "kscreen-doctor", "hyprctl"):
        cmd, parse = {"wlr-randr": (["wlr-randr", "--json"], parse_wlr),
                      "kscreen-doctor": (["kscreen-doctor", "-j"], parse_kscreen),
                      "hyprctl": (["hyprctl", "monitors", "-j"], parse_hypr)}[backend]
        r = run(cmd, 8)
        try:
            items = parse(json.loads(r.out)) if r.ok else []
            why = "" if r.ok else r.why
        except (ValueError, KeyError) as e:
            why = f"unreadable {backend} output: {e}"
    kernel = drm()
    if not items:
        items, note = kernel, "position unknown on this desktop"
        if not items:
            if not Path("/sys/class/drm").is_dir() or why:
                return Section(error=why or "no display information available")
            return Section()
    else:
        note = ""
        nice = {k["id"].replace("-", "").lower(): k for k in kernel}
        for i in items:                      # the port name says little; EDID knows
            k = nice.get(re.sub(r"-|(?<=HDMI)-A", "", str(i["id"])).lower())
            if k:
                i["name"], i["inches"] = k["name"], k["inches"]
    if items and not any(i["main"] for i in items):
        min(items, key=lambda d: (d["x"], d["y"]))["main"] = True
    return Section(_finish(items), note=note)


# ── Public API ──────────────────────────────────────────────────────────────

def read() -> Section:
    return _mac_read() if MAC else _win_read() if WIN else _linux_read()


def find(which) -> tuple[dict | None, str]:
    """A display by number, name, "main", "left", "right", "other"..."""
    s = read()
    if s.error:
        return None, s.error
    text = str(which or "main").strip().lower()
    text = {"primary": "main", "first": "1", "second": "2", "third": "3"}.get(text, text)
    if text in ("main", "this"):
        return next((d for d in s.items if d.get("main")), None), "no main display"
    if text in ("other", "external") and len(s.items) == 2:
        return s.items[1], ""
    side = [d for d in s.items if d.get("position", "").startswith(text + " ")]
    got = side[0] if len(side) == 1 else pick(s.items, text, "name", "id")
    names = ", ".join(f"#{d['index']} {d['name']}" for d in s.items)
    return got, f"no single display matches '{which}'. There are: {names}"


def modes(which="main") -> tuple[list[tuple], str]:
    d, err = find(which)
    if not d:
        return [], err
    got = _mac_modes(d) if MAC else _win_modes(d) if WIN else \
        [(*m, None) for m in d.get("modes", [])]
    return sorted(got, key=lambda m: m[:3], reverse=True), ""


def choose(available: list[tuple], width: int, height: int, hz: float = 0):
    """The listed mode for this size: the asked rate, else the fastest."""
    same = [m for m in available if m[0] == width and m[1] == height]
    if hz:
        same = [m for m in same if abs(m[2] - hz) < 1]
    return max(same, key=lambda m: m[2]) if same else None


def _settled(which_id, check, tries: int = 12) -> bool:
    for _ in range(tries):
        d = next((i for i in read().items if i["id"] == which_id), None)
        if d and check(d):
            return True
        time.sleep(0.4)
    return False


def set_mode(which, width: int, height: int, hz: float = 0) -> Outcome:
    d, err = find(which)
    if not d:
        return fail(err)
    available, _ = modes(d["index"])
    m = choose(available, width, height, hz)
    if not m:
        sizes = sorted({(a[0], a[1]) for a in available}, reverse=True)[:12]
        return fail(f"{d['name']} does not support {width}x{height}"
                    f"{f' at {hz:g}Hz' if hz else ''}. It supports: "
                    + ", ".join(f"{w}x{h}" for w, h in sizes))
    if MAC:
        why = _mac_apply(lambda Q, cfg: Q.CGConfigureDisplayWithDisplayMode(
            cfg, d["id"], m[3], None))
    elif WIN:
        why = _win_change(d["id"], dmPelsWidth=m[0], dmPelsHeight=m[1],
                          dmDisplayFrequency=m[2])
    else:
        why = _linux_mode(d, m)
    if why:
        return fail(why)
    good = _settled(d["id"], lambda n: n["width"] == width and n["height"] == height)
    return Outcome(True, f"{d['name']} (#{d['index']}) is {m[0]}x{m[1]} at {m[2]:g}Hz", good)


def _linux_mode(d: dict, m: tuple) -> str:
    backend = linux_backend()
    size, rate = f"{m[0]}x{m[1]}", f"{m[2]:g}"
    cmd = {
        "xrandr": ["xrandr", "--output", d["id"], "--mode", size, "--rate", rate],
        "wlr-randr": ["wlr-randr", "--output", d["id"], "--mode", f"{size}@{rate}Hz"],
        "kscreen-doctor": ["kscreen-doctor",
                           f"output.{d['id']}.mode.{size}@{round(m[2])}"],
        "hyprctl": ["hyprctl", "keyword", "monitor",
                    f"{d['id']},{size}@{rate},{d['x']}x{d['y']},1"],
    }.get(backend)
    if not cmd:
        return ("this Wayland desktop has no command for changing resolution "
                "(GNOME needs its own Settings app)")
    r = run(cmd, 10)
    return "" if r.ok else r.why


def set_main(which) -> Outcome:
    d, err = find(which)
    if not d:
        return fail(err)
    if d["main"]:
        return Outcome(True, f"{d['name']} (#{d['index']}) is already the main display", True)
    others = read().items
    if MAC:
        def change(Q, cfg):
            for o in others:                 # the main display is the one at 0,0
                e = Q.CGConfigureDisplayOrigin(cfg, o["id"], o["x"] - d["x"], o["y"] - d["y"])
                if e:
                    return e
            return 0
        why = _mac_apply(change)
    elif WIN:
        why = ""
        for o in {o["id"]: o for o in others}.values():
            flags = 0x10000000 | 1 | (0x10 if o["id"] == d["id"] else 0)
            why = why or _win_change(o["id"], flags, dmPositionX=o["x"] - d["x"],
                                     dmPositionY=o["y"] - d["y"])
        _win_types()[1].ChangeDisplaySettingsExW(None, None, None, 0, None)
    else:
        backend = linux_backend()
        cmd = {"xrandr": ["xrandr", "--output", d["id"], "--primary"],
               "kscreen-doctor": ["kscreen-doctor", f"output.{d['id']}.primary"]}.get(backend)
        if not cmd:
            return fail("this desktop has no notion of a main display")
        r = run(cmd, 10)
        why = "" if r.ok else r.why
    if why:
        return fail(why)
    return Outcome(True, f"{d['name']} is now the main display",
                   _settled(d["id"], lambda n: n["main"]))


def place(which, side: str) -> Outcome:
    """Tell the system where a display physically stands, next to the main one."""
    d, err = find(which)
    if not d:
        return fail(err)
    main, _ = find("main")
    if d["main"]:
        return fail("the main display is the reference; move the other one")
    spots = {"left": (main["x"] - d["width"], main["y"]),
             "right": (main["x"] + main["width"], main["y"]),
             "above": (main["x"], main["y"] - d["height"]),
             "below": (main["x"], main["y"] + main["height"])}
    if side not in spots:
        return fail("side must be left, right, above or below")
    x, y = spots[side]
    if MAC:
        why = _mac_apply(lambda Q, cfg: Q.CGConfigureDisplayOrigin(cfg, d["id"], x, y))
    elif WIN:
        why = _win_change(d["id"], dmPositionX=x, dmPositionY=y)
    elif linux_backend() == "xrandr":
        flag = {"left": "--left-of", "right": "--right-of", "above": "--above",
                "below": "--below"}[side]
        r = run(["xrandr", "--output", d["id"], flag, main["id"]], 10)
        why = "" if r.ok else r.why
    else:
        return fail("arranging displays is not available on this Wayland desktop")
    if why:
        return fail(why)
    want = f"{side} {'of ' if side in ('left', 'right') else ''}main"
    return Outcome(True, f"{d['name']} is placed {want}",
                   _settled(d["id"], lambda n: n.get("position") == want))


def mirror(on: bool) -> Outcome:
    items = read().items
    if len(items) < 2:
        return fail("only one display is connected")
    main = items[0]
    if MAC:
        def change(Q, cfg):
            for o in items[1:]:
                e = Q.CGConfigureDisplayMirrorOfDisplay(cfg, o["id"], main["id"] if on else 0)
                if e:
                    return e
            return 0
        why = _mac_apply(change)
    elif WIN:
        r = run(["DisplaySwitch.exe", "/clone" if on else "/extend"], 15)
        why = "" if r.ok else r.why
    elif linux_backend() == "xrandr":
        cmd = ["xrandr"]
        left = main
        for o in items[1:]:
            cmd += ["--output", o["id"], "--auto"] + (
                ["--same-as", main["id"]] if on else ["--right-of", left["id"]])
            left = o
        r = run(cmd, 10)
        why = "" if r.ok else r.why
    else:
        return fail("mirroring is not available on this Wayland desktop")
    if why:
        return fail(why)

    def mirrored() -> bool:
        now = read().items
        return any(d.get("mirrored") for d in now) or \
            len({(d["x"], d["y"]) for d in now}) < len(now)
    good = False
    for _ in range(12):
        time.sleep(0.4)
        if mirrored() == on:
            good = True
            break
    return Outcome(True, "displays are mirrored" if on else "displays are extended", good)


def rotate(which, degrees: int) -> Outcome:
    d, err = find(which)
    if not d:
        return fail(err)
    if degrees not in (0, 90, 180, 270):
        return fail("rotation must be 0, 90, 180 or 270")
    if MAC:
        return fail("macOS has no public way to rotate a display. Open System "
                    "Settings > Displays and use the Rotation menu")
    if WIN:
        turned = (degrees // 90) % 2 != (d["rotation"] // 90) % 2
        w, h = (d["height"], d["width"]) if turned else (d["width"], d["height"])
        why = _win_change(d["id"], dmDisplayOrientation=degrees // 90,
                          dmPelsWidth=w, dmPelsHeight=h)
    else:
        word = {0: "normal", 90: "left", 180: "inverted", 270: "right"}[degrees]
        cmd = {"xrandr": ["xrandr", "--output", d["id"], "--rotate", word],
               "wlr-randr": ["wlr-randr", "--output", d["id"], "--transform",
                             str(degrees) if degrees else "normal"],
               "kscreen-doctor": ["kscreen-doctor", f"output.{d['id']}.rotation."
                                  + ("none" if not degrees else word)]}.get(linux_backend())
        if not cmd:
            return fail("rotation is not available on this Wayland desktop")
        r = run(cmd, 10)
        why = "" if r.ok else r.why
    return fail(why) if why else Outcome(
        True, f"{d['name']} rotated to {degrees} degrees",
        _settled(d["id"], lambda n: n.get("rotation") == degrees))
