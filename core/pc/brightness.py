"""Per-display brightness, contrast and input source.

Order: the panel's own control (laptops), then DDC/CI over the cable, then
software dimming. Dimming only darkens the picture and, on macOS, ends when
Jarvis quits, so the result always says when it was used.
"""
from __future__ import annotations

import ctypes
import functools
import re
import time

from core.pc import displays
from core.pc.host import MAC, WIN, Outcome, fail, have, powershell, ps_json, run

VCP = {"brightness": 0x10, "contrast": 0x12, "input": 0x60, "volume": 0x62}
INPUTS = {"vga": 0x01, "dvi": 0x03, "displayport": 0x0F, "dp": 0x0F, "dp1": 0x0F,
          "dp2": 0x10, "hdmi": 0x11, "hdmi1": 0x11, "hdmi2": 0x12, "usbc": 0x1B}
_soft: dict = {}                    # display id -> software level in percent


# ── DDC/CI packets (pure) ───────────────────────────────────────────────────

def ddc_get_packet(code: int) -> bytes:
    body = [0x82, 0x01, code]
    return bytes(body + [functools.reduce(lambda a, b: a ^ b, body, 0x6E)])


def ddc_set_packet(code: int, value: int) -> bytes:
    body = [0x84, 0x03, code, value >> 8, value & 0xFF]
    return bytes(body + [functools.reduce(lambda a, b: a ^ b, body, 0x6E ^ 0x51)])


def ddc_parse(reply: bytes, code: int) -> tuple[int, int] | None:
    """(current, maximum), or None for the null message and for noise."""
    if len(reply) < 11 or reply[1] != 0x88 or reply[2] != 0x02 or reply[4] != code:
        return None
    if functools.reduce(lambda a, b: a ^ b, reply[:10], 0x50) != reply[10]:
        return None
    top = reply[6] << 8 | reply[7]
    return (reply[8] << 8 | reply[9], top) if top else None


# ── macOS ───────────────────────────────────────────────────────────────────

@functools.lru_cache(1)
def _mac_io():
    P = ctypes.c_void_p
    io = ctypes.CDLL("/System/Library/Frameworks/IOKit.framework/IOKit")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    io.IOServiceMatching.restype, io.IOServiceMatching.argtypes = P, [ctypes.c_char_p]
    io.IOServiceGetMatchingServices.argtypes = [ctypes.c_uint, P,
                                                ctypes.POINTER(ctypes.c_uint)]
    io.IOIteratorNext.restype, io.IOIteratorNext.argtypes = ctypes.c_uint, [ctypes.c_uint]
    io.IOObjectRelease.argtypes = [ctypes.c_uint]
    io.IOAVServiceCreateWithService.restype = P
    io.IOAVServiceCreateWithService.argtypes = [P, ctypes.c_uint]
    for f in (io.IOAVServiceReadI2C, io.IOAVServiceWriteI2C):
        f.argtypes = [P, ctypes.c_uint, ctypes.c_uint, P, ctypes.c_uint]
    io.IOAVServiceCopyEDID.argtypes = [P, ctypes.POINTER(P)]
    cf.CFDataGetLength.restype, cf.CFDataGetLength.argtypes = ctypes.c_long, [P]
    cf.CFDataGetBytePtr.restype, cf.CFDataGetBytePtr.argtypes = P, [P]
    cf.CFRelease.argtypes = [P]
    return io, cf


def _mac_identity(display_id: int) -> tuple | None:
    """Vendor, product, week, year: twins from one model differ by week."""
    import objc
    from Foundation import NSBundle
    b = NSBundle.bundleWithPath_("/System/Library/Frameworks/CoreDisplay.framework")
    g: dict = {}
    objc.loadBundleFunctions(b, g, [("CoreDisplay_DisplayCreateInfoDictionary", b"@I")])
    info = g["CoreDisplay_DisplayCreateInfoDictionary"](display_id)
    keys = ("DisplayVendorID", "DisplayProductID", "DisplayWeekManufacture",
            "DisplayYearManufacture")
    return tuple(int(info[k]) for k in keys) if info and all(k in info for k in keys) \
        else None


