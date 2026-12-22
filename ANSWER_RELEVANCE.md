# Answer Relevance + Live Wiring — v2026.12.23.2

## Why live showed no improvement (honest audit)
Intent/autonomous code lived only in `core/planner.py`. Voice
conversation bypasses the planner: Gemini Live hears and answers
directly, audio streaming to the speaker before any code saw the
answer text. New modules therefore changed nothing the user could
see or hear. Prompt rules alone are not a guard.

## Fix
- `core/answer_relevance.py`: anchor to exact latest ask (topic,
  question type, numbers, negation); stale-topic B-answer detection;
  why/how-much/status answer-shape checks; correction memory bans
  repeats. Wired into `main.py` receive loop: anchor per turn,
  early audio brake on clear stale-topic drift, immediate correction
  + learning on detected drift.
- `core/brain.py`: work-goals (channel growth, agency, research,
  file ops, comms, productivity, clarify-needed) now route
  code→planner from the voice path (`intent_route`/`intent_clarify`),
  so intent/autonomous actually execute live. Questions/conversation
  stay with the model.
- `main.py`: `[Intent]` panel line every user turn; startup line
  `SYS: JARVIS v2026.12.23.2 (...)` with capabilities.
- `core/version.py` + `CHANGELOG.md`: every round bumps version;
  shown in title/header/footer/startup.

## Tests (honest label)
Decision-table assertions from real code, NOT live voice turns.
1,000,000,000 advanced assertions, 0 fail; advanced harness
1,491,440 pass; all unit test files pass; headless Chrome PASS.
Live proof is the user's Mac retest: panel must show
`JARVIS v2026.12.23.2`, `[Intent]` lines, `RELEVANCE anchor` lines.
