# Cross-profile tab transfer + resize reliability (2026-12-23)

User: many tabs opened in wrong Chrome profile; same serial arrangement
must copy to another profile, ALL tabs, never "cannot". Tabs already
closed once, so recently-closed recovery included. Also: 30%/40%
resize worked sometimes, not always; Jarvis claimed done without
verifying; speed up.

## Tab transfer
- Say: "ei profile-er sob tab trial ai profile-e niye jao",
  "sob tab onno profile e shift koro sajiye",
  "bondho kore felchi tab gula onno profile e ferot ano".
- `core/tab_transfer.py` parse/plan/verify/gates (pure);
  `actions/_mac_chrome.transfer_tabs` executor: capture front-window
  tabs in exact order (pinned first when known), open destination
  profile identity-verified, recreate ALL transferable tabs in a new
  window in one AppleScript, poll read-back, retry missing twice,
  only then Verified with count. Internal pages skipped+reported.
- Source kept by default; closes only if explicitly told AND
  destination verified. Wrong/unknown/same profile = honest FAILED,
  nothing touched.
- Recently-closed: History DB copy query, Sessions SNSS scan
  fallback, honest source label; exact closed-window order is not
  stored by Chrome.
- Profile switch any->any fast plan: "trial ai profile e jao",
  "onno profile e switch koro" (other resolved vs front).

## Resize reliability (30/40/any %)
Root causes: garble variants (parsent/parsen) unparsed; frontmost-app
ambiguity (Jarvis panel frontmost); first method's clamped rect
stopped search; single correction pass.
Fixes: percent word/digit variants + Bengali number words 15-95;
Chrome-first when no app named; both methods every pass, closest
read-back wins; up to 4 passes alternating size-first/position-first;
verified bounds or honest FAILED with actual.

## Verify-before-answer + speed
- `core/verify_gate.py`: bare mutating result without verifier/
  verified marker is NOT done; empty/failed/partial never done;
  speak done-claim needs a verified step. Worker no-spec path now
  gates instead of passing. Planner auto-verifiers extended
  (transfer/resize/profile/close/scroll...).
- Speed: brain reflex grace 2.5s -> 1.2s; verify poll 0.4 -> 0.25s;
  tab transfer one-script open + 0.4s poll instead of fixed sleeps.

Honest limits: AppleScript exposes no pinned flag; app minimum sizes
may refuse tiny percents (reported, not faked); mic/Gemini hearing
and real Chrome behaviour = live Mac retest.
