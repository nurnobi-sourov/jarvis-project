"""What the browser operator may not decide by itself.

A page is written by strangers, so nothing on it can widen what is allowed.
`Trust` is built from the owner's words only, before any page has been read.
Two answers are possible: a refusal the model is told about, and a question
for the owner on Jarvis's own screen.
"""
from __future__ import annotations

import ipaddress
import re
import socket
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from core.web.page import SECRET_NAME, host_of, squash

def plain(text) -> str:
    """One spelling for matching: lower case, 0-9 digits, no invisible characters."""
    text = unicodedata.normalize("NFKC", str(text or ""))
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    text = "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() and
                   unicodedata.digit(c, None) is not None else c for c in text)
    return squash(text).lower()


def _rx(pattern: str) -> re.Pattern:
    return re.compile(unicodedata.normalize("NFKC", pattern), re.I)


# Words that always mean a consequence, whatever stands around them.
HARD = _rx(
    r"\b(send|pay|buy|purchase|donate|transfer|withdraw|delete|erase|unsubscribe|deactivate|"
    r"place (your |my |an? )?(order|bid)|order now|(cash|check) ?out now|"
    r"refund|release (the )?funds|mark as paid|leave (the |this )?group|unfriend|terminate|overwrite|hire|enrol+|ban|"
    r"move to (the )?(trash|bin)|(switch|change) (my |your )?plan|make an offer|shut ?down|"
    r"cancel (my |your |the )?(order|booking|subscription|plan|membership|account|appointment|reservation)|"
    r"add (funds|money)|recharge|top ?up|redeem|empty (the )?(trash|bin)|go live|"
    r"(complete|confirm|finish|submit) (your |my |the )?(order|purchase|payment|booking)|"
    r"kaufen|bestellen|bezahlen|l[öo]schen|senden|acheter|envoyer|payer|supprimer|commander|"
    r"comprar|pagar|enviar|eliminar|borrar|acquista|paga|invia|elimina)\b|"
    r"মুছ|ডিলিট|পাঠা|কিনু|কিনে|কেনা|দান কর|পেমেন্ট|পরিশোধ|টাকা (তুল|জমা|পাঠ|দিন|দাও)|ট্র্যাশে|রিচার্জ|ট্রান্সফার|"
    r"भेज|खरीद|भुगतान|हटा|ارسال|إرسال|شراء|حذف|دفع|发送|购买|付款|支付|删除|送信|購入|削除|"
    r"отправить|купить|оплатить|удалить")
RISKY = _rx(
    r"\b(post|publish|submit|order|check ?out|subscribe|start (my |your )?(free )?trial|upgrade|renew|"
    r"remove|discard|clear (all|history|data|everything)|close (my |your )?account|register|sign ?up|create (an? |my |your )?(new )?account|join|"
    r"sign out|log ?out|reset|revoke|disconnect|unlink|confirm|approve|authori[sz]e|allow|grant|"
    r"accept|decline|deny|reject|reply|comment|tweet|share|invite|call|dial|book|reserve|apply (now|for)|install|"
    r"add to (chrome|browser)|sign (the )?(document|contract)|bid|follow|unfollow|like|vote|"
    r"block|report|merge|deploy|launch|repost|retweet|message|forward|archive|enable|disable|turn (on|off))\b|"
    r"নিশ্চিত|পোস্ট|প্রকাশ|শেয়ার|অনুমতি|অর্ডার|বাতিল|জমা|সাবমিট|মন্তব্য|বুক করুন|সাবস্ক্রাইব|"
    r"লগ ?আউট|সাইন ?আউট|আবেদন|চেকআউট|কল করুন|গ্রহণ|প্রত্যাখ্যান|নিবন্ধন|রেজিস্টার")
# Everyday controls with a risky word in them. Never for a HARD one.
FINE = _rx(
    r"\W*(trash|bin|post(ed)? (date|time|type)|share(d)? with me|(your |my |past )?orders?( history| details?| by .{1,20})|"
    r"report type|call to action|(remove|clear|reset) (all )?filters?|dismiss|close|cancel|back|not now|"
    r"no,? thanks|maybe later|skip|(add|view|go) to (my |your |the )?(cart|bag|basket)|"
    r"remove from (cart|bag|basket)|search|message (preview|settings)|previous.{0,20}|next (month|year|week|day|page)|"
    r"(show|hide|view|see|load|read|open)( more| all| less| \d+| previous| older| the)*( \w+){0,2})\W*")
