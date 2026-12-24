"""Read what is attached to this computer, live, on macOS, Windows and Linux.

Every reader returns a Section. `error` set means the reader failed and the
number is unknown; an empty `items` without an error means there are none.
"""
from __future__ import annotations

import json
import os
import platform
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from core.pc import parsers
from core.pc.host import (LINUX, MAC, OS, WIN, Section, have, ps_json, run)

SYS = Path("/sys")


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


# ── Displays ────────────────────────────────────────────────────────────────

def displays() -> Section:
    from core.pc import displays as d
    try:
        return d.read()
    except Exception as e:
        return Section(error=f"{type(e).__name__}: {e}")


# ── USB ─────────────────────────────────────────────────────────────────────

_WIN_PNP = r"""
$ErrorActionPreference='Stop'
$rows = Get-PnpDevice -PresentOnly | Where-Object { $_.InstanceId -match 'VID[_&]' } |
  Select-Object @{n='id';e={$_.InstanceId}}, @{n='name';e={$_.FriendlyName}},
    @{n='vendor';e={$_.Manufacturer}}, @{n='cls';e={[string]$_.Class}}
ConvertTo-Json -Compress -InputObject @($rows)
"""


def usb() -> Section:
    if MAC:
        devs = run(["ioreg", "-a", "-p", "IOUSB", "-l"])
        if not devs.ok:
            return Section(error=devs.why)
        ifs = run(["ioreg", "-a", "-r", "-c", "IOUSBHostInterface", "-d1"])
        return Section(parsers.mac_usb(devs.out.encode(), ifs.out.encode()))
    if WIN:
        rows, err = ps_json(_WIN_PNP)
        return Section(parsers.win_usb(rows), error=err)
    return linux_usb(SYS / "bus/usb/devices")


def _read(path: Path) -> str:
    try:
        return path.read_text(errors="replace").strip()
    except OSError:
        return ""


def linux_usb(base: Path) -> Section:
    if not base.is_dir():
        return Section(error=f"{base} is not available")
    items = []
    for dev in sorted(base.iterdir()):
        vid, pid = _read(dev / "idVendor"), _read(dev / "idProduct")
        if not vid or dev.name.startswith("usb"):      # usbN = the controller
            continue
        ifs = set()
        for i in base.glob(f"{dev.name}:*"):
            triple = [_read(i / f"bInterface{k}")
                      for k in ("Class", "SubClass", "Protocol")]
            if all(triple):
                ifs.add(tuple(int(t, 16) for t in triple))
        speed = _read(dev / "speed")
        items.append(parsers.usb_item(
            int(vid, 16), int(pid, 16), _read(dev / "product"),
            _read(dev / "manufacturer"), _read(dev / "serial"), ifs,
            f"{speed} Mb/s" if speed else ""))
    return Section(items)


# ── Bluetooth ───────────────────────────────────────────────────────────────

# WinRT: DeviceInformation for paired classic and LE devices, with the
# documented connection status, plus the radio state.
_WIN_BT = r"""
$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
  $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Await($op, $type) {
  $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); [void]$t.Wait(8000); $t.Result }
[void][Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime]
[void][Windows.Devices.Bluetooth.BluetoothDevice,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
[void][Windows.Devices.Bluetooth.BluetoothLEDevice,Windows.Devices.Bluetooth,ContentType=WindowsRuntime]
[void][Windows.Devices.Enumeration.DeviceInformation,Windows.Devices.Enumeration,ContentType=WindowsRuntime]
$out = @()
$radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
$bt = $radios | Where-Object { [string]$_.Kind -eq 'Bluetooth' } | Select-Object -First 1
$out += @{ radio = $(if ($bt) { [string]$bt.State } else { 'None' }) }
$coll = [Windows.Devices.Enumeration.DeviceInformationCollection]
foreach ($t in @([Windows.Devices.Bluetooth.BluetoothDevice], [Windows.Devices.Bluetooth.BluetoothLEDevice])) {
  $infos = Await ([Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync($t::GetDeviceSelectorFromPairingState($true))) $coll
  foreach ($i in $infos) {
    $d = Await ($t::FromIdAsync($i.Id)) $t
    if (-not $d) { continue }
    $cod = 0; if ($d.ClassOfDevice) { $cod = $d.ClassOfDevice.RawValue }
    $out += @{ name = $i.Name; connected = ([string]$d.ConnectionStatus -eq 'Connected');
      address = ('{0:X12}' -f $d.BluetoothAddress); cod = $cod }
  }
}
ConvertTo-Json -Compress -InputObject @($out)
"""


