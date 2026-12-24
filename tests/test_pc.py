"""core.pc without any hardware: parsers get output captured from real machines
(serial numbers replaced), and the operator runs against a scripted app."""
import json
import plistlib

import pytest

from core.pc import android, brightness, classify, displays, intent, inventory, parsers
from core.pc import operator as op
from core.pc import skills, ui
from core.pc.host import Outcome, Section, pick


# ── What is a phone? ────────────────────────────────────────────────────────

@pytest.mark.parametrize("vid,pid,name,ifs,kind", [
    (0x04e8, 0x6860, "SAMSUNG_Android", [(6, 1, 1), (2, 2, 1), (10, 0, 0)], "phone"),
    (0x22d9, 0x2769, "realme RMX3710", [(255, 66, 1)], "phone"),
    (0x05ac, 0x12a8, "Apple iPhone", [(6, 1, 1), (255, 254, 2)], "phone"),
    (0x18d1, 0x4ee1, "Google Pixel 9", [(6, 1, 1)], "phone"),
    (0x04e8, 0x61f5, "Samsung Portable SSD T7", [(8, 6, 80)], "storage"),
    (0x04e8, 0x6860, "", [], "phone"),
    (0x05ac, 0x024f, "Apple Magic Keyboard", [(3, 1, 1)], "keyboard"),
    (0x046d, 0xc534, "Logitech USB Receiver", [(3, 1, 1), (3, 1, 2)],
     "keyboard and mouse"),
    (0x04a9, 0x32c1, "Canon Digital Camera", [(6, 1, 1)], "camera"),
    (0x214b, 0x7250, "USB2.0 HUB", [(9, 0, 0)], "hub"),
    (0x001f, 0x0b21, "Generic AB13X USB Audio", [(1, 1, 0), (3, 0, 0)], "audio"),
    (0x2717, 0x5014, "Xiaomi Buds", [(1, 1, 0)], "audio"),
])
def test_usb_kind(vid, pid, name, ifs, kind):
    assert classify.usb_kind(vid, pid, name, ifs) == kind


@pytest.mark.parametrize("minor,name,cod,kind", [
    ("Headphones", "RE-Air2", 0, "headphones"), ("", "Rahim's phone", 0x5a020c, "phone"),
    ("Keyboard", "K380", 0, "keyboard"), ("", "MX", 0x002580, "mouse"),
    ("", "Galaxy S24", 0, "phone"), ("", "Galaxy Watch6", 0, "watch"),
    ("Speaker", "JBL Charge 5", 0, "speaker"), ("", "thing", 0, "unknown")])
def test_bluetooth_kind(minor, name, cod, kind):
    assert classify.bluetooth_kind(minor, name, cod) == kind


# ── macOS ───────────────────────────────────────────────────────────────────

def test_mac_usb_nested_hub_and_interfaces():
    phone = {"idVendor": 0x22d9, "idProduct": 0x2769, "USB Product Name": "RMX3710",
             "USB Vendor Name": "realme", "USB Serial Number": "SER1", "locationID": 7,
             "UsbLinkSpeed": 480000000}
    hub = {"idVendor": 0x214b, "idProduct": 0x7250, "USB Product Name": "USB2.0 HUB",
           "bDeviceClass": 9, "locationID": 5, "IORegistryEntryChildren": [phone]}
    tree = plistlib.dumps({"IORegistryEntryChildren": [
        {"IORegistryEntryName": "controller", "IORegistryEntryChildren": [hub]}]})
    ifs = plistlib.dumps([{"locationID": 7, "bInterfaceClass": 255,
                           "bInterfaceSubClass": 66, "bInterfaceProtocol": 1}])
    got = parsers.mac_usb(tree, ifs)
    assert [(d["name"], d["kind"]) for d in got] == [("USB2.0 HUB", "hub"),
                                                     ("RMX3710", "phone")]
    assert got[1]["serial"] == "SER1" and got[1]["speed"] == "480 Mb/s"
    assert parsers.mac_usb(b"") == []


def test_mac_bluetooth_off_on_and_missing():
    off = {"SPBluetoothDataType": [{"controller_properties": {
        "controller_state": "attrib_off"}}]}
    assert parsers.mac_bluetooth(off) == (False, [])
    on = {"SPBluetoothDataType": [{
        "controller_properties": {"controller_state": "attrib_on"},
        "device_connected": [{"K380": {"device_minorType": "Keyboard",
                                       "device_address": "AA", "device_batteryLevelMain": "80%"}}],
        "device_not_connected": [{"JBL": {"device_minorType": "Speaker"}}]}]}
    powered, items = parsers.mac_bluetooth(on)
    assert powered and [(i["kind"], i["connected"]) for i in items] == [
        ("keyboard", True), ("speaker", False)]
    assert parsers.mac_bluetooth({"SPBluetoothDataType": []}) == (None, [])


