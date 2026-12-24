"""Turn operating-system output into plain dicts. Pure, tested with fixtures."""
from __future__ import annotations

import plistlib
import re

from core.pc.classify import bluetooth_kind, usb_kind, vendor_name


def usb_item(vid, pid, name, vendor, serial, interfaces, speed="") -> dict:
    name = (name or "").strip()
    vendor = (vendor or "").strip() or vendor_name(vid)
    return {"name": name or vendor or f"USB device {vid:04x}:{pid:04x}",
            "vendor": vendor, "serial": (serial or "").strip(),
            "id": f"{vid:04x}:{pid:04x}", "speed": speed,
            "kind": usb_kind(vid, pid, f"{vendor} {name}", interfaces)}


# ── macOS ───────────────────────────────────────────────────────────────────

def mac_usb(device_plist: bytes, interface_plist: bytes = b"") -> list[dict]:
    """`ioreg -a -p IOUSB -l` plus `ioreg -a -r -c IOUSBHostInterface -d1`."""
    interfaces: dict = {}
    if interface_plist.strip():
        for i in plistlib.loads(interface_plist):
            interfaces.setdefault(i.get("locationID"), set()).add(
                (i.get("bInterfaceClass", 0), i.get("bInterfaceSubClass", 0),
                 i.get("bInterfaceProtocol", 0)))
    found: list[dict] = []

    def walk(node):
        if isinstance(node, list):
            for child in node:
                walk(child)
            return
        if node.get("idVendor") is not None and node.get("idProduct") is not None:
            ifs = set(interfaces.get(node.get("locationID"), ()))
            if node.get("bDeviceClass") == 9:
                ifs.add((9, 0, 0))
            mbps = (node.get("UsbLinkSpeed") or 0) / 1e6
            found.append(usb_item(
                node["idVendor"], node["idProduct"],
                node.get("USB Product Name") or node.get("kUSBProductString"),
                node.get("USB Vendor Name") or node.get("kUSBVendorString"),
                node.get("USB Serial Number") or node.get("kUSBSerialNumberString"),
                ifs, f"{mbps:g} Mb/s" if mbps else ""))
        walk(node.get("IORegistryEntryChildren", []))

    if device_plist.strip():
        walk(plistlib.loads(device_plist))
    return found


def mac_bluetooth(data: dict) -> tuple[bool | None, list[dict]]:
    """system_profiler SPBluetoothDataType -json -> (powered, devices)."""
    powered, items = None, []
    for block in data.get("SPBluetoothDataType") or []:
        state = (block.get("controller_properties") or {}).get("controller_state")
        if state:
            powered = state.endswith("_on")
        for key, connected in (("device_connected", True),
                               ("device_not_connected", False)):
            for entry in block.get(key) or []:
                for name, p in entry.items():
                    battery = (p.get("device_batteryLevelMain")
                               or p.get("device_batteryLevelLeft") or "")
                    items.append({
                        "name": name, "connected": connected, "paired": True,
                        "address": p.get("device_address", ""),
                        "battery": battery,
                        "kind": bluetooth_kind(p.get("device_minorType", ""), name)})
    return powered, items


def mac_hid(rows: list[dict]) -> list[dict]:
    """Rows of `hidutil list --ndjson` -> one entry per physical device."""
    merged: dict = {}
    for r in rows:
        if r.get("PrimaryUsagePage") != 1 or r.get("PrimaryUsage") not in (2, 6):
            continue
        vid, pid = r.get("VendorID") or 0, r.get("ProductID") or 0
        name = (r.get("Product") or "").strip()
        if not name or (not vid and not r.get("Built-In")):
            continue             # synthetic event sources, not hardware
        key = (vid, pid, r.get("LocationID"))
        item = merged.setdefault(key, {
            "name": name, "vendor": "", "roles": set(),
            "connection": r.get("Transport") or "",
            "built_in": bool(r.get("Built-In"))})
        item["vendor"] = item["vendor"] or (r.get("Manufacturer") or "").strip()
        item["roles"].add("keyboard" if r["PrimaryUsage"] == 6 else "mouse")
    return [_input_item(i) for i in merged.values()]


def _input_item(i: dict) -> dict:
    i["roles"] = sorted(i["roles"])
    i["wireless_receiver"] = "receiver" in i["name"].lower()
    return i


# ── Linux ───────────────────────────────────────────────────────────────────

