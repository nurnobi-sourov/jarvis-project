"""Answer-relevance hard guard: user says A, Jarvis must answer A.

WHY (2026-12-23 01:20): user rightly asked — if this fix makes Jarvis
answer correctly, why was it not done earlier? Honest audit of drift:
  1. Live audio streams to the speaker BEFORE the output transcript is
     complete, and nothing compared the answer against the ask. A
     B-answer was already heard before any code saw its text.
  2. Stale context: pending tool results / previous topic could be
     answered instead of the LATEST utterance.
  3. Garbled transcription repaired toward a familiar topic, not the
     words actually said.
  4. Model improvisation: prompt rules existed, but no code gate —
     a rule the model can ignore is not a guard.

This module is the code gate:
  - anchor(): restate the exact latest utterance internally — topic
    tokens, question type, entities/numbers, negations. First
    communication needs no prior context; latest utterance wins over
    any stale topic.
  - check_answer(): pre-delivery relevance — topic overlap, question
    type match, entity coverage, stale-topic detection, generic
    filler. Mismatch = do not deliver; correct/regenerate anchored.
  - CorrectionMemory: user corrections ("na, ami X bolsi") are learned
    as banned drift signatures so the same B-answer never repeats.
Pure/deterministic, fuzz-testable.
"""
from __future__ import annotations

import hashlib
import re

_STOP = set("""ami tumi se eta ota eita oita ki keno kivabe kokhon kothay
konta ke kar jonno bolo boloto dao koro korba hobe ache nai na ha
the a an is are was were do does did what why how when where which
who please jarvis ekta ekhon tahole ar o to ye mane mane hocche
korte chai chao pari parbo hobe holo korchi korbo dichhi diccho
bolchi bolcho shuno dekho nao jao aso thako rakho""".split())
# Synonym canonicalisation so Banglish/Bengali/English match each other.
_SYN = {
    "dam": "price", "দাম": "price", "price": "price", "rate": "price",
    "abohawa": "weather", "আবহাওয়া": "weather", "weather": "weather",
    "kholo": "open", "খোলো": "open", "open": "open", "chalao": "play",
    "play": "play", "bondho": "close", "বন্ধ": "close", "close": "close",
    "profile": "profile", "প্রোফাইল": "profile", "tab": "tab",
    "ট্যাব": "tab", "sound": "sound", "শব্দ": "sound", "audio": "sound",
    "voice": "voice", "কথা": "voice", "budget": "budget",
    "বাজেট": "budget", "campaign": "campaign", "ক্যাম্পেইন": "campaign",
    "channel": "channel", "চ্যানেল": "channel", "video": "video",
    "ভিডিও": "video", "report": "report", "রিপোর্ট": "report",
    "window": "window", "screen": "screen", "display": "screen",
    "percent": "percent", "parsent": "percent", "শতাংশ": "percent",
    "grow": "grow", "boro": "grow", "baraw": "grow",
    "problem": "problem", "সমস্যা": "problem", "shomossha": "problem",
    "kaj": "work", "কাজ": "work", "work": "work", "task": "work",
    "answer": "answer", "উত্তর": "answer", "uttor": "answer",
    "email": "email", "file": "file", "folder": "folder",
    "downloads": "downloads", "organize": "organize", "sajao": "organize",
    "youtube": "youtube", "facebook": "facebook", "google": "google",
    "sheet": "sheet", "figma": "figma", "capcut": "capcut",
    "dollar": "dollar", "taka": "taka", "টাকা": "taka",
    "nvidia": "nvidia", "stock": "stock", "share": "stock",
    "bluetooth": "bluetooth", "mic": "mic", "microphone": "mic",
    "speaker": "speaker", "update": "update", "test": "test",
    "memory": "memory", "মেমরি": "memory", "context": "context",
    "intent": "intent", "notification": "notification",
}
_QTYPES = [
    ("why", r"\b(keno|কেন|why)\b"),
    ("how", r"\b(kivabe|কিভাবে|how|kemon kore)\b"),
    ("when", r"\b(kokhon|কখন|when|koyta baje)\b"),
    ("where", r"\b(kothay|কোথায়|where)\b"),
    ("which", r"\b(konta|কোনটা|which)\b"),
    ("how_much", r"\b(koto|কত|how much|how many|dam|দাম)\b"),
    ("status", r"\b(ki obostha|কি অবস্থা|update ki|holo ki|hoiche ki|"
               r"status|kotodur|কতদূর)\b"),
    ("command", r"\b(kholo|koro|dao|banaw|chalao|bondho|pathao|"
                r"organize|likho|খোলো|করো|দাও|বানাও)\b"),
    ("yes_no", r"\b(ki|কি|hobe ki|parba ki|ache ki)\b.*\?|"
               r"(parba|hobe|ache|jabe)\s*(ki|কি)\b"),
]
_GENERIC = ("ami apnake sahajjo korte pari", "how can i help",
            "ki korte pari apnar jonno", "bolun ki lagbe",
            "as an ai", "ami ekta ai", "doya kore bolun")