def test_mac_hid_merges_receiver_and_drops_sensors():
    base = {"Product": "USB Receiver", "VendorID": 1133, "ProductID": 50484,
            "LocationID": 9, "Transport": "USB", "PrimaryUsagePage": 1}
    rows = [{**base, "PrimaryUsage": 6}, {**base, "PrimaryUsage": 2, "Manufacturer": "Logitech"},
            {"Product": "PMU tdie8", "PrimaryUsagePage": 65280, "PrimaryUsage": 5,
             "VendorID": 0, "ProductID": 0}]
    (got,) = parsers.mac_hid(rows)
    assert got["roles"] == ["keyboard", "mouse"] and got["wireless_receiver"]
    assert got["vendor"] == "Logitech"


# ── Linux ───────────────────────────────────────────────────────────────────

_XRANDR = """Screen 0: minimum 320 x 200, current 3840 x 1080, maximum 16384 x 16384
eDP-1 connected primary 1920x1080+0+0 (normal left inverted right x axis y axis) 344mm x 194mm
   1920x1080     60.05*+  59.93    40.04
   1280x720      60.00
HDMI-1 connected 1920x1080+1920+0 (normal left inverted right x axis y axis) 527mm x 296mm
   1920x1080     60.00 +  74.97*
DP-1 disconnected (normal left inverted right x axis y axis)
DP-2 connected (normal left inverted right x axis y axis)
   2560x1440     59.95 +
"""


def test_xrandr():
    a, b, c = parsers.xrandr(_XRANDR)
    assert a["main"] and a["built_in"] and a["hz"] == 60.05
    assert (b["x"], b["hz"], b["main"]) == (1920, 74.97, False)
    assert not c["active"] and (2560, 1440, 59.95) in c["modes"]


def test_linux_input_ignores_buttons_and_virtual_devices():
    text = '''I: Bus=0011 Vendor=0001 Product=0001 Version=ab41
N: Name="AT Translated Set 2 keyboard"
P: Phys=isa0060/serio0/input0
H: Handlers=sysrq kbd event3 leds
B: EV=120013

I: Bus=0019 Vendor=0000 Product=0001 Version=0000
N: Name="Power Button"
P: Phys=PNP0C0C/button/input0
H: Handlers=kbd event0
B: EV=3

I: Bus=0003 Vendor=046d Product=c52b Version=0111
N: Name="Logitech USB Receiver"
P: Phys=usb-0000:00:14.0-2/input0
H: Handlers=sysrq kbd leds event5
B: EV=120013

I: Bus=0003 Vendor=046d Product=c52b Version=0111
N: Name="Logitech USB Receiver Mouse"
P: Phys=usb-0000:00:14.0-2/input1
H: Handlers=mouse0 event6
B: EV=17

I: Bus=0006 Vendor=0000 Product=0000 Version=0000
N: Name="py-evdev-uinput"
P: Phys=py
H: Handlers=sysrq kbd event9
B: EV=120013
'''
    got = parsers.linux_input(text)
    assert [(g["name"], g["roles"]) for g in got] == [
        ("AT Translated Set 2 keyboard", ["keyboard"]),
        ("Logitech USB Receiver", ["keyboard", "mouse"])]
    assert got[0]["built_in"] and got[1]["wireless_receiver"]


def test_linux_usb_from_sysfs(tmp_path):
    def dev(name, **files):
        d = tmp_path / name
        d.mkdir()
        for k, v in files.items():
            (d / k).write_text(v + "\n")
    dev("usb1", idVendor="1d6b", idProduct="0002", product="xHCI Host Controller")
    dev("1-2", idVendor="04e8", idProduct="6860", product="SAMSUNG_Android",
        manufacturer="SAMSUNG", serial="S1", speed="480")
    dev("1-2:1.0", bInterfaceClass="06", bInterfaceSubClass="01", bInterfaceProtocol="01")
    got = inventory.linux_usb(tmp_path)
    assert [(i["name"], i["kind"], i["serial"]) for i in got.items] == [
        ("SAMSUNG_Android", "phone", "S1")]
    assert inventory.linux_usb(tmp_path / "nope").error