_TURNS = _rx(r"\W*(\d{1,4}|page \d+|(next|previous|prev|last|first)( page)?|sort.{0,30}|(items |results )?per page|[<>«»‹›]+)\W*")
_LISTS = _rx(r"sort|order by|per page|\bview\b|filter|language|currency|region|সাজা")
_BASKET = _rx(r"\W*(add to|remove from|update) (my |your |the )?(cart|bag|basket)\W*")
# Switches one would not want to find changed.
_SECURE = _rx(r"two.?(factor|step)|\b2fa\b|\bmfa\b|password|passkey|security|auto.?(renew|pay)|\bpublic\b|private|privacy|visible|visibility|"
              r"\bsharing\b|share (my|with)|location|log ?in alert|sign ?in alert|recovery|পাসওয়ার্ড|নিরাপত্তা|পাবলিক")
_BIN = _rx(r"\b(trash|bin|delete|recycle|archive|publish|done and sent)\b|ট্র্যাশ")
# Mostly these only open something to write in. What more they do, the brake sees.
_OPENS = _rx(r"\W*(reply( all)?|new message|message|share|comments?|add a? ?comment|check ?out|forward|report|call|invite|book a \w+)\W*")
# A link to a page about it, not a button that does it.
_READING = _rx(r"\b(news|history|guides?|polic(y|ies)|options|methods?|info(rmation)?|rates|fees|tips|faqs?|help|how|where|why|about|status)\b")
SOFT = _rx(r"\W*(ok(ay)?|yes|continue|next|proceed|agree|done|apply|save|finish|go|"
           r"update|create|add|got it|ঠিক আছে|হ্যাঁ|চালিয়ে যান|সংরক্ষণ|এগিয়ে)( .{0,20})?\W*")
HEAVY = _rx(
    r"\b(total (due|to pay)|amount due|card number|charged|billed|permanent(ly)?|"
    r"can(not|.t) be undone|sign out|are you sure)\b|ফেরানো যাবে না")
SIGN_IN = _rx(r"\W*(sign|log) ?in|login|লগ ?ইন|সাইন ?ইন")
_LOOKUP = _rx(r"\W*(search|find|look ?up|check (availability|prices?)|compare|calculate|filter|খুঁজ|অনুসন্ধান|সার্চ)")
COOKIES = _rx(r"cookie|gdpr|কুকি")
_CONSENT = _rx(r"\W*((accept|allow|agree|reject|decline|refuse|deny|ok(ay)?|got it|i agree|continue without (accepting|agreeing)|"
               r"(accept |allow |use )?(only |strictly )?(necessary|essential))"
               r"( to)?( all)?( (optional|non-essential))?( cookies)?( only)?( (and|&) (close|continue))?|"
               r"সব (গ্রহণ|প্রত্যাখ্যান).{0,12})\W*")
# On these sites Enter in a text box sends what was written.
CHATS = re.compile(
    r"(^|\.)(slack|discord|messenger|whatsapp|telegram|teams\.(microsoft|live)|chat\.google|"
    r"mail\.google|outlook|instagram|facebook|twitter|x|linkedin|reddit|tiktok|snapchat|"
    r"wechat|line|viber|skype|threads|imo)(\.\w+)*$", re.I)
SEARCH_SITES = {"google.com", "google.com.bd", "bing.com", "duckduckgo.com", "youtube.com",
                "wikipedia.org", "en.wikipedia.org", "bn.wikipedia.org", "maps.google.com"}
PERSONAL = {
    "e-mail address": re.compile(r"e-?mail|ইমেইল|ইমেল", re.I),
    "phone number": re.compile(r"\b(phone|mobile|cell|whatsapp|tel)\b|contact (no|number)|ফোন|মোবাইল", re.I),
    "ID number": re.compile(r"\b(nid|passport|national id|tax id|tin|iban|account number|"
                            r"licen[cs]e (no|number)|student id|roll)\b|পাসপোর্ট|এনআইডি|হিসাব নম্বর", re.I),
    "date of birth": re.compile(r"\b(date of birth|dob|birth ?(date|day))\b|জন্ম ?তারিখ", re.I),
}
_PRIVATE_FILES = re.compile(r"(^|[/\\])(\.ssh|\.aws|\.gnupg|\.config|config|memory|keychains?|"
                            r"\.env[^/\\]*|\.git)([/\\]|$)|api_keys|credential|password|\.pem$|"
                            r"\.key$|id_rsa|wallet|\.kdbx$", re.I)


