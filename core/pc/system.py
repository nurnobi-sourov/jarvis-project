"""Power, processes, applications, Wi-Fi and the bin."""
from __future__ import annotations

import os
import re
import threading
import time

from core.pc.host import (MAC, WIN, Outcome, fail, have, osascript, powershell, run,
                          spawn)

# Ending one of these takes the whole session down with it.
PROTECTED = {
    "kernel_task", "launchd", "windowserver", "loginwindow", "system", "registry",
    "csrss", "wininit", "winlogon", "services", "lsass", "smss", "svchost", "dwm",
    "systemd", "init", "xorg", "xwayland", "gnome-shell", "kwin_wayland", "kwin_x11",
    "plasmashell", "sddm", "gdm", "dbus-daemon", "dbus-broker"}


# ── Processes ───────────────────────────────────────────────────────────────

def processes(sort: str = "cpu", count: int = 10) -> str:
    import psutil
    procs = list(psutil.process_iter(["pid", "name", "memory_info"]))
    for p in procs:
        try:
            p.cpu_percent(None)
        except psutil.Error:
            pass
    time.sleep(0.4)
    rows: dict = {}
    for p in procs:
        try:
            r = rows.setdefault(p.info["name"] or "?", [0.0, 0, 0])
            r[0] += p.cpu_percent(None)
            r[1] += p.info["memory_info"].rss if p.info["memory_info"] else 0
            r[2] += 1
        except psutil.Error:
            continue
    top = sorted(rows.items(), key=lambda kv: kv[1][0 if sort == "cpu" else 1],
                 reverse=True)[:max(1, min(30, count))]
    return f"{len(procs)} processes. Top by {sort}: " + "; ".join(
        f"{n} {v[0]:.0f}% CPU, {v[1] / 1e6:.0f} MB" + (f" ({v[2]} processes)" if v[2] > 1
                                                       else "") for n, v in top)


def find_processes(name: str) -> list:
    """By pid, or by exact name; never by a loose fragment."""
    import psutil
    want = re.sub(r"\.exe$", "", str(name).strip().lower())
    if not want:
        return []
    out = []
    for p in psutil.process_iter(["pid", "name"]):
        n = re.sub(r"\.exe$", "", (p.info["name"] or "").lower())
        if (want.isdigit() and p.info["pid"] == int(want)) or n == want:
            out.append(p)
    return out


def check_kill(name: str) -> tuple[list, str]:
    procs = find_processes(name)
    if not procs:
        return [], f"no process is named exactly '{name}'"
    names = {re.sub(r"\.exe$", "", (p.info["name"] or "").lower()) for p in procs}
    if names & PROTECTED or any(p.info["pid"] in (0, 1, 4, os.getpid(), os.getppid())
                                for p in procs):
        return [], f"'{name}' keeps this session alive, so I will not end it"
    return procs, ""


def kill(procs: list) -> Outcome:
    import psutil
    for p in procs:
        try:
            p.terminate()
        except psutil.Error:
            pass
    _gone, alive = psutil.wait_procs(procs, timeout=4)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass
    _gone, alive = psutil.wait_procs(alive, timeout=3)
    if alive:
        return fail(f"{len(alive)} of {len(procs)} processes refused to end "
                    "(administrator rights may be needed)")
    return Outcome(True, f"ended {procs[0].info['name']} ({len(procs)} processes)", True)


def quit_app(name: str) -> Outcome:
    """Ask the app to quit, so it can still offer to save."""
    from core.pc import ui
    a, err = ui.find_app(name)
    if not name or not a:
        return fail(err if name else "say which app")
    if a["pid"] == os.getpid():
        return fail("that is me")
    if MAC:
        from AppKit import NSRunningApplication
        NSRunningApplication.runningApplicationWithProcessIdentifier_(a["pid"]).terminate()
    else:
        for w in ui.windows():
            if w["pid"] == a["pid"]:
                ui.backend().window_do(w, "close")
    for _ in range(12):
        time.sleep(0.4)
        if all(x["pid"] != a["pid"] for x in ui.backend().apps()):
            return Outcome(True, f"{a['name']} has quit", True)
    return Outcome(True, f"{a['name']} is still running; it may be asking to save")


# ── Power ───────────────────────────────────────────────────────────────────

_awake: dict = {"proc": None, "timer": None, "until": 0.0}


def keep_awake(minutes: float) -> Outcome:
    """Stop the computer and its screen from sleeping. 0 ends it."""
    if _awake["proc"]:
        _awake["proc"].terminate()
        _awake["proc"] = None
    if _awake["timer"]:
        _awake["timer"].set()
        _awake["timer"] = None
    if minutes <= 0:
        return Outcome(True, "the computer may sleep normally again", True)
    seconds = int(min(minutes, 24 * 60) * 60)
    if WIN:
        import ctypes
        stop = threading.Event()

        def hold():                   # the request belongs to the thread that made it
            k = ctypes.WinDLL("kernel32")
            k.SetThreadExecutionState(0x80000000 | 1 | 2)
            stop.wait(seconds)
            k.SetThreadExecutionState(0x80000000)
        threading.Thread(target=hold, daemon=True, name="keep-awake").start()
        _awake["timer"] = stop
        good = True
    else:
        cmd = ["caffeinate", "-di", "-t", seconds] if MAC else \
            ["systemd-inhibit", "--what=idle:sleep", "--why=Jarvis", "sleep", seconds]
        proc = spawn(cmd)
        time.sleep(0.3)
        good = bool(proc and proc.poll() is None)
        if not good:
            return fail("the system refused to stay awake")
        _awake["proc"] = proc
    return Outcome(True, f"the computer stays awake for {seconds // 60} minutes", good)