def test_bluetoothctl_and_pactl():
    got = parsers.bluetoothctl_info(
        "Device AA:BB:CC:DD:EE:FF (public)\n\tName: Pixel 9\n\tClass: 0x005a020c\n"
        "\tIcon: phone\n\tPaired: yes\n\tConnected: yes\n\tBattery Percentage: 0x4b (75)\n")
    assert (got["kind"], got["connected"], got["battery"]) == ("phone", True, "75%")
    assert parsers.bluetoothctl_info("nothing") is None
    text = ("Sink #1\n\tName: alsa.hdmi\n\tDescription: HDMI\nSink #2\n\tName: alsa.usb\n"
            "\tDescription: USB Audio\nSource #3\n\tName: alsa.usb.monitor\n\tDescription: M\n")
    assert [(d["name"], d["default"]) for d in parsers.pactl_devices(text, "alsa.usb")] == [
        ("HDMI", False), ("USB Audio", True)]


def test_wayland_readers_and_drm(tmp_path):
    (w,) = displays.parse_wlr([{"name": "DP-1", "model": "GW2283", "enabled": True,
                                "scale": 1, "position": {"x": 0, "y": 0}, "modes": [
        {"width": 1920, "height": 1080, "refresh": 60.0, "current": True}]}])
    assert (w["name"], w["width"], w["hz"]) == ("GW2283", 1920, 60.0)
    (k,) = displays.parse_kscreen({"outputs": [
        {"name": "HDMI-A-1", "connected": True, "enabled": True, "priority": 1,
         "currentModeId": "1", "pos": {"x": 0, "y": 0}, "modes": [
             {"id": "1", "size": {"width": 2560, "height": 1440}, "refreshRate": 74.9}]},
        {"name": "DP-9", "connected": False}]})
    assert k["main"] and k["height"] == 1440
    port = tmp_path / "card1-HDMI-A-1"
    port.mkdir()
    (port / "status").write_text("connected\n")
    (port / "modes").write_text("1920x1080\n1280x720\n")
    (port / "edid").write_bytes(_edid())
    (d,) = displays.drm(tmp_path)
    assert (d["name"], d["width"], d["inches"]) == ("BenQ GW2283", 1920, 21.7)


