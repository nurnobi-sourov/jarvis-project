"""Plain questions and settings about this computer -> a tool call, in code.

Pure and deliberately narrow: it answers only when the sentence clearly is about
the user's own hardware. Anything else returns None and stays with the model.
"""
from __future__ import annotations

import re

_NOUNS = (
    ("displays", r"monitor|display|মনিটর|ডিসপ্লে"),
    ("phones", r"phone|mobile|ফোন|মোবাইল"),
    ("keyboards", r"keyboard|কিবোর্ড|কীবোর্ড"),
    ("mice", r"\bmouse|মাউস"),
    ("usb", r"\busb\b|ইউএসবি"),
    ("bluetooth", r"bluetooth|blutooth|ব্লুটুথ"),
    ("audio", r"speaker|microphone|\bmic\b|headphone|স্পিকার|মাইক"),
    ("cameras", r"webcam|ওয়েবক্যাম"),
    ("printers", r"printer|প্রিন্টার"),
    ("battery", r"battery|ব্যাটারি|charge koto|চার্জ কত"),
    ("storage", r"\bdisk|storage|hard ?drive|\bssd\b|ডিস্ক|স্টোরেজ"),
    ("system", r"\bram\b|\bcpu\b|processor|র‍্যাম|র‌্যাম|প্রসেসর"),
)
_ASK = re.compile(
    r"how many|how much|which|what|list|show|is there|are there|do i have|connected|"
    r"attached|plugged|koyta|koita|koyti|koiti|kota|koto|kotogulo|kon\b|ki ki|\bki\b|ache|"
    r"lagano|dekhao|bolo|কয়টা|কয়টা|কয়টি|কয়টি|কত|কোন|কি|কী|আছে|লাগানো|কানেক্ট|দেখাও|বলো")
# About buying, about someone else, or about using the thing: not a hardware question.
_NOT = re.compile(
    r"price|\bdam\b|daam|\bbuy|kinbo|kinte|review|\bbest\b|valo|bhalo|compare|\bvs\b|"
    r"rong\b|colou?r|রং|রঙ|দাম|কিনব|কিনতে|রিভিউ|ভালো|number|nambar|নাম্বার|নম্বর|how to|kivabe|kibhabe|"
    r"কিভাবে|কীভাবে|\bif\b|\bjodi\b|যদি|youtube|google|search|send|pathao|\bcall|"
    r"news|tesla|likho|লিখ|\btype\b|open|kholo|khulo|খোল|off koro|on koro|bondho|বন্ধ")
_THIS = re.compile(
    r"\bamar\b|\bmy\b|\bamra\b|\bi\b|\bpc\b|\bmac\b|laptop|computer|connected|attached|"
    r"plugged|ache|lagano|usb|bluetooth|আমার|পিসি|ম্যাক|ল্যাপটপ|কম্পিউটার|কানেক্ট|আছে|লাগানো")

_WHICH = (
    ("1", r"\b(first|1st|main|prothom|primary)\b|প্রথম|মেইন"),
    ("2", r"\b(second|2nd|ditiyo|dui number|2 number|other|onno)\b|দ্বিতীয়|দ্বিতীয়|"
          r"সেকেন্ড|অন্য"),
    ("3", r"\b(third|3rd|tritiyo)\b|তৃতীয়|তৃতীয়"))
_SCREEN = r"(?:monitor|display|screen|মনিটর|ডিসপ্লে|স্ক্রিন)"
_BN_APPS = {"ক্রোম": "chrome", "স্ল্যাক": "slack", "নোটস": "notes", "নোট": "notes",
            "টার্মিনাল": "terminal", "ফাইন্ডার": "finder", "সাফারি": "safari",
            "ফায়ারফক্স": "firefox", "ফায়ারফক্স": "firefox", "ভিএস কোড": "code",
            "vs code": "code", "এক্সেল": "excel", "ওয়ার্ড": "word", "ওয়ার্ড": "word"}
_BN = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")


def _which(low: str) -> str:
    return next((n for n, pat in _WHICH if re.search(pat, low)), "")


def parse(text: str) -> tuple[str, dict] | None:
    low = " ".join((text or "").lower().translate(_BN).split()).strip(" ?.!।")
    if not low or len(low) > 160 or re.search(
            r"\b(tarpor|and then|then|erpor)\b|তারপর|এরপর", low):
        return None
    return _phone_job(low, text) or _setting(low) or _question(low)