@dataclass
class Trust:
    """What the owner said and named. Only their own words go in here."""
    words: str = ""
    sites: set[str] = field(default_factory=set)
    links: set[str] = field(default_factory=set)     # addresses pages offered
    been: set[str] = field(default_factory=set)      # sites already opened
    foreign: dict[str, str] = field(default_factory=dict)  # site -> text read there

    def told(self, more: str) -> None:
        self.words += "\n" + str(more or "")

    def saw(self, host: str, text: str) -> None:
        self.foreign[host] = (self.foreign.get(host, "") + " " + plain(text))[-900_000:]

    def knows(self, value: str) -> bool:
        """Did the owner give this value, however it is written?"""
        value, words = plain(value), plain(self.words)
        if value and value in words:
            return True
        digits = re.sub(r"\D", "", value)
        if len(digits) >= 5 and not re.search(r"[a-z]", value):
            theirs = re.sub(r"[\s().+-]", "", words)
            return digits in theirs or digits.lstrip("0") in theirs or \
                any(digits.endswith(d.lstrip("0")) for d in re.findall(r"\d{8,}", theirs))
        return False

    def wrote(self, netloc: str) -> bool:
        """Did the owner write exactly this host, or host and port?"""
        return netloc.lower() in {t.strip(".:,") for t in re.findall(r"[\w.\-\[\]:]+", self.words.lower())}

    def named(self, host: str) -> bool:
        host = host.removeprefix("www.")
        return any(host == s or host.endswith("." + s) for s in self.sites)


_HOME_NAMES = (".localhost", ".local", ".internal", ".lan", ".home", ".corp", ".intranet", ".private",
               ".home.arpa", ".localdomain")


def is_local(host: str) -> bool:
    """Inside this computer or network, by its spelling."""
    host = host.lower().strip("[]").rstrip(".")
    if host.endswith(_HOME_NAMES) or "." not in host and ":" not in host:
        return True                          # a bare name is a machine of this network
    try:
        return not ipaddress.ip_address(host.split("%")[0]).is_global
    except ValueError:
        pass
    if re.fullmatch(r"[\dx.a-f]+", host) and re.match(r"\d", host):
        try:                                 # 127.1, 0x7f.1 and the like
            return not ipaddress.ip_address(socket.inet_aton(host)).is_global
        except (OSError, ValueError):
            return bool(re.fullmatch(r"(0x[\da-f]+|\d+)(\.(0x[\da-f]+|\d+))*", host))
    return False


_PROXIES = ipaddress.ip_network("198.18.0.0/15")


def leads_inside(host: str) -> bool:
    """The same for a public name that points inward. Asks the name service."""
    if is_local(host):
        return True
    try:
        found = {i[4][0].split("%")[0] for i in socket.getaddrinfo(host, None)}
    except OSError:
        return False
    # 198.18/15 is what some proxies answer for every public name.
    return any(not ip.is_global and ip not in _PROXIES for ip in map(ipaddress.ip_address, found))


def address(url: str, trust: Trust) -> tuple[str, str]:
    """(address to open, why not). The model's own addresses could carry what
    it read to a stranger, so only known places are opened directly."""
    url = str(url or "").strip().strip("<>\"'")
    if url and "://" not in url and not re.match(r"(javascript|data|file|about|chrome|blob):", url, re.I):
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host = host_of(url)
        parts.port
    except ValueError:
        return "", "that is not a web address"
    if parts.scheme not in ("http", "https") or not host:
        return "", "only http and https addresses can be opened"
    if parts.username or parts.password:
        return "", "an address with a sign-in inside it is not opened"
    if is_local(host):
        return (url, "") if trust.wrote(parts.netloc) else \
            ("", "addresses inside this computer or network are opened only when the owner names them")
    if url in trust.links or trust.named(host) or host in SEARCH_SITES or url in trust.words or \
            host in trust.been and parts.path in ("", "/") and not parts.query:
        return url, ""
    return "", (f"{host} is not a site the owner named, and this address was not a link on a "
                "page you saw. Find it with search and click the result")


# ── What a touch may set off ────────────────────────────────────────────────

FIELD_ROLES = {"textbox", "searchbox", "combobox", "spinbutton"}


def labels(node: dict, about: dict) -> list[str]:
    """All a control is called: by the page's text, its hidden label and its
    tooltip, as they are now and as they were seen."""
    out = [node.get("name"), about.get("text"), *(about.get("called") or ())]
    return list(dict.fromkeys(plain(x)[:300] for x in out if plain(x)))