def _edid():
    b = bytearray(128)
    b[:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
    b[8:12] = bytes.fromhex("09d1e978")
    b[16], b[17], b[21], b[22] = 29, 34, 48, 27
    b[54:72] = b"\x00\x00\x00\xfc\x00BenQ GW2283\n "
    return bytes(b)


def test_edid():
    e = parsers.edid(_edid())
    assert (e["vendor"], e["product"], e["week"], e["year"]) == ("BNQ", 0x78e9, 29, 2024)
    assert parsers.edid(b"junk") == {}


# ── Windows ─────────────────────────────────────────────────────────────────

def test_win_usb_composite_phone_is_one_device():
    v = r"USB\VID_04E8&PID_6860"
    rows = [
        {"id": v + r"\R9ABC", "name": "SAMSUNG Mobile USB Composite Device",
         "vendor": "SAMSUNG", "cls": "USB"},
        {"id": v + r"&MI_00\6&1&0&0000", "name": "Galaxy S24", "vendor": "Samsung",
         "cls": "WPD"},
        {"id": r"USB\VID_046D&PID_C534\5&2", "name": "USB Composite Device",
         "vendor": "(Standard USB Host Controller)", "cls": "USB"},
        {"id": r"HID\VID_046D&PID_C534&MI_00\7&1", "name": "HID Keyboard Device",
         "vendor": "(Standard keyboards)", "cls": "Keyboard"}]
    got = parsers.win_usb(rows)
    assert [(d["name"], d["kind"], d["serial"]) for d in got] == [
        ("Galaxy S24", "phone", "R9ABC"), ("USB Composite Device", "keyboard", "")]


def test_win_input_merges_collections():
    rows = [
        {"id": r"HID\VID_046D&PID_C534&MI_00\7&1", "name": "HID Keyboard Device",
         "vendor": "x", "cls": "Keyboard", "bus_name": "USB Receiver"},
        {"id": r"HID\VID_046D&PID_C534&MI_01&COL01\7&2", "name": "HID-compliant mouse",
         "vendor": "x", "cls": "Mouse", "bus_name": "USB Receiver"},
        {"id": r"ACPI\LEN0071\4&1", "name": "Standard PS/2 Keyboard", "vendor": "(Standard)",
         "cls": "Keyboard"},
        {"id": r"ROOT\RDP_KBD\0000", "name": "Remote Desktop Keyboard", "cls": "Keyboard"}]
    got = parsers.win_input(rows)
    assert [(g["name"], g["roles"], g["built_in"]) for g in got] == [
        ("USB Receiver", ["keyboard", "mouse"], False),
        ("Standard PS/2 Keyboard", ["keyboard"], True)]


def test_win_monitor_names_match_across_apis():
    assert displays._monitor_key(r"\\?\DISPLAY#BNQ78E9#4&1a&0&UID2#{e6f0}") == \
        displays._monitor_key(r"DISPLAY\BNQ78E9\4&1a&0&UID2_0") != ""


# ── Shared logic ────────────────────────────────────────────────────────────

def test_a_failed_read_is_never_zero():
    text = inventory.describe("phones", Section(error="timed out"))
    assert "COULD NOT READ" in text and "do not report zero" in text
    assert inventory.describe("phones", Section()).startswith("Phones: 0")


def test_phones_merge_usb_adb_bluetooth():
    usb = Section([{"name": "RMX3710", "vendor": "realme", "serial": "S1", "kind": "phone"},
                   {"name": "SAMSUNG_Android", "vendor": "SAMSUNG", "serial": "S2",
                    "kind": "phone"},
                   {"name": "HUB", "vendor": "", "serial": "", "kind": "hub"}])
    bt = Section([{"name": "iPhone", "address": "AA", "kind": "phone", "connected": False}],
                 note="on")
    adb = android.parse_devices(
        "List of devices attached\nS1  device usb:1 model:RMX3710\n"
        "192.168.0.5:5555 device model:Pixel_9\n")
    got = inventory.merge_phones(usb, bt, adb).items
    assert [(p["name"], p["via"], p["control"]) for p in got] == [
        ("RMX3710", "USB", "ready to control"),
        ("SAMSUNG_Android", "USB", "not authorised for control"),
        ("Pixel 9", "Wi-Fi (adb)", "ready to control"),
        ("iPhone", "Bluetooth", "paired only")]


def test_one_phone_on_cable_and_wifi_is_one_phone():
    adb = android.one_each(android.parse_devices(
        "List of devices attached\nR9Z unauthorized usb:1\n"
        "adb-R9Z-vZzahN._adb-tls-connect._tcp device model:SM_M145F\n"))
    usb = Section([{"name": "SAMSUNG_Android", "vendor": "SAMSUNG", "serial": "R9Z",
                    "kind": "phone"}])
    got = inventory.merge_phones(usb, Section(), adb).items
    assert [(p["name"], p["via"], p["control"]) for p in got] == [
        ("SM M145F", "USB, controlled over Wi-Fi", "ready to control")]
    both = android.one_each(android.parse_devices(
        "x\nR9Z device usb:1 model:A\nadb-R9Z-v._adb-tls-connect._tcp device model:A\n"))
    assert [d["serial"] for d in both] == ["R9Z"]


def test_display_numbering_and_position():
    s = displays._finish([
        {"id": 2, "name": "B", "x": -1920, "y": 0, "width": 1920, "height": 1080, "main": False},
        {"id": 1, "name": "A", "x": 0, "y": 0, "width": 1920, "height": 1080, "main": True}])
    assert [(d["index"], d["id"], d.get("position")) for d in s] == [
        (1, 1, None), (2, 2, "left of main")]
    modes = [(1920, 1080, 60.0, "a"), (1920, 1080, 75.0, "b"), (1280, 720, 60.0, "c")]
    assert displays.choose(modes, 1920, 1080)[3] == "b"
    assert displays.choose(modes, 1920, 1080, 60)[3] == "a"
    assert displays.choose(modes, 3840, 2160) is None


def test_ddc_packets_and_null_reply():
    assert brightness.ddc_get_packet(0x10) == bytes([0x82, 0x01, 0x10, 0xFD])
    body = bytes([0x6E, 0x88, 0x02, 0x00, 0x10, 0x00, 0x00, 0x64, 0x00, 0x32])
    ck = 0x50
    for b in body:
        ck ^= b
    assert brightness.ddc_parse(body + bytes([ck, 0]), 0x10) == (50, 100)
    assert brightness.ddc_parse(body + bytes([ck ^ 1, 0]), 0x10) is None
    assert brightness.ddc_parse(bytes.fromhex("6e80be6e80be6e80be6e80be"), 0x10) is None


def test_pick_refuses_to_guess():
    items = [{"index": 1, "name": "BenQ"}, {"index": 2, "name": "BenQ"},
             {"index": 3, "name": "USB Audio"}]
    assert pick(items, "benq", "name") is None
    assert pick(items, "2", "name")["index"] == 2
    assert pick(items, "audio", "name")["index"] == 3


def test_outcome_wording_feeds_the_verify_gate():
    from core.verify_gate import classify_result
    ok = lambda o: classify_result(str(o), "pc_control", {"action": "x"})["done_allowed"]  # noqa: E731
    assert ok(Outcome(True, "volume is 30%", True))
    assert not ok(Outcome(True, "asked"))
    assert not ok(Outcome(False, "nope"))
    assert not ok("[CONFIRMATION_PENDING] waiting")


# ── Language ────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("text,section", [
    ("amar pc te koyta display ache", "displays"),
    ("আমার কয়টা মনিটর কানেক্টেড আছে?", "displays"),
    ("how many phones are connected via usb or bluetooth", "phones"),
    ("amar keyboard ar mouse ki", "keyboards,mice"),
    ("amar phone er battery koto", "phone_details")])
