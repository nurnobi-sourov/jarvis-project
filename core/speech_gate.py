"""Addressed-to-Jarvis gate + quiet/chatter rules (23-bag round).

User complaints this answers:
- "Jarvis sohoje kotha bujhte pare na" — Bengali/Banglish understanding.
- "Kon kotha take bola hocche, kon ta take bola hocche na — se jeno bujhte
  pare" — background speech, other people, YouTube/video audio must NOT
  trigger reactions (23-bag 1:03-1:23: Jarvis talked over the MrBeast video
  asking about sound).
- "Ojotha kotha bole, kaj shesh howar agei 'kaj shesh' bole" — no step
  narration, no premature done claims.

Honest limit: Gemini Live hears the mic audio directly; a transcript-level
gate cannot un-hear it. This gate therefore works at three points where
code CAN act:
1. Tool-call gate — a tool call whose triggering user text classifies as
   high-confidence background (video narration / echo / third-party) is
   blocked before it runs (stop/pause commands always pass).
2. Media guard — while Jarvis itself started a video, only wake-word or
   clear command speech counts as addressed; everything else is background.
3. Prompt + chatter filter — quiet rules in prompt.txt, and progress
   speech through plugin_say is filtered here (terminal outcomes and
   approval requests only; "verified/khulechi/play korchi" step claims
   are dropped unless the end-state was verified).

Pure functions, no I/O — heavily fuzz/parametrized tested.
"""
from __future__ import annotations

import re
import time
from difflib import SequenceMatcher

# ── Vocabulary ───────────────────────────────────────────────────────────────
WAKE_WORDS = ("jarvis", "জার্ভিস", "জারভিস", "jarvice", "jarves")

# Command verbs: Banglish + Bengali + English. Presence = likely addressed.
COMMAND_PATTERNS = [
    r"\b(kholo|khule|khul|open|chalao|chalu|play|bondho|bondo|close|thamo|"
    r"thamao|stop|pause|scroll|search|khujo|khuijjo|dekhao|dekhaw|bolo|bol|"
    r"likho|likhe|type|send|pathao|banaw|banao|make|create|report|koro|kor|"
    r"dao|daw|give|show|jao|jaw|go|click|select|set|change|baraw|komao|"
    r"sound|volume|mute|unmute|skip|next|back|reload|refresh|download|"
    r"upload|call|message|email|check|verify|test|run|start)\b",
    r"\b(sound|video|light|volume)\s+(on|off)\b",
    r"\bturn\s+(on|off)\b",
    r"(খোলো|খুলে|খুল|চালাও|চালু|বন্ধ|থামো|থামাও|খোঁজো|দেখাও|বলো|লেখো|"
    r"লিখে|পাঠাও|বানাও|করো|কর|দাও|যাও|সার্চ|প্লে|পজ|স্ক্রল|ক্লিক)",
]

# Second-person / direct-address markers (Banglish + Bengali).
ADDRESS_PATTERNS = [
    r"\b(tumi|tumi ki|apni|tumar|tomar|apnar|kemon acho|ki obostha|chup thako|shunte paccho|kotha shuno|"
    r"ke avasta|ka avasta|hello jarvis|hey jarvis|hi jarvis)\b",
    r"(তুমি|আপনি|তোমার|আপনার|কেমন আছো|কি অবস্থা|কী অবস্থা)",
]

# Question-to-assistant markers.
QUESTION_PATTERNS = [
    r"\b(koto|koyta|kobe|kothay|keno|ki hobe|price|dam|rate|weather|"
    r"abohawa|time|somoy|baje)\b",
    r"(কত|কয়টা|কবে|কোথায়|কেন|দাম|আবহাওয়া|সময়|বাজে)",
]

