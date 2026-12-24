"""scam_check: is this message, call or link a trick?"""
from __future__ import annotations

from core import scam

_DO = {
    scam.HIGH: "Do not reply, pay, tap or give any code. Check with the company on its official "
               "number, or with the person on the number you already have.",
    scam.SOME: "Do not tap or pay yet. Check it through a number or an app you already know.",
    scam.NONE: "That is NOT proof that it is genuine. If it asks for money, a code or a click, "
               "check through a number you already know.",
}
_HELP = ("bKash 16247 (or dial *247#), other banks and wallets: the number inside their own app. In "
         "Bangladesh emergency and police: 999. If a PIN or code was already given: change the "
         "PIN now and call that number.")


def scam_check(parameters: dict | None = None, response=None, player=None,
               session_memory=None) -> str:
    p = parameters or {}
    text = " ".join(str(p.get(k) or "") for k in ("text", "link")).strip()
    if not text:
        return "Failed: give the message, the link, or what the caller said."
    got = scam.check(text, str(p.get("sender") or ""))
    out = [got.level + "."]
    if got.reasons:
        out += ["Why:"] + [f"- {r}" for r in got.reasons]
    elif got.links:
        out.append("It holds a link: " + ", ".join(got.links[:3]))
    out.append(_DO[got.level])
    if got.level != scam.NONE:
        out.append(_HELP)
    out.append("Never tell the user that it is safe.")
    return "\n".join(out)


TOOL = {
    "name": "scam_check",
    "description": (
        "Check a message, a link or what a caller said for signs of a scam, in English, Bengali "
        "or Banglish. Use it whenever the user asks 'is this real?', got a strange SMS, call, "
        "prize, job offer, 'money sent by mistake', a blocked-account warning, or is about to "
        "send money or a code to a stranger. Gives the reasons and the official numbers. Never "
        "open the link to check it."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "text": {"type": "STRING", "description": "The full message, or what the caller said"},
            "sender": {"type": "STRING", "description": "Who it came from: number or name"},
            "link": {"type": "STRING", "description": "The link, if it is about a link"},
        },
        "required": ["text"],
    },
    "handler": scam_check,
}
