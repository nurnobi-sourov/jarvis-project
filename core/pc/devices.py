"""Bluetooth, mouse, keyboard and removable disks."""
from __future__ import annotations

import ctypes
import json
import re
import time

from core.pc import displays, inventory
from core.pc.host import (MAC, WIN, Outcome, child_python, fail, have, pick,
                          powershell, ps_json, run)
from core.undo import push_undo

# ── Bluetooth ───────────────────────────────────────────────────────────────

# In a child process: without the Bluetooth permission macOS aborts the caller.
_MAC_BT = """
import ctypes, sys, time, objc
from Foundation import NSBundle, NSRunLoop, NSDate
P = '/System/Library/Frameworks/IOBluetooth.framework'
NSBundle.bundleWithPath_(P).load()
lib = ctypes.CDLL(P + '/IOBluetooth')
what, arg = sys.argv[1], sys.argv[2]
if what == 'power':
    lib.IOBluetoothPreferenceSetControllerPowerState(int(arg))
    for _ in range(20):
        NSRunLoop.currentRunLoop().runUntilDate_(NSDate.dateWithTimeIntervalSinceNow_(0.25))
        if lib.IOBluetoothPreferenceGetControllerPowerState() == int(arg):
            sys.exit(0)
    sys.exit('the Bluetooth power state did not change')
dev = objc.lookUpClass('IOBluetoothDevice').deviceWithAddressString_(arg)
if dev is None:
    sys.exit('unknown device')
rc = dev.openConnection() if what == 'connect' else dev.closeConnection()
sys.exit(0 if rc == 0 else 'the device did not answer (IOReturn %#x)' % (rc & 0xffffffff))
"""

_WIN_RADIO = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) {
  $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); [void]$t.Wait(8000); $t.Result }