# Background/video narration signals: third-person storytelling, video
# hooks, no command. English narration with these shapes while media plays
# is almost never the user commanding Jarvis.
BACKGROUND_PATTERNS = [
    r"\b(subscribe|like and|comment below|in this video|welcome back|subscribe kore dao|like diye dao|bell icon|chap dao|"
    r"let'?s go|oh my god|no way|look at this|check this out|"
    r"last to leave|wins? \$|million dollars|challenge|day \d+|"
    r"above \d+ iq|high iq|understands you|isolating)\b",
    r"\b(he|she|they) (said|went|did|was|were|has|had)\b",
    r"\b(the (first|next|last) (person|one|contestant))\b",
]

STOP_PATTERNS = [
    r"(?:^|\s)(stop|cancel|abort|pause|break|থামো|থাম|বন্ধ\s*করো|ব্রেক|পজ)"
    r"(?:\s|$|[।,.!?])",
    r"\b(video|sound|volume).{0,12}\b(pause|off|bondho|mute|komao)\b",
    r"\b(pause|mute|sound off|volume komao)\b",
]

_DONE_CLAIM = re.compile(
    r"\b(done|finished|complete|completed|verified|khulechi|khulsi|"
    r"korechi|korsi|play korchi|chaliyechi|hoye geche|hoise|shesh|"
    r"কাজ শেষ|হয়ে গেছে|খুলেছি|করেছি|চালিয়েছি)\b", re.I)

_PROGRESS_CHATTER = re.compile(
    r"\b(search korechi|notun tab khulechi|screen-e|screen e|dekhte pacchi|"
    r"porer ki|next ki|khujchi|try korchi|check korchi|wait koro|"
    r"ek minute|processing|loading|working on it|let me check)\b", re.I)