def _mac_service(display_id: int):
    from core.pc.parsers import edid
    want = _mac_identity(display_id)
    if want is None:
        return None
    io, cf = _mac_io()
    it, matches = ctypes.c_uint(), []
    if io.IOServiceGetMatchingServices(0, io.IOServiceMatching(b"DCPAVServiceProxy"),
                                       ctypes.byref(it)):
        return None
    while True:
        svc = io.IOIteratorNext(it)
        if not svc:
            break
        av = io.IOAVServiceCreateWithService(None, svc)
        io.IOObjectRelease(svc)
        if not av:
            continue
        data = ctypes.c_void_p()
        io.IOAVServiceCopyEDID(av, ctypes.byref(data))
        found = {}
        if data.value:
            found = edid(ctypes.string_at(cf.CFDataGetBytePtr(data),
                                          cf.CFDataGetLength(data)))
            cf.CFRelease(data)
        raw = found and (found["vendor"], found["product"], found["week"], found["year"])
        if raw and raw[1:] == want[1:]:
            matches.append(av)
        else:
            cf.CFRelease(av)
    io.IOObjectRelease(it)
    if len(matches) == 1:
        return matches[0]
    for av in matches:                   # identical twins: never guess
        cf.CFRelease(av)
    return None


def _mac_ddc(display_id: int, code: int, value: int | None = None):
    av = _mac_service(display_id)
    if not av:
        return None
    io, cf = _mac_io()
    try:
        if value is not None:
            pkt = ddc_set_packet(code, value)
            ok = True
            for _ in range(2):
                ok = io.IOAVServiceWriteI2C(av, 0x37, 0x51, pkt, len(pkt)) == 0 and ok
                time.sleep(0.05)
            if not ok:
                return None
        pkt = ddc_get_packet(code)
        for _ in range(4):
            io.IOAVServiceWriteI2C(av, 0x37, 0x51, pkt, len(pkt))
            time.sleep(0.05)
            out = (ctypes.c_ubyte * 12)()
            if io.IOAVServiceReadI2C(av, 0x37, 0x51, out, 12) == 0:
                got = ddc_parse(bytes(out), code)
                if got:
                    return got
            time.sleep(0.03)
        return None
    finally:
        cf.CFRelease(av)


@functools.lru_cache(1)
def _mac_panel():
    lib = ctypes.CDLL("/System/Library/PrivateFrameworks/DisplayServices.framework"
                      "/DisplayServices")
    lib.DisplayServicesGetBrightness.argtypes = [ctypes.c_uint,
                                                 ctypes.POINTER(ctypes.c_float)]
    lib.DisplayServicesSetBrightness.argtypes = [ctypes.c_uint, ctypes.c_float]
    lib.DisplayServicesCanChangeBrightness.argtypes = [ctypes.c_uint]
    lib.DisplayServicesCanChangeBrightness.restype = ctypes.c_bool
    return lib


# ── Windows ─────────────────────────────────────────────────────────────────

def _win_ddc(d: dict, code: int, value: int | None = None):
    from ctypes import wintypes as w
    user32, dxva2 = ctypes.WinDLL("user32"), ctypes.WinDLL("dxva2")

    class PHYSICAL(ctypes.Structure):
        _fields_ = [("handle", w.HANDLE), ("text", w.WCHAR * 128)]
    user32.MonitorFromPoint.restype = w.HMONITOR
    user32.MonitorFromPoint.argtypes = [w.POINT, w.DWORD]
    hmon = user32.MonitorFromPoint(w.POINT(d["x"] + 5, d["y"] + 5), 0)
    n = w.DWORD()
    dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR.argtypes = [w.HMONITOR,
                                                              ctypes.POINTER(w.DWORD)]
    if not hmon or not dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(
            hmon, ctypes.byref(n)) or not n.value:
        return None
    arr = (PHYSICAL * n.value)()
    dxva2.GetPhysicalMonitorsFromHMONITOR.argtypes = [w.HMONITOR, w.DWORD,
                                                      ctypes.POINTER(PHYSICAL)]
    if not dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, n, arr):
        return None
    dxva2.SetVCPFeature.argtypes = [w.HANDLE, w.BYTE, w.DWORD]
    dxva2.GetVCPFeatureAndVCPFeatureReply.argtypes = [
        w.HANDLE, w.BYTE, ctypes.c_void_p, ctypes.POINTER(w.DWORD), ctypes.POINTER(w.DWORD)]
    dxva2.DestroyPhysicalMonitors.argtypes = [w.DWORD, ctypes.POINTER(PHYSICAL)]
    try:
        h = arr[0].handle
        if value is not None:
            if not dxva2.SetVCPFeature(h, code, value):
                return None
            time.sleep(0.1)
        cur, top = w.DWORD(), w.DWORD()
        if not dxva2.GetVCPFeatureAndVCPFeatureReply(h, code, None, ctypes.byref(cur),
                                                     ctypes.byref(top)):
            return None
        return (cur.value, top.value) if top.value else None
    finally:
        dxva2.DestroyPhysicalMonitors(n, arr)


