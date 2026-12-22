# Skydive-window round (2026-12-22)

User: Skydive video-te (https://youtu.be/1_UDR7tRZyE) size bolle exactly
sei size kore; Jarvis 50%-o pare na. He had not pulled yet — improve/test
more before pull.

## Skydive video — observed vs inferred (honest)

Observed from the video page description (fetched 2026-12-22): voice
commands control a Mac to create a Figma mood board, build a website,
design a logo in Affinity, move YouTube analytics into Google Sheets,
test CapCut editing; Claude brought in when Skydive struggles.
Title: "I Built a Website Just by Speaking With OpenAI Skydive!".

NOT observed: the exact size-command moment/timestamp — no transcript
was available to this agent, so no timestamp is claimed. The size
behaviour ("size eto-eto koro -> exactly that size") is the USER's
report of the video, taken as the target behaviour.

Inferred target pattern (also from public Skydive coverage): live screen
feed, immediate visible action on command, multi-step completion,
minimal chatter, interrupt/stop anytime.

## Gap found in Jarvis code

Only sizing path was arrange_profiles (two profiles tiled, bounds never
read back). "window 50% koro" / "left half koro" / "1200x800 koro" had
no fast plan and no brain reflex -> Live model mood -> stall/question.

## What was built

- `core/window_layout.py` — deterministic parser (Banglish/Bengali/
  English/garbled: 50%, pachash percent, ৫০%, ordhek, bam/dan pashe,
  third, fullscreen, majhkhane, 1200x800, duto window pasapashi;
  negated "koro na" never resizes) + exact rect math on the pinned
  display (odd widths split with no pixel lost at the seam) +
  read-back verify + AppleScript builders.
- `actions/window_control.py` — executor: set via System Events
  (Accessibility), app-bounds fallback, READ BACK, one correction pass
  if off, "Verified" only when actual bounds match target; honest
  FAILED with actual bounds when app minimum size/fullscreen refuses.
- `browser_control` actions `resize_window` / `arrange_windows`;
  arrange_profiles now tiles through the same verified path.
- fast_plan + brain reflex own resize commands (compound tail kept:
  "youtube khule left half koro" = open -> exact resize).
- Prompt: Skydive window-size rule.

## Retest (after pull + restart)

1. "Window 50% koro" — exactly half of icon's display, panel/result
   says Verified with bounds.
2. "Right half koro" / "Bam pashe ordhek rakho"
3. "Window 1200x800 koro"
4. "Fullscreen koro", then "Majhkhane rakho"
5. "Duto window pasapashi koro" / "Duto profile pasapashi 50% display"
6. "YouTube khule left half koro"

## Honest macOS limits

Accessibility permission needed for System Events window control;
fullscreen/Space windows and app minimum sizes can refuse exact bounds
— then Jarvis reports FAILED with actual bounds, not false done.
Simulated tests prove decision/geometry logic; live Mac retest is proof.
