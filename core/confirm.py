"""
core/confirm.py — a confirmation the model cannot forge.

THE PROBLEM WITH THE OLD GATE
    computer_settings guarded shutdown and restart like this:

        confirmed = str(params.get("confirmed", "")).lower()
        if confirmed not in ("yes", "true", "1", "confirm"):
            return "Please confirm by calling again with confirmed=yes."

    `confirmed` is a tool parameter, which means the *model* writes it. Nothing
    stops it from sending confirmed=yes on the first call, and nothing checks
    that a human was ever involved. It is a convention, not a gate — and its
    coverage was two actions, so deleting files and switching off the WiFi the
    assistant is talking over went through with no gate at all.

THE DESIGN HERE
    The confirmation token is issued by the *interface*, never by the model:

      1. An action calls `request(...)` with a callable that does the real work.
      2. This module hands the UI a banner with CONFIRM / CANCEL and returns
         IMMEDIATELY with a sentence for the model to say out loud.
      3. If — and only if — the user presses CONFIRM, the UI calls `resolve()`,
         which tells the active conversation what the user chose and runs the
         stored callable off the Qt thread.

    Nothing blocks. The model keeps talking while the banner is up, so this
    costs no latency at all; in fact it is cheaper than the old gate, which
    burned two tool round trips (reject, then re-call) on every shutdown.

WHAT BELONGS HERE AND WHAT DOES NOT
    Only genuinely irreversible things. Anything that can be reversed should be
    done at once and pushed onto core/undo.py instead — undo is faster than a
    question, and an assistant that asks before every action is one nobody uses.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

# A pending confirmation is abandoned after this long. Chosen to outlast a
# normal "hang on, let me look at the screen" pause without leaving a live
# shutdown button sitting on the HUD for the rest of the day.
TIMEOUT_SECONDS = 90.0
# A yes within this time of the banner appearing cannot have been a reading of it.
READ_SECONDS = 0.7
DETAIL_MAX = 6000


@dataclass
class _Pending:
    key:     str
    title:   str
    detail:  str
    run:     Callable[[], str]
    at:      float
    settled: threading.Event = field(default_factory=threading.Event)
    awaited: bool = False            # someone waits for the result and will tell it
    outcome: str = "expired"         # declined | expired | whatever run() returned


_pending: Optional[_Pending] = None
_latest: Optional[_Pending] = None
_lock = threading.Lock()

# Set once at startup by main.py. Signature: (title, detail) -> None for show,
# and () -> None for hide. Both are marshalled onto the Qt thread by the UI.
_show_cb: Optional[Callable[[str, str], None]] = None
_hide_cb: Optional[Callable[[], None]] = None
_log_cb:  Optional[Callable[[str], None]] = None
_resolved_cb: Optional[Callable[[str, bool], None]] = None
_finished_cb: Optional[Callable[[str, str], None]] = None


def bind(show, hide, log=None, resolved=None, finished=None) -> None:
    """Wire this module to the HUD. Called once from main.py at startup."""
    global _show_cb, _hide_cb, _log_cb, _resolved_cb, _finished_cb
    _show_cb, _hide_cb, _log_cb, _resolved_cb = show, hide, log, resolved
    _finished_cb = finished


def _log(msg: str) -> None:
    if _log_cb:
        try:
            _log_cb(msg)
        except Exception:
            pass


def request(key: str, title: str, detail: str, run: Callable[[], str]) -> str:
    """Park an irreversible action behind the on-screen gate.

    Returns the sentence the tool should hand back to the model — phrased as an
    instruction so the assistant asks the user out loud in their own language,
    rather than reading an English string verbatim."""
    global _pending, _latest

    if _show_cb is None:
        # No interface bound (headless, or a very early call). Refuse rather
        # than silently performing something irreversible.
        return (f"I cannot confirm '{title}' right now because the interface is "
                f"not available, so I have not done it.")

    detail = str(detail)
    if len(detail) > DETAIL_MAX:             # never ask for a yes to something unseen
        return (f"I have not done '{title}': it is {len(detail)} characters long, too long "
                f"to show for confirmation. Make it shorter or do it in parts.")
    with _lock:
        if _pending is not None and time.monotonic() - _pending.at <= TIMEOUT_SECONDS:
            # Swapping the banner under the user's finger would turn a yes to one
            # thing into a yes to another.
            return (f"Not done: '{_pending.title}' is still waiting for the user's answer on "
                    f"screen. Ask them to answer that first, then try '{title}' again.")
        if _pending is not None:
            _pending.settled.set()           # ran out of time, never answered
        _pending = _Pending(key=key, title=title, detail=detail,
                            run=run, at=time.monotonic())
        _latest = _pending

    try:
        _show_cb(title, detail)
    except Exception as e:
        with _lock:
            _latest.settled.set()
            _pending = None
        return f"Could not ask for confirmation: {e}. Nothing was done."

    _log(f"SYS: Awaiting confirmation — {title}")
    return (
        f"[CONFIRMATION_PENDING] I have put a confirmation on screen for: {title}. "
        f"Say ONE short sentence in the user's own language telling them you need "
        f"them to confirm it on the HUD before you do it. Do not claim it is done."
    )


def resolve(accepted: bool) -> None:
    """Called by the UI when the user presses CONFIRM or CANCEL.

    Runs the stored callable on a worker thread — this is invoked from the Qt
    thread, and shutting the machine down from inside a button handler would
    freeze the interface on its way out."""
    global _pending

    with _lock:
        if accepted and _pending is not None and \
                time.monotonic() - _pending.at < READ_SECONDS:
            early = _pending
        else:
            early = None
            p, _pending = _pending, None
    if early is not None:
        _show_cb(early.title, early.detail)      # still open; it was too fast
        return

    if _hide_cb:
        try:
            _hide_cb()
        except Exception:
            pass

    if p is None:
        return

    if time.monotonic() - p.at > TIMEOUT_SECONDS:
        _log(f"SYS: Confirmation expired — {p.title}")
        p.settled.set()
        return

    if _resolved_cb:
        try:
            _resolved_cb(p.title, accepted)
        except Exception as e:
            _log(f"ERR: Could not notify JARVIS about confirmation — {e}")

    if not accepted:
        _log(f"SYS: Cancelled — {p.title}")
        p.outcome = "declined"
        p.settled.set()
        return

    def _worker():
        try:
            result = p.run() or "Done."
            _log(f"SYS: Confirmed — {p.title}. {result}")
        except Exception as e:
            result = f"Failed: {type(e).__name__}: {e}"
            _log(f"ERR: {p.title} failed — {e}")
        p.outcome = str(result)
        p.settled.set()
        # "Being carried out" was already said; how it ended must follow, above
        # all when it failed.
        if _finished_cb and not p.awaited:
            try:
                _finished_cb(p.title, str(result))
            except Exception as e:
                _log(f"ERR: Could not report the result — {e}")

    threading.Thread(target=_worker, daemon=True,
                     name=f"confirm-{p.key}").start()


def withdraw(p: Optional[_Pending]) -> None:
    """The work that asked was stopped: take its question off the screen."""
    global _pending
    with _lock:
        if p is None or _pending is not p:
            return
        _pending = None
        p.outcome = "declined"
        p.settled.set()
    if _hide_cb:
        _hide_cb()


def refused(p: _Pending) -> str:
    """Wait for the answer only: 'declined', 'expired', or '' for a yes."""
    if p.settled.wait(max(0.0, TIMEOUT_SECONDS - (time.monotonic() - p.at))):
        return p.outcome if p.outcome in ("declined", "expired") else ""
    if _pending is p:
        withdraw(p)
        p.outcome = "expired"
        return "expired"
    return ""


def ticket():
    """The request that is on screen now, to be given to outcome()."""
    return _latest


def outcome(p: Optional[_Pending] = None, running: float = 900.0) -> str:
    """For a background task that just called request(): wait for the user's
    answer and then for the work. 'declined', 'expired' or the work's result.
    Only the interface can settle it, so this gives the model no way around it."""
    p = p or _latest
    if p is None:
        return "expired"
    p.awaited = True
    if not p.settled.wait(max(0.0, TIMEOUT_SECONDS - (time.monotonic() - p.at))):
        with _lock:
            if _pending is p:                # never answered
                return "expired"
        p.settled.wait(running)              # answered yes; the work is running
    return p.outcome


# Tools that can press keys or click on this computer.
_HANDS = {"computer_control", "computer_settings", "pc_control", "pc_operator",
          "send_message", "desktop_control", "game_updater", "open_app", "social_media",
          "browser_control", "browser_autopilot", "browser_flow", "form_fill", "ai_site",
          "youtube_video", "email_manager", "jobs", "reminder", "self_diagnose",
          "shell", "python_exec", "code_helper", "dev_agent"}


def wait_clear(stopped: Callable[[], object] = lambda: False) -> None:
    """For work already under way: pause while the user is being asked."""
    while pending_title() and not stopped():
        time.sleep(0.3)


def hands_off(tool: str, unknown: bool = False) -> str:
    """Why `tool` may not run now, or ''. While the user is being asked, nothing
    Jarvis controls may touch the screen: it could press the button itself."""
    title = pending_title()
    if title and (unknown or tool in _HANDS):
        return (f"Not done: '{title}' is waiting for the user's own answer on screen. "
                "Ask them for it; nothing may click or type until then.")
    return ""


def is_bound() -> bool:
    """True once the HUD has wired this module. Callers can use it to skip
    the gate in headless or test contexts rather than refusing outright."""
    return _show_cb is not None


def pending_title() -> str:
    """'' when nothing is waiting. Lets an action avoid stacking two banners."""
    with _lock:
        if _pending is None:
            return ""
        if time.monotonic() - _pending.at > TIMEOUT_SECONDS:
            return ""
        return _pending.title