# ── Linux ───────────────────────────────────────────────────────────────────

def _linux_ddc(d: dict, code: int, value: int | None = None):
    if not have("ddcutil"):
        return None
    bus = ""
    for block in re.split(r"\n\s*\n", run(["ddcutil", "detect", "--brief"], 20).out):
        conn = re.search(r"DRM connector:\s*card\d+-(\S+)", block)
        i2c = re.search(r"I2C bus:\s*/dev/i2c-(\d+)", block)
        if conn and i2c and conn.group(1).replace("-A-", "-") == \
                str(d["id"]).replace("-A-", "-"):
            bus = i2c.group(1)
    if not bus:
        return None
    if value is not None and not run(["ddcutil", "--bus", bus, "setvcp",
                                      f"{code:x}", str(value)], 15).ok:
        return None
    r = run(["ddcutil", "--bus", bus, "getvcp", f"{code:x}", "--brief"], 15)
    m = re.search(r"VCP \w+ C (\d+) (\d+)", r.out)
    return (int(m.group(1)), int(m.group(2))) if m else None


def _ddc(d: dict, code: int, value: int | None = None):
    try:
        return (_mac_ddc(d["id"], code, value) if MAC else
                _win_ddc(d, code, value) if WIN else _linux_ddc(d, code, value))
    except (OSError, AttributeError, KeyError, TypeError):
        return None                       # private or missing library


# ── Panel brightness (laptops) ──────────────────────────────────────────────

def _panel(d: dict, percent: int | None = None) -> int | None:
    if MAC:
        try:
            lib = _mac_panel()
        except (OSError, AttributeError):
            return None
        if not lib.DisplayServicesCanChangeBrightness(d["id"]):
            return None
        if percent is not None:
            lib.DisplayServicesSetBrightness(d["id"], percent / 100)
            time.sleep(0.1)
        v = ctypes.c_float(-1)
        lib.DisplayServicesGetBrightness(d["id"], ctypes.byref(v))
        return round(v.value * 100) if v.value >= 0 else None
    if WIN:
        rows, err = ps_json(
            "$b=Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness "
            "-ErrorAction SilentlyContinue | Select-Object @{n='id';e={$_.InstanceName}},"
            "@{n='v';e={$_.CurrentBrightness}};"
            "if($b){ConvertTo-Json -Compress -InputObject @($b)}")
        key = displays._monitor_key(d.get("monitor", ""))
        row = next((r for r in rows if displays._monitor_key(r["id"]) == key), None)
        if err or not row:
            return None
        if percent is None:
            return row["v"]
        powershell("Get-CimInstance -Namespace root/WMI -ClassName "
                   "WmiMonitorBrightnessMethods | Where-Object InstanceName -eq $env:JV_ID |"
                   " Invoke-CimMethod -MethodName WmiSetBrightness -Arguments "
                   "@{Timeout=[uint32]1;Brightness=[byte]$env:JV_V}", id=row["id"], v=percent)
        time.sleep(0.3)
        return _panel(d)
    if not d.get("built_in") or not have("brightnessctl"):
        return None
    if percent is not None:
        run(["brightnessctl", "-c", "backlight", "set", f"{percent}%"], 6)
    m = re.search(r",(\d+)%,", run(["brightnessctl", "-c", "backlight", "-m"], 6).out)
    return int(m.group(1)) if m else None