def test_hardware_questions(text, section):
    from core.fast_intent import fast_plan
    assert intent.parse(text) == ("pc_info", {"section": section})
    assert fast_plan(text)[0]["tool"] == "pc_info"


@pytest.mark.parametrize("text", [
    "iphone 17 er price koto", "best gaming monitor ki", "rahim er phone number koto",
    "youtube e mouse er video chalao", "screen e ki ache", "monitor kinbo koto taka lagbe",
    "Tesla share price koto", "don't turn bluetooth off", "amar mone valo nai",
    "chrome kholo tarpor second monitor e niye jao"])
def test_not_a_hardware_question(text):
    assert intent.parse(text) is None


@pytest.mark.parametrize("text,args", [
    ("সেকেন্ড মনিটরের ব্রাইটনেস ৪০ করো",
     {"action": "brightness", "value": "40", "display": "2"}),
    ("ক্রোমটা দ্বিতীয় মনিটরে নিয়ে যাও",
     {"action": "move_window", "target": "chrome", "display": "2"}),
    ("move slack to the second monitor",
     {"action": "move_window", "target": "slack", "display": "2"}),
    ("bluetooth off koro", {"action": "bluetooth", "value": "off"})])
def test_settings(text, args):
    assert intent.parse(text) == ("pc_control", args)


# ── The operator, against a scripted app ────────────────────────────────────

class FakeApp:
    """A calculator-like app whose list numbers differ from its key labels."""

    def __init__(self):
        self.shown, self.pressed = "0", []

    def nodes(self):
        rows = [("text", self.shown), ("button", "8"), ("button", "9"), ("button", "Clear"),
                ("button", "Send"), ("text field", "Name")]
        return [{"i": n, "role": r, "name": t, "value": "", "secret": False,
                 "selected": False, "enabled": True, "x": 0, "y": 0, "w": 9, "h": 9,
                 "pid": 1, "ref": None} for n, (r, t) in enumerate(rows, 1)]

    def press(self, target, *a, **k):
        node, err = ui.find_node(target)
        if not node:
            return Outcome(False, err)
        self.pressed.append(node["name"])
        self.shown = "" if node["name"] == "Clear" else self.shown.lstrip("0") + node["name"]
        return Outcome(True, f"pressed {node['name']}", True)


@pytest.fixture
def app(monkeypatch, tmp_path):
    fake = FakeApp()

    def snapshot(_name="", limit=400):
        ui._snap.update(pid=1, app="Fake", nodes=fake.nodes())
        return ui._snap["nodes"], ""

    class Backend:
        apps = staticmethod(lambda: [{"name": "Fake", "pid": 1, "front": True}])
        capture = staticmethod(lambda pid: None)
    monkeypatch.setattr(ui, "snapshot", snapshot)
    monkeypatch.setattr(ui, "press", fake.press)
    monkeypatch.setattr(ui, "backend", lambda: Backend)
    monkeypatch.setattr(skills, "PATH", tmp_path / "skills.json")
    monkeypatch.setattr(op.killswitch, "is_active", lambda: False)
    return fake


def _go(goal, replies, judge=lambda *a: (True, "")):
    script = iter(replies)
    return op.start(goal, "Fake", wait=20, decide=lambda *a: next(script), judge=judge)


def _press(n, name=""):
    return {"do": "press", "target": n, "name": name}


DONE = {"do": "done", "result": "shows 98", "evidence": "98"}


def test_operator_uses_list_numbers_not_labels(app):
    out = _go("make it show 98", [{"steps": [_press(3), _press(2)]}, DONE])
    assert app.pressed == ["9", "8"] and out.startswith("Verified:")


def test_operator_trusts_the_name_when_number_disagrees(app):
    _go("make it show 9", [{"steps": [_press(2, "9")]}, {**DONE, "evidence": "9"}])
    assert app.pressed == ["9"]


def test_operator_learns_then_replays_without_a_model(app):
    _go("make it show 98", [{"steps": [_press(3), _press(2)]}, DONE])
    app.shown, app.pressed = "0", []
    out = _go("Make it show 98!", [])
    assert app.pressed == ["9", "8"] and "no model call" in out


def test_a_sum_from_the_goal_is_remembered_but_other_text_is_not(app):
    skills.learn("work out 137 times 24", "Calc", [{"do": "keypad", "text": "137*24="}], "3,288")
    assert skills.exact("work out 137 times 24")["steps"][0]["text"] == "137*24="
    skills.learn("call the bank", "Phone", [{"do": "keypad", "text": "9912"}], "x")
    assert skills.exact("call the bank") is None and "9912" not in skills.PATH.read_text()