def bluetooth() -> Section:
    """`note` is "on", "off" or "no adapter"; items are paired devices."""
    from core.pc.classify import bluetooth_kind
    if MAC:
        r = run(["system_profiler", "SPBluetoothDataType", "-json"], 20)
        if not r.ok:
            return Section(error=r.why)
        try:
            powered, items = parsers.mac_bluetooth(json.loads(r.out))
        except ValueError as e:
            return Section(error=str(e))
        if powered is None:
            return Section(note="no adapter")
        return Section(items, note="on" if powered else "off")
    if WIN:
        rows, err = ps_json(_WIN_BT, 40)
        if err:
            return Section(error=err)
        radio = next((r["radio"] for r in rows if "radio" in r), "None")
        seen: dict = {}
        for r in rows:
            if "radio" in r:
                continue
            item = {"name": r.get("name") or r.get("address"),
                    "connected": bool(r.get("connected")), "paired": True,
                    "address": r.get("address", ""), "battery": "",
                    "kind": bluetooth_kind("", r.get("name") or "",
                                           int(r.get("cod") or 0))}
            old = seen.get(item["address"])
            if not old or item["connected"]:
                seen[item["address"]] = item
        return Section(list(seen.values()), note={
            "On": "on", "None": "no adapter"}.get(radio, "off"))
    if not have("bluetoothctl"):
        return Section(error="bluetoothctl is not installed (package: bluez)")
    show = run(["bluetoothctl", "show"], 6)
    if "Powered:" not in show.out:
        if "No default controller" in show.out + show.err:
            return Section(note="no adapter")
        return Section(error=show.why)
    listing = run(["bluetoothctl", "devices"], 6)
    items = []
    for mac in re.findall(r"Device ([0-9A-F:]{17})", listing.out):
        info = parsers.bluetoothctl_info(run(["bluetoothctl", "info", mac], 6).out)
        if info and (info["paired"] or info["connected"]):
            items.append(info)
    return Section(items, note="on" if "Powered: yes" in show.out else "off")


# ── Keyboards and mice ──────────────────────────────────────────────────────

_WIN_INPUT = r"""
$ErrorActionPreference='Stop'
$rows = foreach ($d in (Get-PnpDevice -PresentOnly | Where-Object { $_.Class -in 'Keyboard','Mouse' })) {
  $bus = ''
  try {
    $id = $d.InstanceId
    foreach ($n in 1..3) {
      $p = (Get-PnpDeviceProperty -InstanceId $id -KeyName 'DEVPKEY_Device_Parent').Data
      if (-not $p) { break }
      $b = (Get-PnpDeviceProperty -InstanceId $p -KeyName 'DEVPKEY_Device_BusReportedDeviceDesc').Data
      if ($b) { $bus = $b; break }
      $id = $p
    }
  } catch {}
  @{ id = $d.InstanceId; name = $d.FriendlyName; vendor = $d.Manufacturer; cls = [string]$d.Class; bus_name = $bus }
}
ConvertTo-Json -Compress -InputObject @($rows)
"""


def input_devices() -> Section:
    if MAC:
        r = run(["hidutil", "list", "--ndjson"])
        if not r.ok:
            return Section(error=r.why)
        rows = []
        for line in r.out.splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return Section(parsers.mac_hid(rows))
    if WIN:
        rows, err = ps_json(_WIN_INPUT, 40)
        return Section(parsers.win_input(rows), error=err)
    try:
        text = Path("/proc/bus/input/devices").read_text(errors="replace")
    except OSError as e:
        return Section(error=str(e))
    return Section(parsers.linux_input(text))


