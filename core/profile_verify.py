"""Profile identity verification for Chromium browsers — honest, tri-state.

Why (2026-12-23, Minimax round): Jarvis opened YouTube in the WRONG
Chrome profile and then claimed the correct profile was open. Two code
defects produced that failure:

  1. `_profile_matches()` returned True when the front-window profile name
     could not be read at all ("cannot disprove" -> treat as a match).
     An UNREADABLE identity was therefore reported as a verified match,
     so `open_profile` printed "Verified: opened Chrome profile 'trial ai'"
     on a guess.
  2. Nothing re-read the front window AFTER a repair attempt, so a switch
     that never took effect was still reported as success.

This module is the decision core and is pure: no AppleScript, no macOS,
no I/O. The macOS bridge asks it what to conclude from what it actually
observed. States:

    match     - the front window's identity equals the target profile
    mismatch  - it was read and it belongs to a different profile
    unknown   - it could not be read (menu closed, no accessibility
                permission, profile not front, empty name)

Only 'match' may ever be reported as success. 'unknown' is the state that
used to be silently upgraded to 'match' — that upgrade is the false
claim this module exists to prevent.

Also answers "which profile IS the front window?" via `find_profile()`,
which compares the observed identity against the known profile list.
"""
from __future__ import annotations

import re


def norm(text: str) -> str:
    """Lowercase, punctuation to space, collapsed whitespace."""
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _token_set(text: str) -> set[str]:
    return {t for t in norm(text).split() if t}


def identity_keys(profile: dict | None) -> list[str]:
    """Distinctive identity strings of a profile (name, gaia, email, ...)."""
    keys: list[str] = []
    for field in ("name", "gaia", "email", "shortcut", "display", "dir"):
        value = str((profile or {}).get(field) or "").strip()
        if value and value not in keys:
            keys.append(value)
    return keys


def _match_key(observed: str, key: str) -> bool:
    o, k = _token_set(observed), _token_set(key)
    if not o or not k:
        return False
    if o == k:
        return True
    # Observed carries extra words ("trial ai - Md Nurnobi").
    if k < o:
        return True
    # Observed is a strict subset of the key ("trial" vs "trial ai") ->
    # ambiguous: it could be a different profile, so NOT a match.
    return False


def classify_front(observed: str, target: dict | None) -> dict:
    """match | mismatch | unknown — the front window against `target`."""
    obs = (observed or "").strip()
    if not obs:
        return {"state": "unknown", "observed": "",
                "reason": "front-window profile name could not be read"}
    for key in identity_keys(target):
        if _match_key(obs, key):
            return {"state": "match", "observed": obs, "key": key,
                    "reason": f"front window identity matches '{key}'"}
    return {"state": "mismatch", "observed": obs,
            "reason": "front window belongs to a different profile"}


def is_verified(observed: str, target: dict | None) -> bool:
    """True ONLY on a positively read, positively matching identity."""
    return classify_front(observed, target)["state"] == "match"


def find_profile(observed: str, profiles: list[dict] | None) -> dict | None:
    """Which known profile the front window belongs to (None if unknown)."""
    obs = (observed or "").strip()
    if not obs:
        return None
    for profile in profiles or []:
        if classify_front(obs, profile)["state"] == "match":
            return profile
    return None


def claim_verdict(state: str, target: dict | None, observed: str = "") -> str:
    """Honest sentence for the model to speak and for the panel to log."""
    disp = str((target or {}).get("display")
               or (target or {}).get("dir") or "the requested profile")
    if state == "match":
        return (f"Verified: the front window is Chrome profile '{disp}' "
                f"(identity read back as '{observed}').")
    if state == "mismatch":
        return (f"NOT verified: the front window is '{observed}', not '{disp}'.")
    return (f"UNVERIFIED: I could not read which Chrome profile the front "
            f"window belongs to, so I cannot confirm '{disp}'.")


def repair_attempts(state: str) -> list[str]:
    """What to try, in order, before reporting failure honestly."""
    if state == "match":
        return []
    return [
        "switch the front window to the target profile via the Profiles menu",
        "re-read the front window profile identity",
        "open a window with --profile-directory for the target and re-read it",
    ]