def test_operator_does_not_give_up_before_trying(app):
    out = _go("make it show 9", [{"do": "stuck", "result": "no app"}, _press(3),
                                 {**DONE, "evidence": "9"}])
    assert out.startswith("Verified:")
    out = _go("another thing", [{"do": "stuck", "result": "the PIN"}] * 2)
    assert "the PIN" in out


def test_json_followed_by_talk_is_read():
    from core.gemini import loads_loose
    assert loads_loose('{"a": {"b": 1}} {"c": 2}') == {"a": {"b": 1}}


def test_replay_needs_proof_that_was_not_there_before(app, monkeypatch):
    _go("make it show 98", [{"steps": [_press(4), _press(3), _press(2)]}, DONE])
    out = _go("make it show 98", [])                         # Clear removes the old 98 first
    assert "no model call" in out and app.pressed == ["Clear", "9", "8"] * 2
    recipe = {"app": "Fake", "evidence": "98", "steps": [{"do": "press", "target": "8"}]}
    rows = app.nodes
    monkeypatch.setattr(app, "nodes", lambda: [
        {**n, "role": "switch" if n["name"] == "8" else n["role"]} for n in rows()])
    app.pressed = []
    assert not op._replay(op._Run("x", "Fake", None, None), recipe) and app.pressed == []


def test_operator_rejects_missing_evidence_and_a_wrong_result(app):
    verdicts = iter([(False, "it shows 9, not 98"), (True, "")])
    out = _go("make it show 98", [
        DONE, _press(3), {**DONE, "evidence": "9"}, _press(2), DONE],
        judge=lambda *a: next(verdicts))
    assert out.startswith("Verified:")
    assert sum("REJECTED" in h for h in op._current.history) == 2
    assert skills.exact("make it show 98") is None          # a messy run is only a hint
    assert skills.similar("make it show 98")


def test_operator_without_a_second_opinion_stays_unverified(app):
    out = _go("make it show 9", [_press(3), {**DONE, "evidence": "9"}],
              judge=lambda *a: (None, "offline"))
    assert out.startswith("Requested, NOT verified:") and skills.load() == []


def test_operator_stops_before_sending_and_resumes_after_yes(app, monkeypatch):
    asked = {}

    def request(key, title, detail, run):
        asked.update(title=title, run=run)
        return "[CONFIRMATION_PENDING] ..."
    monkeypatch.setattr(op.confirm, "request", request)
    out = _go("send it", [_press(5), {**DONE, "evidence": "Send"}])
    assert out.startswith("WAITING") and app.pressed == [] and "Send" in asked["title"]
    assert asked["run"]().startswith("Verified:") and app.pressed == ["Send"]


def test_operator_refuses_risk_without_a_confirmation_window(app, monkeypatch):
    monkeypatch.setattr(op.confirm, "request", lambda **k: "I cannot confirm")
    out = _go("send it", [_press(5)])
    assert app.pressed == [] and out.startswith("Failed")


def test_operator_gives_up_when_nothing_changes(app, monkeypatch):
    monkeypatch.setattr(ui, "press", lambda *a, **k: Outcome(True, "pressed"))
    out = _go("press 9 forever", [_press(3)] * 20)
    assert "no effect" in out


@pytest.mark.parametrize("step,app_name,gated", [
    ({"do": "press", "target": "Delete"}, "Notes", True),
    ({"do": "press", "target": "Bold"}, "Notes", False),
    ({"do": "keys", "keys": "enter"}, "Slack", True),
    ({"do": "keys", "keys": "enter"}, "Notes", False),
    ({"do": "keys", "keys": "command+backspace"}, "Finder", True),
    ({"do": "type", "text": "rm -rf x\n"}, "Terminal", True),
    ({"do": "menu", "path": ["File", "Move to Trash and Delete"]}, "Finder", True)])
def test_risky_steps(step, app_name, gated):
    assert bool(op.risky(step, app_name)) == gated


def test_private_text_is_not_stored(tmp_path, monkeypatch):
    monkeypatch.setattr(skills, "PATH", tmp_path / "s.json")
    skills.learn("fill my form", "App", [{"do": "set_text", "target": "PIN",
                                          "text": "4821"}], "ok")
    assert "4821" not in (tmp_path / "s.json").read_text()
    assert skills.exact("fill my form") is None


# ── Tools and safety ────────────────────────────────────────────────────────

