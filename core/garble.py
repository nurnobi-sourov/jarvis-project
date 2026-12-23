"""Bengali / Banglish transcription-garble repair for the LIVE path.

Why (2026-12-23 Minimax round): the Live session transcribes Bengali
speech into Banglish or the wrong script often enough that a plain
substring match on the user's words misses the intent entirely
("trial ai" heard as "Child AI", "khule" heard as "kholo"). The prompt
cannot fix this — the model never sees the corrected text. The repair
happens in code, on the text the CODE reasons about (the relevance
anchor, the intent read, the fast-plan route), so the deterministic
paths stop misreading the user.

Pure and offline: no model, no network. It REPAIRS THE CODE'S VIEW of
the utterance; the Live model still receives the raw audio, and the
repaired form is handed to it as the canonical intent line.
"""
from __future__ import annotations

import re

# Entities the Live transcription gets wrong most often.
_ENTITY_FIXES = (
    (r"\bchild\s*ai\b|\bjal\s*a\b|\bjal\b|\bjail\b|\badvertisers?\b|"
     r"\btry\s*ai\b|\btrail\s*ai\b|\bchail\s*ai\b|\bitalee\b",
     "trial ai"),
    (r"\btreal\s*ai\b|\btrial\s*a\b(?![a-z])", "trial ai"),
    (r"\byotub\b|\byou\s*tube\b|\byoutub\b|\byoutobe\b", "youtube"),
    (r"\bfasebok\b|\bfacebok\b|\bfacbook\b", "facebook"),
    (r"\bgimel\b|\bgamil\b", "gmail"),
    (r"\bnotun\s*tab\b|\bnotun\s*tap\b", "notun tab"),
    (r"\bprofile\s*e\b|\bprofile\s*er\b", "profile e"),
    (r"\bpercent\b|\bparcent\b|\bparsent\b", "percent"),
)

# Verb garbles: spoken Banglish -> the canonical spelling.
_VERB_FIXES = (
    (r"\b(kholo|kholu|khola|khol|kulo|kholo\b|khulu|কোলো)\b", "kholo"),
    (r"\b(chalao|chalaw|chalo|chalu|chala|চালাও)\b", "chalao"),
    (r"\b(khulechi|khulechi|khulecchi|kholchi|korechi|korbo|kore)\b",
     "korechi"),
    (r"\b(bondho|bondho\b|bandho|bondhu|বন্ধ)\b", "bondho"),
    (r"\b(dhorja|dhore|dhorechi|dhorechi)\b", "dhorechi"),
    (r"\b(thamo|thama|thamb|থামো)\b", "thamo"),
    (r"\b(sorate|soratechi|sorate\b)\b", "soratechi"),
    (r"\b(pathao|pathay|pathiye|pachao|পাঠাও)\b", "pathao"),
    (r"\b(danaw|danay|দাও)\b", "dao"),
    (r"\b(search|serch|sarch|সার্চ)\b", "search"),
    (r"\b(play|plai|প্লে)\b", "play"),
)

_GREETING_FIX = re.compile(
    r"^(chiamo la suora|kiya hota( tumhara)?|ki obostha( tumar| tumhara)?|"
    r"kemon acho|ciao|buongiorno|hola|bonjour)[!.? ]*$", re.I)


def repair(text: str, *, context: str = "") -> str:
    """Best-effort repair of a garbled Bengali/Banglish utterance."""
    body = (text or "").strip()
    if not body:
        return body
    if _GREETING_FIX.match(body):
        return "ki obostha tumar"
    out = body
    for pattern, replacement in _ENTITY_FIXES:
        out = re.sub(pattern, replacement, out, flags=re.I)
    for pattern, replacement in _VERB_FIXES:
        out = re.sub(pattern, replacement, out, flags=re.I)
    # "trial ai profile" vs "trial ai ai profile" — collapse the duplicate.
    out = re.sub(r"\b(trial ai)\s+ai\b", r"\1", out, flags=re.I)
    # A number spoken with a stray unit ("50 percent" / "50 parcent").
    out = re.sub(r"\b(\d+)\s*(?:parcent|persent|percent)\b", r"\1 percent",
                 out, flags=re.I)
    return out


def is_garbled(text: str) -> bool:
    """True when the utterance looks like a transcription accident."""
    body = (text or "").strip()
    if not body:
        return False
    if _GREETING_FIX.match(body):
        return True
    low = body.lower()
    if re.search(r"\b(child ai|jal a|jal|advertisers?|italy|italian)\b", low):
        return True
    if re.search(r"\b(yotub|youtub|facebok|facbook|gimel|gamil)\b", low):
        return True
    # A foreign-looking word where a Bengali command was expected.
    if re.fullmatch(r"[a-zà-ÿ]{4,}", low) and not re.search(
            r"(youtube|facebook|gmail|google|profile|percent)", low):
        return True
    return False