def _role(section: Section, role: str) -> Section:
    return Section([i for i in section.items if role in i["roles"]],
                   section.error, section.note)


def keyboards() -> Section:
    return _role(input_devices(), "keyboard")


def mice() -> Section:
    return _role(input_devices(), "mouse")


# ── Phones: USB, adb and Bluetooth merged ───────────────────────────────────

def merge_phones(usb_s: Section, bt_s: Section, adb: list[dict]) -> Section:
    by_serial = {a.get("hardware") or a["serial"]: a for a in adb}
    items, used = [], set()
    for d in usb_s.items:
        if d["kind"] != "phone":
            continue
        a = by_serial.get(d["serial"])
        if a:
            used.add(a["serial"])
        items.append({
            "name": (a or {}).get("model") or d["name"], "vendor": d["vendor"],
            "via": "USB, controlled over Wi-Fi" if a and a.get("wifi") else "USB",
            "serial": d["serial"],
            "control": (a or {}).get("state") or "not authorised for control"})
    for a in adb:
        if a["serial"] not in used and not a["serial"].startswith("emulator-"):
            items.append({"name": a.get("model") or a["serial"], "vendor": "",
                          "via": "Wi-Fi (adb)" if a.get("wifi") or ":" in a["serial"] else "USB",
                          "serial": a["serial"], "control": a["state"]})
    for b in bt_s.items:
        if b["kind"] == "phone":
            items.append({"name": b["name"], "vendor": "", "via": "Bluetooth",
                          "serial": b["address"], "connected": b["connected"],
                          "control": "connected" if b["connected"] else "paired only"})
    errors = [f"USB: {usb_s.error}" if usb_s.error else "",
              f"Bluetooth: {bt_s.error}" if bt_s.error else ""]
    return Section(items, "; ".join(e for e in errors if e),
                   f"Bluetooth is {bt_s.note}" if bt_s.note else "")


def phones() -> Section:
    from core.pc import android
    with ThreadPoolExecutor(3) as pool:
        u, b, a = pool.submit(usb), pool.submit(bluetooth), pool.submit(android.devices)
        return merge_phones(u.result(), b.result(), a.result())


# ── Audio, camera, printer ──────────────────────────────────────────────────

def audio() -> Section:
    from core.pc import audio as a
    try:
        return a.read()
    except Exception as e:
        return Section(error=f"{type(e).__name__}: {e}")


def cameras() -> Section:
    if MAC:
        r = run(["system_profiler", "SPCameraDataType", "-json"], 20)
        if not r.ok:
            return Section(error=r.why)
        return Section([{"name": c.get("_name", "camera")}
                        for c in json.loads(r.out).get("SPCameraDataType", [])])
    if WIN:
        rows, err = ps_json(
            "$r = Get-PnpDevice -PresentOnly | Where-Object { $_.Class -in 'Camera','Image' } |"
            " Select-Object @{n='name';e={$_.FriendlyName}};"
            "ConvertTo-Json -Compress -InputObject @($r)")
        return Section(rows, error=err)
    names = {_read(v / "name") for v in (SYS / "class/video4linux").glob("video*")}
    return Section([{"name": n} for n in sorted(names) if n])


def printers() -> Section:
    if WIN:
        rows, err = ps_json(
            "$r = Get-Printer | Select-Object @{n='name';e={$_.Name}},"
            "@{n='status';e={[string]$_.PrinterStatus}};"
            "ConvertTo-Json -Compress -InputObject @($r)")
        return Section(rows, error=err)
    r = run(["lpstat", "-p"], 8)
    if r.rc == 127:
        return Section(error=r.why)
    return Section([{"name": m.group(1), "status": m.group(2).strip(" .")}
                    for m in re.finditer(r"^printer (\S+) (.*)$", r.out, re.M)])


# ── Network, storage, power, system ─────────────────────────────────────────

