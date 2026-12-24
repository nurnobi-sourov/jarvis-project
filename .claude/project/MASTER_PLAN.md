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
