"""Bills, subscriptions, promises and birthdays, turned into reminders by themselves.

Each store knows its dates but none of them ever spoke up. `gather()` reads them and keeps
one reminder for each; paid or finished ones take their reminder with them.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from pathlib import Path

from core import reminders

_MEMORY = Path(__file__).resolve().parent.parent / "memory"


def _money(row: dict) -> str:
    return f"{float(row['amount']):,.0f} {row['currency']}" if row.get("amount") else ""


def _bills() -> dict[str, tuple[str, datetime, str, str]]:
    from core import finance
    if not (_MEMORY / "finance.sqlite").exists() and finance._DB is None:
        return {}
    if finance._DB is None:
        finance.connect(_MEMORY / "finance.sqlite")
    finance.roll_subscriptions()
    out = {}
    for b in finance.upcoming_bills(within_days=3650):
        try:
            due = datetime.combine(date.fromisoformat(b["due_date"][:10]), time(10))
        except ValueError:
            continue
        out[f"bill:{b['id']}"] = (f"Pay {b['name']} ({_money(b)}), due {due:%d %b}",
                                  due, "2880", "task")
    for s in finance.active_subscriptions():
        try:
            day = date.fromisoformat((s["next_charge"] or "")[:10])
        except ValueError:
            continue
        if date.today() <= day <= date.today() + timedelta(days=14):
            out[f"sub:{s['id']}:{day}"] = (
                f"{s['name']} takes {_money(s)}. Still needed?", datetime.combine(day, time(10)),
                "4320", "event")
    return out


def _promises() -> dict[str, tuple[str, datetime, str, str]]:
    from core import commitments
    if not (_MEMORY / "commitments.sqlite").exists() and commitments._DB is None:
        return {}
    if commitments._DB is None:
        commitments.connect(_MEMORY / "commitments.sqlite")
    return {f"promise:{c['id']}": (f"You promised: {c['text']}",
                                   datetime.fromtimestamp(float(c["due_ts"])), "60", "task")
            for c in commitments.due_within(24 * 3650)
            if c.get("due_ts") and float(c["due_ts"]) > datetime.now().timestamp() - 86400}


def _birthdays() -> dict[str, tuple[str, datetime, str, str]]:
    from core import crm
    if not (_MEMORY / "crm.sqlite").exists() and crm._DB is None:
        return {}
    from actions.birthdays import upcoming_birthdays
    out = {}
    for c in upcoming_birthdays(days=7):
        day = date.today() + timedelta(days=c["_days_until"])
        out[f"birthday:{c['id']}:{day.year}"] = (
            f"{c['name']}'s birthday", datetime.combine(day, time(9)), "1440", "event")
    return out


_AHEAD = {"bill": 14, "promise": 2}      # days before it gets its reminder


def gather(sources=(_bills, _promises, _birthdays)) -> int:
    """Bring the reminders in line with the stores. How many are new."""
    new, now = 0, datetime.now().replace(microsecond=0)
    for source in sources:
        try:
            wanted = source()
        except Exception as e:                       # one broken store must not hide the others
            print(f"[Duties] {source.__name__}: {e}")
            continue
        kinds = {_bills: ("bill:", "sub:"), _promises: ("promise:",),
                 _birthdays: ("birthday:",)}.get(source, ())
        have = {r["key"]: r for r in reminders.listing() + reminders.listing("unanswered")
                if (r["key"] or "").startswith(kinds or ("\0",))}
        for row in reminders.listing("done"):         # answered in a window, without Jarvis
            if row["key"] in wanted and row["key"].startswith(("bill:", "promise:")):
                settled(row["key"])
                wanted.pop(row["key"])
        for key, row in have.items():
            if key not in wanted and (_is_over(key) if key.startswith(("bill:", "promise:"))
                                      else True):       # cancelled, or it has another date now
                reminders.close(row["id"], "cancelled")
        for key, (text, due, leads, kind) in wanted.items():
            old, says, was = have.get(key), f"{due:%Y-%m-%d %H:%M:%S}|{text}", reminders.source(key)
            if old:
                # Only what changed in the store: the user may have moved the reminder itself.
                before = was.partition("|") if was else (old["due"], "|", old["text"])
                moved = due > now and before[0] != says[:19]
                if moved or before[2] != text:
                    reminders.edit(old["id"], text=text if before[2] != text else "",
                                   due=due if moved else None)
                if was != says:
                    reminders.source(key, says)
                continue
            if due - now > timedelta(days=_AHEAD.get(key.partition(":")[0], 3650)):
                continue
            closed = {r["key"] for r in reminders.listing("done") + reminders.listing("cancelled")}
            if key not in closed:
                reminders.source(key, says)
                reminders.add(text, max(due, now), leads=leads, kind=kind, key=key)
                new += 1
    return new


def _is_over(key: str) -> bool:
    kind, _, rid = key.partition(":")
    if kind == "bill":
        from core import finance
        return finance.bill_paid(int(rid))
    from core import commitments
    return not any(c["id"] == int(rid) for c in commitments.list_open(500))


def settled(key: str) -> str:
    """The user answered 'done': tell the store it came from."""
    kind, _, rid = key.partition(":")
    if kind == "bill":
        from core import finance
        finance._DB or finance.connect(_MEMORY / "finance.sqlite")
        nxt = finance.pay_bill(int(rid))
        if not nxt:
            return "\nThe bill was already marked as paid."
        return "\nThe bill is marked as paid" + (
            f"; the next one is due {nxt}." if isinstance(nxt, str) else ".")
    if kind == "promise":
        from core import commitments
        commitments._DB or commitments.connect(_MEMORY / "commitments.sqlite")
        return "\nThe promise is marked as kept." if commitments.resolve(int(rid)) else ""
    return ""
