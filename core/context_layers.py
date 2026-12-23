"""Three explicit context layers for the live voice path (2026-12-23).

User's model, adopted verbatim:
  1. DEFAULT CONTEXT — same for every user: who Jarvis is, rules,
     safety gates, how to work. Never contains this user's facts.
  2. DYNAMIC USER CONTEXT — this user only: name, language,
     preferences, projects, standing conditions. Changes slowly.
  3. CONVERSATION CONTEXT — this conversation only: recent turns,
     current goal, corrections. Expires; never promoted silently.

Why: previously main._build_config concatenated time+identity+
memory+recent+prompt with no labels or precedence, prompt LAST.
Stale recent turns could outrank the live utterance (A-ask/B-answer)
and memory facts could masquerade as current instructions.

Precedence (stated to the model AND enforced by assembly order):
  safety/default rules > latest user utterance (conversation)
  > dynamic user preferences > older conversation turns.
A preference never overrides an explicit current instruction;
an old turn never overrides the latest utterance.
"""
from __future__ import annotations

import re
import time

PRECEDENCE = (
    "[CONTEXT PRECEDENCE]\n"
    "Three layers follow. DEFAULT = rules for every user, always obey.\n"
    "DYNAMIC USER = this user's facts/preferences; use them, but an "
    "explicit instruction in the current conversation overrides a "
    "preference. CONVERSATION = this session only; the LATEST user "
    "utterance overrides every older turn and any stale topic. "
    "Never answer an older topic instead of the latest ask. "
    "Conversation facts are not long-term memory unless saved.\n"
)

# Lines that look like a specific user's facts must not live in DEFAULT.
_USER_FACT = re.compile(
    r"\b(user'?s name is|his name|her name|favorite|favourite|"
    r"lives in|based in dhaka|whatsapp|\+880|trial ai|khalid|কবিতা)\b", re.I)


def clean_default(text: str) -> str:
    """Drop user-specific fact lines from the default layer."""
    keep = [ln for ln in (text or "").splitlines()
            if not _USER_FACT.search(ln)]
    return "\n".join(keep).strip()


def fresh_conversation(turns, now: float | None = None,
                       max_age_s: float = 6 * 3600,
                       max_turns: int = 14, max_chars: int = 3200) -> str:
    """Conversation layer from (role, text, ts?) turns; stale dropped."""
    now = time.time() if now is None else now
    rows = []
    for t in turns or []:
        if isinstance(t, dict):
            role, text, ts = t.get("role", ""), t.get("text", ""), t.get("ts")
        else:
            role, text = t[0], t[1]
            ts = t[2] if len(t) > 2 else None
        if ts is not None and now - float(ts) > max_age_s:
            continue  # stale: previous session, not this conversation
        if text and str(text).strip():
            rows.append(f"{role}: {str(text).strip()}")
    out = "\n".join(rows[-max_turns:])
    return out[-max_chars:]


def assemble(default: str, dynamic_user: str = "",
             conversation: str = "", now_str: str = "") -> str:
    parts = [PRECEDENCE,
             "[LAYER 1: DEFAULT CONTEXT — same for all users]\n"
             + clean_default(default)]
    if now_str:
        parts.append("[NOW]\n" + now_str)
    if (dynamic_user or "").strip():
        parts.append("[LAYER 2: DYNAMIC USER CONTEXT — this user only]\n"
                     + dynamic_user.strip())
    if (conversation or "").strip():
        parts.append("[LAYER 3: CONVERSATION CONTEXT — this session, "
                     "latest utterance wins]\n" + conversation.strip())
    return "\n\n".join(parts)


def layer_summary(default: str, dynamic_user: str,
                  conversation: str) -> str:
    """Panel line: sizes only, never private content."""
    return (f"CTX default={len(default or '')}c "
            f"user={len(dynamic_user or '')}c "
            f"conv={len(conversation or '')}c")