def test_risky_controls_need_the_owner(monkeypatch):
    from actions import pc_control as pc
    monkeypatch.setattr(pc.confirm, "_show_cb", None)
    ran = []
    for name in ("sleep_now", "log_out", "empty_bin"):
        monkeypatch.setattr(pc.system, name, lambda n=name: ran.append(n))
    monkeypatch.setattr(pc.devices, "bluetooth_power", lambda on: ran.append(on))
    for args in ({"action": "sleep"}, {"action": "log_out"}, {"action": "empty_bin"},
                 {"action": "bluetooth", "value": "off"},
                 {"action": "sleep", "confirmed": "yes"}):
        assert "cannot confirm" in pc.pc_control(args)
    assert ran == []


def test_unknown_and_bad_input_do_not_crash():
    from actions.pc_control import pc_control
    assert pc_control({"action": "nonsense"}).startswith("Failed")
    assert pc_control({"action": "volume"}).startswith("Failed")
    assert pc_control({"action": "resolution", "value": "big"}).startswith("Failed")
    assert pc_control(None).startswith("Failed")


def test_session_processes_are_protected():
    from core.pc import system
    import os
    for name in (str(os.getpid()), "1"):
        procs, err = system.check_kill(name)
        assert not procs and err


def test_no_bundled_tool_is_dropped():
    from pathlib import Path

    from core.action_loader import discover_actions
    said = []
    names = discover_actions(Path(__file__).parent.parent / "actions",
                             logger=said.append).names()
    assert {"habit", "download", "pdf_generate", "phone", "solve", "memory"} <= names
    assert not [m for m in said if "TOOL['" in m]


def test_every_bundled_tool_loads():
    from pathlib import Path

    from core.action_loader import _upper_types
    assert _upper_types({"type": "object", "properties": {"type": {"type": "string"}}}) == \
        {"type": "OBJECT", "properties": {"type": {"type": "STRING"}}}
    for f in ("pc_info", "pc_control", "pc_operator"):
        mod = __import__(f"actions.{f}", fromlist=["TOOL"])
        assert mod.TOOL["name"] == f and callable(mod.TOOL["handler"])
        json.dumps(mod.TOOL["parameters"])
        assert Path(mod.__file__).is_file()


def test_second_cursor_leaves_the_users_pointer_alone():
    from core import agent_cursor as ac
    seen = []
    ac.set_listener(lambda x, y, d, start: seen.append(start))
    try:
        ac.move_to(1, 2)
        with ac.detached():
            ac.move_to(3, 4)
        ac.move_to(5, 6, start=(0, 0))
    finally:
        ac.set_listener(None)
    assert seen == [None, ac.AGENT_ONLY, (0, 0)]


# ── Phones ──────────────────────────────────────────────────────────────────

_SCREEN = """UI hierarchy<?xml version='1.0' encoding='UTF-8' ?><hierarchy rotation="0">
<node class="android.widget.FrameLayout" package="com.whatsapp" bounds="[0,0][1080,2400]">
 <node class="android.widget.LinearLayout" package="com.whatsapp" clickable="true" bounds="[0,100][1080,300]">
  <node class="android.widget.TextView" package="com.whatsapp" text="Rahim" bounds="[200,120][600,180]"/>
  <node class="android.widget.TextView" package="com.whatsapp" text="kal asbo" bounds="[200,200][600,260]"/>
 </node>
 <node class="android.widget.EditText" package="com.whatsapp" text="hello" hint="Message" bounds="[0,2200][900,2300]"/>
 <node class="android.widget.ImageButton" package="com.whatsapp" clickable="true" resource-id="com.whatsapp:id/send_btn" bounds="[900,2200][1080,2300]"/>
 <node class="android.widget.EditText" package="com.whatsapp" password="true" text="1234" bounds="[0,1000][900,1100]"/>
 <node class="android.widget.TextView" package="com.whatsapp" text="gone" bounds="[0,0][0,0]"/>
</node></hierarchy>UI hierchary dumped to: /dev/tty"""


def test_phone_screen_becomes_named_controls():
    from core.pc import phone_ui
    nodes = phone_ui.parse(_SCREEN)
    assert [(n["role"], n["name"], n["value"]) for n in nodes] == [
        ("button", "Rahim | kal asbo", ""), ("text field", "Message", "hello"),
        ("button", "send btn", ""), ("text field", "", "")]
    assert nodes[3]["secret"] and "1234" not in str(nodes)
    assert op.risky({"do": "press", "target": "send btn"}, "com.whatsapp")
    assert phone_ui.parse("ERROR: could not get idle state") == []


