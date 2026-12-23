"""Serious-operator tone guard: reject childlike / excited register.

The [VOICE] section of the prompt describes the register, but a prompt
rule the model can ignore is not a guard — the same reasoning the
answer-relevance guard is built on. This module detects the markers that
actually showed up in live use: excited exclamations, a cartoon persona,
chummy filler, emoji, exclamation spam, and the "I'm just an AI"
deflection. It returns a correction instruction that the caller hands
back to the model so the same reply is reissued in a professional voice.
"""
from __future__ import annotations

import re

_CHILD = [
    (r"\byay+\b|\byayyy+\b|\bwoo+h+o+\b|\bhurra+y+\b|\bhooray\b",
     "childish_exclamation"),
    (r"\blet'?s (play|have fun)\b|\bthat'?s so fun\b", "playful_persona"),
    (r"\b(super duper|totally awesome|amazinggg?)\b", "hype_word"),
    (r"\b(i'?m your friend|my dear friend|my buddy|\bbuddy\b|\bpal\b|"
     r"\bdude\b)", "chummy_filler"),
    (r"\bhehe\b|\bhahaha+\b|\bhehehe\b", "giggle_filler"),
    (r"\bsparkles?\b|\bhugs? and kisses\b|\bbig hug\b", "cartoon_persona"),
    (r"\bgonna\b|\bwanna\b|\bain'?t i (just|think)\b", "casual_slang"),
    (r"\bi'?m so (excited|happy)\b|\blet'?s celebrate\b", "over_enthusiasm"),
]
_EMOJI = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_EXCLAIM = re.compile(r"!{2,}")
_AI_DEFLECT = re.compile(r"\b(as an ai|i'?m an ai|i am an ai|"
                          r"i'?m just an ai|as a language model)\b", re.I)


def check_tone(text: str) -> dict:
    """{'ok': bool, 'reasons': [...], 'instruction': str}."""
    body = (text or "").strip()
    if not body:
        return {"ok": True, "reasons": [], "instruction": ""}
    reasons: list[str] = []
    for pattern, name in _CHILD:
        if re.search(pattern, body, re.I):
            reasons.append(name)
    if _EMOJI.search(body):
        reasons.append("emoji_in_speech")
    if _EXCLAIM.search(body):
        reasons.append("exclamation_spam")
    if _AI_DEFLECT.search(body):
        reasons.append("ai_self_disclaimer")
    if not reasons:
        return {"ok": True, "reasons": [], "instruction": ""}
    return {
        "ok": False,
        "reasons": reasons,
        "instruction": (
            "STOP. That reply is not how a serious operator talks — it reads "
            f"childish ({', '.join(reasons)}). Say it again as a professional "
            "would: outcome first, one steady register, no exclamation marks, "
            "no emoji, no cartoon persona, no chatty filler. Same facts, plain "
            "words."),
    }
