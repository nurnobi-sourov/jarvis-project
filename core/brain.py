"""Jarvis brain layer (24-bag round): the code that thinks when the Live
model only talks.

24-bag root cause class: every deterministic brain piece (router,
fast_plan, worker, speech_gate) only ran IF the Gemini Live model chose
to call a tool. Live, it instead narrated, repeated done-claims, asked
"apni ki ki korte chan?" four times in a row, searched a garbled query
into "No results found" and never recovered, and clicked a wrong gaming
video. Simulated tests called the brain directly with clean text, so
14.9 lakh cases passed while basic live work failed.

This module closes the runtime/test gap at the points code CAN act:
1. Emotion read — frustration/anger/urgency from Banglish/Bengali/English
   text (the user asked: emotion bujhte hobe). Frustrated user => stop
   asking, act on the last clear command, one short calm line.
2. Garbled-command repair — known entities and command shapes survive
   transcription garble (yo yoyo honey singer -> Yo Yo Honey Singh,
   tap now -> tab bondho in tab context, mrbeast sobcheye -> MrBeast).
3. Basic reflex decision — a clear addressed command with a fast plan
   is executed by CODE after a short grace period if the Live model
   produced no tool call (main.py wires the timer). Model mood can no
   longer stall basic work.
4. Question-loop breaker — same clarifying question twice => act with
   best guess instead of asking a third time.
5. No-results recovery — corrected retry queries for YouTube search.
6. Diagnostics line — heard/route/emotion/addressed/plan in the panel,
   so the next video shows WHY Jarvis did what it did.

Pure functions, no I/O. Honest limit: code cannot un-hear audio or stop
the Live model's own voice; it can act anyway, correct queries, and
instruct the model with state it cannot ignore as easily.
"""
from __future__ import annotations

import re
import time
from difflib import SequenceMatcher

# ── Emotion ──────────────────────────────────────────────────────────────
_FRUSTRATED = (
    "birokto", "বিরক্ত", "rag", "রাগ", "dhur", "ধুর", "dhuur", "faltu",
    "ফালতু", "ki korcho", "কি করছো", "ki kortecho", "parcho na",
    "পারছো না", "partacho na", "bujhte parcho na", "বুঝতে পারছো না",
    "koybar bolbo", "কয়বার বলবো", "abar bolte hobe", "shunte paccho na",
    "শুনতে পাচ্ছো না", "hello hello", "are ", "আরে", "uff", "উফ",
    "khichuri", "খিচুড়ি", "has্যকর", "hassokor", "child", "baccha",
    "বাচ্চা", "annoying", "stupid", "useless", "kaj kore na", "my god", "oh god",
    "omg", "ki obostha eta", "eta ki holo",
    "কাজ করে না", "hoyni", "হয়নি", "ekhono hoyni", "koto khon",
    "কতক্ষণ", "late hocche", "slow", "taratarি", "taratari",
)
_HAPPY = ("bhalo", "ভালো", "darun", "দারুণ", "great", "awesome", "thanks",
          "dhonnobad", "ধন্যবাদ", "perfect", "nice", "khushi", "খুশি",
          "hoise", "হইছে", "hoye geche", "হয়ে গেছে", "cholche", "চলছে")
_SAD = ("kharap lagche", "খারাপ লাগছে", "mon kharap", "মন খারাপ",
        "sad", "kosto", "কষ্ট", "tired", "klanto", "ক্লান্ত")
_URGENT = ("ekhoni", "এখনই", "urgent", "joruri", "জরুরি", "quick",
           "fast", "taratari koro", "তাড়াতাড়ি করো", "asap")


def detect_emotion(text: str) -> dict:
    """Offline emotion read. Returns primary/confidence/tone/frustrated."""
    t = f" {(text or '').lower().strip()} "
    if not t.strip():
        return {"primary": "neutral", "confidence": 0.5,
                "suggested_tone": "calm", "frustrated": False}
    scores = {
        "frustrated": sum(1 for w in _FRUSTRATED if w in t),
        "happy": sum(1 for w in _HAPPY if w in t),
        "sad": sum(1 for w in _SAD if w in t),
        "urgent": sum(1 for w in _URGENT if w in t),
    }
    # Repeated command / exclamation / caps = frustration signal.
    if t.count("!") >= 2:
        scores["frustrated"] += 1
    primary = max(scores, key=scores.get)
    if scores[primary] == 0:
        return {"primary": "neutral", "confidence": 0.55,
                "suggested_tone": "calm", "frustrated": False}
    conf = min(0.95, 0.6 + 0.15 * scores[primary])
    tone = {"frustrated": "calm_brief_act_dont_ask",
            "happy": "warm_brief", "sad": "gentle",
            "urgent": "fast_brief"}[primary]
    return {"primary": primary, "confidence": conf,
            "suggested_tone": tone,
            "frustrated": primary == "frustrated"}


