# Execution Log

Append-only. One entry per phase outcome or gate result.

- 2026-12-24 T8: security review (12 findings) and correctness review (15 + 1 low) taken in; all fixed.
  Gate: 397 tests pass on macOS (unit). `core.pc.selftest --live` all good. Live with real Gemini:
  phone job 137*24 verified, replayed without model in 14.9 s; TextEdit Bengali job verified in 18.1 s;
  QR code made and read back; newest Python version found on python.org.
  Not run: Windows, Linux (CI on push), sending a real message or call, the full voice app.
- 2026-12-24 G1-G10 (v2026.12.24.2): needs research, build, independent review (20 findings), all fixed.
  Gate: 524 tests pass on macOS, 1 skipped (Windows CI only). The reminder loop of main.py was driven
  with a broken item between good ones. Not run: installing the background job for real, Windows,
  Linux, a phone, the real Calendar app, a backup to a USB disk, the full voice app.
- 2026-12-24 W1-W7 (v2026.12.24.3): research, new engine `core/web/`, three review passes, all findings
  fixed. Gate: 721 unit tests, 64 live browser tests, six jobs with real Gemini all "Verified"
  (booking and order: one question, one sending, right data on the server). Incident: a live test of
  the builder reached the owner's Chrome; the owner was told, `link.sealed()` prevents it since.