def linux_input(text: str) -> list[dict]:
    """/proc/bus/input/devices. A keyboard is what has the LED/sysrq/kbd
    handlers and a full key map; power buttons also carry `kbd`."""
    merged: dict = {}
    for block in re.split(r"\n\s*\n", text or ""):
        name = re.search(r'N: Name="(.*)"', block)
        handlers = re.search(r"H: Handlers=(.*)", block)
        bus = re.search(r"I: Bus=(\w+) Vendor=(\w+) Product=(\w+)", block)
        if not (name and handlers and bus):
            continue
        h = handlers.group(1).split()
        ev = re.search(r"B: EV=(\w+)", block)
        evbits = int(ev.group(1), 16) if ev else 0
        roles = set()
        if any(x.startswith("mouse") for x in h):
            roles.add("mouse")
        # EV_REP (0x14) separates a typing keyboard from buttons.
        if "kbd" in h and evbits & (1 << 0x14) and evbits & (1 << 0x11):
            roles.add("keyboard")
        if not roles:
            continue
        busno = bus.group(1)
        if busno == "0006":
            continue                                  # virtual device
        phys = re.search(r"P: Phys=(.*)", block)
        port = (phys.group(1).split("/input")[0] if phys else "") or name.group(1)
        clean = re.sub(r"\s+(Mouse|Keyboard|Consumer Control|System Control)$", "",
                       name.group(1)) if busno == "0003" else name.group(1)
        item = merged.setdefault((bus.group(2), bus.group(3), port), {
            "name": clean, "vendor": "", "roles": set(),
            "connection": {"0003": "USB", "0005": "Bluetooth", "0011": "PS/2",
                           "0018": "I2C"}.get(busno, busno),
            "built_in": busno in ("0011", "0018")})
        item["roles"] |= roles
    return [_input_item(i) for i in merged.values()]


_XR_HEAD = re.compile(
    r"^(\S+) connected (primary )?(?:(\d+)x(\d+)\+(-?\d+)\+(-?\d+))?"
    r"\s*(left|right|inverted|normal)?(?:[^)]*\))?\s*(?:(\d+)mm x (\d+)mm)?")


def xrandr(text: str) -> list[dict]:
    out: list[dict] = []
    current = None
    for line in (text or "").splitlines():
        if line and not line[0].isspace():
            m = _XR_HEAD.match(line)
            current = None
            if not m:
                continue
            g = m.groups()
            current = {
                "id": g[0], "name": g[0], "main": bool(g[1]),
                "active": g[2] is not None,
                "width": int(g[2] or 0), "height": int(g[3] or 0),
                "x": int(g[4] or 0), "y": int(g[5] or 0),
                "rotation": {"left": 90, "inverted": 180, "right": 270}.get(
                    line.split("(")[0].split()[-1] if "(" in line else "", 0),
                "hz": 0.0, "built_in": g[0].lower().startswith(("edp", "lvds", "dsi")),
                "modes": []}
            out.append(current)
            continue
        if current is None:
            continue
        m = re.match(r"\s+(\d+)x(\d+)i?\s+(.*)", line)
        if m:
            for rate in re.finditer(r"([\d.]+)(\*?)", m.group(3)):
                if not rate.group(1).strip("."):
                    continue
                hz = float(rate.group(1))
                current["modes"].append((int(m.group(1)), int(m.group(2)), hz))
                if rate.group(2):
                    current["hz"] = hz
    return out


def edid(blob: bytes) -> dict:
    """Name, week, year and size from a monitor's EDID."""
    if len(blob) < 128 or blob[:8] != b"\x00\xff\xff\xff\xff\xff\xff\x00":
        return {}
    code = (blob[8] << 8) | blob[9]
    vendor = "".join(chr(((code >> s) & 31) + 64) for s in (10, 5, 0))
    name = ""
    for off in (54, 72, 90, 108):
        if blob[off:off + 4] == b"\x00\x00\x00\xfc":
            name = blob[off + 5:off + 18].decode("ascii", "ignore").strip()
    return {"name": name or vendor, "vendor": vendor, "week": blob[16],
            "year": 1990 + blob[17], "cm": (blob[21], blob[22]),
            "product": blob[10] | (blob[11] << 8),
            "serial": int.from_bytes(blob[12:16], "little")}


def bluetoothctl_info(text: str) -> dict | None:
    head = re.search(r"Device ([0-9A-F:]{17})", text or "")
    if not head:
        return None

    def get(key):
        m = re.search(rf"^\s*{key}: (.*)$", text, re.M)
        return m.group(1).strip() if m else ""

    battery = re.search(r"Battery Percentage: .*\((\d+)\)", text)
    name = get("Name") or get("Alias") or head.group(1)
    cod = get("Class")
    return {"name": name, "address": head.group(1),
            "connected": get("Connected") == "yes", "paired": get("Paired") == "yes",
            "battery": f"{battery.group(1)}%" if battery else "",
            "kind": bluetooth_kind(get("Icon"), name,
                                   int(cod, 16) if cod.startswith("0x") else 0)}


