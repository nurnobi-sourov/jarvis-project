# 24-bag brain round

Live failure: basic work failed while simulated tests passed — Live
model talked/asked questions instead of calling tools, garbled search
query hit "No results found" with no recovery, wrong video clicked,
question loop x4, frustration not read.

Fixes:
- `core/brain.py`: emotion read, garbled entity/query repair,
  no-results retry queries, question-loop breaker, basic reflex
  decision, diagnostics line.
- `main.py`: brain reflex — clear command + no model tool call within
  2.5s grace => code executes plan itself; BRAIN diagnostics in panel;
  question-loop injection; emotion fallback when core.emotion absent.
- `actions/browser_control.py`: YouTube query/click text cleaned
  before search (yo yoyo honey singer -> Yo Yo Honey Singh).
- `actions/_mac_chrome.py`: click_video no-results auto-retry with
  corrected query once.
- `core/prompt.txt`: EMOTION + BRAIN section (act, don't ask).

Tests (exact, honest):
- Billion harness: 1,000,000,000 vectorized invariant assertions,
  0 fails, 43.2s. Label: decision input-space invariants, table from
  real classify(); NOT live scenarios. `python3 tests/billion_harness.py`
- Advanced harness: 1,491,440 passed, 0 failed.
- Unit: 72/72 (incl. tests/test_brain.py 10/10, 24-bag scenarios).
- Headless Chrome DOM: PASS (SENT:hello jarvis). py_compile OK.

Limit: simulated/vectorized tests do not prove mic hearing, Gemini
Live behaviour, or macOS GUI. Live Mac retest is the proof. Panel
"BRAIN heard=... action=... reason=..." line shows why next time.
