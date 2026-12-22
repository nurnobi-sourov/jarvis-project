# Advance-own-judgment + voice fix + self-diagnosis (2026-12-23)

User asked: only his listed items fixed, no extra advanced work?
This round, on own judgment, beyond tab/resize/profile/playbooks:

## New capabilities
1. **Self-diagnosis** (`core/self_diagnose.py`, `actions/self_diagnose.py`)
   — "sound asche na / voice kaj kore na / ki problem" => Jarvis checks
   ITSELF: audio output/input devices, Bluetooth/default switch (the
   actual cause of the text-only incident: output had moved to a
   Bluetooth device), mute/volume, mic, permissions; reports cause in
   Bengali + exact one-step fix. Brain-reflex routed, prompt rule added.
2. **Screen-state recovery** (`core/advance_own.py`) — login wall,
   captcha, OTP, paywall, cookie/permission popup, crash, 404, blank,
   error classified with recovery playbooks; password/OTP/payment
   never entered; 2 failures => alternative route, no loops.
3. **Barge-in** — thamo/pause/na-na-age-eta/ager-kaj-continue decided
   in code; negation ("thamo na") never stops; redirect queues old task.
4. **Long-task memory** — goal/entities/verified/pending survive
   interruption; resume skips verified steps; "ota kholo" resolves.
5. **Mac file/code ops** (`actions/mac_ops.py`) — find files, organize
   Downloads/Desktop by type (never deletes, collision-safe, verified),
   zip, code search, git summary (read-only), recent files.
6. **Comms drafting** (`actions/comms_draft.py`) — email/meeting
   agenda/doc outline/follow-up drafts, verified files, placeholders
   for missing facts, NEVER sends/books.

## Voice fix (text-only replies)
- `_interrupted` flag auto-expires after 1.5s (stuck flag discarded
  every later reply's audio while transcription showed as text).
- plugin_say never injects a client turn mid-speech (that interrupts
  audio generation); terminal outcomes retry after speech ends.
- Brain reflex no longer injects "stay silent" at 1.2s grace.
- Playback stream write failure reopens default output instead of
  killing voice for the session.
- Prompt: quiet = fewer words, never text-only when addressed.
Note: the reported incident's root cause was output switching to a
Bluetooth device — hence self-diagnosis above.

## Tests
Probe 1M, then 1e9 advanced assertions (decision tables from real
code, no basic filler, NOT live Mac tasks), advanced harness, unit
incl. voice-path regression, headless Chrome. See commit message.