def network() -> Section:
    import socket

    import psutil
    items = []
    stats = psutil.net_if_stats()
    wifi_ports = _mac_ports() if MAC else {}
    for name, addrs in psutil.net_if_addrs().items():
        ip = next((a.address for a in addrs if a.family == socket.AF_INET), "")
        if not ip or ip.startswith("127.") or not stats.get(name) or not stats[name].isup:
            continue
        items.append({"name": wifi_ports.get(name, name), "interface": name, "ip": ip,
                      "speed": f"{stats[name].speed} Mb/s" if stats[name].speed else ""})
    from core.pc import system
    return Section(items, note=system.wifi_status())


def _mac_ports() -> dict:
    r = run(["networksetup", "-listallhardwareports"])
    return dict((dev, port) for port, dev in re.findall(
        r"Hardware Port: (.+)\nDevice: (\S+)", r.out))


def storage() -> Section:
    import psutil
    items, seen = [], set()
    skip = ("/System/Volumes", "/private/var", "/snap", "/boot", "/run", "/dev",
            "/proc", "/sys", "/etc", "/Library/Developer")
    for p in psutil.disk_partitions(all=False):
        if p.device in seen or p.mountpoint.startswith(skip) and \
                not p.mountpoint.startswith("/run/media/"):
            continue
        if not p.fstype or "cdrom" in p.opts:
            continue
        try:
            u = psutil.disk_usage(p.mountpoint)
        except OSError:
            continue
        seen.add(p.device)
        items.append({"name": p.mountpoint, "device": p.device,
                      "total_gb": round(u.total / 1e9, 1),
                      "free_gb": round(u.free / 1e9, 1),
                      "used_percent": u.percent,
                      "removable": p.mountpoint.startswith(("/Volumes/", "/media/", "/run/media/"))
                      or "removable" in p.opts})
    return Section(items)


def battery() -> Section:
    import psutil
    b = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    if b is None:
        return Section(note="no battery (desktop computer)")
    return Section([{"name": "battery", "percent": round(b.percent),
                     "charging": bool(b.power_plugged)}])


def system() -> Section:
    import psutil
    model = cpu = ""
    if MAC:
        model = run(["sysctl", "-n", "hw.model"]).out.strip()
        cpu = run(["sysctl", "-n", "machdep.cpu.brand_string"]).out.strip()
        name = f"macOS {platform.mac_ver()[0]}"
    elif WIN:
        rows, _ = ps_json(
            "$c=Get-CimInstance Win32_ComputerSystem; $p=Get-CimInstance Win32_Processor |"
            " Select-Object -First 1; $o=Get-CimInstance Win32_OperatingSystem;"
            "ConvertTo-Json -Compress -InputObject @(@{model=\"$($c.Manufacturer) $($c.Model)\";"
            "cpu=$p.Name;os=$o.Caption})")
        row = rows[0] if rows else {}
        model, cpu = row.get("model", ""), row.get("cpu", "")
        name = row.get("os") or f"Windows {platform.release()}"
    else:
        model = _read(SYS / "class/dmi/id/product_name")
        m = re.search(r"model name\s*: (.+)", _read(Path("/proc/cpuinfo")))
        cpu = m.group(1) if m else platform.machine()
        m = re.search(r'PRETTY_NAME="(.+)"', _read(Path("/etc/os-release")))
        name = m.group(1) if m else "Linux"
    mem = psutil.virtual_memory()
    up = int(time.time() - psutil.boot_time())
    return Section([{
        "name": platform.node(), "os": name, "model": model, "cpu": cpu,
        "cores": os.cpu_count(), "ram_gb": round(mem.total / 1024 ** 3),
        "ram_used_percent": mem.percent, "cpu_percent": psutil.cpu_percent(0.2),
        "uptime": f"{up // 86400}d {up % 86400 // 3600}h {up % 3600 // 60}m"}])


READERS = {
    "displays": displays, "phones": phones, "keyboards": keyboards, "mice": mice,
    "usb": usb, "bluetooth": bluetooth, "audio": audio, "cameras": cameras,
    "printers": printers, "network": network, "storage": storage,
    "battery": battery, "system": system,
}