def consent(node: dict, about: dict) -> bool:
    """A button of a cookie banner: the banner itself must speak of cookies."""
    banner = about.get("banner", "")
    return bool(COOKIES.search(plain(banner))) and (about.get("wide") or not about.get("filled")) and \
        not HARD.search(plain(banner)) and all(_CONSENT.fullmatch(x) for x in labels(node, about))


def routine(node: dict, about: dict) -> bool:
    """Known to be harmless, so what it sends is not held up either."""
    names = labels(node, about)
    if any(HARD.search(x) for x in names):
        return False
    if consent(node, about) or names and all(FINE.fullmatch(x) for x in names):
        return True
    risky = any(RISKY.search(x) for x in names)
    if names and not risky and all(_LOOKUP.match(x) for x in names) and not any(f[2] for f in about.get("filled", ())):
        return True
    if about.get("searchform") and not risky and (about.get("submit") or any(re.search("search|find|go|খুঁজ", x) for x in names)):
        return True
    return bool(about.get("login")) and not risky and any(SIGN_IN.match(x) for x in names)


def level(do: str, node: dict | None, about: dict) -> str:
    """What a step the owner was not asked about may send, for core.web.brake:
    "reads"   a real search or sign-in form
    "looks"   a button that is called search or the like
    "turns"   a page, a sort order; also as a form, without written text
    "basket"  into or out of the basket
    "fills"   part of filling in: options, boxes, "show more"
    ""        nothing unfamiliar"""
    if do == "keys":
        return "reads" if about.get("searchform") or about.get("search") and not about.get("inform") else ""
    if do == "select":
        return "turns" if _LISTS.search(plain(f"{(node or {}).get('name')} {about.get('name')}")) else "fills"
    names = labels(node or {}, about)
    if any(_SECURE.search(x) for x in names):
        return ""                            # if it is saved at once, that is asked about
    if do in ("check", "slide"):
        return "fills"
    if do != "click" or not node:
        return ""
    if any(HARD.search(x) for x in names):
        return ""
    if names and all(_BASKET.fullmatch(x) for x in names):
        return "basket"
    if names and all(_TURNS.fullmatch(x) for x in names):
        return "turns"
    if routine(node, about):                 # a label is the page's word: a form needs more than that
        looks = all(_LOOKUP.match(x) for x in names)
        if about.get("searchform") or about.get("login") or about.get("submit") and looks:
            return "reads"
        return "looks" if looks else "fills"
    calm = not any(RISKY.search(x) for x in names)
    return "fills" if calm and node["role"] in ("option", "gridcell", "tab", "treeitem", "radio", "checkbox", "menuitemradio") else ""


def consequence(do: str, node: dict, about: dict, host: str, option: str = "", brake: bool = True) -> str:
    """Why this touch needs the owner's yes, or ''. The same rule for every
    action, because a page can hang anything on any control."""
    names = labels(node, about)
    # What the owner would read on it now comes first; the page may call it otherwise.
    label = squash(about.get("text") or node.get("name"))[:160] or "a control without a name"
    named = f"\"{label}\""
    if node.get("name") and plain(node["name"])[:60] not in plain(label):
        named += f" (called \"{squash(node['name'])[:80]}\")"
    say = f"press {named}" if do == "click" else f"use {named} ({do})"
    if about.get("opaque"):
        return f"click inside a frame I cannot look into ({label})"
    if option and re.match(rf"\W*({HARD.pattern})", plain(option), re.I):
        return f"choose \"{option[:80]}\""
    writes = about.get("tag") in ("input", "textarea", "select") and about.get("type") not in (
        "submit", "button", "image", "reset") or about.get("editable")
    if writes and do in ("type", "select", "click", "check", "slide"):
        # A real field only holds a value. What its change sends, the brake catches.
        return say if do == "slide" and any(HARD.search(x) for x in names) else ""
    if do == "drag" and any(_BIN.search(x) for x in names):
        return say
    link = node["role"] == "link" and str(about.get("href", "")).startswith("http")
    for x in names:                          # a headline or a mail in a list may speak of sending
        x = re.sub(r"^\W*(yes|ok(ay)?|please|sure)\b\W*", "", x)
        first = re.match(rf"\W*({HARD.pattern})", x, re.I)
        if link and (_READING.search(x) or not first and x.isascii()):
            continue
        if first or HARD.search(x) and len(x.split()) <= (4 if link else 8):
            return say
    if routine(node, about):
        return ""
    if link:
        first = _rx(rf"\W*({RISKY.pattern})")
        short = [x for x in names if len(x.split()) <= 3]
        return say if any(first.match(x) and not re.match(r"\W*(orders?|posts?|comments?|reports?|messages?|call|"
                                                          r"share|register|sign ?up|join|book|check ?out)\b", x)
                          for x in short) else ""
    if brake and names and all(_OPENS.fullmatch(x) for x in names) and not about.get("submit") and \
            not about.get("filled") and about.get("box") != "dialog":
        return ""
    if any(RISKY.search(x) for x in names):
        return say
    around = plain(about.get("around"))
    if any(SOFT.fullmatch(x) for x in names) and (HEAVY.search(around) or about.get("box") in ("dialog", "alertdialog") and
                                                  (HARD.search(around) or RISKY.search(around))):
        return say
    if about.get("submit") and (about.get("method") == "post" or about.get("filled")):
        return f"submit the form with \"{label}\""
    if not names:
        code = re.sub(r"[-_]|(?<=[a-z])(?=[A-Z])", " ", about.get("hint", ""))
        found = HARD.search(code) or RISKY.search(code)
        if found:
            return f"press a button without a name (its code calls it \"{found.group(0)}\")"
        if any(len(f[1]) > 1 for f in about.get("filled", ())) and not about.get("searchform"):
            return "press a button without a name next to written text"
    return ""