# ── Software dimming ────────────────────────────────────────────────────────

def _dim(d: dict, percent: int) -> bool:
    level = max(10, min(100, percent)) / 100       # never a black screen
    if MAC:
        import Quartz as Q
        err = Q.CGSetDisplayTransferByFormula(d["id"], 0, level, 1, 0, level, 1, 0, level, 1)
        got = Q.CGGetDisplayTransferByFormula(d["id"], *[None] * 9)
        good = not err and abs(got[2] - level) < 0.02
    elif WIN:
        gdi = ctypes.WinDLL("gdi32")
        gdi.CreateDCW.restype = ctypes.c_void_p
        gdi.SetDeviceGammaRamp.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        gdi.DeleteDC.argtypes = [ctypes.c_void_p]
        dc = gdi.CreateDCW(None, d["id"], None, None)
        ramp = (ctypes.c_ushort * 768)(*[int(i * 257 * level) for i in range(256)] * 3)
        good = bool(dc) and bool(gdi.SetDeviceGammaRamp(dc, ctypes.byref(ramp)))
        if dc:
            gdi.DeleteDC(dc)
    else:
        good = displays.linux_backend() == "xrandr" and run(
            ["xrandr", "--output", d["id"], "--brightness", f"{level:.2f}"], 8).ok
    if good:
        _soft[d["id"]] = round(level * 100)
    return good


# ── Public API ──────────────────────────────────────────────────────────────

def get(which="main") -> tuple[int | None, str]:
    """(percent, method). None when nothing on this display can be read."""
    d, err = displays.find(which)
    if not d:
        return None, err
    v = _panel(d)
    if v is not None:
        return v, "panel"
    got = _ddc(d, VCP["brightness"])
    if got:
        return round(got[0] * 100 / got[1]), "DDC"
    return _soft.get(d["id"], 100), "software dimming"


def set_level(which, percent: int) -> Outcome:
    d, err = displays.find(which)
    if not d:
        return fail(err)
    percent = max(0, min(100, int(percent)))
    label = f"{d['name']} (#{d['index']})"
    now = _panel(d, percent)
    if now is not None:
        return Outcome(True, f"{label} brightness is {now}%", abs(now - percent) <= 2)
    current = _ddc(d, VCP["brightness"])
    if current:
        got = _ddc(d, VCP["brightness"], round(percent * current[1] / 100))
        if got:
            now = round(got[0] * 100 / got[1])
            return Outcome(True, f"{label} brightness is {now}%", abs(now - percent) <= 2)
    if _dim(d, percent):
        until = " It lasts until Jarvis closes." if MAC else ""
        return Outcome(True, f"{label} is dimmed to {max(10, percent)}% by software. The "
                       "monitor does not accept brightness commands; its DDC/CI option may "
                       f"be off in its own menu.{until}", True)
    return fail(f"{label} does not accept brightness control")


def set_feature(which, feature: str, value) -> Outcome:
    """Contrast, speaker volume (percent) or input source of a monitor."""
    d, err = displays.find(which)
    if not d:
        return fail(err)
    code = VCP[feature]
    if feature == "input":
        raw = INPUTS.get(re.sub(r"[^a-z0-9]", "", str(value).lower()))
        if raw is None:
            return fail(f"unknown input '{value}'. Known: {', '.join(INPUTS)}")
    current = _ddc(d, code)
    if not current:
        return fail(f"{d['name']} does not accept {feature} commands (DDC/CI may be off "
                    "in the monitor's own menu)")
    if feature != "input":
        raw = round(max(0, min(100, int(value))) * current[1] / 100)
    got = _ddc(d, code, raw)
    return Outcome(True, f"{d['name']} {feature} set to {value}",
                   bool(got and (got[0] & 0xFF) == (raw & 0xFF)))