def read_many(names) -> dict[str, Section]:
    """Several sections at once. A reader that raises becomes an error."""
    def one(n):
        try:
            return READERS[n]()
        except Exception as e:
            return Section(error=f"{type(e).__name__}: {e}")
    names = [n for n in names if n in READERS]
    with ThreadPoolExecutor(6) as pool:
        return dict(zip(names, pool.map(one, names)))


# ── Wording ─────────────────────────────────────────────────────────────────

def _line(section: str, i: dict) -> str:
    if section == "displays":
        bits = [f"{i['width']}x{i['height']}"]
        if i.get("hz"):
            bits.append(f"{i['hz']:g}Hz")
        bits += [w for w, on in (("main", i.get("main")), ("built-in", i.get("built_in")),
                                 ("mirrored", i.get("mirrored"))) if on]
        if i.get("inches"):
            bits.append(f"{i['inches']} inch")
        if i.get("position"):
            bits.append(i["position"])
        return f"#{i['index']} {i['name']} ({', '.join(bits)})"
    if section == "phones":
        maker = f"{i['vendor']} " if i.get("vendor") and \
            i["vendor"].lower() not in i["name"].lower() else ""
        return f"{maker}{i['name']} via {i['via']} [{i['control']}]"
    if section in ("keyboards", "mice"):
        maker = f"{i['vendor']} " if i.get("vendor") else ""
        how = "wireless, through a USB receiver" if i["wireless_receiver"] else \
            "built-in" if i["built_in"] else i["connection"]
        return f"{maker}{i['name']} ({how})"
    if section == "usb":
        maker = f"{i['vendor']} " if i["vendor"] and \
            i["vendor"].lower() not in i["name"].lower() else ""
        return f"{maker}{i['name']} ({i['kind']})"
    if section == "bluetooth":
        batt = f", battery {i['battery']}" if i.get("battery") else ""
        return (f"{i['name']} ({i['kind']}, "
                f"{'connected' if i['connected'] else 'paired, not connected'}{batt})")
    if section == "audio":
        tag = " [in use]" if i.get("default") else ""
        return f"{i['kind']}: {i['name']}{tag}"
    if section == "storage":
        return (f"{i['name']}: {i['free_gb']} GB free of {i['total_gb']} GB"
                f"{' (removable)' if i['removable'] else ''}")
    if section == "network":
        return f"{i['name']} {i['ip']}"
    if section == "battery":
        return f"{i['percent']}%, {'plugged in' if i['charging'] else 'on battery'}"
    if section == "system":
        return (f"{i['name']}: {i['os']}, {i['model']}, {i['cpu']}, {i['cores']} cores, "
                f"{i['ram_gb']} GB RAM ({i['ram_used_percent']}% used), "
                f"CPU {i['cpu_percent']}%, up {i['uptime']}")
    return str(i.get("name")) + (f" ({i['status']})" if i.get("status") else "")


def describe(section: str, s: Section) -> str:
    title = {"usb": "USB devices"}.get(section, section.capitalize())
    if s.error and not s.items:
        return (f"{title}: COULD NOT READ ({s.error}). "
                "The number is unknown; do not report zero.")
    if section in ("system", "battery") and s.items:
        return f"{title}: {_line(section, s.items[0])}"
    note = f" [{s.note}]" if s.note else ""
    if section == "bluetooth" and s.note:
        note = f" [Bluetooth is {s.note}]"
    if not s.items:
        return f"{title}: 0{note}"
    body = "; ".join(_line(section, i) for i in s.items)
    partial = f" (partly unreadable: {s.error})" if s.error else ""
    extra = ""
    if section in ("keyboards", "mice") and any(i["wireless_receiver"] for i in s.items):
        extra = (" Note: a wireless receiver hides the exact model, and shows a "
                 "keyboard and a mouse even if only one is paired.")
    if section == "phones":
        extra = " Phones that are only charging, with no data link, cannot be seen."
    return f"{title}: {len(s.items)}{note} - {body}{partial}.{extra}"


def report(names=None) -> str:
    names = list(names or READERS)
    return "\n".join(describe(n, s) for n, s in read_many(names).items())


__all__ = ["READERS", "read_many", "report", "describe", "OS", "LINUX"]
