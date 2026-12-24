## v2026.12.24.6 — Trust layer from live test (2026-12-24)
Live voice test (Muse instructed, user watched): overlapping voices,
status opposite to reality, Facebook new-tab lost the YouTube tab,
wrong search text read as results, stale-session questions, approval
asked for safe actions. No new features; wiring + subtraction.
- **One mouth** (`core/trust.py` speech gate in `plugin_say` + worker
  notify): narration/apology-loop/stale-session/safe-approval speech
  suppressed; only verified result, blocked report, risky approval.
- **Tab preservation + recovery**: `list_tabs` returns real tab ids;
  `new_tab` snapshots before, verifies every previous tab survives,
  recovers a lost tab (restore closed, else reopen URL) before
  reporting; unverified preservation is FAILED, never claimed.
- **Profile search**: in-place YouTube search only when front profile
  identity reads back as the requested profile; search verified by
  exact query in search box / result URL.
- **Task ledger**: goal/steps with done-definition + evidence,
  checkpointed; no evidence = not done; stale ledger archived silently.
- Prompt lifecycle/notification sections shortened to the one-mouth rule.

## v2026.12.24.5 — Freefall execution layer (2026-12-24)
- Instant exact commands (Bengali/Banglish/English), whole-or-none, negation-safe; no 1.2s grace, no planner.
- 15-verb command grammar + streaming line dispatch, max 6/turn, fallback to existing planner on any mismatch.
- Decider split (small judgements local, hard plan via router), latency clocks panel line + ~/.jarvis_latency.jsonl.
- Voice prompt compacted (browser catalogue section -> grammar+rules); Bengali/routing/evidence/hard rules verbatim.
- One-fork browser_state + 2s is_running cache. Flag JARVIS_FREEFALL_EXEC=0 restores old path.

# Jarvis Changelog

**Standing rule (2026-12-23): every update round bumps the version
number in `core/version.py` (`JARVIS_VERSION`) to a new number.**
The version shows in the window title, header, footer and the
startup panel line `SYS: JARVIS v<version> (...)`, so a pull can be
verified before testing. Never reuse a version for a different build.

## v2026.12.24.4 — Audit top-5 fix (2026-12-24)
Fixes from the read-only audit (REPORT.md), in order. No new features;
complexity removed.
- **Approval truly wired**: steps persist `approval`/`approved`;
  planner + orchestrator pass it through (it was dropped, so the
  checkpoint ran as speak and the task was marked done). Gated
  publish/spend/send/delete/password steps wait in `awaiting_user`
  (task too); "approve koro" releases them, "cancel koro" refuses.
  Live voice tool calls are gated the same way; drafts pass.
  browser_autopilot/computer/pc_operator/phone/solve are no longer
  blanket auto-run.
- **Guard budget**: relevance/verify/tone/question guards collect
  into ONE coalesced correction per turn; a correction's own reply
  is exempt; plugin_say retries expire after 20s and never inject
  mid-tool-call. Apology-loop source removed.