# ── Garbled entity / command repair ─────────────────────────────────────
_ENTITIES = [
    (r"\b(yo\s*yoyo|yoyo|yo\s*yo|yoo\s*yoo)\s*(honey|hani|hony)\s*"
     r"(singh|singer|sing|shing)?\b", "Yo Yo Honey Singh"),
    (r"\b(mr\.?\s*beast|mister\s*beast|mrbeast|mistar\s*bist)\b", "MrBeast"),
    (r"\b(trial|trail|tryal|child|chail|jal|jail|try|trai|trayal|italian|italy|"
     r"advertisers?|advisers?)\s*\.?\s*(ai|a\.i\.|a)\b", "trial ai"),
    (r"\btrial\s*a\b", "trial ai"),
    (r"\b(yutub|youtub|iu\s*tube)\b", "YouTube"),
    (r"\b(facebok|fesbuk|face\s*book)\b", "Facebook"),
    (r"\b(chat\s*gtp|chatgtp|chet\s*gpt)\b", "ChatGPT"),
    (r"\b(gamil|gimel)\b", "Gmail"),
]
_FILLER = ("sobcheye", "সবচেয়ে", "sobjeye", "shobcheye", "er", "এর",
           "ta", "টা", "video", "ভিডিও", "popular", "latest", "new",
           "notun", "নতুন", "please", "plz", "ektu", "একটু")


def repair_entities(text: str) -> str:
    out = text or ""
    for pat, canon in _ENTITIES:
        out = re.sub(pat, canon, out, flags=re.I)
    return out


def clean_search_query(query: str) -> str:
    """YouTube/Google query from garbled speech: canonical entity, no
    filler ('MrBeast sobcheye' -> 'MrBeast', 'yo yoyo honey singer' ->
    'Yo Yo Honey Singh')."""
    q = repair_entities((query or "").strip())
    # If a known entity is present, it IS the query (channel search).
    for canon in ("Yo Yo Honey Singh", "MrBeast"):
        if canon.lower() in q.lower():
            return canon
    words = [w for w in re.split(r"\s+", q) if w]
    kept = [w for w in words if w.lower() not in _FILLER]
    return " ".join(kept).strip() or q


def repair_command(text: str, *, context: str = "") -> str:
    """Repair a garbled command using context. 'Tap now' after video/tab
    talk = 'tab bondho koro' (24-bag end panel)."""
    t = (text or "").strip()
    low = t.lower()
    ctx = (context or "").lower()
    if low in ("tap now", "tap bondho", "tab now", "tap close",
               "ট্যাপ বন্ধ", "tab bondho", "close tap"):
        return "tab bondho koro"
    if low in ("no", "na", "না") and ("pause" in ctx or "পজ" in ctx):
        return "na, pause thak"  # answer, not a new command
    # 27-bag: Bengali greeting transcribed as Italian/other language.
    # Short foreign-looking utterance from a Bengali user is garble,
    # never proof he switched language.
    if re.fullmatch(r"(chiamo la suora|kiya hota( tumhara)?|"
                    r"ki obostha( tumar| tumhara)?|kemon acho|"
                    r"ciao|buongiorno|hola|bonjour)[!.? ]*", low):
        return "ki obostha tumar"
    out = repair_entities(t)
    if "profile" in low or "প্রোফাইল" in t:
        out = re.sub(r"\b(advertisers?|child|jal|jail)\b(?!\s*ai)",
                     "trial ai", out, flags=re.I)
        out = re.sub(r"(trial ai)\s+ai\b", r"\1", out, flags=re.I)
    return out


