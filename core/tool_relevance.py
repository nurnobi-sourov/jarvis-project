"""Did-B detection: is this tool call for the thing the user asked for?

The answer-relevance guard only ever sees the SPOKEN answer. If the user
asks A and the model acts on B, the wrong thing has already happened by
the time anybody checks the words. This module compares the tool call's
own target against the anchored ask and reports a clearly unrelated
target, so the call can be refused before it does damage.

Deliberately conservative — it fires only on strong signals:

  * a different named site than the ask mentions ("you asked about
    youtube, this targets facebook"),
  * a target that matches the PREVIOUS topic instead of the current ask,
  * a named site the ask never mentions at all.

It never fires on vague targets, and it never fires when the ask has no
topic tokens of its own.
"""
from __future__ import annotations

from core.answer_relevance import tokens

_SITES = {
    "youtube", "facebook", "gmail", "google", "instagram", "whatsapp",
    "linkedin", "github", "netflix", "amazon", "twitter", "reddit",
    "spotify", "drive", "telegram", "discord", "signal", "messenger",
}

_TARGET_KEYS = ("url", "query", "text", "title", "target", "receiver",
                "path", "name", "profile")


def target_text(tool: str, args: dict | None) -> str:
    """The human-visible target of a tool call, if it has one."""
    params = args or {}
    for key in _TARGET_KEYS:
        value = params.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def unrelated_target(anchor: dict | None, tool: str,
                      args: dict | None) -> str | None:
    """Short description of the mismatch, or None when the call looks right."""
    if not anchor:
        return None
    current = set(anchor.get("topic") or ())
    stale = set(anchor.get("stale_topic") or ())
    if not current:
        return None
    text = target_text(tool, args)
    if not text:
        return None
    target_tokens = set(tokens(text))
    if not target_tokens:
        return None
    current_hit = target_tokens & current
    stale_hit = target_tokens & stale
    site_current = current & _SITES
    site_target = target_tokens & _SITES
    if site_current and site_target and not (site_target & site_current):
        return (f"'{', '.join(sorted(site_target))}' — you asked about "
                f"'{', '.join(sorted(site_current))}'")
    if stale_hit and not current_hit:
        return "the previous topic instead of the current ask"
    if site_target and not site_current and not current_hit:
        return (f"'{', '.join(sorted(site_target))}', which the ask never "
                "mentions")
    return None
