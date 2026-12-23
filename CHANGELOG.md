# Jarvis Changelog

**Standing rule (2026-12-23): every update round bumps the version
number in `core/version.py` (`JARVIS_VERSION`) to a new number.**
The version shows in the window title, header, footer and the
startup panel line `SYS: JARVIS v<version> (...)`, so a pull can be
verified before testing. Never reuse a version for a different build.

## v2026.12.23.9 — Muse review of Minimax branch, critical fixes, merged to development
- Reviewed minimax-test@2e1b52e (20 files). Real wins kept: tri-state profile
  verification (unreadable != match), verify_profile tool, router wired into
  planner LLM path, did-B guard, garble/repair/tone modules.
- Critical fixes before merge: stale repaired text could hijack the NEXT
  utterance's intent/brain route; turn-evidence clear was dead code; garble
  repair mangled meaning (bondhu->bondho, jail->trial ai, kore->korechi);
  repair detection missed Bengali script (হয় নাই / ভুল); worker approval
  gate now fails closed; router strips JSON fences; repair instruction
  sent once per utterance, not per transcript chunk.

## v2026.12.23.8 — Minimax round: honest verification & serious register
- Chrome profile identity is now READ BACK, never assumed. `core/profile_verify.py`
  gives a tri-state verdict (match / mismatch / **unknown**); an unreadable
  front-window identity used to count as a match, which is how YouTube ended up
  in the wrong profile with a false "Verified". `open_profile` now reports
  UNVERIFIED / NOT verified instead of claiming success, and re-verifies after
  the Profiles-menu repair. New read-only tool: `browser_control(action="verify_profile")`.
- Asked-A/did-B guard (`core/tool_relevance.py`): a tool call whose target is a
  different site, the previous topic, or a site the ask never mentions is refused
  BEFORE it runs, so the wrong action never happens.
- Verify-before-claim (`core/verify_gate.py` now consulted on the live voice path):
  a completion claim needs a VERIFIED tool result behind it; otherwise code tells
  the model to check the real state before saying "done".
- Honest repair (`core/repair.py`): "wrong" now starts a code-driven cycle — admit
  once, diagnose with a tool, repair, re-verify, report verified facts only.
- Serious register (`core/tone_guard.py`): childlike / excited / cartoon replies are
  re-issued in a professional register, in code, not only in the prompt.
- Bengali/Banglish garble repair (`core/garble.py`) runs on the live path before the
  relevance anchor, the intent read and the fast-plan route.
- Model router is now actually wired: the planner calls through
  `model_router.call_json`, so difficulty picks the tier and the provider chain runs.
  Gemini cooldown shortened so one transient error cannot disable planning.
- Worker steps carrying an approval reason (spend/publish/send/delete/password) now
  pause as `awaiting_user` instead of executing unchecked.
- API-key status surfaced at startup without ever printing a key.

## v2026.12.23.5 — 27-bag hearing pin + named split
- Transcription pinned bn-BD/en-US + custom vocabulary (trial ai etc);
  foreign-language garble of Bengali greeting canonicalised, never
  blamed on user; apology/retry/driver-excuse bans in relevance guard.
- Named split "chrome 70% jarvis 30%": atomic, own panel resizes
  in-process (min width 420 so 30% possible), both verified.
- New tab verified by tab-count growth + active URL.
- Frustrated repeat re-runs instead of dedupe lock.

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

## v2026.12.23.3 — 26-bag + context layers + model router + API keys
- 26-bag: "notun tab-e YouTube kholo trial ai profile-e" now opens a
  new TAB inside the same profile window (both word orders); already
  in that profile = reuse window, no extra window stacking.
- Internal correction instructions no longer leak into panel as
  "(quiet) STOP..." and actually reach the model (internal channel).
- Greeting ("ki obostha tumar") = conversation, not unknown_project;
  greeting answer is not flagged as drift.
- Three context layers in live voice path: Default (all users) /
  Dynamic User (this user) / Conversation (session, latest wins);
  resume no longer re-injects stale recent tail.
- Model router: easy=flash-lite, standard=flash, hard plan/recovery=
  stronger Gemini tier (same key), then optional free OpenRouter /
  Nvidia if keys set; Claude/ChatGPT slots disabled until armed.
  429/5xx cooldown + fallback chain.
- Settings: clear "🔑 API KEYS" card; Gemini/OpenRouter/Nvidia/
  Claude/OpenAI masked fields, saved in config/api_keys.json.

## v2026.12.23.4 — audit follow-up
- Complaint ("keno extra tab khulle") -> repair close-tab, no lecture.
- Profile fuzzy match threshold >=70; worker verified only on real
  "verified" evidence; correction memory survives turn reset;
  planner invalid plan escalates once to HARD tier; HARD ladder
  full Flash first (Pro free-tier honest caveat).
