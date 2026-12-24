# State

- Phase: round 3 (browser control, v2026.12.24.3) delivered, not committed
- Last completed: W7, three review passes: all findings fixed. 721 tests pass on macOS (65 skipped,
  64 of them need Playwright 1.60 or newer and pass separately: `tests/test_web_live.py`)
- Next: the owner runs `pip install -r requirements.txt`, shares Chrome once, tries it; commit when
  the owner says so. CI runs on a pull request to main or a push to main, not on development
- Not run: Windows, Linux, the owner's real shared Chrome, the Mac script way since the incident of
  2026-12-24, real shops, mail or bank sites, the full voice app