def _norm(text: str) -> str:
    t = (text or "").lower().strip()
    t = re.sub(r"[^\w\s\u0980-\u09ff$%.,!?'-]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _any(patterns, t) -> bool:
    return any(re.search(p, t, re.I) for p in patterns)


def is_stop_command(text: str) -> bool:
    t = _norm(text)
    # Negated stop is not a stop: "don't stop watching", "stop koro na".
    if re.search(r"\b(don'?t|do not|never)\s+(stop|pause)\b", t):
        return False
    if re.search(r"\b(stop|pause|thamo|bondho)\b[^.]{0,16}\bna\b", t):
        return False
    if re.search(r"\bthamo\b", t):
        return True
    return _any(STOP_PATTERNS, t)


def has_wake_word(text: str) -> bool:
    t = _norm(text)
    return any(w in t for w in WAKE_WORDS)


def similarity(a: str, b: str) -> float:
    a, b = _norm(a), _norm(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def classify(text: str, *, media_playing: bool = False,
             recent_jarvis_speech: str = "",
             in_conversation: bool = False) -> dict:
    """Decide whether speech was addressed to Jarvis.

    Returns {addressed: bool, confidence: 0..1, reason: str}.
    Bias: when NOT media-playing and in conversation, ambiguous short
    Bengali/Banglish speech counts as addressed (user shouldn't repeat
    himself). When media IS playing, the bar flips: wake word or a clear
    command/stop is required — video audio must not trigger Jarvis.
    """
    t = _norm(text)
    if not t:
        return {"addressed": False, "confidence": 0.9, "reason": "empty"}
    # Own-voice echo: transcript closely matches what Jarvis just said.
    if recent_jarvis_speech and similarity(t, recent_jarvis_speech) >= 0.72:
        return {"addressed": False, "confidence": 0.95, "reason": "own_echo"}
    if is_stop_command(t):
        return {"addressed": True, "confidence": 0.97, "reason": "stop_command"}
    if has_wake_word(t):
        return {"addressed": True, "confidence": 0.97, "reason": "wake_word"}
    has_cmd = _any(COMMAND_PATTERNS, t)
    has_addr = _any(ADDRESS_PATTERNS, t)
    has_q = _any(QUESTION_PATTERNS, t)
    has_bg = _any(BACKGROUND_PATTERNS, t)
    bengali = bool(re.search(r"[\u0980-\u09ff]", t))
    banglish = bool(re.search(
        r"\b(koro|kholo|chalao|kemon|acho|obostha|ekta|amar|tumi|"
        r"profile|video ta|sound ta|chup|thako|shunte|paccho|shuno)\b", t))

    if media_playing:
        # Video CTA ("subscribe kore dao") is the video talking, even
        # though it contains command verbs — unless wake word (above).
        if re.search(r"\b(subscribe kore|like diye|bell icon|chap dao|"
                     r"comment below|subscribe now)\b", t):
            return {"addressed": False, "confidence": 0.9,
                    "reason": "video_cta"}
        # Frustration at Jarvis during media IS addressed (25-bag my god)
        if re.search(r"\b(my god|oh god|dhur|birokto|hello hello|"
                     r"shunte paccho)\b", t):
            return {"addressed": True, "confidence": 0.9,
                    "reason": "frustrated_during_media"}
        # Strong narration shapes win even over weak verbs (back/like)
        if re.search(r"\b(welcome back|my channel|like share|"
                     r"in this video|ajke amra)\b", t):
            return {"addressed": False, "confidence": 0.93,
                    "reason": "video_narration"}
        # Video is playing: narration shapes win unless a real command.
        if has_bg and not has_cmd:
            return {"addressed": False, "confidence": 0.93,
                    "reason": "video_narration"}
        if has_cmd and (bengali or banglish or has_addr):
            return {"addressed": True, "confidence": 0.9,
                    "reason": "command_during_media"}
        if has_cmd and len(t.split()) <= 6:
            return {"addressed": True, "confidence": 0.78,
                    "reason": "short_command_during_media"}
        if not (bengali or banglish):
            # Plain English sentences during playback = the video, unless
            # they address Jarvis (handled above by wake word).
            return {"addressed": False, "confidence": 0.85,
                    "reason": "english_during_media"}
        if has_addr or has_q:
            return {"addressed": True, "confidence": 0.8,
                    "reason": "addressed_during_media"}
        return {"addressed": False, "confidence": 0.7,
                "reason": "ambiguous_during_media"}

    if has_bg and not (has_cmd or has_addr or bengali or banglish):
        return {"addressed": False, "confidence": 0.88,
                "reason": "background_narration"}
    if has_cmd or has_addr or has_q or bengali or banglish:
        conf = 0.92 if (has_cmd or has_addr) else 0.82
        return {"addressed": True, "confidence": conf, "reason": "command_or_address"}
    if in_conversation and len(t.split()) <= 8:
        return {"addressed": True, "confidence": 0.65,
                "reason": "in_conversation_short"}
    # Long English monologue, no command/address: likely other people/video.
    if len(t.split()) >= 9:
        return {"addressed": False, "confidence": 0.75,
                "reason": "long_unaddressed"}
    return {"addressed": True, "confidence": 0.55, "reason": "ambiguous_default"}


# ── Media guard state ────────────────────────────────────────────────────────
_media_until = 0.0


def set_media_playing(seconds: float = 600.0) -> None:
    """Jarvis started a video: guard speech for `seconds` (renewable)."""
    global _media_until
    _media_until = time.monotonic() + max(0.0, float(seconds))


def clear_media_playing() -> None:
    global _media_until
    _media_until = 0.0


def media_playing() -> bool:
    return time.monotonic() < _media_until


# ── Quiet rules: chatter + premature done ────────────────────────────────────

def is_done_claim(text: str) -> bool:
    return bool(_DONE_CLAIM.search(_norm(text)))


def should_speak_progress(text: str, *, verified: bool = False,
                          terminal: bool = False,
                          approval: bool = False) -> bool:
    """Progress speech policy: speak only terminal outcomes, approval
    requests, or verified end-state. Step narration ("search korechi",
    "notun tab khulechi", "screen-e dekhte pacchi") is dropped."""
    if approval or terminal:
        return True
    t = _norm(text)
    # Approval requests must always be spoken, flag or not.
    if re.search(r"\bapproval\b", t):
        return True
    if _PROGRESS_CHATTER.search(t):
        return False
    if is_done_claim(t) and not verified:
        return False
    return verified


def done_claim_allowed(verified: bool) -> bool:
    """'Kaj shesh' may be spoken only after end-state verification."""
    return bool(verified)
