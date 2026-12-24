# Master Plan: PC awareness and control

## Problem
Jarvis could not answer "how many displays / phones / keyboards do I have?".
No tool read hardware at all, and "amar phone er battery koto" was routed to a
web search.

## Goals
1. Jarvis reads live hardware state: displays, USB, Bluetooth, phones,
   keyboards, mice, audio, cameras, printers, network, storage, battery, system.
2. Jarvis controls it: displays, windows, any app's UI, audio, Bluetooth, Wi-Fi,
   keyboard and mouse settings, power, processes, disks, Android phones.
3. macOS, Windows and Linux each have a real backend, not a stub.
4. A self-test that anyone can run on any of the three.

## Non-goals
Bypassing OS permission prompts, admin rights, lock screens or Apple's iOS
restrictions. Actions that cannot be undone still need the on-screen confirm.

## Acceptance criteria
- A1 On this Mac: 2 displays, 2 USB phones (realme, Samsung), Logitech
  receiver as keyboard and mouse, Bluetooth reported as OFF.
- A2 A probe that fails says "could not read", never "0".
- A3 Every setting change is read back; the result starts with "Verified:" only
  if the read-back matches.
- A4 Risky actions go through core/confirm.py and are undoable where possible.
- A5 No user or model text is ever interpolated into a script.
- A6 Banglish/Bengali/English hardware questions reach the new tools.
- A7 The full test suite passes.
- A8 Unverified platforms are named as such in the hand-over.

## Added by the user mid-way
- A9 Jarvis works in an app without moving the user's pointer or taking keyboard
  focus where the app allows it, and shows its own second cursor. Where an app
  only accepts the real pointer, the result says so.
- A10 A desktop operator takes a goal and runs observe, decide, act, verify on
  its own, stops on the kill switch, and never crosses a confirm gate alone.
- A11 It learns: a verified run is stored as a recipe and reused for a similar goal.

## Added 2026-12-24 on the owner's request
- A12: Jarvis does a whole job in a phone app and proves it, while the phone's own screen stays free.
- A13: Jarvis solves a problem that has no ready tool, and never says "I can't" before different routes were tried.
- A14: Nothing told to Jarvis is lost by a crash, a locked keychain or a long conversation.

# Round 2 (2026-12-24): the gap between people's needs and Jarvis

Every gap below was first reproduced in the code or on temporary data, then ranked by how
often research says it hurts. Sources are in `reports/human-needs-research.md`.

| need (evidence) | what Jarvis did | fix |
|---|---|---|
| Not forgetting: the commonest everyday memory failure is a planned action | two reminders in one minute overwrote each other; no list, repeat, snooze or "done"; lost after a power cut | G1 reminder engine |
| Bills: 37% paid a late fee in a year; 27% thought it was already paid | a monthly bill vanished after its first payment; nothing was ever announced | G2 bills and promises that speak up |
| Scams: 29% of Bangladeshi mobile-money users were targeted | nothing | G3 scam check |
| Finding files | search stopped after 500 folders and answered "No ... found" | G4 honest search, by name and content |
| Losing data: 20-33% never back up | nothing | G5 backup with proof |
| Trust: undo, a record of what was done, no surprises | undo forgotten at restart; no way to ask "what did you do?" | G6 activity log, lasting undo |
| Messages: who is waiting for my answer | raw lists only | G7 waiting list |
| "Do it like last time" | nothing | G8 routines |
| Calendar outside macOS | refused | G9 own calendar |

## Acceptance criteria
- A15 A reminder fires once, on time, with Jarvis open or closed, on all three systems; one
  missed while the computer was off is shown at the next start, marked late.
- A16 A reminder stays until the user answers it; an accidental Enter never marks it done.
- A17 Times are understood in English, Bengali and Banglish and read back in full.
- A18 Paying a recurring bill creates the next one; "did I pay it?" is answered from the record.
- A19 The scam check names its reasons, never says a message is safe, and gives official numbers.
- A20 A search that did not look everywhere says so.
- A21 A backup is compared by content before it is called done and never deletes anything.
- A22 "What did you do today?" is answered from the journal, with failures; undo survives a restart.
- A23 The browser operator works on macOS, Windows and Linux.
- A24 The hard widgets of `tests/web_site.py` are operated and read back in a real browser.
- A25 A command with many conditions arrives at the server with every one of them; "Verified"
  needs proof for each point.
- A26 No page text can cause sending, buying, uploading or leaking without the owner's yes; no
  secret value reaches a model.
- A27 The yes covers exactly what was shown; nothing is sent twice in silence.
- A28 The owner's browser is never closed, their open tab never led away, their settings never
  changed, and tests cannot reach it.
