"""Signs of a scam in a message, a call or a link. Works offline, sends nothing anywhere.

Rules come from what bKash, the FTC and Bangladeshi police reports describe. The answer is
"signs found" or "no known signs found", never "safe": a clean message proves nothing.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import urlsplit

HIGH, SOME, NONE = "HIGH RISK", "BE CAREFUL", "NO KNOWN SIGNS"

# (name, weight, what to tell the user, pattern)
_SIGNS = [
    ("asks for a secret code", 5,
     "It asks for a PIN, OTP, password or code. bKash, Nagad, banks and police never do.",
     r"(?:(?:send|share|tell|give|provide|confirm|enter|reply|forward|bol(?:un|en|o)|"
     r"d(?:in|en|ao)|pathan|janan|verify|submit)\b.{0,50}\b(?:otp|pin|password|passcode|cvv|"
     r"(?:verification|security|secret|login|one.time|\d.digit) code|"
     r"\d.digit (?:number|pin)|code (?:you|u|i|we) (?:\w+ )?(?:got|received|sent|get))\b"
     r"|\b(?:otp|pin|password|cvv|code)\b.{0,30}\b(?:ta )?(?:send|share|bol(?:un|en|o)|"
     r"d(?:in|en|ao)|pathan|janan|lagbe|needed)\b"
     r"|(?:ওটিপি|পিন|পাসওয়ার্ড|গোপন (?:নম্বর|কোড)|কোড).{0,30}(?:দিন|দেন|দাও|বলুন|বলেন|বলো|পাঠান|"
     r"পাঠাও|জানান|শেয়ার করুন|লাগবে))"),
    ("money sent by mistake", 5,
     "'I sent you money by mistake, send it back' is a known trick. Open the bKash or Nagad "
     "app and look at the balance: an SMS can be forged.",
     r"(?:by mistake|mistakenly|wrong number|wrongly sent|vul kore|bhul kore|vule|bhule|vul numbere)"
     r".{0,90}(?:send|return|refund|back|ferot|pathan|pathiye)"
     r"|(?:send|return|refund|ferot|pathan).{0,60}(?:by mistake|wrong number|vul kore|bhul kore)"
     r"|ভুল (?:করে|নাম্বারে|নম্বরে).{0,90}(?:ফেরত|পাঠ|দিন|দেন)|ফেরত.{0,50}ভুল"),
    ("account will be closed", 3,
     "A threat that an account, SIM or card is blocked is there to frighten you. Call the "
     "official number yourself.",
     r"(?:account|card|sim|wallet|bkash|nagad|rocket|parcel|package).{0,50}(?:block|suspend|"
     r"clos|deactivat|restrict|lock|on hold|bondho|expire)"
     r"|(?:একাউন্ট|অ্যাকাউন্ট|কার্ড|সিম|বিকাশ|নগদ).{0,40}(?:বন্ধ|ব্লক|স্থগিত|লক)"),
    ("a prize you did not ask for", 4,
     "Prizes and lotteries that ask for a fee, a code or a click are scams.",
     r"\b(?:you(?:'ve| have)? won|congratulations\b.{0,80}\b(?:won|win|winner|selected|chosen|"
     r"prize|reward|claim|taka|cash)|lottery|jackpot|winner|lucky draw|"
     r"free (?:gift|iphone|recharge|data)|lotari|puroshkar)\b"
     r"|লটারি|পুরস্কার|পুরষ্কার|জিতেছেন|অভিনন্দন.{0,40}(?:টাকা|উপহার)|ফ্রি (?:রিচার্জ|গিফট)"),
    ("pay in a way nobody can undo", 4,
     "Gift cards, crypto and payments in advance cannot be taken back.",
     r"\b(?:gift cards?|bitcoin|usdt|crypto(?:currency)?|western union|wire transfer|"
     r"(?:processing|registration|clearance|customs|advance) (?:fee|charge|payment))\b"
     r"|(?:রেজিস্ট্রেশন|প্রসেসিং|অগ্রিম|কাস্টমস) (?:ফি|চার্জ|টাকা)"),
    ("easy money", 5,
     "Fixed high profit, or pay for liking videos, is how investment and task scams begin.",
     r"\b(?:guaranteed|fixed|daily) (?:profit|return|income|earning)|double your money"
     r"|earn .{0,30}(?:per day|daily|a day)|(?:proti|per) ?din .{0,20}(?:income|aay|ay koru)"
     r"|taka (?:double|dbigun)|দ্বিগুণ|ঘরে বসে.{0,20}(?:আয়|ইনকাম)"
     r"|(?:প্রতিদিন|দৈনিক).{0,25}(?:আয়|লাভ|ইনকাম)"),
    ("a job out of nowhere", 2,
     "Unasked job offers that start with small payments end with you paying them.",
     r"\bpart.?time job|work from home|online job|পার্ট ?টাইম|অনলাইন জব"),
    ("hurry", 2, "It pushes you to act at once, so that you do not check.",
     r"\b(?:urgent(?:ly)?|immediately|right now|within \d+ ?(?:hours?|minutes?|hrs?|mins?)|"
     r"last chance|act now|final notice|today only|ekhoni|ekhuni|taratari|joldi|druto)\b"
     r"|এখনই|এক্ষুনি|তাড়াতাড়ি|জরুরি|দ্রুত|শেষ সুযোগ|\d+ ?(?:ঘণ্টা|ঘন্টা|মিনিট)(?:ের|র)? মধ্যে"),
    ("secrecy", 4, "Being told to keep it secret or stay on the line cuts you off from help.",
     r"(?:don'?t|do not|never) tell (?:any|your)|keep (?:this|it) (?:a )?secret|stay on the (?:line|call)"
     r"|digital arrest|kauke bol(?:ben|o|be) na|call katben na"
     r"|কাউকে (?:বল|জানা)\S* না|(?:লাইন|কল|ফোন) কাটবেন না|ডিজিটাল অ্যারেস্ট"),
    ("a fine or a document check", 3,
     "Fake traffic-fine, police, KYC and parcel notices are common now. Look at the official "
     "site yourself, not through the link.",
     r"\b(?:traffic (?:fine|violation|case)|e-?challan|unpaid (?:toll|fine)|brta|customs|"
     r"kyc|nid (?:update|verif\w+)|legal action|arrest warrant)\b"
     r"|ট্রাফিক (?:মামলা|জরিমানা)|জরিমানা|বিআরটিএ|কেওয়াইসি|এনআইডি (?:আপডেট|যাচাই)|গ্রেফতার"),
    ("an app from outside the store", 5,
     "An app sent as a file (.apk) or a screen-sharing app gives them your whole phone.",
     r"\.apk\b|\b(?:any ?desk|team ?viewer|rust ?desk|quick ?support|screen ?shar\w+)\b"
     r"|install (?:this|the|our) app|অ্যাপ(?:টি)? (?:ইনস্টল|ডাউনলোড)"),
    ("a relative in custody", 5,
     "'Your son is at the police station, send money' is a known trick. Call him and the station "
     "yourself.",
     r"\b(?:police|thanay?|custody|arrested|jail)\b.{0,80}(?:\b(?:send|pay|transfer)\b|pathan|pathao|"
     r"taka (?:din|den|lagbe))"
     r"|(?:থানায়|পুলিশ|হাজতে|জেলে|আটক|গ্রেফতার).{0,80}(?:টাকা|বিকাশ).{0,25}(?:পাঠ|দিন|দেন|দাও|লাগবে)"),
    ("a relative with a new number", 4,
     "Call them on the number you already have before sending anything.",
     r"(?:this is my new number|lost my phone|my phone (?:broke|is broken)|new number).{0,120}"
     r"(?:money|send|urgent|help|pay)"
     r"|(?:notun number|phone (?:ta )?(?:hariye|haray|nosto|churi|venge|bhenge)|accident).{0,120}(?:taka|bkash|bikash|pathao|pathan)"
     r"|(?:নতুন নাম্বার|নতুন নম্বর|ফোন(?:টা)? (?:হারিয়ে|নষ্ট|চুরি|ভেঙে)|এক্সিডেন্ট|দুর্ঘটনা).{0,120}(?:টাকা|বিকাশ|পাঠা)"),
]
_BRANDS = {"bkash": ("bkash.com",), "nagad": ("nagad.com.bd",), 
           "facebook": ("facebook.com", "fb.com", "fb.me", "meta.com", "facebookmail.com"),
           "whatsapp": ("whatsapp.com", "wa.me"), "google": ("google.com", "goo.gl", "google.com.bd", "googleapis.com",
                                                            "gmail.com", "withgoogle.com",
                                                            "googleusercontent.com"),
           "paypal": ("paypal.com", "paypal.me"), "amazon": ("amazon.com", "amzn.to", "amazonaws.com"),
           "netflix": ("netflix.com",), "apple": ("apple.com", "icloud.com"),
           "microsoft": ("microsoft.com", "live.com", "office.com", "microsoftonline.com"), "dhl": ("dhl.com",),
           "brta": ("brta.gov.bd",), "pathao": ("pathao.com",), "daraz": ("daraz.com.bd", "daraz.com", "daraz.pk", "daraz.lk"),
           "grameenphone": ("grameenphone.com",), "instagram": ("instagram.com",),
           "telegram": ("telegram.org", "telegram.me", "telegram.dog", "t.me")}
_SHORT = {"bit.ly", "tinyurl.com", "t.co", "is.gd", "cutt.ly", "rb.gy", "ow.ly", "shorturl.at",
          "rebrand.ly", "s.id", "goo.su", "tiny.cc", "v.gd"}
# These two own their name under the ending of nearly every country.
_WORLDWIDE = re.compile(r"(?:google|amazon)\.(?:com?\.)?(?!(?:tk|ml|ga|cf|gq)$)[a-z]{2}")
# "Do not share it" is the opposite of asking. Only that clause goes: "do not share it with
# others, just tell me the OTP" still asks.
_DO_NOT = re.compile(
    r"\b(?:do not|don'?t|never|not to|nobody|no one)\s+(?:[\w']+\s+){0,4}?"
    r"(?:share|disclose|give|tell|send|enter|reveal|asks?)\b"
    r"(?:(?!\b(?:but|just|only|except|then|please)\b)[^.!?।\n,;])*"
    r"|[^.!?।\n,;]*\b(?:kauke|karo|share)\b[^.!?।\n,;]*\bna\b"
    r"|[^.!?।\n,;]*(?:বেন|বে|ও|িও) না(?=[\s।,.!?]|$)")
_ONLY_ME = re.compile(
    r"\b(?:just|only|except|sudhu|shudhu)\s+(?:\w+\s+){0,2}?(?:tell|give|send|me|us|amake|amader)\b"
    r"|শুধু (?:আমাকে|আমাদের)")
_CODE = re.compile(r"\b(?:otp|pin|password|code)\b|ওটিপি|পিন|কোড|পাসওয়ার্ড")
_CHEAP = {"top", "xyz", "icu", "click", "buzz", "cfd", "sbs", "shop", "live", "cyou", "rest", "vip",
          "loan", "win", "monster", "quest", "bond", "zip", "mov"}
_URL = re.compile(r"(?:https?://|www\.)[^\s<>\"'()]+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\."
                  r"(?:com|net|org|info|bd|" + "|".join(sorted(_CHEAP)) + r")\b(?:/[^\s<>\"'()]*)?",
                  re.I)
_SECOND = {"com", "net", "org", "gov", "edu", "ac", "co", "info", "mil"}


@dataclass
class Verdict:
    level: str
    reasons: list[str] = field(default_factory=list)
    links: list[str] = field(default_factory=list)


def owner(host: str) -> str:
    """The part of an address that somebody had to register: a.b.bkash.com -> bkash.com"""
    p = host.lower().strip(".").split(".")
    n = 3 if len(p) >= 3 and len(p[-1]) == 2 and p[-2] in _SECOND else 2
    return ".".join(p[-n:])


def _lookalike(word: str) -> str:
    return word.translate(str.maketrans("013457@$", "oieastas")).replace("vv", "w").replace(
        "rn", "m").replace("-", "")


def link_signs(url: str) -> list[tuple[int, str]]:
    full = url if "://" in url else "http://" + url
    try:
        parts = urlsplit(full)
        host = (parts.hostname or "").lower()
    except ValueError:
        return [(4, f"The address {url[:60]} is malformed on purpose or by mistake.")]
    if not host:
        return []
    out, mine = [], owner(host)
    if "@" in parts.netloc:
        out.append((5, f"The address hides its real target: it leads to {host}."))
    if re.fullmatch(r"[\d.]+", host) or ":" in host:
        out.append((4, f"The link goes to a bare number ({host}), not to a company's name."))
    if "xn--" in host or not host.isascii():
        out.append((5, "The address uses letters that only look like normal ones."))
    whole = _lookalike(host)
    for brand, real in _BRANDS.items():
        end = r"(?:$|[.\-_])" if brand == "apple" else ""      # not pineapple, not applebee
        name = re.search(rf"(?:^|[.\-_]){brand}{end}", host) if len(brand) < 6 else brand in whole
        if name and mine not in real and not _WORLDWIDE.fullmatch(mine) and not any(host.endswith("." + r) for r in real):
            out.append((5, f"It uses the name {brand}, but the address belongs to {mine}, "
                           f"not to {real[0]}."))
            break
    if mine in _SHORT:
        out.append((2, f"{mine} is a shortened link: where it leads is hidden."))
    if mine.rsplit(".", 1)[-1] in _CHEAP:
        out.append((2, f"Addresses ending in .{mine.rsplit('.', 1)[-1]} are often used for scams."))
    if parts.path.lower().endswith((".apk", ".exe", ".scr", ".msi", ".bat")):
        out.append((5, "The link downloads a program."))
    return out


def check(text: str, sender: str = "") -> Verdict:
    said = unicodedata.normalize("NFC", text).lower()
    score, reasons, links, names = 0, [], [], []
    asks = _DO_NOT.sub(" ", said)
    if _ONLY_ME.search(asks) and _CODE.search(said):
        asks += "\nsend the otp"
    given = re.search(r"(?:otp|code|pin|ওটিপি|কোড|পিন)\D{0,15}\d{4,8}\b", said)
    for name, weight, why, pattern in _SIGNS:
        if name == "secrecy" and given:              # "your code is 1234, tell nobody"
            continue
        source = asks if name == "asks for a secret code" else said
        if name == "secrecy":                        # "tell nobody your PIN" is good advice
            source = " . ".join(x for x in re.split(r"[.!?।\n]", said) if not _CODE.search(x))
        if re.search(unicodedata.normalize("NFC", pattern), source, re.S):
            score += weight
            reasons.append(why)
            names.append(name)
    for m in _URL.finditer(text):
        url = m[0].rstrip(".,;!?।")
        found = link_signs(url)
        links.append(url)
        score += sum(w for w, _ in found) or 1      # any link in an unexpected message
        reasons += [w for _, w in found]
    who = re.sub(r"[\s-]", "", sender)
    if re.fullmatch(r"(?:\+?88)?01\d{9}", who) and re.search(
            r"\b(?:bkash|nagad|rocket|bank|police|customer care|head office|gp|robi)\b|বিকাশ|নগদ|"
            r"ব্যাংক|পুলিশ|কাস্টমার কেয়ার", said):
        score += 4
        reasons.append("It speaks for a company but comes from a private mobile number.")
    if names == ["hurry"] and score == 2:            # "come quickly, mum is calling"
        return Verdict(NONE, [], links)
    level = HIGH if score >= 5 else SOME if score >= 2 else NONE
    return Verdict(level, list(dict.fromkeys(reasons)), links)