def no_results_retry_queries(query: str) -> list[str]:
    """Brain recovery for 'No results found': progressively simpler,
    corrected queries. Never repeat the exact failed query."""
    q = (query or "").strip()
    out: list[str] = []
    cleaned = clean_search_query(q)
    if cleaned and cleaned.lower() != q.lower():
        out.append(cleaned)
    words = cleaned.split()
    if len(words) > 2:
        out.append(" ".join(words[:2]))
    if len(words) > 1:
        out.append(words[0])
    # Known-entity fallback from partial garble.
    low = q.lower()
    if "honey" in low or "hani" in low or "yoyo" in low:
        out.append("Yo Yo Honey Singh")
    if "beast" in low or "bist" in low:
        out.append("MrBeast")
    seen, uniq = set(), []
    for r in out:
        if r.lower() not in seen and r.lower() != q.lower():
            seen.add(r.lower())
            uniq.append(r)
    return uniq


# ── Question-loop breaker ────────────────────────────────────────────────
_CLARIFY = re.compile(
    r"(ki korte chan|ki korte chao|কি করতে চান|কি করতে চাও|"
    r"aro kichu|আরো কিছু|jante chan|জানতে চান|bolun|বলুন|"
    r"what (do|would) you|how can i help|ki lagbe|কি লাগবে|"
    r"abar chesta korbo|আবার চেষ্টা করব|shall i retry|try again\?|"
    r"dukkhito|দুঃখিত|sorry|display (driver|resolution)|"
    r"driver update)", re.I)


class QuestionLoopBreaker:
    """Same clarifying question twice = act, don't ask a third time.
    24-bag 3:52-4:05: 'apni ki ki korte chan seta bolun' x4."""

    def __init__(self, window_s: float = 90.0):
        self.window_s = window_s
        self._asked: list[tuple[float, str]] = []

    def note_assistant(self, text: str, now: float | None = None) -> bool:
        """Record assistant speech. True => loop: next move must be
        action on the last clear command, not another question."""
        now = time.monotonic() if now is None else now
        t = (text or "").strip()
        if not _CLARIFY.search(t):
            return False
        self._asked = [(ts, q) for ts, q in self._asked
                       if now - ts < self.window_s]
        similar = any(SequenceMatcher(None, t.lower(), q.lower()).ratio()
                      >= 0.55 for _, q in self._asked)
        self._asked.append((now, t))
        return similar or len(self._asked) >= 3

    def reset(self) -> None:
        self._asked.clear()


# ── Basic reflex: code acts when the model only talks ───────────────────
def reflex_decision(user_text: str, *, media_playing: bool = False,
                    recent_jarvis_speech: str = "",
                    last_goal: str = "") -> dict:
    """Decide what CODE should do with a finished user turn.

    execute_plan: clear addressed command with a deterministic fast plan
    (or agent route) — main.py runs it after a grace period if the Live
    model made no tool call. ignore: background/video speech. none:
    conversation / unclear — model handles it.
    """
    from core import speech_gate
    from core.router import route

    raw = (user_text or "").strip()
    emotion = detect_emotion(raw)
    if not raw:
        return {"action": "none", "reason": "empty", "emotion": emotion}
    repaired = repair_command(raw, context=last_goal)
    cls = speech_gate.classify(repaired, media_playing=media_playing,
                               recent_jarvis_speech=recent_jarvis_speech,
                               in_conversation=True)
    if not cls["addressed"] and cls["confidence"] >= 0.8:
        return {"action": "ignore", "reason": cls["reason"],
                "emotion": emotion, "goal": repaired}
    # Status check ("hello hello shunte paccho?", "hoise?") — answer,
    # don't execute; frustrated status check = act on last goal.
    low = repaired.lower()
    if re.search(r"(shunte paccho|শুনতে পাচ্ছো|hoise|হইছে|ki obostha|"
                 r"কি অবস্থা|kemon acho|কেমন আছো)", low):
        if emotion["frustrated"] and last_goal:
            return {"action": "execute_plan", "reason": "frustrated_retry",
                    "emotion": emotion, "goal": last_goal}
        return {"action": "none", "reason": "status_check",
                "emotion": emotion, "goal": repaired}
    if re.search(r"(extra|beshi|অতিরিক্ত).{0,20}(tab|window)|"
                 r"(tab|window).{0,20}(extra|beshi)|keno.{0,30}"
                 r"(tab|window).{0,20}(khul|open)", low):
        return {"action": "execute_plan", "reason": "complaint_repair",
                "emotion": emotion,
                "goal": "extra tab ta bondho koro"}
    if speech_gate.is_stop_command(repaired):
        return {"action": "execute_plan", "reason": "stop",
                "emotion": emotion, "goal": repaired}
    # Freefall instant: exact whole command -> code owns it now,
    # no grace/planner. Inexact/negated/compound -> None, unchanged.
    try:
        from core.freefall_exec import instant_command
        if instant_command(repaired) is not None:
            return {"action": "execute_plan", "reason": "freefall_instant",
                    "emotion": emotion, "goal": repaired, "steps": 1}
    except Exception:
        pass
    # Deterministic plan exists? Then code owns it.
    try:
        from core.fast_intent import fast_plan
        plan = fast_plan(repaired)
    except Exception:
        plan = None
    if plan:
        return {"action": "execute_plan", "reason": "fast_plan",
                "emotion": emotion, "goal": repaired,
                "steps": len(plan)}
    if route(repaired) == "agent":
        return {"action": "execute_plan", "reason": "agent_route",
                "emotion": emotion, "goal": repaired}
    # LIVE WIRING FIX (2026-12-23): intent/autonomous lived only in the
    # planner, but voice conversation bypasses the planner — Gemini
    # Live answered directly and new code never ran (user verdict: no
    # visible improvement). Work-goals now route code->planner from
    # the voice path itself. Pure questions/conversation stay model.
    try:
        from core.intent_notify import understand_intent
        _intent = understand_intent(repaired)
        _work_domains = {"channel_growth", "ads_campaign",
                         "business_agency", "content_creation",
                         "research_report", "file_ops",
                         "comms_draft", "personal_productivity"}
        _is_question = bool(re.search(
            r"\b(ki|কি|keno|কেন|kivabe|কিভাবে|koto|কত|kokhon|কখন)\b.*\?",
            low)) and not re.search(
            r"\b(koro|banaw|dao|setup|organize|likho|grow|dar koraw)\b", low)
        if _intent["clarify"]:
            return {"action": "execute_plan", "reason": "intent_clarify",
                    "emotion": emotion, "goal": repaired,
                    "intent": _intent}
        if _intent["domain"] in _work_domains and not _is_question:
            return {"action": "execute_plan", "reason": "intent_route",
                    "emotion": emotion, "goal": repaired,
                    "intent": _intent}
    except Exception:
        pass
    return {"action": "none", "reason": "conversation",
            "emotion": emotion, "goal": repaired}


