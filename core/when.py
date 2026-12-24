"""Understand when: English, Bengali and Banglish, as people say it.

    parse("kal bikal 5 tay")            -> tomorrow 17:00
    parse("প্রতিদিন রাত ৯টায়")            -> 21:00, repeat daily
    parse("in 20 minutes")              -> now + 20 min
    parse("every friday at 10")         -> repeat weekly:4

`guessed` names what had to be assumed, so the caller can say it out loud.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timedelta

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
          "september", "october", "november", "december")


@dataclass
class When:
    due: datetime
    repeat: str = ""        # see core.reminders.next_after
    until: str = ""         # YYYY-MM-DD, last day of a repeat
    guessed: str = ""       # what was assumed
    rest: str = ""          # the words that were not about time
    dated: bool = False     # a day was named
    timed: bool = False     # a clock time was named
    fixed: bool = False     # counted from now, or complete: no other date or time fits it
    left: list[str] = field(default_factory=list)     # time words that were NOT understood
    more: list["When"] = field(default_factory=list)  # further clock times: "8 am and 8 pm"


class Past(ValueError):
    """The moment named is already over."""


def _n(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _table(spec: str) -> dict[str, str]:
    out = {}
    for line in spec.strip().splitlines():
        canon, words = line.split("=", 1)
        for w in words.split():
            out[_n(w)] = canon.strip()
    return out


_WORDS = _table("""
tomorrow = tomorrow tmrw tomorow kal kalke kalk kalkei agamikal agamikalke কাল কালকে আগামীকাল আগামিকাল কালকেই
today = today aj ajke ajkei আজ আজকে আজকেই
overmorrow = porshu porsu parshu পরশু পরশুদিন
tonight = tonight
dawn = dawn bhor bhore vor vore ভোর ভোরে
morning = morning sokal sokale shokal shokale sokaal সকাল সকালে সকালবেলা
noon = noon dupur dupure দুপুর দুপুরে দুপুরবেলা
afternoon = afternoon bikal bikale bikel bikele বিকাল বিকালে বিকেল বিকেলে বিকেলবেলা
evening = evening sondha sondhay sondhya shondha shondhay sandhya সন্ধ্যা সন্ধ্যায় সন্ধায় সন্ধা
night = night raat raate raatre rat ratre রাত রাতে রাত্রে
midnight = midnight
oclock = oclock tay টা টায় টার টাতে
minute = minute minutes min mins minit minuter মিনিট মিনিটের
second = second seconds sec secs সেকেন্ড
hour = hour hours hr hrs ghonta ghontar ghonta ghontay ঘণ্টা ঘন্টা ঘণ্টার ঘন্টার
day = day days din diner দিন দিনের
week = week weeks soptaho shoptaho sopta hopta সপ্তাহ সপ্তাহের হপ্তা
month = month months mash mas masher maser mashe mase মাস মাসে মাসের
year = year years bochor bochhor bochore বছর বছরে বছরের
after = after por pore পর পরে later
every = every each proti prottek প্রতি প্রত্যেক
daily = daily everyday protidin rojroj roj প্রতিদিন রোজ প্রত্যহ
weekdays = weekdays weekday
until = until till porjonto পর্যন্ত
before = before আগে
date = tarikh tarikhe তারিখ তারিখে
next = next agami আগামী সামনের porer পরের
during = dhore ধরে jabot যাবত
half = sare share shade সাড়ে
quarter_past = soa shoa sowa সোয়া
quarter_to = poune pone পৌনে
1.5 = derta der dersho দেড় দেড়টা দেড়টায়
2.5 = arai araita aray আড়াই আড়াইটা আড়াইটায়
0.5 = adha adh আধা আধ
and = and ar r আর এবং ও
am = am a.m
pm = pm p.m
monday = monday sombar shombar সোমবার
tuesday = tuesday mongolbar mongalbar মঙ্গলবার
wednesday = wednesday budhbar budbar বুধবার
thursday = thursday brihospotibar brihoshpotibar bishudbar বৃহস্পতিবার বিষ্যুদবার
friday = friday shukrobar sukrobar shukrabar শুক্রবার
saturday = saturday shonibar sonibar shanibar শনিবার
sunday = sunday robibar rabibar রবিবার রোববার
every monday = mondays
every tuesday = tuesdays
every wednesday = wednesdays
every thursday = thursdays
every friday = fridays
every saturday = saturdays
every sunday = sundays
january = january jan জানুয়ারি জানুয়ারী
february = february feb ফেব্রুয়ারি ফেব্রুয়ারী
march = march mar মার্চ
april = april apr এপ্রিল
may = may মে
june = june jun জুন
july = july jul জুলাই
august = august aug আগস্ট অগাস্ট
september = september sep sept সেপ্টেম্বর
october = october oct অক্টোবর
november = november nov নভেম্বর
december = december dec ডিসেম্বর
""")
_NUMBERS = _table("""
1 = one ek এক একটা একটায়
2 = two dui duita দুই দুইটা দুইটায় দুটো দুটায়
3 = three tin tinta তিন তিনটা তিনটায় তিনটে
4 = four char charta চার চারটা চারটায় চারটে
5 = five pach panch pachta pachtay পাঁচ পাঁচটা পাঁচটায়
6 = six choy chhoy chhoi choi ছয় ছয়টা ছয়টায় ছটা ছটায়
7 = seven sat shat satta সাত সাতটা সাতটায়
8 = eight at aat atta আট আটটা আটটায়
9 = nine noy noi noyta নয় নয়টা নয়টায় নটা নটায়
10 = ten dosh dos doshta দশ দশটা দশটায়
11 = eleven egaro এগারো এগারোটা এগারোটায় এগারটা এগারটায়
12 = twelve baro বারো বারোটা বারোটায় বারটা বারটায়
15 = fifteen ponero পনেরো পনের
20 = twenty bish bis বিশ কুড়ি
30 = thirty trish tirish ত্রিশ তিরিশ
45 = fortyfive poytallish পঁয়তাল্লিশ
""")
# Short names are ordinary words too (mon: mind, sat: seven, sun), so they need company.
_SHORT_DAY = {"mon": "monday", "tue": "tuesday", "tues": "tuesday", "wed": "wednesday",
              "thu": "thursday", "thur": "thursday", "thurs": "thursday", "fri": "friday",
              "sat": "saturday", "sun": "sunday"}
_NOT_TIME = {"and", "after", "before", "next", "during"}      # may stay over without harm
_TOKEN = re.compile(r"\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}(?:/\d{2,4})?|\d{1,2}:\d{2}|\d+(?:\.\d+)?"
                    r"|[a-z][a-z'.]*[a-z]|[a-z]|[\u0980-\u09ff]+|[^\s\w]")
_UNIT = r"(second|minute|hour|day|week|month|year)"
_NUM = r"(\d+(?:\.\d+)?)"
_PART = r"(dawn|morning|noon|afternoon|evening|night)"
_DOW = "(" + "|".join(DAYS) + ")"
_MON = "(" + "|".join(MONTHS) + ")"
_DEFAULT = {"dawn": 5, "morning": 8, "noon": 13, "afternoon": 16, "evening": 19, "night": 21}


class _Text:
    """Canonical words, remembering which original words each came from."""

    def __init__(self, text: str):
        text = _n(text).translate({0x09e6 + i: str(i) for i in range(10)})
        self.orig = [(m[0], m.start(), m.end()) for m in _TOKEN.finditer(text.lower())]
        self.source = text
        words = [w for w, _s, _e in self.orig]
        canon = [self._word(words, i) for i in range(len(words))]
        self._short_days(words, canon)
        for i in range(len(canon) - 1, -1, -1):       # number words, seen from the right
            nxt = canon[i + 1] if i + 1 < len(canon) else ""
            prev = canon[i - 1] if i else ""
            w = words[i]
            if canon[i] in DAYS:
                continue
            if re.fullmatch(r"(?:[01]?\d|2[0-3])\.[0-5]\d", w) and (      # 5.30 tay, at 8.30
                    re.fullmatch("oclock|am|pm|" + _PART, nxt)
                    or re.fullmatch("at|by|" + _PART, prev) and not re.fullmatch(_UNIT, nxt)):
                canon[i] = w.replace(".", ":")
                continue
            if w == "at" and not (                    # আট, or only the English word
                    re.fullmatch(_UNIT + "|oclock|am|pm", nxt)
                    or re.fullmatch(_PART + "|half|quarter_past|quarter_to", prev)
                    and nxt in ("", ",")):
                continue
            if w in _NUMBERS and (
                    re.search(r"(টা|টায়|টে|টো|ta|tay)$", _n(w)) and len(w) > 3
                    or re.fullmatch(_UNIT + "|oclock|am|pm", nxt)
                    or re.fullmatch(_PART + "|half|quarter_past|quarter_to", prev)
                    or prev in ("at", "every", "past") or prev == "to" and words[i - 2:i - 1] == ["quarter"]):
                canon[i] = _NUMBERS[w]
                if re.search(r"(টা|টায়|টে|টো|ta|tay)$", _n(w)) and nxt != "oclock":
                    canon[i] += "@"                    # the o'clock was part of the word
        self.canon, self.at, pos = [], [], 0
        for i, w in enumerate(canon):
            for piece in ([w[:-1], "oclock"] if w.endswith("@") else w.split()):
                self.canon.append(piece)
                self.at.append((pos, pos + len(piece), i))
                pos += len(piece) + 1
        self.line = " ".join(self.canon)
        self.used: set[int] = set()
        self.since = 0                                 # look only behind this place

    @staticmethod
    def _short_days(words: list[str], canon: list[str]) -> None:
        for i, w in enumerate(words):
            if w not in _SHORT_DAY:
                continue
            near = [x for x in words[:i][::-1] if x not in (",", "/", "&", "and", ".")][:1] + \
                   [x for x in words[i + 1:] if x not in (",", "/", "&", "and", ".")][:1]
            after = words[i + 1:i + 3]
            if any(x in _SHORT_DAY or _WORDS.get(x) in DAYS for x in near) \
                    or i and words[i - 1] in ("every", "on", "next", "this", "until") \
                    and _WORDS.get("".join(after[:1])) not in ("day", "oclock") \
                    or re.match(r"(?:at )?\d", " ".join(after)):
                canon[i] = _SHORT_DAY[w]

    @staticmethod
    def _word(words: list[str], i: int) -> str:
        w = words[i]
        before = words[i - 1] if i else ""
        if w in ("ta", "tar", "o'clock"):
            return "oclock" if re.match(r"[\d:.]+$", before) or before in _NUMBERS \
                or before in _WORDS and _WORDS[before] in ("1.5", "2.5") else w
        if w == "rate":
            return "night" if i + 1 < len(words) and (words[i + 1][0].isdigit()
                                                      or words[i + 1] in _NUMBERS) else w
        if w in ("age", "agey"):                       # before; in English how old
            return "before" if _WORDS.get(before) in (
                "second", "minute", "hour", "day", "week", "month") else w
        if w in ("por", "r", "mas", "pone", "may", "mar", "der", "min", "sec", "share", "date"):
            # Ordinary words in English or Banglish too: only next to a number.
            near = before + " " + (words[i + 1] if i + 1 < len(words) else "")
            if not re.search(r"\d", near) and not any(
                    x in _NUMBERS or w == x == "por" or _WORDS.get(x) in ("minute", "hour", "day", "week", "month",
                                                       "every")
                    for x in near.split()):
                return w
        return _WORDS.get(w, w)

    def _words_of(self, m) -> set[int]:
        return {i for s, e, i in self.at if s < m.end() and e > m.start()}

    def find(self, pattern: str) -> list:
        """Every match among the unused words."""
        line = list(self.line)
        for start, end, i in self.at:
            if i in self.used:
                line[start:end] = "#" * (end - start)
        return [m for m in re.finditer(r"(?<!\S)(?:" + pattern + r")(?!\S)", "".join(line))
                if m.end() > m.start() >= self.since]

    def take(self, pattern: str):
        """Find `pattern` among unused words, mark them used."""
        m = next(iter(self.find(pattern)), None)
        if m:
            self.used |= self._words_of(m)
        return m

    def left(self) -> list[str]:
        """Unused words that say something about time: not understood, so not to be hidden."""
        known = set(" ".join(_WORDS.values()).split()) - _NOT_TIME
        return [self.orig[i][0] for w, (_s, _e, i) in zip(self.canon, self.at)
                if i not in self.used and (w in known or w[0].isdigit()
                                           or self.orig[i][0] in _NUMBERS and w != "at")]

    def rest(self) -> str:
        keep = [(s, e) for i, (_w, s, e) in enumerate(self.orig) if i not in self.used]
        out = re.sub(r"\s+", " ", " ".join(self.source[s:e] for s, e in keep))
        return re.sub(r"\s+([,.!?;:।])", r"\1", out).strip(" ,.;:।-")


def _num(text) -> float:
    return float(text)


def _step(n: float, unit: str) -> timedelta | None:
    return {"second": timedelta(seconds=n), "minute": timedelta(minutes=n),
            "hour": timedelta(hours=n), "day": timedelta(days=n),
            "week": timedelta(weeks=n)}.get(unit)


def add_months(d: datetime, n: int, day: int | None = None) -> datetime:
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    want = day or d.day
    while True:
        try:
            return d.replace(year=y, month=m + 1, day=want)
        except ValueError:
            want -= 1


def _hour(h: int, part: str) -> tuple[int, int]:
    """(hour, days to add) for an hour said together with a part of the day."""
    if h > 12:
        return h, 0
    if part == "dawn":
        return h % 12, 0
    if part == "morning":
        return (h if h != 12 else 12), 0
    if part == "noon":
        return (h if h in (11, 12) else h + 12), 0
    if part in ("afternoon", "evening"):
        return (12 if h == 12 else h + 12), 0
    return (h + 12, 0) if 5 <= h <= 11 else (h % 12, 1)          # night


_HM = r"(\d{1,2})(?::(\d{2}))?"
_ANY_CLOCK = (r"\d{1,2}(?::\d{2})? (?:oclock|am|pm)|\d{1,2}:\d{2}|at \d{1,2}|" + _PART
              + r" \d{1,2}(?::\d{2})?")


def _part_of(t: _Text, clock) -> str:
    """The part of the day that belongs to this clock time and not to another one."""
    def gap(a, b):
        return max(a.start() - b.end(), b.start() - a.end(), 0)
    parts = t.find(r"(?:in the |at )?(?:" + _PART + "|tonight)")
    if not parts:
        return ""
    best = min(parts, key=lambda m: gap(m, clock))
    for other in t.find(_ANY_CLOCK):
        nearer = gap(best, other) - gap(best, clock)
        if nearer < 0 or nearer == 0 and other.start() > best.start() \
                and not best[0].startswith(("at ", "in ")):
            return ""
    t.used |= t._words_of(best)
    if best[0].endswith("tonight"):
        t.night = True
        return "night"
    return best[1]


def _range(t: _Text):
    """"5 to 6 pm": the start. The end is not a second time."""
    m = next((m for m in t.find(r"(?:at |from )?" + _HM + r"(?: (am|pm|oclock))? (?:to|until|-|–|theke) "
                                + _HM + r"(?: (am|pm|oclock))?")
              if m[2] or m[3] or m[5] or m[6]), None)
    if not m:
        return None
    t.used |= t._words_of(m)
    h, mi, mark = int(m[1]), int(m[2] or 0), m[3]
    if mark not in ("am", "pm") and m[6] in ("am", "pm") and h <= 12:
        end = int(m[4]) % 12 + (12 if m[6] == "pm" else 0)
        mark = m[6] if h % 12 + (12 if m[6] == "pm" else 0) <= end else "am"
    return m, h, mi, mark in ("am", "pm") and mark


def _clock(t: _Text):
    """(hour, minute, part, sure) or None. sure: no a.m./p.m. was left open."""
    part = ""
    span = _range(t)
    m = None if span else t.take(
        r"(?:at |by |before )?(half|quarter_past|quarter_to|quarter past|quarter to)(?: past)? "
        r"(\d{1,2})(?: oclock)?(?: (am|pm))?")
    if span:
        m, h, mi, mark = span
        if mark:
            if not 1 <= h <= 12 or mi > 59:
                raise ValueError("that is not a time of day")
            return h % 12 + (12 if mark == "pm" else 0), mi, "", True
    elif m:
        h, mi = int(m[2]), {"half": 30, "quarter_past": 15, "quarter past": 15}.get(m[1], -15)
        if mi < 0:
            h, mi = (h - 1) or 12, 45
        if m[3]:
            return h % 12 + (12 if m[3] == "pm" else 0), mi, "", True
    else:
        m = t.take(r"(?:at |by |before )?(1\.5|2\.5) oclock") or t.take(_PART + r" (1\.5|2\.5)")
        if m:
            h, mi = int(float(m[m.lastindex])), 30
            if m.lastindex == 2:
                part = m[1]
        else:
            m = t.take(r"(?:at |by |before |around )?" + _HM + r" ?(am|pm)(?: ?\.)?")
            if m:
                h, mi = int(m[1]), int(m[2] or 0)
                if not 1 <= h <= 12 or mi > 59:
                    raise ValueError("that is not a time of day")
                _part_of(t, m)
                return h % 12 + (12 if m[3] == "pm" else 0), mi, "", True
            m = (t.take(r"(?:at |by |before |around )?" + _HM + r" oclock")
                 or t.take(r"(?:at |by |before |around )?(\d{1,2}):(\d{2})")
                 or t.take(r"(?:at|by|before|around) (\d{1,2})()(?! (?:%|" + _MON + "|" + _UNIT
                           + "))"))
            if m:
                h, mi = int(m[1]), int(m[2] or 0)
                if re.search(r"(?<!\d)0\d:", m[0]) or h == 0:
                    _part_of(t, m)
                    if h > 23 or mi > 59:
                        raise ValueError("that is not a time of day")
                    return h, mi, "", True
            else:
                m = t.take(_PART + r" " + _HM + r"(?! (?:date|" + _MON[1:-1] + "|" + _UNIT[1:-1]
                           + "))")
                if m:
                    part, h, mi = m[1], int(m[2]), int(m[3] or 0)
                elif t.take("midnight"):
                    return 0, 0, "midnight", True
                else:
                    return None
    if h > 23 or mi > 59:
        raise ValueError("that is not a time of day")
    part = part or _part_of(t, m)
    return h, mi, part, bool(part) or h > 12


def _repeat(t: _Text, now: datetime):
    """(repeat, weekday set) — the clock time is read separately."""
    m = t.take(r"(?:(once|twice|thrice)|(\d+) times?)(?: a| an| per| every| in a)? (day|week|month)"
               r"|(?:dine|day|দিনে) (?:(\d+) (?:bar|বার))|(twice|thrice) daily|daily (twice|thrice)")
    if m:
        word = m[1] or m[5] or m[6]
        n = {"once": 1, "twice": 2, "thrice": 3}[word] if word else int(m[2] or m[4])
        if n > 1 and (m[3] or "day") != "day":
            raise ValueError("say which days it is on")
        t.times = n
        return {"week": "weekly", "month": "monthly"}.get(m[3], "daily")
    if t.take(r"(?:every (?:other|alternate|second)|alternate|1) day(?: after after)?") \
            if re.search("other|alternate|second|1 day after after", t.line) else None:
        return "every:2d"
    m = t.take(r"every " + _DOW + r"(?:(?: [,/&])?(?: and)?(?: every)? " + _DOW + r")*")
    if m:
        days = sorted({DAYS.index(w) for w in m[0].split() if w in DAYS})
        return "weekly:" + ",".join(map(str, days))
    if t.take(r"(?:every |on )?weekdays"):
        return "weekly:" + ("0,1,2,3,6" if _weekend_is_friday() else "0,1,2,3,4")
    m = t.take(r"every month(?: on)?(?: the)? (\d{1,2})(?: ?(?:st|nd|rd|th))?(?: date)?"
               r"(?! ?(?:oclock|am|pm|:))") or t.take(
        r"(\d{1,2})(?: ?(?:st|nd|rd|th))?(?: date)?(?: of)? every month")
    if m:
        if not 1 <= int(m[1]) <= 31:
            raise ValueError("a month has no such day")
        return f"monthly:{int(m[1])}"
    if t.take("every month|monthly"):
        return "monthly"
    if t.take("every year|yearly|annually"):
        return "yearly"
    if t.take("every week|weekly"):
        return "weekly"
    if t.take("daily|every day"):
        return "daily"
    m = t.take(r"every " + _PART)
    if m:
        t.part = m[1]
        return "daily"
    m = t.take(r"(?:every )?" + _NUM + " " + _UNIT + " after after") or t.take(
        r"every " + _NUM + " " + _UNIT + "(?: after)?") or t.take("every ()(hour|minute)")
    if m:
        n, unit = _num(m[1] or 1), m[2]
        if unit in ("month", "year"):
            return "monthly" if unit == "month" and n == 1 else "yearly" if unit == "year" \
                and n == 1 else ""
        minutes = _step(n, unit).total_seconds() / 60
        if minutes < 1:
            raise ValueError("a repeat needs at least one minute between")
        if minutes % 1440 == 0:
            return "daily" if minutes == 1440 else f"every:{int(minutes // 1440)}d"
        return f"every:{int(minutes)}m"
    return ""


def _weekend_is_friday() -> bool:
    """Bangladesh and its neighbours in rhythm rest on Friday and Saturday."""
    import time
    return -time.timezone == 6 * 3600 or -time.timezone == 3 * 3600


def _day(t: _Text, now: datetime):
    """(date, how) named in the text, or None."""
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    m = t.take(r"(?:on )?" + _DOW + " (?:of )?next week") or t.take("next week(?: on)? " + _DOW)
    if m:                                             # the week after this one, from Monday
        return midnight + timedelta(days=7 - now.weekday() + DAYS.index(m[1])), "day"
    m = t.take(r"(?:on |by |before )?(\d{4})-(\d{2})-(\d{2})")
    if m:
        return datetime(int(m[1]), int(m[2]), int(m[3])), "date"
    m = t.take(r"(?:on |by |before )?(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?")
    if m:                                             # day first, as in Bangladesh
        d, mo = int(m[1]), int(m[2])
        if mo > 12 >= d:
            d, mo = mo, d
        return _future(now, mo, d, int(m[3]) if m[3] else None), "date"
    m = t.take(r"(?:on |by |before )?(?:the )?(\d{1,2})(?: ?(?:st|nd|rd|th|e|ই|শে))?(?: of)? "
               + _MON + r"(?: ,)?(?: (\d{4}))?")
    if m:
        return _future(now, MONTHS.index(m[2]) + 1, int(m[1]), m[3] and int(m[3])), "date"
    m = t.take(r"(?:on |by |before )?" + _MON + r" (\d{1,2})(?: ?(?:st|nd|rd|th))?"
               r"(?: ,)?(?: (\d{4}))?(?! ?(?:oclock|am|pm))")
    if m:
        return _future(now, MONTHS.index(m[1]) + 1, int(m[2]), m[3] and int(m[3])), "date"
    m = t.take(r"(\d{1,2}) date") or t.take(r"on the (\d{1,2}) ?(?:st|nd|rd|th)")
    if m:
        d = int(m[1])
        if not 1 <= d <= 31:
            raise ValueError("a month has no such day")
        for n in range(13):
            got = add_months(midnight.replace(day=1), n, d)
            if got.day == d and got >= midnight:
                return got, "date"
    if t.take("day after tomorrow|(?:on )?overmorrow"):
        return midnight + timedelta(days=2), "day"
    if t.take("(?:by |before )?tomorrow"):
        return midnight + timedelta(days=1), "day"
    if t.take("(?:by |before )?today"):
        return midnight, "day"
    m = t.take(r"(?:on |by |before |this )?(next )?" + _DOW)
    if m:
        ahead = (DAYS.index(m[2]) - now.weekday()) % 7
        return midnight + timedelta(days=ahead), "weekday"
    m = t.take("next (week|month)")
    if m:
        return (midnight + timedelta(days=7) if m[1] == "week" else add_months(midnight, 1)), "day"
    return None


def _future(now: datetime, month: int, day: int, year: int | None) -> datetime:
    if year and year < 100:
        year += 2000
    got = datetime(year or now.year, month, day)      # ValueError for 31 February
    if not year and got.date() < now.date():
        got = add_months(got, 12)
    return got


def parse(text: str, now: datetime | None = None) -> When | None:
    """None when the text names no time. Past when it is over. ValueError when it
    names something that does not exist."""
    now = (now or datetime.now()).replace(microsecond=0)
    t = _Text(str(text or ""))
    if not t.line:
        return None
    t.part, t.night, t.times = "", False, 0
    # "2026-12-25 17:05" comes from a program and is meant literally.
    iso = re.fullmatch(r"\s*(\d{4}-\d{2}-\d{2})[ T](\d{1,2}):(\d{2})(?::\d{2})?\s*", t.source)
    if iso:
        due = datetime.strptime(iso[1], "%Y-%m-%d").replace(hour=int(iso[2]), minute=int(iso[3]))
        if due <= now:
            raise Past(f"{due:%d %b %Y %H:%M} is already over")
        return When(due, dated=True, timed=True, fixed=True)

    ahead = t.take(_NUM + " " + _UNIT + " before") or t.take(
        "(half an?|an?|1) (minute|hour|day|week) before")      # "1 hour before 5 pm"
    repeat = _repeat(t, now)
    until, span = "", None
    if repeat:
        m = t.take(r"(?:for |next )?(\d+) (day|week|month)(?: during)?")
        if m:
            span = int(m[1]), m[2]                    # counted from the first time, below
        last = t.take("until")
        if last:
            t.since = last.end()
            end = _day(t, now)
            t.since = 0
            end = end or _day(t, now)
            if end is None:
                raise ValueError("I did not understand until which day")
            until = f"{end[0]:%Y-%m-%d}"
    else:
        m = (t.take(r"(?:in |after )" + _NUM + " " + _UNIT + r"(?:(?: and)? (\d+) " + _UNIT
                    + r")?(?: from now)?")
             or t.take(_NUM + " " + _UNIT + r"(?:(?: and)? (\d+) " + _UNIT
                       + r")? (?:after|from now)")
             or t.take(r"(?:in |after )(?:an?|half an?) (?:hour|minute|week|month|day)")
             or t.take(r"(?:an?|half an?) (?:hour|minute|week|month|day) (?:after|from now)"))
        if m:
            if m.lastindex:
                pairs = [(_num(m[1]), m[2])] + ([(_num(m[3]), m[4])] if m[3] else [])
            else:
                pairs = [(0.5 if "half" in m[0] else 1.0, re.search(_UNIT, m[0])[1])]
            due = now
            for n, unit in pairs:
                due = add_months(due, int(n) * (12 if unit == "year" else 1)) \
                    if unit in ("month", "year") else due + _step(n, unit)
            far = any(u in ("day", "week", "month", "year") for _n2, u in pairs)
            clock = _clock(t) if far else None
            if clock:
                h, mi, part, _sure = clock
                h, plus = _hour(h, part) if part and part != "midnight" else (h, 0)
                due = due.replace(hour=h, minute=mi, second=0) + timedelta(days=plus)
            return When(due, rest=t.rest(), dated=far, timed=not far or bool(clock), fixed=True,
                        left=t.left())

    clocks = []
    while len(clocks) < 12 and (one := _clock(t)):
        if one not in clocks:                         # "every day at 21:00", and 21:00 again
            clocks.append(one)
    if t.times > 1 and len(clocks) != t.times:
        raise ValueError(f"say all {t.times} times of the day")
    day = _day(t, now)
    part = t.part
    if not part and not all(c[2] for c in clocks) or not clocks and not part:
        p = t.take(r"(?:in the |at )?" + _PART)
        part = p[1] if p else ""
        if not part and t.take("tonight"):
            part, t.night = "night", True
    if not clocks and day is None and not part and not repeat:
        return None
    got = [_moment(t, now, c, day, c and c[2] or part, repeat, until, span)
           for c in clocks or [None]]
    if ahead:
        if repeat:
            raise ValueError("say the time itself, not how long before")
        n, unit = 0.5 if ahead[1].startswith("half") else 1.0 if ahead[1][0] == "a" \
            else _num(ahead[1]), ahead[2]
        for g in got:
            g.due = add_months(g.due, -int(n) * (12 if unit == "year" else 1)) \
                if unit in ("month", "year") else g.due - _step(n, unit)
            if g.due <= now:
                raise Past(f"{g.due:%d %b %Y %H:%M} is already over")
    got.sort(key=lambda g: g.due)
    got[0].more, got[0].left = got[1:], t.left()
    return got[0]


def _moment(t: _Text, now: datetime, clock, day, part: str, repeat: str, until: str,
            span) -> When:
    """The first time this clock time comes round."""
    guessed, plus = "", 0
    options: list[int]
    if clock:
        h, mi, _p, sure = clock
        if part and part != "midnight" and not (sure and not clock[2]):
            h, plus = _hour(h, part)
            options = [h]
        elif sure:
            options = [h]
            plus = 1 if part == "midnight" else 0
        else:
            options = [h % 12, h % 12 + 12]
    else:
        mi, options = 0, [12 if part == "noon" and "noon" in t.source else _DEFAULT.get(part, 9)]
        guessed = "the time of day was not said"

    def last(due: datetime) -> str:
        if not span:
            return until
        end = add_months(due, span[0]) if span[1] == "month" else due + _step(*span)
        return f"{end - timedelta(days=1):%Y-%m-%d}"

    base = day[0] if day else now.replace(hour=0, minute=0, second=0, microsecond=0)
    if repeat.startswith("every:") and not clock and not day:
        n, unit = int(repeat[6:-1]), repeat[-1]
        due = now + (timedelta(minutes=n) if unit == "m" else timedelta(days=n))
        return When(due, repeat, last(due), "", t.rest(), False, True, True)

    def at(d: datetime, hour: int) -> datetime:
        return d.replace(hour=hour, minute=mi) + timedelta(days=plus)

    if len(options) == 2:
        guessed = "morning or evening was not said"
        awake = [o for o in options if 7 <= o <= 18] or options
        if day or repeat:
            tries = [at(base, awake[0])] + [at(base, o) for o in options if o != awake[0]]
        else:
            tries = sorted(at(base + timedelta(days=n), o) for n in (0, 1) for o in options)
            # The next one that a person would be awake for.
            tries = [x for x in tries if 7 <= x.hour <= 23] + tries
        due = next((x for x in tries if x > now), tries[0])
    else:
        due = at(base, options[0])
        if plus and not day and not repeat and due - timedelta(days=1) > now:
            due -= timedelta(days=1)                  # 1 at night, said at half past midnight

    if repeat:
        kind, _, arg = repeat.partition(":")
        if kind == "weekly":
            days = [int(x) for x in arg.split(",")] if arg else [
                day[0].weekday() if day else now.weekday()]
            repeat = "weekly:" + ",".join(map(str, days))
            due = next(x for n in range(9) for x in [at(base + timedelta(days=n), due.hour)]
                       if (x - timedelta(days=plus)).weekday() in days and x > now)
        elif kind == "monthly":
            want = int(arg) if arg else (day[0].day if day else now.day)
            repeat = f"monthly:{want}"
            due = next(x for n in range(3) for x in [
                add_months(due.replace(day=1), n, want)] if x > now)
        elif kind == "yearly":
            repeat = f"yearly:{due:%m-%d}"
            while due <= now:
                due = add_months(due, 12, int(repeat[-2:]))
        else:
            while due <= now:
                due += timedelta(days=1)
    elif due <= now:
        if day is None:
            due += timedelta(days=1)
        elif day[1] == "weekday":
            due += timedelta(days=7)
        else:
            raise Past(f"{due:%d %b %Y %H:%M} is already over")
    return When(due, repeat, last(due) if repeat else "", guessed, t.rest(), bool(day), bool(clock))


def say(d: datetime, now: datetime | None = None) -> str:
    """The moment in full, with how far away it is, so a wrong one is heard."""
    now = now or datetime.now()
    mins = round((d - now).total_seconds() / 60)
    past, mins = mins < 0, abs(mins)
    if mins < 60:
        far = f"{mins} min"
    elif mins < 1440:
        far = f"{mins // 60} h" + (f" {mins % 60} min" if mins % 60 else "")
    else:
        far = f"{(d.date() - now.date()).days if not past else mins // 1440} days"
        far = "1 day" if far == "1 days" else far
    name = {0: "today", 1: "tomorrow", -1: "yesterday"}.get((d.date() - now.date()).days, "")
    clock = d.strftime("%I:%M %p").lstrip("0")
    return (f"{name + ', ' if name else ''}{d:%A} {d.day} {d:%B %Y}, {clock} "
            f"({far + ' ago' if past else 'in ' + far})")