[void][Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]
[void][Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime]
[void](Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus]))
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$r = $radios | Where-Object { [string]$_.Kind -eq $env:JV_KIND } | Select-Object -First 1
if (-not $r) { [Console]::Error.WriteLine('no such radio'); exit 1 }
$s = Await ($r.SetStateAsync($env:JV_STATE)) ([Windows.Devices.Radios.RadioAccessStatus])
if ([string]$s -ne 'Allowed') { [Console]::Error.WriteLine("Windows answered: $s"); exit 1 }
"""


def _bt_child(what: str, arg) -> str:
    if have("blueutil"):
        r = run(["blueutil", "--power" if what == "power" else f"--{what}", arg], 20)
        return "" if r.ok else r.why
    r = child_python(_MAC_BT, what, arg, timeout=25)
    if r.rc < 0:
        return ("macOS has not allowed Bluetooth access. Turn it on in System Settings > "
                "Privacy & Security > Bluetooth for the app that runs Jarvis")
    return "" if r.ok else r.why


def bluetooth_power(on: bool) -> Outcome:
    if MAC:
        why = _bt_child("power", int(on))
    elif WIN:
        r = powershell(_WIN_RADIO, 30, kind="Bluetooth", state="On" if on else "Off")
        why = "" if r.ok else r.why
    else:
        if on and have("rfkill"):
            run(["rfkill", "unblock", "bluetooth"], 5)
        r = run(["bluetoothctl", "power", "on" if on else "off"], 8)
        why = "" if r.ok else r.why
    if why:
        return fail(why)
    want = "on" if on else "off"
    for _ in range(6):
        if inventory.bluetooth().note == want:
            return Outcome(True, f"Bluetooth is {want}", True)
        time.sleep(0.5)
    return Outcome(True, f"asked for Bluetooth {want}")


def bluetooth_link(name: str, connect: bool) -> Outcome:
    s = inventory.bluetooth()
    if s.error:
        return fail(s.error)
    if s.note != "on":
        return fail(f"Bluetooth is {s.note}")
    d = pick(s.items, name, "name", "address")
    if not d:
        return fail(f"no single paired device matches '{name}'. Paired: "
                    + (", ".join(i["name"] for i in s.items) or "none"))
    word = "connect" if connect else "disconnect"
    if MAC:
        why = _bt_child(word, d["address"])
    elif WIN:
        return fail("Windows has no public way to connect a paired device from a program. "
                    "Open Settings > Bluetooth & devices")
    else:
        r = run(["bluetoothctl", word, d["address"]], 20)
        why = "" if r.ok else r.why
    if why:
        return fail(f"{d['name']}: {why}")
    time.sleep(1)
    now = pick(inventory.bluetooth().items, d["address"], "address")
    return Outcome(True, f"{d['name']} {word}ed", bool(now and now["connected"] == connect))


# ── Mouse and keyboard settings ─────────────────────────────────────────────

# The ten stops of the macOS tracking-speed slider.
_MAC_SPEED = (0.0, 0.125, 0.5, 0.6875, 0.875, 1.0, 1.5, 2.0, 2.5, 3.0)
_MOUSE = '{"PrimaryUsagePage":1,"PrimaryUsage":2}'
_KEYBOARD = '{"PrimaryUsagePage":1,"PrimaryUsage":6}'


def _hid_get(match: str, key: str) -> int | None:
    m = re.search(rf"{key}\s+(\d+)", run(["hidutil", "property", "--matching", match,
                                          "--get", key]).out)
    return int(m.group(1)) if m else None


def _hid_set(match: str, key: str, value: int) -> str:
    r = run(["hidutil", "property", "--matching", match, "--set", json.dumps({key: value})])
    return "" if r.ok else r.why


def _spi(code: int, a: int = 0, b=None, flags: int = 0) -> bool:
    return bool(ctypes.WinDLL("user32").SystemParametersInfoW(code, a, b, flags))


def _spi_get(code: int) -> int:
    v = ctypes.c_int()
    _spi(code, 0, ctypes.byref(v))
    return v.value


def _gset(schema: str, key: str, value=None) -> str:
    if value is not None:
        run(["gsettings", "set", schema, key, str(value)], 4)
    return run(["gsettings", "get", schema, key], 4).out.strip()


_GM = "org.gnome.desktop.peripherals.mouse"


def mouse_speed() -> int | None:
    """Pointer speed as 1 to 10."""
    if MAC:
        raw = _hid_get(_MOUSE, "HIDMouseAcceleration")
        if raw is None:
            return None
        v = raw / 65536
        return 1 + min(range(10), key=lambda n: abs(_MAC_SPEED[n] - v))
    if WIN:
        return max(1, round(_spi_get(0x70) / 2))
    try:
        return round((float(_gset(_GM, "speed")) + 1) * 4.5) + 1
    except ValueError:
        return None


def set_mouse_speed(level: int) -> Outcome:
    level = max(1, min(10, int(level)))
    old = mouse_speed()
    why = ""
    if MAC:
        v = _MAC_SPEED[level - 1]
        why = _hid_set(_MOUSE, "HIDMouseAcceleration", int(v * 65536))
        run(["defaults", "write", "-g", "com.apple.mouse.scaling", "-float", v])
    elif WIN:
        why = "" if _spi(0x71, 0, ctypes.c_void_p(level * 2), 3) else "Windows refused"
    elif old is not None:
        _gset(_GM, "speed", f"{(level - 1) / 4.5 - 1:.3f}")
    else:
        why = "only GNOME-based desktops expose the pointer speed"
    if why:
        return fail(why)
    if old and old != level:
        push_undo("mouse speed", lambda: str(set_mouse_speed(old)))
    now = mouse_speed()
    return Outcome(True, f"mouse speed is {now} of 10", now == level)


def natural_scroll() -> bool | None:
    if MAC:
        try:
            return bool(_mac_scroll_lib().swipeScrollDirection())
        except (OSError, AttributeError):
            return run(["defaults", "read", "-g",
                        "com.apple.swipescrolldirection"]).out.strip() != "0"
    if WIN:
        return None
    got = _gset(_GM, "natural-scroll")
    return got == "true" if got in ("true", "false") else None


def _mac_scroll_lib():
    return ctypes.CDLL("/System/Library/PrivateFrameworks/PreferencePanesSupport.framework"
                       "/PreferencePanesSupport")


def set_natural_scroll(on: bool) -> Outcome:
    old = natural_scroll()
    if MAC:
        run(["defaults", "write", "-g", "com.apple.swipescrolldirection", "-bool",
             "true" if on else "false"])
        try:
            _mac_scroll_lib().setSwipeScrollDirection(ctypes.c_bool(on))
        except (OSError, AttributeError):
            return Outcome(True, "scroll direction saved; it applies after the next login")
    elif WIN:
        return fail("Windows keeps this per device in the registry and needs administrator "
                    "rights and a replug. Open Settings > Bluetooth & devices > Mouse")
    elif old is None:
        return fail("only GNOME-based desktops expose the scroll direction")
    else:
        _gset(_GM, "natural-scroll", "true" if on else "false")
    if old is not None and old != on:
        push_undo("scroll direction", lambda: str(set_natural_scroll(old)))
    return Outcome(True, f"natural scrolling is {'on' if on else 'off'}",
                   natural_scroll() == on)


def key_repeat() -> int | None:
    """Milliseconds between repeats of a held key."""
    if MAC:
        raw = _hid_get(_KEYBOARD, "HIDKeyRepeat")
        return round(raw / 1e6) if raw else None
    if WIN:                                    # 0..31 is about 2.5 to 30 per second
        return round(1000 / (2.5 + _spi_get(0x0A) * 27.5 / 31))
    m = re.search(r"(\d+)$", _gset("org.gnome.desktop.peripherals.keyboard",
                                   "repeat-interval"))
    return int(m.group(1)) if m else None


def set_key_repeat(ms: int) -> Outcome:
    ms = max(15, min(400, int(ms)))
    old = key_repeat()
    why = ""
    if MAC:
        why = _hid_set(_KEYBOARD, "HIDKeyRepeat", ms * 1_000_000)
        run(["defaults", "write", "-g", "KeyRepeat", "-int", max(1, round(ms / 15))])
    elif WIN:
        speed = max(0, min(31, round((1000 / ms - 2.5) * 31 / 27.5)))
        why = "" if _spi(0x0B, speed, None, 3) else "Windows refused"
    elif old is not None:
        _gset("org.gnome.desktop.peripherals.keyboard", "repeat-interval", ms)
    else:
        why = "only GNOME-based desktops expose the key repeat"
    if why:
        return fail(why)
    if old and old != ms:
        push_undo("key repeat", lambda: str(set_key_repeat(old)))
    now = key_repeat()
    return Outcome(True, f"a held key repeats every {now} ms",
                   now is not None and abs(now - ms) <= max(8, ms // 5))


# Text Input Sources must be used on a main thread, which a child always has.
_MAC_TIS = """
import ctypes, sys, objc
from Foundation import NSBundle
P = '/System/Library/Frameworks/Carbon.framework'
lib = ctypes.CDLL(P + '/Carbon')
V = ctypes.c_void_p
lib.TISCreateInputSourceList.restype = V; lib.TISCreateInputSourceList.argtypes = [V, ctypes.c_bool]
lib.TISCopyCurrentKeyboardInputSource.restype = V
lib.TISGetInputSourceProperty.restype = V; lib.TISGetInputSourceProperty.argtypes = [V, V]
lib.TISSelectInputSource.argtypes = [V]
def prop(src, key):
    p = lib.TISGetInputSourceProperty(src, V.in_dll(lib, key))
    return objc.objc_object(c_void_p=V(p)) if p else None
