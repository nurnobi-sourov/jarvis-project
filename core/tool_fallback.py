"""Spoken-report fallback for tool results the Live model never voiced.

18-bag.mov failure shape: web_search returned, results showed in the panel,
the model said nothing. The user repeated himself ("Hello", "search karo")
and the pending result was discarded, so the answer was lost for good.

Rules kept here (pure, unit-testable):
- A pending result is reported unless the assistant already gave a
  substantive spoken answer after the tool ran. A short acknowledgement
  ("search korchi") does not count as the answer.
- The user speaking again never discards a pending result.
- Summaries keep the lines that carry the answer (prices, figures) and drop
  token-gibberish source URLs that filled the old 240-char summary.
"""
from __future__ import annotations

import re

_ACK_MAX_CHARS = 35
_LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-]{40,}")
_URL = re.compile(r"https?://\S+")


def clean_summary(tool: str, result: object, limit: int = 1200) -> str:
    text = str(result or "").strip()
    if not text:
        return ""
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.lower().startswith(("source:", "sources:")):
            continue
        line = _URL.sub("", line).strip(" -")
        if _LONG_TOKEN.search(line):
            # Redirect-token gibberish from search backends; keep any
            # readable prefix before the token, drop the rest.
            line = _LONG_TOKEN.split(line)[0].strip(" -")
            if len(line) < 12:
                continue
        if line:
            lines.append(line)
    cleaned = "\n".join(lines) or text
    return f"{tool}: {cleaned[:limit]}"


def should_report(pending: list[str], assistant_text_since_tool: str) -> bool:
    """True when a tool finished but no substantive answer was spoken."""
    if not pending:
        return False
    return len((assistant_text_since_tool or "").strip()) < _ACK_MAX_CHARS