def sleep_now() -> Outcome:
    if MAC:
        r = run(["pmset", "sleepnow"])
    elif WIN:
        r = powershell("Add-Type -AssemblyName System.Windows.Forms;[void][System.Windows."
                       "Forms.Application]::SetSuspendState('Suspend',$false,$false)")
    else:
        r = run(["systemctl", "suspend"])
    return Outcome(r.ok, "the computer is going to sleep" if r.ok else r.why)


def log_out() -> Outcome:
    if MAC:
        r = osascript('tell application "System Events" to log out')
    elif WIN:
        r = run(["shutdown", "/l"])
    else:
        r = run(["loginctl", "terminate-session", os.environ.get("XDG_SESSION_ID", "self")])
    return Outcome(r.ok, "logging out" if r.ok else r.why)


def low_power() -> str:
    if MAC:
        m = re.search(r"lowpowermode\s+(\d)", run(["pmset", "-g"]).out)
        return "on" if m and m.group(1) == "1" else "off" if m else "unknown"
    return "unknown"


# ── Wi-Fi ───────────────────────────────────────────────────────────────────

def _mac_wifi() -> str:
    m = re.search(r"Hardware Port: Wi-Fi\nDevice: (\S+)",
                  run(["networksetup", "-listallhardwareports"]).out)
    return m.group(1) if m else ""


def wifi_status() -> str:
    if MAC:
        dev = _mac_wifi()
        if not dev:
            return "no Wi-Fi adapter"
        on = run(["networksetup", "-getairportpower", dev]).out.strip().endswith("On")
        if not on:
            return "Wi-Fi is off"
        linked = "status: active" in run(["ifconfig", dev]).out
        return f"Wi-Fi is on, {'connected' if linked else 'not connected'}"
    if WIN:
        out = run(["netsh", "wlan", "show", "interfaces"]).out
        ssid = re.search(r"^\s*SSID\s*: (.+)$", out, re.M)
        return f"Wi-Fi is connected to {ssid.group(1).strip()}" if ssid else \
            "Wi-Fi is not connected" if out.strip() else "no Wi-Fi adapter"
    if not have("nmcli"):
        return "Wi-Fi state unknown (nmcli is not installed)"
    if run(["nmcli", "radio", "wifi"], 5).out.strip() != "enabled":
        return "Wi-Fi is off"
    m = re.search(r"^yes:(.+)$", run(["nmcli", "-t", "-f", "active,ssid", "dev", "wifi"],
                                     12).out, re.M)
    return f"Wi-Fi is connected to {m.group(1)}" if m else "Wi-Fi is on, not connected"


def wifi_power(on: bool) -> Outcome:
    if MAC:
        dev = _mac_wifi()
        if not dev:
            return fail("this computer has no Wi-Fi adapter")
        r = run(["networksetup", "-setairportpower", dev, "on" if on else "off"])
    elif WIN:
        from core.pc.devices import _WIN_RADIO
        r = powershell(_WIN_RADIO, 30, kind="WiFi", state="On" if on else "Off")
    else:
        r = run(["nmcli", "radio", "wifi", "on" if on else "off"], 8)
    if not r.ok:
        return fail(r.why)
    time.sleep(1.5)
    now = wifi_status()
    return Outcome(True, now, ("off" in now) != on if not WIN else False)


def wifi_join(name: str, password: str = "") -> Outcome:
    if MAC:
        r = run(["networksetup", "-setairportnetwork", _mac_wifi(), name,
                 *([password] if password else [])], 40)
        bad = r.out.strip()                       # it reports failure on stdout, rc 0
        if bad:
            return fail(bad[:200])
    elif WIN:
        if password:
            return fail("Windows only joins a new network from its own Wi-Fi menu; "
                        "after that I can join it by name")
        r = run(["netsh", "wlan", "connect", f"name={name}"], 20)
    else:
        r = run(["nmcli", "dev", "wifi", "connect", name,
                 *(["password", password] if password else [])], 45)
    if not r.ok:
        return fail(r.why)
    time.sleep(4)
    now = wifi_status()
    return Outcome(True, now, name in now or (MAC and "connected" in now
                                              and "not connected" not in now))


# ── Bin ─────────────────────────────────────────────────────────────────────

def empty_bin() -> Outcome:
    if MAC:
        r = osascript('tell application "Finder" to empty trash', timeout=120)
    elif WIN:
        r = powershell("Clear-RecycleBin -Force -ErrorAction Stop", 120)
    else:
        r = run(["gio", "trash", "--empty"], 120)
    return Outcome(r.ok, "the bin is empty" if r.ok else r.why, r.ok)


