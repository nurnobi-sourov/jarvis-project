"""Reminders that arrive: kept on disk, shown until answered, also without Jarvis.

Standard library only and no imports from this project: `core/reminders_job.py` puts a
copy next to the store and the system starts it every minute, so a reminder comes even if
Jarvis is closed, crashed, or the computer was off at the time. Whoever shows one first,
Jarvis or that copy, claims it in the database; it never comes twice.

`due` is local wall-clock text: 8 in the morning stays 8 in the morning after a time-zone
or summer-time change.
"""
from __future__ import annotations

import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

_FMT = "%Y-%m-%d %H:%M:%S"
ALIVE_SECONDS = 40            # Jarvis says "I am here" more often than this
ASK_SECONDS = 300             # how long one window waits
_CNW = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}
_ready: set[str] = set()


def folder() -> Path:
    return Path(os.environ.get("JARVIS_HOME") or Path.home() / ".jarvis") / "reminders"


@contextmanager
def _db():
    d = folder()
    d.mkdir(parents=True, exist_ok=True)
    path = d / "reminders.sqlite"
    con = sqlite3.connect(str(path), timeout=20)
    con.row_factory = sqlite3.Row
    try:
        if str(path) not in _ready:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS reminders (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    text TEXT NOT NULL,
                    due TEXT NOT NULL DEFAULT '',      -- this occurrence; '' = waits for a person
                    ring TEXT NOT NULL DEFAULT '',     -- when to show it next
                    repeat TEXT NOT NULL DEFAULT '',
                    until TEXT NOT NULL DEFAULT '',
                    leads TEXT NOT NULL DEFAULT '',    -- extra warnings, minutes before, "10080,1440"
                    kind TEXT NOT NULL DEFAULT 'task', -- task | must | event | routine
                    person TEXT NOT NULL DEFAULT '',
                    ends TEXT NOT NULL DEFAULT '',     -- events: when it is over, where, notes
                    place TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    key TEXT UNIQUE,                   -- set for ones made from a bill, a promise...
                    asked INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'open',
                    created TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS ring_at ON reminders(status, ring);
                CREATE TABLE IF NOT EXISTS log (
                    reminder INTEGER, text TEXT, due TEXT, event TEXT, at TEXT);
                CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);""")
            try:
                os.chmod(d, 0o700)
                os.chmod(path, 0o600)
            except OSError:
                pass
            _ready.add(str(path))
        with con:
            yield con
    finally:
        con.close()


def _t(d: datetime) -> str:
    return d.strftime(_FMT)


def _d(text: str) -> datetime:
    return datetime.strptime(text, _FMT)


# ── Repeats ──────────────────────────────────────────────────────────────────

def _month_day(y: int, m: int, day: int, like: datetime) -> datetime:
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    while True:
        try:
            return like.replace(year=y, month=m, day=day)
        except ValueError:               # the 31st of a shorter month: its last day
            day -= 1


def next_after(due: datetime, repeat: str, now: datetime) -> datetime | None:
    """First occurrence after `now`.
    daily | weekly:0,4 (Monday is 0) | monthly:31 | yearly:02-29 | every:90m | every:3d"""
    kind, _, arg = repeat.partition(":")
    if kind == "every":
        step = timedelta(minutes=int(arg[:-1])) if arg.endswith("m") else timedelta(days=int(arg[:-1]))
        n = max(1, (now - due) // step + 1)
        return due + step * n
    if kind in ("daily", "weekly"):
        days = {int(x) for x in arg.split(",")} if arg else (
            set(range(7)) if kind == "daily" else {due.weekday()})
        got = due + timedelta(days=max(0, (now - due).days))
        while got <= now or got <= due or got.weekday() not in days:
            got += timedelta(days=1)
        return got
    if kind == "monthly":
        n, day = 1, int(arg or due.day)
        while (got := _month_day(due.year, due.month + n, day, due)) <= now:
            n += 1
        return got
    if kind == "yearly":
        mo, day = (int(x) for x in arg.split("-")) if arg else (due.month, due.day)
        n = 1
        while (got := _month_day(due.year + n, mo, day, due)) <= now:
            n += 1
        return got
    return None


def _first_ring(due: datetime, leads: str, after: datetime) -> datetime:
    """The next moment to show it: an early warning still ahead, or the time itself."""
    early = [due - timedelta(minutes=int(x)) for x in leads.split(",") if x.strip()]
    return min([e for e in early if e > after] + [due])


# ── Keeping them ─────────────────────────────────────────────────────────────

def _note(con, row, event: str, now: datetime) -> None:
    con.execute("INSERT INTO log VALUES(?,?,?,?,?)",
                (row["id"], row["text"], row["due"], event, _t(now)))


def add(text: str, due: datetime | None = None, *, repeat: str = "", until: str = "",
        leads: str = "", kind: str = "task", person: str = "", key: str | None = None,
        ends: datetime | None = None, place: str = "", notes: str = "",
        now: datetime | None = None) -> int:
    now = now or datetime.now()
    text = " ".join(str(text).split())[:500]
    if not text:
        raise ValueError("a reminder needs a text")
    if due is None and not person:
        raise ValueError("a reminder needs a time")
    ring = _t(_first_ring(due, leads, now)) if due else ""
    with _db() as con:
        if key:
            old = con.execute("SELECT * FROM reminders WHERE key=?", (key,)).fetchone()
            if old:
                return old["id"]
        else:
            twin = con.execute(
                "SELECT id FROM reminders WHERE status='open' AND text=? AND due=? AND repeat=? "
                "AND person=?", (text, _t(due) if due else "", repeat, person)).fetchone()
            if twin:
                return twin["id"]
        return con.execute(
            "INSERT INTO reminders(text,due,ring,repeat,until,leads,kind,person,key,created,"
            "ends,place,notes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (text, _t(due) if due else "", ring, repeat, until, leads, kind, person, key,
             _t(now), _t(ends) if ends else "", place, notes)).lastrowid


def get(rid: int) -> dict | None:
    with _db() as con:
        row = con.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone()
    return dict(row) if row else None


def listing(status: str = "open") -> list[dict]:
    with _db() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM reminders WHERE status=? ORDER BY due='', due", (status,))]


def events(start: datetime, end: datetime) -> list[dict]:
    """Calendar entries between two moments, also those already over today."""
    with _db() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM reminders WHERE kind='event' AND key IS NULL AND status IN "
            "('open','done') AND due>=? AND due<=? ORDER BY due", (_t(start), _t(end)))]


def history(days: int = 7, now: datetime | None = None) -> list[dict]:
    since = _t((now or datetime.now()) - timedelta(days=days))
    with _db() as con:
        return [dict(r) for r in con.execute(
            "SELECT * FROM log WHERE at>=? ORDER BY at", (since,))]


def for_person(name: str) -> list[dict]:
    """What was to be said the next time this person comes up."""
    from memory.archive import skeleton                 # only Jarvis asks this, never the copy

    def forms(text: str) -> set[str]:
        words = [w for w in text.lower().split() if len(w) > 1]
        return set(words) | {"~" + s for w in words if len(s := skeleton(w)) > 2}
    said = forms(name)
    return [r for r in listing() if r["person"] and said & forms(r["person"])]


def _following(row, due: datetime) -> datetime | None:
    """The occurrence after `due`, unless the repeat ends before it."""
    nxt = next_after(due, row["repeat"], due) if row["repeat"] else None
    return None if nxt and row["until"] and f"{nxt:%Y-%m-%d}" > row["until"] else nxt


def _roll(con, row, now: datetime) -> str:
    """Move a repeating one to the time after this one; '' when there is none. That time may
    just have passed: then claim() shows it, it is not skipped."""
    nxt = _following(row, _d(row["due"]))
    if nxt is None:
        return ""
    con.execute("UPDATE reminders SET due=?, ring=?, asked=0 WHERE id=?",
                (_t(nxt), _t(_first_ring(nxt, row["leads"], now)), row["id"]))
    return _t(nxt)


def close(rid: int, event: str = "done", now: datetime | None = None) -> dict | None:
    """done: this occurrence is over. cancelled: all of it is. The row as it is now."""
    now = now or datetime.now()
    with _db() as con:
        row = con.execute("SELECT * FROM reminders WHERE id=? AND status IN ('open','unanswered')",
                          (rid,)).fetchone()
        if not row:
            return None
        _note(con, row, event, now)
        if event == "cancelled" or not _roll(con, row, now):
            con.execute("UPDATE reminders SET status=?, ring='' WHERE id=?", (event, rid))
        else:
            con.execute("UPDATE reminders SET status='open' WHERE id=?", (rid,))
        return dict(con.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone())


def earlier_open(rid: int) -> dict | None:
    """The time before the coming one, if it was shown or missed and never answered."""
    with _db() as con:
        row = con.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone()
        last = row and con.execute(
            "SELECT * FROM log WHERE reminder=? AND due!='' AND due<? ORDER BY due DESC, rowid DESC "
            "LIMIT 1", (rid, row["due"])).fetchone()
    return dict(last) if last and last["event"] != "done" else None


def close_earlier(rid: int, now: datetime | None = None) -> str:
    """Mark that earlier time as done; the coming one stays. Its due time, or ''."""
    last = earlier_open(rid)
    if not last:
        return ""
    with _db() as con:
        con.execute("INSERT INTO log VALUES(?,?,?,?,?)",
                    (rid, last["text"], last["due"], "done", _t(now or datetime.now())))
    return last["due"]


def snooze(rid: int, until: datetime, now: datetime | None = None) -> datetime | None:
    """When it really comes back: never later than its own next time. None: no such one.
    An event counts as over once it was said, but may still be put off."""
    now = now or datetime.now()
    with _db() as con:
        row = con.execute("SELECT * FROM reminders WHERE id=? AND (status IN ('open','unanswered') "
                          "OR status='done' AND kind='event')", (rid,)).fetchone()
        if not row:
            return None
        said = con.execute("SELECT * FROM log WHERE reminder=? ORDER BY rowid DESC LIMIT 1",
                           (rid,)).fetchone()
        again = row["kind"] == "event" and row["repeat"] and said and said["due"] < row["due"]
        _note(con, {**dict(row), "due": said["due"]} if again else row, "snoozed", now)
        if not again:
            nxt = _following(row, _d(row["due"])) if row["due"] else None
            if nxt and nxt > now:
                until = min(until, _first_ring(nxt, row["leads"], now))
            con.execute("UPDATE reminders SET ring=?, asked=0, status='open' WHERE id=?",
                        (_t(until), rid))
    if again:                             # the row already stands for the next meeting
        add(row["text"], until, kind="event", now=now)
    return until


def edit(rid: int, *, text: str = "", due: datetime | None = None, repeat: str | None = None,
         until: str | None = None, now: datetime | None = None) -> dict | None:
    now = now or datetime.now()
    with _db() as con:
        row = con.execute("SELECT * FROM reminders WHERE id=? AND status IN ('open','unanswered')",
                          (rid,)).fetchone()
        if not row:
            return None
        if text:
            con.execute("UPDATE reminders SET text=? WHERE id=?", (" ".join(text.split())[:500], rid))
        if due:
            con.execute("UPDATE reminders SET due=?, ring=?, asked=0, status='open' WHERE id=?",
                        (_t(due), _t(_first_ring(due, row["leads"], now)), rid))
        if repeat is not None:
            con.execute("UPDATE reminders SET repeat=? WHERE id=?", (repeat, rid))
        if until is not None:
            con.execute("UPDATE reminders SET until=? WHERE id=?", (until, rid))
        return dict(con.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone())


# ── Showing them ─────────────────────────────────────────────────────────────

def source(key: str, value: str | None = None) -> str:
    """What the bill, promise... said when the reminder was last brought in line with it."""
    with _db() as con:
        if value is not None:
            con.execute("INSERT OR REPLACE INTO meta VALUES(?,?)", ("source:" + key, value))
        row = con.execute("SELECT v FROM meta WHERE k=?", ("source:" + key,)).fetchone()
    return row["v"] if row else ""


def _gap(row, asked: int, late: timedelta) -> timedelta:
    """How long until it is shown again without an answer."""
    if late > timedelta(hours=24):
        return timedelta(hours=6)
    often = 12 if row["kind"] == "must" else 2
    return timedelta(minutes=10 if asked <= often else 60)


def claim(now: datetime | None = None) -> list[dict]:
    """Take what has to be shown now. Each is handed out once, to one caller."""
    now = now or datetime.now()
    out = []
    with _db() as con:
        con.execute("BEGIN IMMEDIATE")
        rows = con.execute("SELECT * FROM reminders WHERE status='open' AND ring!='' AND ring<=? "
                           "ORDER BY ring", (_t(now),)).fetchall()
        for row in rows:
            item, due = dict(row), _d(row["due"])
            # A repeating one that was slept through: only its latest time matters.
            skipped = []
            nxt = _following(row, due)
            while nxt and nxt <= now:
                skipped.append(item["due"])
                item["due"], item["asked"], due = _t(nxt), 0, nxt
                nxt = _following(row, due)
            for old in skipped[-60:]:
                seen = con.execute("SELECT 1 FROM log WHERE reminder=? AND due=? AND event IN "
                                   "('shown','snoozed')", (row["id"], old)).fetchone()
                _note(con, {**item, "due": old}, "unanswered" if seen else "missed", now)
            early = due > now
            first = not con.execute(
                "SELECT 1 FROM log WHERE reminder=? AND due=? AND event IN ('shown','snoozed')",
                (row["id"], item["due"])).fetchone()
            asked = item["asked"] + (0 if early else 1)
            if early:
                ring, status = _t(_first_ring(due, row["leads"], now)), "open"
            elif row["kind"] in ("event", "routine"):   # over once it was said
                ring, status = "", "done"
            elif asked >= 3 and now - due > timedelta(hours=24) and not nxt:
                ring, status = "", "unanswered"
            else:
                again = now + _gap(row, asked, now - due)
                if nxt:                                 # never ring past the next occurrence
                    again = min(again, _first_ring(nxt, row["leads"], now))
                ring, status = _t(again), "open"
            con.execute("UPDATE reminders SET due=?, asked=?, ring=?, status=? WHERE id=?",
                        (item["due"], asked, ring, status, row["id"]))
            item.update(asked=asked, ring=ring, status=status, early=early,
                        late=int((now - due).total_seconds() // 60), skipped=len(skipped),
                        first=first)
            _note(con, item, "early" if early else "shown", now)
            if status == "done" and row["repeat"] and _roll(con, item, now):
                con.execute("UPDATE reminders SET status='open' WHERE id=?", (row["id"],))
            out.append(item)
    return out


def line(item: dict) -> str:
    """What the user reads or hears."""
    due, text = _d(item["due"]), item["text"]
    clock = due.strftime("%I:%M %p").lstrip("0")
    if item.get("early"):
        mins = -item["late"]
        far = f"{mins} minutes" if mins < 90 else f"{round(mins / 60)} hours" if mins < 2880 \
            else f"{round(mins / 1440)} days"
        return f"In {far}: {text} ({due:%a %d %b}, {clock})"
    if item.get("late", 0) > 12 and item.get("first"):
        day = "" if due.date() == datetime.now().date() else f"{due:%a %d %b} "
        more = f", and {item['skipped']} earlier" if item.get("skipped") else ""
        return f"Missed while I could not show it: {text} (was due {day}{clock}{more})"
    if not item.get("first", True):
        return f"Still open: {text} (due {clock})"
    return text


def _q(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


_MAC = '''on run argv
tell me to activate
set b to {"Later", "Done"}
if item 3 of argv is "ok" then set b to {"OK"}
set r to display dialog (item 1 of argv) with title "Jarvis" buttons b default button 1 ¬
giving up after ((item 2 of argv) as integer)
if gave up of r then return ""
return button returned of r
end run'''


def _wait(args: list[str], seconds: int, gone, **more) -> tuple[int | None, str]:
    """Run a window until it is answered, time is up, or `gone()` says it is settled."""
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                         stdin=subprocess.DEVNULL, **more)
    end = time.monotonic() + seconds
    while True:
        try:
            out, _ = p.communicate(timeout=1.0)
            return p.returncode, (out or "").strip()
        except subprocess.TimeoutExpired:
            if time.monotonic() > end or gone():
                p.kill()
                p.communicate()
                return None, ""


def ask(text: str, seconds: int = ASK_SECONDS, ok_only: bool = False,
        gone=lambda: False) -> str:
    """A window on top. 'done', 'later', 'ok', or '' when nobody answered.
    Enter means Later: a key meant for another window must not mark it done."""
    system, answer = platform.system(), ""
    yes = "OK" if ok_only else "Done"
    try:
        if system == "Darwin":
            subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            answer = _wait(["osascript", "-e", _MAC, text, str(seconds), "ok" if ok_only else ""],
                           seconds + 15, gone)[1]
        elif system == "Windows":
            exe = Path(sys.executable)
            exe = exe.with_name("pythonw.exe") if exe.with_name("pythonw.exe").exists() else exe
            code = _wait([str(exe), "-I", str(Path(__file__).resolve()), "--window", text,
                          str(seconds), "ok" if ok_only else "-"], seconds + 15, gone, **_CNW)[0]
            answer = {10: "Done", 11: "Later", 12: "OK"}.get(code, "")
        elif shutil.which("zenity"):
            args = ["--info", "--ok-label=OK"] if ok_only else \
                ["--question", "--ok-label=Done", "--cancel-label=Later", "--default-cancel"]
            code = _wait(["zenity", *args, "--title=Jarvis", f"--text={_q(text)}",
                          f"--timeout={seconds}"], seconds + 15, gone)[0]
            answer = {0: yes, 1: "Later"}.get(code, "")
        elif shutil.which("kdialog"):
            # Enter presses "yes" and Escape "cancel", so neither of them may be Done.
            args = ["--msgbox", _q(text)] if ok_only else \
                ["--yesnocancel", _q(text), "--yes-label", "Later", "--no-label", "Done",
                 "--cancel-label", "Close"]
            code = _wait(["kdialog", "--title", "Jarvis", *args], seconds, gone)[0]
            answer = ({0: "OK"} if ok_only else {0: "Later", 1: "Done", 2: "Later"}).get(code, "")
        elif shutil.which("notify-send"):
            subprocess.run(["notify-send", "--urgency=critical", "Jarvis", _q(text)], timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass
    return {"Done": "done", "Later": "later", "OK": "ok"}.get(answer, "")


def _window(text: str, seconds: int, ok_only: bool) -> int:
    """The Windows version of that window; the exit code carries the answer."""
    try:
        import tkinter as tk
        root, got = tk.Tk(), [0]
        root.title("Jarvis")
        root.attributes("-topmost", True)
        tk.Label(root, text=text, wraplength=420, font=("Segoe UI", 13), padx=24, pady=20,
                 justify="left").pack()
        bar = tk.Frame(root)
        bar.pack(pady=(0, 16))

        def end(code):
            got[0] = code
            root.destroy()
        for name, code in ([("OK", 12)] if ok_only else [("Later", 11), ("Done", 10)]):
            tk.Button(bar, text=name, width=12, command=lambda c=code: end(c)).pack(
                side="left", padx=8)
        root.after(seconds * 1000, root.destroy)
        root.update_idletasks()
        x = (root.winfo_screenwidth() - root.winfo_width()) // 2
        root.geometry(f"+{x}+{root.winfo_screenheight() // 4}")
        root.bell()
        root.mainloop()
        return got[0]
    except Exception:
        try:
            import ctypes
            # topmost + to the front; Yes/No with No as the default
            style = 0x51040 if ok_only else 0x51124
            tail = "" if ok_only else "\n\nDone?"
            got = ctypes.windll.user32.MessageBoxW(0, text + tail, "Jarvis", style)
            return {1: 12, 6: 10, 7: 11}.get(got, 0)
        except Exception:
            return 0


def show(item: dict, asker=ask) -> str:
    """Put one on screen and carry out the answer."""
    simple = item.get("early") or item["kind"] in ("event", "routine")
    text = line(item)
    if item["kind"] == "routine" and not item.get("early"):
        text = f"Time for: {item['text']}. Open Jarvis to run it."

    def settled() -> bool:                    # answered by voice meanwhile, or moved on
        now = get(item["id"])
        return not now or now["due"] != item["due"] or now["ring"] != item["ring"] \
            or now["status"] not in ("open", "unanswered")
    answer = asker(text, ASK_SECONDS, bool(simple), (lambda: False) if simple else settled)
    if simple or settled():
        return answer
    if answer == "done":
        close(item["id"], "done")
    elif answer == "later":
        snooze(item["id"], datetime.now() + timedelta(minutes=10))
    return answer


# ── Jarvis and its stand-in ──────────────────────────────────────────────────

def beat(now: float | None = None) -> None:
    """Jarvis is running and will show them itself."""
    with _db() as con:
        con.execute("INSERT OR REPLACE INTO meta VALUES('alive', ?)", (str(now or time.time()),))


def rest() -> None:
    """Jarvis is closing."""
    with _db() as con:
        con.execute("DELETE FROM meta WHERE k='alive'")


def jarvis_alive(now: float | None = None) -> bool:
    with _db() as con:
        row = con.execute("SELECT v FROM meta WHERE k='alive'").fetchone()
    return bool(row) and 0 <= (now or time.time()) - float(row["v"]) < ALIVE_SECONDS


def stand_in(asker=ask, pause: float = 10.0) -> int:
    """What the system starts every minute. Stays while a window is open."""
    if not (folder() / "reminders.sqlite").exists():
        return 0
    shown, threads = 0, []
    while True:
        if not jarvis_alive():
            for item in claim():
                th = threading.Thread(target=show, args=(item, asker))
                th.start()
                threads.append(th)
                shown += 1
        threads = [t for t in threads if t.is_alive()]
        if not threads:
            return shown
        time.sleep(pause)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--window"]:
        sys.exit(_window(sys.argv[2], int(sys.argv[3]), sys.argv[4] == "ok"))
    stand_in()