def pactl_devices(text: str, default: str) -> list[dict]:
    """`pactl list sinks|sources` -> devices; monitors of sinks are dropped."""
    out = []
    for block in re.split(r"\n(?=(?:Sink|Source) #)", text or ""):
        name = re.search(r"^\s*Name: (.+)$", block, re.M)
        desc = re.search(r"^\s*Description: (.+)$", block, re.M)
        if not name or name.group(1).endswith(".monitor"):
            continue
        out.append({"id": name.group(1),
                    "name": desc.group(1) if desc else name.group(1),
                    "default": name.group(1) == default})
    return out


# ── Windows (rows already decoded from JSON) ────────────────────────────────

_WIN_ID = re.compile(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", re.I)


def win_usb(rows: list[dict]) -> list[dict]:
    """Rows: {id, name, vendor, cls}. A phone shows up as one USB device plus
    child functions; children only add evidence to their parent."""
    devices: dict = {}
    evidence: dict = {}
    for r in rows:
        inst = str(r.get("id") or "")
        m = _WIN_ID.search(inst)
        if not m:
            continue
        key = (int(m.group(1), 16), int(m.group(2), 16))
        cls = str(r.get("cls") or "").lower()
        name = str(r.get("name") or "")
        ev = evidence.setdefault(key, set())
        if cls == "wpd":
            ev.add((6, 1, 1))
        if cls == "androidusbdeviceclass" or "adb interface" in name.lower():
            ev.add((0xff, 0x42, 1))
        if "apple mobile device" in name.lower():
            ev.add((0xff, 0xfe, 2))
        for word, tup in (("diskdrive", (8, 6, 80)), ("usbstor", (8, 6, 80)),
                          ("media", (1, 1, 0)), ("camera", (14, 1, 0)),
                          ("image", (14, 1, 0)), ("printer", (7, 1, 2)),
                          ("keyboard", (3, 1, 1)), ("mouse", (3, 1, 2)),
                          ("bluetooth", (0xe0, 1, 1))):
            if cls == word:
                ev.add(tup)
        if inst.upper().startswith("USB\\") and "&MI_" not in inst.upper():
            serial = inst.rsplit("\\", 1)[-1]
            devices[inst] = (key, name, str(r.get("vendor") or ""),
                             "" if "&" in serial else serial, cls)
        elif cls == "wpd" and key not in {d[0] for d in devices.values()}:
            devices.setdefault(inst, (key, name, str(r.get("vendor") or ""), "", cls))
    # The WPD child carries the phone's real name; the parent says "Composite".
    nice = {}
    for r in rows:
        m = _WIN_ID.search(str(r.get("id") or ""))
        if m and str(r.get("cls") or "").lower() == "wpd":
            nice[(int(m.group(1), 16), int(m.group(2), 16))] = r.get("name")
    out = []
    for key, name, vendor, serial, _cls in devices.values():
        label = str(nice.get(key) or name)
        ifs = set(evidence.get(key, ()))
        if "hub" in name.lower():
            ifs.add((9, 0, 0))
        out.append(usb_item(*key, label, vendor, serial, ifs))
    return out


def win_input(rows: list[dict]) -> list[dict]:
    """Rows of class Keyboard/Mouse. One physical USB device often exposes
    several HID collections, so they merge on vendor and product id."""
    merged: dict = {}
    for r in rows:
        inst = str(r.get("id") or "")
        role = {"keyboard": "keyboard", "mouse": "mouse"}.get(
            str(r.get("cls") or "").lower())
        if not role or inst.upper().startswith(("ROOT\\", "TERMINPUT", "RDP")):
            continue
        m = _WIN_ID.search(inst) or re.search(
            r"VID&(?:\w\w\w\w)?(\w{4})_PID&(\w{4})", inst, re.I)
        key = (m.group(1).lower(), m.group(2).lower()) if m else inst
        bluetooth = "{00001124" in inst.lower() or "{00001812" in inst.lower()
        item = merged.setdefault(key, {
            "name": str(r.get("name") or role), "roles": set(),
            "vendor": str(r.get("vendor") or "").strip("()"),
            "connection": "Bluetooth" if bluetooth else "USB" if m else "built-in",
            "built_in": not m and not bluetooth})
        item["roles"].add(role)
        better = str(r.get("bus_name") or "")
        if better and "HID" in item["name"]:
            item["name"] = better
    return [_input_item(i) for i in merged.values()]
