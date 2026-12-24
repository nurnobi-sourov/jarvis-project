"""
Calendar manager — wraps macOS Calendar.app via AppleScript.

Handles: create event, list upcoming events. Falls back cleanly with a
clear error when the user hasn't granted Automation permission (-1743).
"""
from __future__ import annotations

import platform
from typing import Any


_REPEATS = ("\n(Repeating events are listed only on the day they first took place.)"
            if platform.system() == "Darwin" else "")


def _end(text: str, begin: str) -> str:
    """"6 pm" is 6 pm on the day it begins."""
    from datetime import datetime

    from core import when
    start = datetime.strptime(begin, "%Y-%m-%d %H:%M")
    try:
        over = _moment(text)
        got = when.parse(text, start)
        if got and not got.dated:
            over = f"{got.due:%Y-%m-%d %H:%M}"
    except when.Past:
        over = ""
    if over <= begin:
        raise ValueError(f"the end, '{text}', is not after the start, {begin}")
    return over


def _moment(text: str) -> str:
    """YYYY-MM-DD HH:MM, also from words like 'kal bikal 5 tay'."""
    from actions._mac_apps import AppleScriptError, _parse_dt
    from core import when
    try:
        return f"{_parse_dt(text):%Y-%m-%d %H:%M}"
    except AppleScriptError:
        got = when.parse(text)
        if got is None:
            raise ValueError(f"I could not tell the time from '{text}'") from None
        return f"{got.due:%Y-%m-%d %H:%M}"


def _clash(start: str, end: str | None, minutes: int) -> str:
    """What is already there at that time. Only a note: the user decides."""
    from datetime import datetime, timedelta

    from actions import _mac_apps as _ap
    from core.gatekeeper import detect_conflict
    begin = datetime.strptime(start, "%Y-%m-%d %H:%M")
    over = _moment(end) if end else f"{begin + timedelta(minutes=minutes):%Y-%m-%d %H:%M}"
    try:
        found = detect_conflict(
            _ap.calendar_list_events(days=max(1, (begin - datetime.now()).days + 2)), start, over)
    except _ap.AppleScriptError:
        return ""
    return "" if not found else "\nALREADY THERE at that time, tell the user: " + "; ".join(
        f"{e['title']} {e['start'][11:]}-{e['end'][11:]}" for e in found[:3])


def _alert(title: str, start: str) -> str:
    """The Calendar app would stay silent: events made by a script carry no alarm."""
    from datetime import datetime

    from core import reminders, reminders_job
    due = datetime.strptime(start, "%Y-%m-%d %H:%M")
    if due <= datetime.now():
        return ""
    if platform.system() == "Darwin":            # elsewhere the event is its own reminder
        reminders.add(title, due, kind="event", leads="15", key=f"calendar:{start}:{title}")
    return " I remind you 15 minutes before and on time." + reminders_job.ensure()


def calendar_manager(
    parameters:    dict | None = None,
    response: Any = None,
    player:   Any = None,
    session_memory: Any = None,
) -> str:
    """Manage events in the user's macOS Calendar.

    Actions:
      list   days=<n>  calendar=<name>              — upcoming events
      add    title=<x> start=<YYYY-MM-DD HH:MM>
             end=<...>|duration_min=<int>
             calendar=<name> location=<...> notes=<...>
    """
    params = parameters or {}
    action = str(params.get("action", "list")).lower().strip()

    from actions import _mac_apps as _ap

    try:
        if action == "add":
            title = str(params.get("title") or "").strip()
            start = str(params.get("start") or "").strip()
            if not title or not start:
                return "calendar add: provide 'title' and 'start'."
            end = params.get("end")
            try:
                dur = int(params.get("duration_min") or 60)
            except (TypeError, ValueError):
                dur = 60
            begin = _moment(start)
            end = _end(str(end), begin) if end else None
            clash = _clash(begin, end, dur)
            out = _ap.calendar_create_event(
                title=title,
                start=begin,
                end=end,
                duration_min=dur,
                calendar_name=params.get("calendar"),
                location=str(params.get("location") or ""),
                notes=str(params.get("notes") or ""),
            )
            return out + _alert(title, begin) + clash

        if action == "list":
            try:
                days = int(params.get("days") or 7)
            except (TypeError, ValueError):
                days = 7
            evs = _ap.calendar_list_events(
                days=days, calendar_name=params.get("calendar"))
            if not evs:
                return f"No events in the next {days} day(s)." + _REPEATS
            lines = [f"Events in the next {days} day(s):"]
            for e in evs[:40]:
                loc = f" @ {e['location']}" if e.get("location") else ""
                lines.append(f"  [{e['calendar']}] {e['start']} — {e['title']}{loc}")
            return "\n".join(lines) + _REPEATS

        return f"calendar_manager: unknown action {action!r}."

    except ValueError as e:
        return f"calendar add failed: {e}. Ask the user which time they mean."
    except _ap.AppleScriptError as e:
        err = str(e)
        if "-1743" in err:
            return ("Calendar access blocked. Open System Settings → "
                    "Privacy & Security → Automation and allow your terminal/"
                    "Python app to control Calendar.")
        return f"calendar_manager error: {err}"


TOOL = {
    "name": "calendar_manager",
    "description": (
        "Read the user's upcoming calendar events and create new ones in "
        "the macOS Calendar app (on Windows and Linux: Jarvis's own "
        "calendar). It warns when the time is taken and reminds before the "
        "event. Use for 'what's on my calendar this week', "
        "'schedule a meeting with X at 3pm tomorrow', 'book a dentist "
        "appointment on Friday'. 'list' with days= shows upcoming events "
        "(default 7); 'add' creates one. ALWAYS resolve relative dates "
        "(today, tomorrow, next Monday) to absolute YYYY-MM-DD HH:MM in "
        "the local timezone before calling. On a Mac the first call opens a "
        "Automation permission dialog; the user grants once. Not for "
        "quick personal reminders — use `reminder` or `todo` instead."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action":       {"type": "STRING",  "description": "add | list"},
            "title":        {"type": "STRING",  "description": "Event title (for 'add')."},
            "start":        {"type": "STRING",  "description": "YYYY-MM-DD HH:MM in local time."},
            "end":          {"type": "STRING",  "description": "YYYY-MM-DD HH:MM — omit to use duration_min."},
            "duration_min": {"type": "INTEGER", "description": "Duration in minutes (default 60)."},
            "calendar":     {"type": "STRING",  "description": "Target calendar name (omit for default)."},
            "location":     {"type": "STRING",  "description": "Event location (optional)."},
            "notes":        {"type": "STRING",  "description": "Event notes/body (optional)."},
            "days":         {"type": "INTEGER", "description": "For 'list': days ahead (default 7)."},
        },
        "required": ["action"],
    },
    "handler": calendar_manager,
}
