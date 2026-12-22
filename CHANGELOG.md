# Jarvis Changelog

**Standing rule (2026-12-23): every update round bumps the version
number in `core/version.py` (`JARVIS_VERSION`) to a new number.**
The version shows in the window title, header, footer and the
startup panel line `SYS: JARVIS v<version> (...)`, so a pull can be
verified before testing. Never reuse a version for a different build.

## v2026.12.23.2 — answer-relevance + live wiring
- Answer-relevance hard guard: anchor to exact latest ask, stale-topic
  B-answer detection, early audio brake, correction memory.
- LIVE WIRING FIX: intent/autonomous previously lived only in the
  planner; voice conversation bypassed it (Gemini Live direct), so
  new code did not change live behavior. Work-goals now route
  code→planner from the voice path; [Intent] line every turn.
- Version visible in title/header/footer/startup panel.

## v2026.12.23.1 — intent + notification (previous, unversioned)
- Intent/context understanding, task completion notification.
