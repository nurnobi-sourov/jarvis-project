"""Decide what a USB or Bluetooth device is. Pure functions, no I/O.

A brand alone proves little: Samsung also makes drives and monitors, Apple also
makes keyboards. So proof (an MTP or ADB interface, a Bluetooth class) wins over
the name, and the name wins over the vendor id.
"""
from __future__ import annotations

import re

# Vendors whose USB devices are nearly always phones or tablets.
_PHONE_VENDORS = {
    0x22d9: "OPPO/realme", 0x2717: "Xiaomi", 0x2d95: "vivo", 0x2a70: "OnePlus",
    0x22b8: "Motorola", 0x18d1: "Google", 0x0bb4: "HTC", 0x2e04: "HMD/Nokia",
    0x1ebf: "Coolpad", 0x2a45: "Meizu", 0x2ae5: "Fairphone",
}
# Vendors that make phones and much else: need a name, id or interface too.
_MIXED_VENDORS = {
    0x04e8: "Samsung", 0x05ac: "Apple", 0x12d1: "Huawei", 0x0fce: "Sony",
    0x1004: "LG", 0x17ef: "Lenovo", 0x0b05: "ASUS", 0x19d2: "ZTE",
    0x0e8d: "MediaTek", 0x05c6: "Qualcomm", 0x1782: "Unisoc",
}
_SAMSUNG_PHONE_IDS = {0x6860, 0x6861, 0x6862, 0x6863, 0x6864, 0x6865, 0x6866,
                      0x685b, 0x685c, 0x685d, 0x685e}

_PHONE_NAME = re.compile(
    r"iphone|ipad|ipod|android|galaxy|\bsm-[a-z]\d|\brmx\d|\bcph\d|redmi|poco\b|"
    r"\bpixel\b|oneplus|infinix|tecno|\bphone\b", re.I)
_NOT_PHONE = re.compile(
    r"hub\b|keyboard|mouse|receiver|headset|headphone|earbud|buds|audio|speaker|"
    r"camera|webcam|storage|ssd|flash|drive|disk|printer|scanner|monitor|"
    r"controller|gamepad|ethernet|\blan\b|adapter|watch|\btv\b", re.I)

ADB = (0xff, 0x42, 0x01)
MTP = (0x06, 0x01, 0x01)
_APPLE_MUX = (0xff, 0xfe, 0x02)      # usbmux, only on iPhone/iPad/iPod

_KIND_BY_CLASS = {
    0x08: "storage", 0x09: "hub", 0x01: "audio", 0x0e: "camera",
    0x07: "printer", 0xe0: "wireless adapter",
}


def usb_kind(vid: int, pid: int, name: str = "", interfaces=()) -> str:
    """phone | hub | keyboard | mouse | storage | audio | camera | ... | unknown

    `interfaces` is an iterable of (class, subclass, protocol).
    """
    ifs = {tuple(i) for i in interfaces}
    classes = {i[0] for i in ifs}
    if ADB in ifs or _APPLE_MUX in ifs:
        return "phone"
    not_phone = bool(_NOT_PHONE.search(name or ""))
    phone_name = bool(_PHONE_NAME.search(name or ""))
    phone_brand = vid in _PHONE_VENDORS or vid in _MIXED_VENDORS
    if MTP in ifs and not not_phone and (phone_brand or phone_name):
        return "phone"
    if 0x09 in classes or re.search(r"\bhub\b", name or "", re.I):
        return "hub"
    if phone_name and not not_phone:
        return "phone"
    if vid == 0x04e8 and pid in _SAMSUNG_PHONE_IDS:
        return "phone"
    if vid in _PHONE_VENDORS and not not_phone and not (classes & {0x03, 0x01}):
        return "phone"
    for cls in (0x08, 0x0e, 0x07, 0x01, 0xe0):
        if cls in classes:
            return _KIND_BY_CLASS[cls]
    if 0x06 in classes:
        return "camera"
    if 0x03 in classes:
        boot = {i[2] for i in ifs if i[0] == 0x03}
        if {1, 2} <= boot:
            return "keyboard and mouse"
        return "keyboard" if 1 in boot else "mouse" if 2 in boot else "input device"
    return "unknown"


def vendor_name(vid: int) -> str:
    return _PHONE_VENDORS.get(vid) or _MIXED_VENDORS.get(vid) or ""


def bluetooth_kind(minor: str = "", name: str = "", cod: int = 0) -> str:
    """From macOS's minor type, BlueZ's icon, or the class of device."""
    low = f"{minor} {name}".lower()
    for kind, words in (
            ("keyboard", ("keyboard",)),
            ("mouse", ("mouse", "trackpad", "touchpad")),
            ("headphones", ("headphone", "headset", "airpod", "buds",
                            "earphone", "hands-free")),
            ("speaker", ("speaker",)),
            ("watch", ("watch", "band")),
            ("gamepad", ("gamepad", "gaming", "controller", "joystick")),
            ("phone", ("phone", "smartphone"))):
        if any(w in low for w in words):
            return kind
    major = (cod >> 8) & 0x1F
    if major == 2:
        return "phone"
    if major == 4:
        return "headphones"
    if major == 5:
        peripheral = (cod >> 6) & 0x3
        return {1: "keyboard", 2: "mouse", 3: "keyboard and mouse"}.get(
            peripheral, "input device")
    if major == 1:
        return "computer"
    if _PHONE_NAME.search(name or "") and not _NOT_PHONE.search(name or ""):
        return "phone"
    return "unknown"
