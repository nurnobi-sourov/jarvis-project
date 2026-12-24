"""reminder: set, list, answer and change reminders, routines' times and medicine."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from core import reminders, reminders_job, when

_KINDS = {"medicine": "must", "important": "must", "must": "must", "event": "event"}
_REPEATS = {"daily": "daily", "weekly": "weekly", "monthly": "monthly", "yearly": "yearly"}


def _spoken_repeat(rep: str) -> str:
    kind, _, arg = rep.partition(":")
    if kind == "weekly" and arg:
        return "every " + ", ".join(when.DAYS[int(x)].title() for x in arg.split(","))
    if kind == "monthly" and arg:
        return f"every month on day {arg}"
    if kind == "every":
        n = int(arg[:-1])
        if arg.endswith("d"):
            return f"every {n} days"
        return f"every {n // 60} hours" if n % 60 == 0 and n > 60 else f"every {n} minutes"
    return {"daily": "every day", "yearly": "every year"}.get(kind, rep)


def _row(r: dict) -> str:
    if not r["due"]:
        return f"#{r['id']} {r['text']} — next time {r['person']} comes up"
    due = datetime.strptime(r["due"], "%Y-%m-%d %H:%M:%S")
    out = f"#{r['id']} {r['text']} — {when.say(due)}"
    if r["repeat"]:
        out += ", " + _spoken_repeat(r["repeat"])
    if r["until"]:
        out += f" until {r['until']}"
    return out


def _match(words: str, text: str) -> int:
    """2: every word is there, also in the other alphabet (osudh finds ওষুধ). 1: some word is
    too short to compare by sound (khaoa, AC), the others are there. 0: another reminder."""
    from memory.archive import skeleton
    low = text.lower()
    own = re.findall(r"[^\W_]+(?:[\u0980-\u09ff]*)", low)
    sounds = {skeleton(w) for w in low.split()} - {""}

    def there(w: str) -> bool:
        return w in own if len(w) < 4 else w in low
    said = [w.strip(".,;:!?।'\"") for w in words.lower().split()]
    said = [w for w in said if w]
    unsure = [w for w in said if not there(w) and not skeleton(w)]
    if len(unsure) == len(said) and said \
            or not all(there(w) or w in unsure or skeleton(w) in sounds for w in said):
        return 0
    return 1 if unsure else 2


def _fits(words: str, text: str) -> bool:
    return _match(words, text) > 0


def _find(p: dict) -> tuple[dict | None, str]:
    """The reminder meant, by number or by words. Never a guess."""
    open_ = reminders.listing() + reminders.listing("unanswered")
    if str(p.get("id") or "").strip().lstrip("#").isdigit():
        rid = int(str(p["id"]).strip().lstrip("#"))
        hit = [r for r in open_ if r["id"] == rid]
        old = reminders.get(rid)
        if not hit and p.get("action") == "snooze" and old and old["kind"] == "event" \
                and old["status"] == "done":              # said once, and put off now
            hit = [old]
        return (hit[0], "") if hit else (None, f"Failed: there is no open reminder #{rid}.")
    words = str(p.get("message") or "").strip()
    if words:
        hit = [r for r in open_ if _fits(words, r["text"])]
        sure = [r for r in hit if _match(words, r["text"]) == 2]
        if len(sure) == 1:
            return sure[0], ""
    else:                                   # "done": the one that was just shown
        hit = [r for r in open_ if r["asked"]]
        if len(hit) == 1:
            return hit[0], ""
    if not hit:
        return None, "Failed: no open reminder fits." + (
            "\nOpen:\n" + "\n".join(map(_row, open_[:10])) if open_ else "")
    return None, "Which one? Ask the user, then call again with id:\n" + "\n".join(map(_row, hit[:10]))


def _times(p: dict) -> list[when.When]:
    """One entry for each time given: "8am, 2pm and 10pm" are three. What was said and not
    understood is an error, never left out in silence."""
    day, clock = str(p.get("date") or "").strip(), str(p.get("time") or "").strip()
    # This field has 24 hours: 10:00 is in the morning.
    clock = re.sub(r"\b1([0-2]):(\d\d)(?!\s*[ap]\.?m)(?![:\d])", lambda m: "1" + m[1] + ":" + m[2] +
                   (" pm" if m[1] == "2" else " am"), clock, flags=re.I)
    text = str(p.get("when") or "").strip()
    now = datetime.now()
    rep = str(p.get("repeat") or "").strip().lower()
    rep = "" if rep in ("none", "no", "once", "never") else rep
    said = " ".join(x for x in (text, day, clock) if x)
    if rep:
        plain = rep in _REPEATS or re.match(r"every|প্রতি|proti|once|twice|thrice|\d+ times|দিনে|dine|ek"
                                            r"|\d+ \w+ por|alternate|on ", rep)
        said = f"{rep if plain else 'every ' + rep} {said}"
    got = when.parse(said, now)
    if got is None:
        raise ValueError("I could not tell the time from that" if said else "a time is missing")
    if got.left:
        raise ValueError(f"in '{said}' I did not understand: {' '.join(got.left)}. Nothing was set. "
                         "Say it in simpler words, or make one reminder for each time")
    if rep and not got.repeat:
        raise ValueError(f"I do not know the repeat '{rep}'. Nothing was set. Use daily, 'every "
                         "monday, friday', 'every 2 days', 'every 8 hours', monthly or yearly")
    end = str(p.get("until") or "").strip()
    if end:
        if not got.repeat:
            raise ValueError("'until' needs a repeat")
        last = re.search(r"\d+ *(?:day|week|month|din|soptaho|mash|দিন|সপ্তাহ|মাস)", end.lower()) and \
            when.parse(f"{said} for {end.lower().removeprefix('for ')}", now)
        day_ = None if last else when.parse(end, now)
        if not (last and last.until and not last.left) and not (day_ and day_.dated
                                                                and not day_.left):
            raise ValueError(f"I did not understand until '{end}'. Nothing was set")
        for g, h in zip([got, *got.more], [last, *last.more] if last else [None] * 12):
            g.until = h.until if h else f"{day_.due:%Y-%m-%d}"
    for g in [got, *got.more]:
        if g.until and f"{g.due:%Y-%m-%d}" > g.until:
            raise ValueError(f"the last day, {g.until}, is before the first time")
    return [got, *got.more]


def _moved(row: dict, got: when.When) -> dict:
    """What an edit changes. Only the time was said: the day stays, and the other way round."""
    due, rep, now = got.due, got.repeat, datetime.now()
    if row["due"] and not got.fixed and not got.repeat:
        old = datetime.strptime(row["due"], "%Y-%m-%d %H:%M:%S")
        if not got.dated and got.timed:
            due = old.replace(hour=due.hour, minute=due.minute, second=0)
            if due <= now:
                due = row["repeat"] and reminders.next_after(due, row["repeat"], now) or got.due
        elif got.dated and not got.timed:
            due = due.replace(hour=old.hour, minute=old.minute, second=0)
            if due <= now:
                raise when.Past(f"{due:%d %b %Y %H:%M} is already over")
    if got.dated and not rep:                  # every Monday, moved to a Friday
        kind, _, arg = row["repeat"].partition(":")
        if kind == "weekly" and "," not in arg:
            rep = f"weekly:{due.weekday()}"
        elif kind == "monthly":
            rep = f"monthly:{due.day}"
        elif kind == "yearly":
            rep = f"yearly:{due:%m-%d}"
    return {"due": due, "repeat": rep or None, "until": got.until or None}


def _leads(p: dict) -> str:
    out = []
    for part in str(p.get("early") or "").replace(" and ", ",").split(","):
        if part.strip():
            now = datetime.now()
            text = re.sub(r"\s*(?:before|age|agey|আগে)$", "", part.strip())
            text = text if not text.isdigit() else text + " minutes"
            got = when.parse("in " + text, now)
            if got is None or not got.fixed or got.left:
                raise ValueError(f"I could not read the early warning '{part.strip()}'")
            out.append(str(round((got.due - now).total_seconds() / 60)))
    return ",".join(out)


def _on_phone(got: when.When, text: str) -> str:
    """The phone rings even when this computer has no power."""
    from core.pc import android
    if got.due - datetime.now() > timedelta(hours=24):
        return " Not on the phone: its alarm clock only takes the next 24 hours."
    out = android.control("alarm", "", f"{got.due:%H:%M}")
    return f" Phone alarm {got.due:%H:%M}: {out}"


def _add(p: dict) -> str:
    text = str(p.get("message") or "").strip()
    if not text:
        return "Failed: say what to remind about."
    person = str(p.get("person") or "").strip()
    kind = _KINDS.get(str(p.get("kind") or "").strip().lower(), "task")
    if person and not any(p.get(k) for k in ("when", "date", "time")):
        rid = reminders.add(text, person=person)
        return (f"Verified: #{rid} is kept. I bring it up the next time you message, call or "
                f"prepare to meet {person}.")
    leads, done = _leads(p), []
    for got in _times(p):
        rid = reminders.add(text, got.due, repeat=got.repeat, until=got.until, leads=leads,
                            kind=kind, person=person)
        row = reminders.get(rid)
        if not row or row["status"] != "open":
            return "Failed: the reminder was not stored."
        note = f" ASSUMED ({got.guessed}): tell the user the full time." if got.guessed else ""
        if str(p.get("phone_alarm")).lower() == "true":
            note += _on_phone(got, text)
        done.append(_row(row) + "." + note)
    return "Verified: set.\n" + "\n".join(done) + reminders_job.ensure()


def _list(p: dict) -> str:
    rows, old = reminders.listing(), reminders.listing("unanswered")
    rows = [r for r in rows if _fits(str(p.get("message") or ""), r["text"])]
    out = [f"{len(rows)} open:"] + [_row(r) for r in rows[:40]] if rows else ["No open reminders."]
    if len(rows) > 40:
        out.append(f"... and {len(rows) - 40} more")
    if old:
        out += ["Shown several times, never answered:"] + [_row(r) for r in old[:10]]
    return "\n".join(out)


def _history(p: dict) -> str:
    words, days = str(p.get("message") or ""), int(p.get("days") or 7)
    all_ = reminders.history(days=days)
    rows = [r for r in all_ if _fits(words, r["text"])]
    if not all_:
        return f"No reminder was shown or answered in the last {days} days, so this is not known."
    if not rows:                             # maybe it goes by another name
        note, rows = f"Nothing is called '{words}'. Everything on record, look for it here. ", all_
    else:
        note = ""
    say = {"shown": "shown", "early": "early warning", "done": "answered DONE",
           "snoozed": "put off", "missed": "MISSED (nothing was running)",
           "unanswered": "shown, NEVER ANSWERED",
           "cancelled": "cancelled"}
    return note + "From the record (only what was answered counts as done):\n" + "\n".join(
        f"{r['at'][:16]} {r['text']} (due {r['due'][:16] or '-'}): {say.get(r['event'], r['event'])}"
        for r in rows[-40:])


def reminder(parameters: dict | None = None, response=None, player=None,
             session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "add").strip().lower()
    try:
        if action in ("add", "set", "create"):
            out = _add(p)
        elif action == "list":
            out = _list(p)
        elif action == "history":
            out = _history(p)
        elif action in ("background_on", "background_off"):
            note = reminders_job.switch(action.endswith("on"))
            out = f"Verified: {action.replace('_', ' ')}.{note} Your reminders are kept."
        elif action in ("done", "cancel", "delete", "snooze", "edit"):
            row, err = _find(p)
            if err:
                return err
            rid = row["id"]
            if action == "snooze":
                got = when.parse(str(p.get("when") or p.get("time") or "in 10 minutes"))
                if got is None or got.left:
                    return "Failed: say until when."
                back = reminders.snooze(rid, got.due)
                out = f"Verified: #{rid} comes back {when.say(back)}."
                if back < got.due:
                    out += " That is its own next time, which comes before the one asked for."
            elif action == "edit":
                moved = any(p.get(k) for k in ("when", "date", "time"))
                got = _times(p) if moved else []
                if len(got) > 1:
                    return ("Failed: one reminder has one time. Change this one, and add another "
                            "for each further time.")
                new = str(p.get("new_message") or "")
                if not moved and not new:
                    return "Failed: say what to change: a new time or new_message."
                now = reminders.edit(rid, text=new, **(_moved(row, got[0]) if got else {}))
                out = f"Verified: changed.\n{_row(now)}."
            else:
                due = datetime.strptime(row["due"], "%Y-%m-%d %H:%M:%S") if row["due"] else None
                if action == "done" and row["repeat"] and not row["asked"] \
                        and due - datetime.now() > timedelta(hours=2) \
                        and str(p.get("ahead")).lower() != "true":
                    # Closing tonight's medicine because of this morning's would skip a dose.
                    last = reminders.earlier_open(rid)
                    if last and str(p.get("ahead")).lower() == "false":
                        was = reminders.close_earlier(rid)
                        return (f"Verified: the time of {was[:16]} is marked as done.\n"
                                f"Next: {_row(row)}.")
                    return (f"Nothing was marked: this one is not due until {when.say(due)}. "
                            + (f"The time before, {last['due'][:16]}, was never answered. Ask the "
                               "user which of the two they did, then call again with ahead=false "
                               "for the earlier or ahead=true for the coming one." if last else
                               "No earlier time is open. If the user means that coming time, "
                               "call again with ahead=true."))
                now = reminders.close(rid, "done" if action == "done" else "cancelled")
                if now["status"] == "open":
                    out = f"Verified: done for this time.\nNext: {_row(now)}."
                else:
                    out = f"Verified: #{rid} '{row['text']}' is {now['status']}."
                if action == "done" and row["key"]:
                    from core import duties
                    out += duties.settled(row["key"])
        else:
            return "Failed: action must be add, list, done, snooze, edit, cancel, history, background_on or background_off."
    except when.Past as e:
        return f"Failed: {e}. Ask the user which time they mean."
    except ValueError as e:
        return f"Failed: {e}."
    if player:
        try:
            player.write_log(f"[Reminder] {out.splitlines()[0][:80]}")
        except Exception:
            pass
    return out


TOOL = {
    "name": "reminder",
    "description": (
        "Reminders that stay until answered and come even if Jarvis is closed or the computer "
        "was off (then marked as missed). Actions: add, list, done, snooze, edit, cancel, "
        "history. Use add for 'remind me', alarms, medicine, deadlines, documents that expire. "
        "Use done when the user says they did it, snooze for 'later', history for 'did I take "
        "my medicine?' and 'what did I miss?'. Repeat the full time from the result to the "
        "user, so a wrong one is heard."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description":
                       "add (default) | list | done | snooze | edit | cancel | history | background_on | "
                       "background_off (whether reminders also come when Jarvis is closed)"},
            "message": {"type": "STRING", "description":
                        "add: what to remember, in the user's language. Others: words from the "
                        "reminder that is meant"},
            "when": {"type": "STRING", "description":
                     "The time in the user's own words, English, Bengali or Banglish: 'kal bikal "
                     "5 tay', 'in 20 minutes', 'every friday at 10', or YYYY-MM-DD HH:MM"},
            "date": {"type": "STRING", "description": "Instead of when: YYYY-MM-DD"},
            "time": {"type": "STRING", "description":
                     "Instead of when: HH:MM, 24 hours. Several, with commas, for several times "
                     "a day"},
            "repeat": {"type": "STRING", "description":
                       "daily, weekly, monthly, yearly, 'every 2 hours', 'every monday, "
                       "friday', 'every other day'. For several times a day: daily, and all the "
                       "times in time"},
            "until": {"type": "STRING", "description": "Last day of a repeat, or how long: '7 days'"},
            "early": {"type": "STRING", "description":
                      "Extra warnings before, e.g. '30 days, 7 days' or '15 minutes'"},
            "kind": {"type": "STRING", "description":
                     "medicine or important: asks again every 10 minutes until answered. event: "
                     "a meeting, said once"},
            "person": {"type": "STRING", "description":
                       "Without a time: bring it up the next time this person is messaged, "
                       "called or met"},
            "phone_alarm": {"type": "BOOLEAN", "description":
                            "Also set the connected Android phone's alarm, which rings when the "
                            "computer has no power"},
            "id": {"type": "INTEGER", "description": "Number of the reminder that is meant"},
            "new_message": {"type": "STRING", "description": "edit: the new text"},
            "ahead": {"type": "BOOLEAN", "description":
                      "done: true only if the user did the coming time in advance, "
                      "false if they mean the earlier one that was never answered"},
            "days": {"type": "INTEGER", "description": "history: how far back, 7 if left out"},
        },
        "required": [],
    },
    "handler": reminder,
}