def test_phone_apps_are_found_by_what_people_call_them():
    from core.pc.phone_ui import pick_app
    launch = {p: p + "/.Main" for p in (
        "com.facebook.orca", "com.facebook.katana", "com.coloros.calculator",
        "com.example.calculator_pro", "com.whatsapp")}
    assert pick_app("Messenger", launch) == ("com.facebook.orca", "")
    assert pick_app("calculator", launch)[0] == "com.coloros.calculator"
    assert "no app" in pick_app("tiktok", launch)[1]


class _Shifting:
    """A driver whose list gains a row on every tap, as real apps do."""
    hidden, serial = True, "S"

    def __init__(self):
        self.taps, self.rows = [], 0

    def dump(self):
        rows = "".join(f'<node class="android.widget.TextView" text="r{i}" package="a.b" '
                       f'bounds="[0,{i}][9,{i + 1}]"/>' for i in range(self.rows))
        keys = "".join(f'<node class="android.widget.Button" text="{k}" package="a.b" '
                       f'clickable="true" bounds="[{k}00,500][{k}50,550]"/>' for k in (1, 2, 5))
        return f"<hierarchy>{rows}{keys}</hierarchy>"

    def tap(self, x, y, hold=False):
        self.taps.append(x // 100)
        self.rows += 1

    def close(self):
        pass


def test_phone_batch_keeps_meaning_the_list_it_was_chosen_from(monkeypatch):
    from core.pc.phone_ui import Phone
    monkeypatch.setattr("core.pc.phone_ui.time.sleep", lambda s: None)
    ph = Phone()
    ph._driver = _Shifting()
    ph.snapshot()
    for n in (1, 2, 3):
        assert ph.press(n).ok
    assert ph._driver.taps == [1, 2, 5]
    ph._driver.dump = lambda: "<hierarchy/>"
    ph._look()
    assert "gone" in ph.press(1).message and len(ph._driver.taps) == 3


def test_phone_message_waits_for_yes(monkeypatch):
    import actions.phone as ap
    monkeypatch.setattr(ap.android, "_target", lambda w="": ("S", ""))
    monkeypatch.setattr(ap.android, "contacts", lambda s, n="": [
        ("Rahim Bhai", "01711"), ("Rahim Uddin", "01812")] if n == "rahim" else [])
    monkeypatch.setattr(ap.confirm, "_show_cb", None)
    opened = []
    monkeypatch.setattr(ap.Phone, "open_link", lambda self, u: opened.append(u))
    assert "ask which" in ap.phone({"action": "whatsapp", "to": "rahim", "value": "hi"})
    for args in ({"action": "message", "to": "01711000000", "value": "hi"},
                 {"action": "call", "value": "01711000000"},
                 {"action": "key", "value": "enter"}):
        assert "cannot confirm" in ap.phone(args)
    assert opened == []


def test_content_rows_and_links():
    from core.pc.host import Result
    text = ("Row: 0 address=bKash, date=1, body=Cash In Tk 5, ok\nsecond line\n"
            "Row: 1 address=+880, date=2, body=x=1, date=9\n")
    old = android._sh
    android._sh = lambda *a, **k: Result(0, text, "")
    try:
        rows = android._rows("S", "content://sms", "address:date:body")
    finally:
        android._sh = old
    assert rows[0]["body"].endswith("second line") and rows[1]["address"] == "+880"
    assert android.message_link("whatsapp", "01711-000000", "কেমন আছো") .startswith(
        "https://wa.me/8801711000000?text=%E0")


@pytest.mark.parametrize("text", ["amar phone e youtube kholo", "ফোনে ইউটিউব খোলো",
                                  "open whatsapp on my phone"])
def test_phone_jobs_go_to_the_phone(text):
    from core.router import route
    assert intent.parse(text) == ("phone", {"action": "do", "value": text})
    assert route(text) == "agent"


@pytest.mark.parametrize("text", ["phone e ki ache", "phone e call koro na",
                                  "how do I open youtube on my phone", "phone er dam koto"])
def test_talk_about_phones_is_not_a_phone_job(text):
    assert (intent.parse(text) or ("",))[0] != "phone"


def test_keypad_presses_in_order(app):
    app.nodes()
    ui.snapshot()
    assert op._keypad("9 8", ui).ok and app.pressed == ["9", "8"]
    assert "no '7' key" in op._keypad("97", ui).message
    assert op.risky({"do": "keypad", "text": "01711"}, "Phone")
    assert not op.risky({"do": "keypad", "text": "12+3="}, "Calculator")


def test_windows_are_told_apart():
    a = {"i": 1, "role": "text", "name": "old", "value": "", "secret": False,
         "selected": False, "enabled": True, "window": "Untitled 2 (in front)"}
    b = {**a, "i": 2, "window": "jv.txt"}
    assert op._listing([a, b]).count("--- window") == 2
    assert "---" not in op._listing([a])