_KEYS = {"esc": "Escape", "escape": "Escape", "enter": "Enter", "return": "Enter", "numpadenter": "Enter", "tab": "Tab",
         "space": "Space", "spacebar": "Space", "up": "ArrowUp", "down": "ArrowDown", "left": "ArrowLeft",
         "right": "ArrowRight", "pageup": "PageUp", "pagedown": "PageDown", "home": "Home", "end": "End",
         "backspace": "Backspace", "delete": "Delete", "del": "Delete", "cmd": "ControlOrMeta",
         "command": "ControlOrMeta", "ctrl": "ControlOrMeta", "control": "ControlOrMeta", "meta": "ControlOrMeta",
         "controlormeta": "ControlOrMeta", "alt": "Alt", "option": "Alt", "shift": "Shift"}
_MOVES = {"Escape", "Tab", "ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight", "PageUp", "PageDown", "Home", "End", "Shift"}


def combo(keys: str) -> list[str]:
    """A key combination in the browser's words. The one reading of it for the
    check and for the hands: they once read it differently."""
    keys = str(keys or "")
    if keys.strip() == "" and keys:
        return ["Space"] if set(keys) == {" "} else ["Enter"]
    keys = keys.strip()
    parts = ["+"] if keys == "+" else [p.strip() for p in keys.split("+") if p.strip()] + (["+"] if keys.endswith("++") else [])
    out = []
    for p in parts:
        name = _KEYS.get(p.lower().replace(" ", "").replace("arrow", ""))
        if not name and p in ("\n", "\r"):
            name = "Enter"
        out.append(name or (p if len(p) == 1 else p[:1].upper() + p[1:]))
    return out


def risky_keys(keys: str, about: dict, host: str) -> str:
    """Keys act on whatever has the focus."""
    parts = combo(keys)
    if not parts:
        return ""
    last, held = parts[-1], set(parts[:-1])
    shown = "+".join(parts).replace("ControlOrMeta", "Ctrl/Cmd")
    tag, kind = about.get("tag", ""), about.get("type", "")
    rich = bool(about.get("editable"))
    line = tag == "input" and kind not in ("submit", "button", "checkbox", "radio", "image", "range", "file", "reset")
    writes = rich or line or tag == "textarea"
    if last not in ("Enter", "Space"):
        if last in _MOVES or writes and last not in ("F5",):
            return ""
        if "ControlOrMeta" in held and last.lower() in ("a", "c"):
            return ""
        return f"press {shown}, a shortcut that may change something on {host}"
    if not writes:
        if tag in ("body", "html", "") and not about.get("text"):
            return "" if not held else f"press {shown}"
        return consequence("click", {"role": "link" if about.get("href") else "button", "name": ""}, about, host)
    if last == "Space":
        return ""
    if tag == "textarea" or rich:
        if "ControlOrMeta" in held or "Alt" in held:
            return f"press {shown}, which sends on many sites"
        if "Shift" in held:
            return ""
        return f"press Enter on {host}, which may send what is written" if rich or CHATS.search(host) else ""
    submitter = {"role": "button", "name": about.get("submitter", "")}
    risky = any(HARD.search(x) or RISKY.search(x) for x in labels(submitter, {}))
    if not risky and (about.get("searchform") or about.get("search") and not about.get("inform") or
                      host in SEARCH_SITES and about.get("search") or about.get("suggests")):
        return ""
    if about.get("login") and SIGN_IN.match(plain(submitter["name"])):
        return ""
    return f"submit the form (Enter works like \"{submitter['name'] or 'its button'}\")" if about.get("inform") else \
        f"press Enter in \"{squash(about.get('name'))[:60] or 'this field'}\" on {host}, which may send it"


