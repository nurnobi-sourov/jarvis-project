"""One coalesced correction per turn (audit 2026-12-24 P0-2/P0-3).

Four guards (relevance, verify, tone, question-loop) each injected
their own correction AFTER the reply audio had played, so one bad
reply produced 3-4 competing correction turns — and a correction
could itself trigger another correction. That is the apology loop.

Rule in code: guards COLLECT instructions for a turn; exactly one
combined correction is sent; the correction's own reply is exempt
from guarding. plugin_say retries also expire (see main.py) so a
stale correction cannot hijack a later topic.
"""
from __future__ import annotations

_PRIORITY = {"relevance": 0, "verify": 1, "question": 2, "tone": 3,
             "recovery": 1}


class CorrectionBudget:
    def __init__(self) -> None:
        self._pending: list[tuple[int, str, str]] = []
        self._sent_for_turn: str | None = None
        self._correction_reply_pending = False

    def collect(self, kind: str, instruction: str) -> None:
        text = (instruction or "").strip()
        if text:
            self._pending.append((_PRIORITY.get(kind, 5), kind, text))

    def flush(self, turn_key: str) -> str | None:
        """The single combined correction for this turn, or None.

        A second flush for the same turn returns None (budget spent).
        Sending a correction marks the NEXT assistant reply as the
        correction reply, which guards must not re-correct.
        """
        if not self._pending or self._sent_for_turn == turn_key:
            self._pending = []
            return None
        items = sorted(self._pending)
        self._pending = []
        self._sent_for_turn = turn_key
        self._correction_reply_pending = True
        if len(items) == 1:
            return items[0][2]
        lines = [f"({kind}) {text}" for _p, kind, text in items]
        return ("ONE correction only, covering all of these, in his "
                "language, briefly, no apology loop:\n"
                + "\n".join(lines))

    def is_correction_reply(self) -> bool:
        """True once for the reply to a correction we sent."""
        if self._correction_reply_pending:
            self._correction_reply_pending = False
            return True
        return False

    def user_spoke(self) -> None:
        """New user utterance: a pending correction reply is stale."""
        self._correction_reply_pending = False
        self._pending = []