_CORRECTION = re.compile(
    r"\b(na na|na,|nah|wrong|bhul|ভুল|eta na|oita na|ami bolsi|"
    r"ami bolchi|bolini|tumi bujho nai|bujho nai|onno kotha)\b")


def tokens(text: str) -> list[str]:
    raw = re.findall(r"[a-z0-9%]+|[\u0980-\u09ff]+", (text or "").lower())
    out = []
    for t in raw:
        # Banglish suffixes: kajta->kaj, channelta->channel, videoti->video
        for suf in ("gulo", "gula", "ta", "ti", "te", "er", "ke"):
            if len(t) > len(suf) + 2 and t.endswith(suf):
                t = t[: -len(suf)]
                break
        t = _SYN.get(t, t)
        if t not in _STOP and len(t) > 1:
            out.append(t)
    return out


def question_type(text: str) -> str:
    low = (text or "").lower()
    for name, pat in _QTYPES:
        if re.search(pat, low):
            return name
    return "statement"


def anchor(utterance: str, stale_topic: str = "") -> dict:
    """Internal restatement of the EXACT latest ask. Latest wins:
    stale_topic is recorded only so a stale answer can be detected,
    never as something to answer."""
    text = (utterance or "").strip()
    toks = tokens(text)
    numbers = re.findall(r"\d+(?:\.\d+)?%?", text)
    negated = bool(re.search(r"\b(koro na|korba na|na koro|don't|"
                             r"do not|করো না)\b", text.lower()))
    return {
        "literal": text, "tokens": toks, "topic": set(toks),
        "qtype": question_type(text), "numbers": numbers,
        "negated": negated, "stale_topic": set(tokens(stale_topic)),
        "restate": f"User asked ({question_type(text)}): {text}",
        "first_communication_ok": True,
    }