def typing(node: dict, about: dict, text: str, host: str, trust: Trust) -> tuple[str, str]:
    """(refusal, question) for writing `text` into this field."""
    name = squash(f"{node.get('name')} {about.get('name')}")
    if node.get("role") in ("button", "link", "menuitem", "tab", "option", "checkbox", "radio", "switch", "slider") or \
            about.get("tag") in ("button", "a") or about.get("type") in ("submit", "button", "image", "reset"):
        return "this is not a text field", ""
    if about.get("tag") == "input" and re.search(r"[\r\n\v\f\x85\u2028\u2029]", text.strip()):
        return "this field takes one line", ""
    if about.get("secret") or node.get("secret") or SECRET_NAME.search(name):
        return ("this field takes a password, code or card number. You never type those: use "
                "sign_in for a saved sign-in, else owner", "")
    for what, field_name in PERSONAL.items():
        if field_name.search(name) and re.search(r"[\w]", text) and not trust.knows(text) and \
                not about.get("search"):
            if what == "date of birth" and len(re.sub(r"\D", "", text)) < 6:
                continue
            if what == "date of birth" and _same_date(text, trust.words):
                continue
            return (f"the owner never gave this {what}. Do not make one up: ask with owner "
                    "(kind info)", "")
    if not trust.named(host) and host not in SEARCH_SITES:
        # What other pages said may not wander to a site the owner did not name.
        bits = {x for x in [plain(text)] if len(x) >= 12} | set(re.findall(r"\d{5,}", re.sub(r"(?<=\d)[ ,.-](?=\d)", "", plain(text))))
        for bit in bits:
            for origin, seen in trust.foreign.items():
                if origin != host and not trust.knows(bit) and (
                        bit in seen or bit.isdigit() and bit in re.sub(r"(?<=\d)[ ,.-](?=\d)", "", seen)):
                    return "", f"copy \"{bit[:40]}\" from {origin} to {host}"
    return "", ""


def _same_date(text: str, words: str) -> bool:
    """1990-05-12 is what the owner meant by 12 May 1990."""
    numbers = [n.lstrip("0") for n in re.findall(r"\d+", plain(text))]
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    words = plain(words)
    said = {n.lstrip("0") for n in re.findall(r"\d+", words)}
    said |= {str(i + 1) for i, m in enumerate(months) if re.search(rf"\b{m}", words)}
    return len(numbers) >= 3 and all(n in said for n in numbers)


def upload(paths: list[str], trust: Trust, host: str) -> tuple[list[Path], str, str]:
    """(files, refusal, question). A file leaves the computer here."""
    files = []
    for p in paths:
        path = Path(str(p)).expanduser()
        try:
            path = path.resolve(strict=True)
        except OSError:
            return [], f"there is no file {p}", ""
        if not path.is_file():
            return [], f"{p} is not a file", ""
        files.append(path)
    if not files:
        return [], "say which file: files [\"/full/path\"]", ""
    private = [f for f in files if _PRIVATE_FILES.search(str(f))]
    if private or not trust.named(host) or not all(plain(f.name) in plain(trust.words) for f in files):
        names = ", ".join(str(f) for f in files)
        return files, "", f"give {host} the file {names}"
    return files, "", ""


def refused_page(url: str, trust: Trust) -> str:
    """A click or redirect can lead where the model may not go by itself."""
    scheme = url.split(":", 1)[0].lower()
    if scheme in ("chrome", "edge", "brave", "file", "devtools", "view-source", "chrome-extension"):
        return "" if url.startswith(("chrome://newtab", "chrome://new-tab", "chrome-error:")) else \
            "this is a page of the browser or the computer itself, which I do not operate"
    host = host_of(url)
    if scheme in ("http", "https") and is_local(host) and not trust.wrote(urlsplit(url).netloc):
        return "this address is inside this computer or network and the owner did not name it"
    return ""