cur = str(prop(lib.TISCopyCurrentKeyboardInputSource(), 'kTISPropertyInputSourceID'))
arr = objc.objc_object(c_void_p=V(lib.TISCreateInputSourceList(None, False)))
rows = []
for s in arr:
    ptr = objc.pyobjc_id(s)
    if str(prop(ptr, 'kTISPropertyInputSourceCategory')) != 'TISCategoryKeyboardInputSource' \\
            or not prop(ptr, 'kTISPropertyInputSourceIsSelectCapable'):
        continue
    rows.append((str(prop(ptr, 'kTISPropertyLocalizedName')),
                 str(prop(ptr, 'kTISPropertyInputSourceID')), ptr))
if len(sys.argv) > 1:
    hit = [r for r in rows if r[1] == sys.argv[1]]
    sys.exit(0 if hit and lib.TISSelectInputSource(hit[0][2]) == 0 else 'refused')
import json
print(json.dumps([{'name': r[0], 'id': r[1], 'current': r[1] == cur} for r in rows]))
"""


def layouts() -> tuple[list[dict], str]:
    if MAC:
        r = child_python(_MAC_TIS)
        if not r.ok:
            return [], r.why
        items = json.loads(r.out)
    elif WIN:
        items, err = ps_json(
            "$c=(Get-WinUserLanguageList); $r=$c | Select-Object "
            "@{n='name';e={$_.LocalizedName}},@{n='id';e={$_.InputMethodTips[0]}};"
            "ConvertTo-Json -Compress -InputObject @($r)")
        if err:
            return [], err
        user32 = ctypes.WinDLL("user32")
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        tid = user32.GetWindowThreadProcessId(
            ctypes.c_void_p(user32.GetForegroundWindow()), None)
        lang = f"{user32.GetKeyboardLayout(tid) & 0xFFFF:04x}"
        for i in items:
            i["current"] = str(i["id"]).lower().startswith(lang)
    else:
        found = re.findall(r"\('(\w+)', '([^']+)'\)",
                           _gset("org.gnome.desktop.input-sources", "sources"))
        cur = _gset("org.gnome.desktop.input-sources", "mru-sources") or ""
        first = re.search(r"\('\w+', '([^']+)'\)", cur)
        if not found:
            m = re.search(r"layout:\s*(\S+)", run(["setxkbmap", "-query"], 4).out)
            if not m:
                return [], "the keyboard layout is not readable on this desktop"
            found = [("xkb", x) for x in m.group(1).split(",")]
        items = [{"name": name, "id": name, "kind": kind,
                  "current": name == (first.group(1) if first else found[0][1])}
                 for kind, name in found]
    for n, i in enumerate(items, 1):
        i["index"] = n
    return items, ""


def set_layout(name: str) -> Outcome:
    items, err = layouts()
    if err:
        return fail(err)
    d = pick(items, name, "name", "id")
    if not d:
        return fail(f"no single layout matches '{name}'. Installed: "
                    + ", ".join(i["name"] for i in items))
    old = next((i for i in items if i["current"]), None)
    if MAC:
        r = child_python(_MAC_TIS, d["id"])
        why = "" if r.ok else r.why
    elif WIN:
        user32 = ctypes.WinDLL("user32")
        user32.LoadKeyboardLayoutW.restype = ctypes.c_void_p
        user32.GetForegroundWindow.restype = ctypes.c_void_p
        hkl = user32.LoadKeyboardLayoutW(f"{str(d['id'])[-8:]}", 1)
        user32.PostMessageW(ctypes.c_void_p(user32.GetForegroundWindow()), 0x50, 0,
                            ctypes.c_void_p(hkl))
        why = "" if hkl else "Windows could not load this layout"
    elif d.get("kind") == "xkb" and have("setxkbmap") and \
            displays.linux_backend() == "xrandr":
        r = run(["setxkbmap", d["id"].split("+")[0]], 5)
        why = "" if r.ok else r.why
    else:
        return fail("this desktop only switches layouts with its own shortcut")
    if why:
        return fail(why)
    time.sleep(0.4)
    if old and old["id"] != d["id"]:
        push_undo("keyboard layout", lambda: str(set_layout(old["id"])))
    now, _ = layouts()
    return Outcome(True, f"keyboard layout is {d['name']}",
                   any(i["current"] and i["id"] == d["id"] for i in now))


def input_settings() -> str:
    items, err = layouts()
    cur = next((i["name"] for i in items if i["current"]), "unknown")
    nat, speed, rep = natural_scroll(), mouse_speed(), key_repeat()
    return (f"Keyboard layout: {cur if not err else 'COULD NOT READ (' + err + ')'}; "
            f"installed: {', '.join(i['name'] for i in items) or 'unknown'}. "
            f"Key repeat: {f'{rep} ms' if rep else 'unknown'}. "
            f"Mouse speed: {f'{speed} of 10' if speed else 'unknown'}. Natural scrolling: "
            f"{'unknown' if nat is None else 'on' if nat else 'off'}.")


# ── Removable disks ─────────────────────────────────────────────────────────

def eject(name: str) -> Outcome:
    drives = [d for d in inventory.storage().items if d["removable"]]
    for n, d in enumerate(drives, 1):
        d["index"] = n
    d = pick(drives, name, "name", "device") if name else \
        drives[0] if len(drives) == 1 else None
    if not d:
        return fail(f"no single removable disk matches '{name}'. Removable now: "
                    + (", ".join(x["name"] for x in drives) or "none"))
    if MAC:
        r = run(["diskutil", "eject", d["device"]], 40)
    elif WIN:
        r = powershell("$s=New-Object -ComObject Shell.Application;"
                       "$s.Namespace(17).ParseName($env:JV_D).InvokeVerb('Eject');"
                       "Start-Sleep 3", 30, d=d["name"][:2])
    else:
        r = run(["udisksctl", "unmount", "-b", d["device"]], 40)
        if r.ok:
            run(["udisksctl", "power-off", "-b", d["device"]], 20)
    if not r.ok:
        return fail(f"{d['name']}: {r.why}")
    gone = all(x["device"] != d["device"] for x in inventory.storage().items)
    return Outcome(True, f"{d['name']} is ejected; it is safe to unplug" if gone else
                   f"asked to eject {d['name']}", gone)