def diagnostics_line(user_text: str, decision: dict) -> str:
    """One panel line so the next video shows WHY. BRAIN heard=.. route=..
    emotion=.. action=.. reason=.."""
    em = (decision.get("emotion") or {}).get("primary", "?")
    return (f"BRAIN heard={user_text[:70]!r} goal="
            f"{str(decision.get('goal',''))[:70]!r} emotion={em} "
            f"action={decision.get('action')} reason={decision.get('reason')}")


# ── Profile alias / two-profile split (25-bag) ──────────────────────────
_PROFILE_ALIASES = {
    "child ai": "trial ai", "child ai profile": "trial ai",
    "jal a": "trial ai", "jal ai": "trial ai", "jail ai": "trial ai",
    "advertisers": "trial ai", "advertiser": "trial ai",
    "try ai": "trial ai", "trail ai": "trial ai", "tryal ai": "trial ai",
    "trial a": "trial ai", "chail ai": "trial ai", "trial ai": "trial ai",
    "child": "trial ai", "jal": "trial ai", "advertisers": "trial ai",
    "italian": "trial ai", "italy": "trial ai", "italy ai": "trial ai",
    "italee": "trial ai", "e trial ai": "trial ai",
}


def canonical_profile(name: str) -> str:
    """25-bag: 'trial ai' heard as Child AI / Jal.A / Advertisers.
    Canonicalise known garbles; leave real names untouched."""
    n = re.sub(r"[^a-z0-9]+", " ", (name or "").lower()).strip()
    n = re.sub(r"\bprofile\b", "", n).strip()
    n = re.sub(r"\s+", " ", n)
    return _PROFILE_ALIASES.get(n, (name or "").strip())


def wants_two_profile_split(text: str) -> bool:
    """'duto profile pasapashi 50% display' incl. garbled/Korean/Urdu
    transcription carrying profile + 50 (25-bag 2:09-2:46)."""
    t = (text or "").lower()
    has_profile = ("profile" in t or "프로필" in t or "پر فیل" in t
                   or "প্রোফাইল" in t)
    has_split = ("50" in t or "pasapashi" in t or "পাশাপাশি" in t
                 or "side by side" in t or "half" in t or "ordhek" in t
                 or "অর্ধেক" in t)
    return bool(has_profile and has_split)