- **Keyword hijack + negation**: business/report/campaign graphs
  need explicit creation intent ("client er website kholo",
  "campaign bondho koro", "report kholo" are simple now).
  fast_intent: negated commands never fast-path ("facebook kholo
  na" no longer opens Facebook); conjunction tails parse whole or
  not at all ("facebook ar gmail" opens both).
- **Voice tool filter**: Live session gets ~30 core tools instead
  of ~88; the rest route through agent plan (planner catalogue
  unchanged). Prompt routing conflicts collapsed into one
  [ROUTING — SINGLE AUTHORITY] section. browser_control schema now
  declares transfer_tabs/verify_profile/arrange_profiles/
  resize_window + source/scope/close_source/limit/submit params.
- **Honest verification**: bare "Clicked/Typed" claims and domain
  substrings no longer pass; wrong-profile/not-playing/not-verified
  results fail; url host identity + login-wall + profile read-back
  checked; empty tool results are FAILED, never "Done."; evidence
  is per-turn.
- Also: browser lease (one browser actor at a time), ready_steps
  dependency filter before limit (starvation), addressed-speech
  latch per utterance.
- Tests: tests/test_audit_fix_2026_12_24.py. Simulated/unit only —
  live Mac retest decides; advanced level not claimed.

## v2026.12.24.3 — The browser operator, built again
Research and reasons: `.claude/project/reports/browser-control-research.md`.
- **`browser_autopilot` works on macOS, Windows and Linux** (`core/web/`), before only on macOS.
  It drives the browser with real input, so the user's own mouse stays free.
- **Nothing left out**: the command becomes a checklist from the user's words alone; every point
  needs proof found on a page by code, then a second model checks the result. "Verified" now
  means that. Before, the worker's own word was enough.
- **Sees the whole page**: text, tables, frames of other sites, shadow DOM, messages, long pages,
  PDFs. **Does** home-made lists, calendars, suggestions, sliders, switches, drag and drop, hover
  menus, uploads, downloads, pop-ups, tabs, page questions. Every action is read back and the
  model is told what changed; a step that led back to the same place is not repeated.
- **Asks first, in code**: send, buy, post, submit, delete and the like wait for the yes on
  screen, which shows what is in the form and the total, and is void when either changes. A
  second sending is pointed out. Forms with empty required fields are not submitted.
- **Held back in the browser itself**: a harmless-looking control that posts a form, deletes, or
  sends what was written is stopped before anything leaves, and becomes a question. One yes is
  one press, for exactly the contents, price and person shown; a page question nobody has seen is
  asked separately. After a no, a page that keeps trying gets nothing out.
- **A look before sending**: a second model compares the form with the command before the user is
  asked. If the result turns out wrong, nothing is sent a second time without the user's word.
- **The right one of several**: "Add to basket" is known by the product beside it, not by its
  place, so a list that was sorted meanwhile does not swap the product. "Load more" and next
  pages must be looked at before an answer about all or the cheapest counts.
- **Pages cannot give orders**: only places the user named, links seen or a search are opened;
  addresses inside the computer never; no made-up phone numbers or e-mail addresses; passwords,
  codes and card numbers are neither read nor typed by a model.
- **Sign-in, code, CAPTCHA**: handed to the user, then the work goes on by itself. After a
  question, the answer continues the same task (`steer`) and starts nothing twice.
- **Inside the user's own Chrome** once they share it (chrome://inspect/#remote-debugging), else
  in Jarvis's own window, where sign-ins stay. The tab the user has open is never led away.
- **Removed**: `start_debug` closed the user's whole browser to reopen it with a switch Chrome
  has ignored since version 136. It now only connects, and closes nothing. A fixed rate of 125
  taka to the dollar no longer counts as "the right amount".
- **Fixed**: a planned step with a browser job was marked done after a moment while the job still
  ran; one short outage benched a Gemini model for 30 minutes.
- Needs Playwright 1.60 or newer: `pip install -r requirements.txt`.

## v2026.12.24.2 — What people really need: remembering, money, scams, files, trust
Research and reasons: `.claude/project/reports/human-needs-research.md`.
- **Reminders** (`core/reminders.py`, `core/when.py`, tool `reminder`): stay until answered,
  repeat, snooze, list, edit, cancel, warn early, wait for a person, keep a record ("did I take
  my medicine?"). Times in English, Bengali and Banglish. Missed ones are shown after a power
  cut, marked as missed. With Jarvis closed, a small background job shows them; Jarvis says so
  when it adds it, and `background_off` removes it. Fixed: two reminders in one minute
  overwrote each other.
- **Bills and promises** speak up by themselves (`core/duties.py`). Fixed: a recurring bill
  vanished after one payment. New `finance bill_status` answers "did I pay it already?".
- **Scam check** (`scam_check`): messages, calls and links, offline, with reasons.
- **File search** by name and by content, over everything, and it says what it did not see.
- **Backup** (`backup`): copies, compares, keeps older versions, deletes nothing, restores.
- **Trust**: `activity` shows what Jarvis did and what failed; undo works after a restart and
  gets files back from the macOS and Linux trash; passwords no longer reach the journal.
- **Phone** `waiting`: who still waits for an answer. **Routines**: several steps, one name.
- **Calendar**: works on Windows and Linux; events remind; clashes are named. Fixed: "am I
  free?" always said free; dates set on the 31st could land in the wrong month.
- **After an independent review** (20 findings, all fixed, each with a test): "8 am and 8 pm"
  sets both; "every night at 10" is 10 and not 9; a repeat or a time that is not understood is
  refused, not set once in silence; a weekly reminder asks until its next time; "done" never
  closes another reminder or the next dose; undo says "NOT undone" when it was not; a backup that
  could not open a folder is not "complete"; the search names what it cannot read inside;
  requests for a code behind a "do not share" are seen.
- CI: the step for `tests/integration` is gone; that folder no longer exists.

## v2026.12.24.1 — Whole-computer control, phone control, a problem solver, lasting memory
- **Computer** (`core/pc/`, tools `pc_info`, `pc_control`): Jarvis reads the real
  displays, phones, keyboards, mice, USB, Bluetooth, sound, disks, windows and apps on
  macOS, Windows and Linux. A read that fails is reported as unknown, never as zero.
  Changes are read back; only a confirmed change says "Verified".
- **Second cursor** (`pc_operator`): does whole jobs inside desktop apps through their
  accessibility controls while the owner keeps the pointer. A separate model call checks
  the end result; verified jobs are learned and replayed without a model.
- **Phone** (`phone`): any job in any Android app, in any language, on a hidden second
  screen while the owner uses the phone (Android 14+). Also notifications, SMS, calls,
  contacts, WhatsApp, settings, files, alarms, pairing over Wi-Fi.
- **Solver** (`solve`, `core/solver.py`): understands, plans, searches, reads pages,
  writes and runs code, uses every other tool, keeps failures in view, changes route,
  proves the result and learns. Its code runs in `core/sandbox.py`: it sees and writes only
  its work folder; the owner's documents only on request, and never with the internet.
  (macOS and Linux; on Windows every piece of code waits for the on-screen yes.)
- **Memory**: every conversation turn is kept, encrypted, and searchable across Bengali
  and Latin spelling (`memory/archive.py`); lasting facts are filed on their own
  (`memory/learn.py`); new tool `memory`. Fixed: an unreadable memory file was treated as
  empty and then overwritten; saves were not atomic; a briefly locked keychain created a
  second key that locked out old memory; two facts with one value lost one of them; old
  values outlived their corrections in meaning-based recall.
- The system prompt told the model that anything without a tool was out of reach and that
  unsaved talk was gone. It now has to try `solve` and search memory first.
- Seven bundled tools (download, file_dedupe, file_watcher, habit, net_monitor,
  pdf_generate, productivity_report) were silently missing: the loader now accepts how
  they spell their schema types and handler. Downloads stay in the usual user folders.
- Finding things by description now looks at every display, not only the main one.
- Models' JSON with raw line breaks, stray backslashes or trailing talk is read instead of
  thrown away.
- **The on-screen yes** (`core/confirm.py`, `ui.py`), after an independent security review:
  the whole text is shown, as plain text; one question at a time; a click within 0.7 s of it
  appearing does not count; nothing Jarvis controls may click or type while it is up; a yes
  covers one step on the screen that was shown and is void when that screen changed; how the
  approved action ended is now told, also when it failed.
- **Changed behaviour:** `send_message` now asks on screen before sending. Trust mode can
  only be switched on by hand and no longer covers shell commands, Python and sending mail;
  it still covers browser and camera, as its own text always said. File commands cannot read
  keys and hidden files, and changing Jarvis's own folder or hidden files needs a yes.
- After the solver has seen the owner's data, anything new that goes online shows where it
  goes and waits for a yes. Unknown tools (plugins, MCP) always ask there.
- A phone linked by cable and Wi-Fi at once was counted as two phones.
- A job still running or waiting for a yes was judged as failed and could be started twice.
- `memory forget` also clears recent turns, summaries and the previous copy, matches whole
  words, and says so when the memory is locked. A locked keychain no longer lets a save
  replace the memory; the change waits until it opens.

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