def check_answer(anch: dict, answer: str) -> dict:
    """Pre-delivery relevance. Deliver only if the answer addresses A."""
    ans = (answer or "").strip()
    low = ans.lower()
    atoks = set(tokens(ans))
    topic = anch.get("topic") or set()
    stale = (anch.get("stale_topic") or set()) - topic
    overlap = topic & atoks
    stale_overlap = stale & atoks
    coverage = len(overlap) / len(topic) if topic else 1.0
    reasons = []
    if not ans:
        reasons.append("empty_answer")
    if any(g in low for g in _GENERIC) and coverage == 0:
        reasons.append("generic_filler_not_answer")
    # Stale topic answered instead of latest ask = classic B-answer.
    if stale_overlap and not overlap:
        reasons.append("stale_topic_answered_not_latest")
    _greet = bool(re.fullmatch(
        r"\s*(hello|hi|hey|হ্যালো|ki obostha|kiya hota|kemon acho|"
        r"কেমন আছো|কি অবস্থা|chiamo la suora|ciao)( tumar| tumhara| jarvis)?[!.? ]*",
        (anch.get("literal") or "").lower()))
    # 27-bag bans: never blame a foreign language for garbled Bengali,
    # never invent display/driver excuses, never ask permission to retry.
    if re.search(r"(italian|ইতালিয়ান|foreign language|onno bhasha|"
                 r"অন্য ভাষা).{0,30}(bujhi na|bujhte pari na|বুঝি না|"
                 r"বুঝতে পারি না|don't understand)", low):
        reasons.append("foreign_language_blame_for_garble")
    if re.search(r"(display (driver|resolution)|driver update|"
                 r"ডিসপ্লে (ড্রাইভার|রেজোলিউশন))", low) and not re.search(
            r"(driver|resolution|ড্রাইভার|রেজোলিউশন)",
            (anch.get("literal") or "").lower()):
        reasons.append("invented_display_excuse")
    if re.search(r"(abar chesta korbo|আবার চেষ্টা করব|shall i retry|"
                 r"try again\?)", low):
        reasons.append("asks_permission_to_retry")
    if _greet and re.search(r"(ager kaj|আগের কাজ|previous (work|task))",
                            low):
        reasons.append("stale_apology_on_greeting")
    if topic and coverage == 0 and len(ans) >= 20 and not _greet:
        reasons.append("zero_topic_overlap")
    # Question-type mismatch: why-ask needs a reason, how_much a number,
    # status a state, command an action/verified result.
    qt = anch.get("qtype")
    if qt == "why" and not re.search(
            r"\b(karon|কারণ|because|tai|তাই|jonno|জন্য|hole|"
            r"thakle|gele|ashe|hoy)\b", low):
        reasons.append("why_ask_no_reason_given")
    if qt == "how_much" and not re.search(r"\d", ans):
        reasons.append("how_much_ask_no_number")
    if qt == "status" and not _greet and not re.search(
            r"\b(hoye|হয়ে|cholche|চলছে|shesh|শেষ|done|running|"
            r"atke|আটকে|complete|progress|push|test)\b", low):
        reasons.append("status_ask_no_state_given")
    if qt == "command" and re.search(
            r"\b(parbo na|পারব না|cannot|can't|somvob na)\b", low) and \
            not overlap:
        reasons.append("command_refused_without_addressing")
    # Numbers the user named (30%, $5) must not silently change.
    for n in anch.get("numbers") or ():
        if "%" in n and n not in ans and re.search(r"\d+%", ans):
            reasons.append("user_number_changed")
            break
    score = round(coverage, 3)
    deliver = not reasons
    return {
        "deliver": deliver, "score": score, "overlap": sorted(overlap),
        "stale_overlap": sorted(stale_overlap), "reasons": reasons,
        "action": "deliver" if deliver else "correct_before_speak",
        "correction_instruction": "" if deliver else (
            "STOP. That answer does not address what the user just "
            f"asked. {anch.get('restate','')} Answer THAT exactly, "
            "in his language, nothing about the previous topic. "
            "If you cannot, say so honestly about THAT ask."),
    }


def is_correction(text: str) -> bool:
    return bool(_CORRECTION.search((text or "").lower()))


class CorrectionMemory:
    """Learned drift signatures: a corrected B-answer never repeats."""
    def __init__(self):
        self.banned: dict[str, str] = {}

    @staticmethod
    def _sig(ask: str, wrong: str) -> str:
        key = " ".join(sorted(set(tokens(ask)))) + "||" + \
            " ".join(sorted(set(tokens(wrong))))
        return hashlib.sha1(key.encode()).hexdigest()[:16]

    def learn(self, ask: str, wrong_answer: str) -> str:
        sig = self._sig(ask, wrong_answer)
        self.banned[sig] = wrong_answer[:200]
        return sig

    def is_banned_repeat(self, ask: str, candidate: str) -> bool:
        return self._sig(ask, candidate) in self.banned

    def guard(self, anch: dict, candidate: str) -> dict:
        verdict = check_answer(anch, candidate)
        if self.is_banned_repeat(anch.get("literal", ""), candidate):
            verdict["deliver"] = False
            verdict["action"] = "correct_before_speak"
            verdict["reasons"] = verdict["reasons"] + \
                ["previously_corrected_repeat"]
            if not verdict["correction_instruction"]:
                verdict["correction_instruction"] = (
                    "STOP. You gave this wrong answer before and the "
                    f"user corrected you. {anch.get('restate','')} "
                    "Answer that, differently and correctly.")
        return verdict