def _phone_job(low: str, text: str) -> tuple[str, dict] | None:
    """"amar phone e youtube kholo": the place named is the phone, so the whole
    sentence goes to the phone and not to a browser on this computer."""
    if not re.search(r"\b(on|in|from|using) (my |the )?(phone|mobile)\b|"
                     r"\b(phone|mobile) ?(e|te|theke|diye)\b|(ফোনে|মোবাইলে|ফোন থেকে|ফোন দিয়ে|"
                     r"ফোন দিয়ে)(?!\S)", low):
        return None
    if "?" in text or re.search(
            r"\b(ki|koto|koyta|keno|na|don.?t|not|what|why|how|is|are|do|does|if|jodi|price|"
            r"dam|kinbo)\b|(?<!\S)(কি|কী|কেন|কত|কয়টা|না|যদি|দাম)(?!\S)", low):
        return None
    if not re.search(r"\b(open|kholo|khulo|play|chalao|chalaw|search|khojo|turn|set|install|"
                     r"write|likho|type|find|ber koro|on koro|off koro|bondho|chalu|scroll|"
                     r"koro|take|tolo)\b|খোলো|খুলো|চালাও|সার্চ|খোঁজ|লেখো|লিখো|করো|তোলো", low):
        return None
    return "phone", {"action": "do", "value": " ".join(text.split())}


def _question(low: str) -> tuple[str, dict] | None:
    if _NOT.search(low) or not _ASK.search(low):
        return None
    nouns = [name for name, pat in _NOUNS if re.search(pat, low)]
    if not nouns:
        if re.search(r"(what|which|ki ki|কি কি|list).{0,30}(device|hardware|ডিভাইস)", low) \
                and _THIS.search(low):
            return "pc_info", {"section": "overview"}
        return None
    if not _THIS.search(low) and not re.search(
            r"how many|koyta|koita|koyti|kotogulo|কয়টা|কয়টা|কয়টি|কয়টি", low):
        return None
    if "phones" in nouns and "battery" in nouns:
        return "pc_info", {"section": "phone_details"}
    if "phones" in nouns:                    # USB and Bluetooth only say how
        nouns = [n for n in nouns if n not in ("usb", "bluetooth", "system")]
    return "pc_info", {"section": ",".join(nouns)}


def _setting(low: str) -> tuple[str, dict] | None:
    if re.search(r"\b(na|don.?t|not|keno|why|kivabe|how to)\b|"
                 r"(?<!\S)(না|কেন|কিভাবে|কীভাবে)(?!\S)", low):
        return None
    number = re.search(r"\b(\d{1,3})\b\s*%?", re.sub(r"\b[123] number\b|\b[12](st|nd)\b", "",
                                                     low))
    if number and re.search(_SCREEN, low) and re.search(r"bright|alo\b|ব্রাইট|উজ্জ্বল", low):
        return "pc_control", {"action": "brightness", "value": number.group(1),
                              "display": _which(low) or "1"}
    m = re.search(r"\b(bluetooth|blutooth)\b|ব্লুটুথ", low)
    if m and len(low.split()) <= 6:
        if re.search(r"\b(on|chalu)\b|অন|চালু", low):
            return "pc_control", {"action": "bluetooth", "value": "on"}
        if re.search(r"\b(off|bondho)\b|অফ|বন্ধ", low):
            return "pc_control", {"action": "bluetooth", "value": "off"}
    if number and re.search(r"\bmouse\b|মাউস", low) and re.search(r"speed|স্পিড", low) \
            and 1 <= int(number.group(1)) <= 10:
        return "pc_control", {"action": "mouse_speed", "value": number.group(1)}
    if re.search(_SCREEN, low) and _which(low):
        m = re.match(rf"(?:please )?(?:move|send|put|shift) (?:the |my )?(.+?)"
                     rf"(?: window)? (?:to|on|onto) (?:the |my )?.*{_SCREEN}", low) or \
            re.match(rf"(.+?)(?: window)?(?: ?ta| ?টা| ke| কে)? (?:amar |আমার )?"
                     rf"(?:first|main|second|2nd|third|other|onno|ditiyo|prothom|2 number|"
                     rf"দ্বিতীয়|দ্বিতীয়|সেকেন্ড|অন্য|প্রথম|মেইন) {_SCREEN}\S* ?(?:e|te|এ|তে)? "
                     r"(?:niye|nao|rakho|pathao|move|dao|shorao|নিয়ে|নিয়ে|নাও|রাখো|পাঠাও|সরাও)",
                     low)
        if m and len(m.group(1).split()) <= 3:
            app = _BN_APPS.get(m.group(1).strip(), m.group(1).strip())
            return "pc_control", {"action": "move_window", "target": app,
                                  "display": _which(low)}
    return None
