"""
core/undo.py — one shared undo stack for every action that changes state.

WHY THIS EXISTS
    A voice assistant misunderstands. When it does, "sorry" is not a remedy —
    the file is already in another folder and the brightness is already at 10%.
    Before this module the only recovery was to fix it by hand.

    The alternative — asking "are you sure?" before everything — is worse. Every
    confirmation is a round trip to the model and back, and an assistant that
    checks with you before turning the volume down is one you stop talking to.

    So: act immediately, remember how to reverse it, and let the user say
    "undo". Confirmation is then reserved for the handful of actions that
    genuinely cannot be reversed (see core/confirm.py).

HOW AN ACTION OPTS IN
    Actions do not have to know anything about this file's internals. They
    capture the "before" state and hand back a zero-argument callable:

        from core.undo import push_undo
        old = volume_get()
        volume_set(new)
        push_undo(f"volume → {new}%", lambda: volume_set(old))

    Only the action itself can know that the reverse of "move A to B" is "move
    B to A", which is why this cannot be fully centralised. What IS central is
    the stack, the ordering, the thread safety and the tool the model calls.

AFTER A RESTART
    A closure dies with the program. A file action therefore also hands over
    `back`, the same reversal as plain data, which is kept on disk for a week:

        {"do": "move", "at": <where it is>, "to": <where it was>}
        {"do": "remove", "at": <what was made>}
        {"do": "restore", "at": <what was written>, "text": <what it held before>}
        {"do": "untrash", "to": <where it was>, "inode": <which file it is>}

    A file that was changed since by somebody else is left alone.

COST
    Pushing is a list append behind a lock: microseconds. Nothing in here runs
    until the user actually asks to undo something. This module cannot make the
    assistant slower.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

# How many reversible operations we keep. Ten is roughly "this conversation":
# far enough back to catch a mistake you noticed a few commands later, short
# enough that a closure holding a file's old contents cannot pile up in RAM.
MAX_DEPTH = 10


class NotUndone(Exception):
    """The reversal did not take place; the message says why."""


@dataclass
class _Entry:
    label:   str                    # human sentence, spoken back to the user
    undo:    Callable[[], str]      # returns a short result string
    at:      float = field(default_factory=time.time)
    back:    dict | None = None
    failed:  bool = False           # tried once; the ones before it come first now


_stack: list[_Entry] = []
_lock = threading.RLock()
_KEEP_DAYS = 7
_loaded = False


def _store() -> Path:
    return Path(os.environ.get("JARVIS_HOME") or Path.home() / ".jarvis") / "undo.json"


def _stamp(path: Path) -> str | None:
    """What is in the file, to notice whether somebody changed it since."""
    try:
        s = path.stat()
        if path.is_dir() or s.st_size > 20_000_000:
            return f"{s.st_size} {s.st_mtime_ns}"
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return None


def _load() -> None:
    """Bring back what an earlier run could still reverse. Once per run."""
    global _loaded
    if _loaded:
        return
    _loaded = True
    try:
        rows = json.loads(_store().read_text(encoding="utf-8"))
        old = [_Entry(r["label"], lambda b=r["back"]: _reverse(b), r["at"], r["back"],
                      bool(r.get("failed")))
               for r in rows if time.time() - r["at"] < _KEEP_DAYS * 86400]
    except (OSError, ValueError, KeyError, TypeError):
        return
    _stack[:0] = old


def _save() -> None:
    try:
        path, rows = _store(), [{"label": e.label, "at": e.at, "back": e.back,
                                 "failed": e.failed}
                                for e in _stack if e.back]
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                       encoding="utf-8") as f:
            json.dump(rows, f, ensure_ascii=False)
        os.replace(tmp, path)
    except OSError as e:
        print(f"[Undo] could not be kept for after a restart: {e}")


def _reverse(back: dict) -> str:
    at, to = Path(back.get("at") or "."), Path(back.get("to") or ".")
    if back["do"] == "untrash":
        return untrash(to, back.get("inode"))
    if not at.exists() and back["do"] != "restore":
        raise NotUndone(f"'{at.name}' is no longer there, nothing was changed.")
    if back["do"] == "move":
        if to.exists() and not to.samefile(at):      # a.txt and A.txt can be one file
            raise NotUndone(f"There is a new '{to.name}' in its old place, so it stays where it is.")
        to.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(at), str(to))
        return f"'{to.name}' is back in {to.parent.name}/."
    if at.is_dir():
        if any(at.iterdir()):
            raise NotUndone(f"'{at.name}' is not empty any more, so it stays.")
        at.rmdir()
        return f"Removed '{at.name}'."
    if at.exists() and back.get("stamp") != _stamp(at):
        raise NotUndone(f"'{at.name}' was changed since, so it stays as it is.")
    if back["do"] == "restore":
        at.parent.mkdir(parents=True, exist_ok=True)
        at.write_text(back["text"], encoding="utf-8")
        return f"'{at.name}' has its earlier contents back."
    at.unlink()
    return f"Removed '{at.name}'."


def untrash(to: Path, inode: int | None) -> str:
    """Take a file out of the trash again. It is known by its number on the disk, not by
    its name: the trash may hold another one with the same name."""
    if to.exists():
        raise NotUndone(f"There is a new '{to.name}' in its old place; the old one is still in the "
                        "trash.")
    bins = [Path.home() / ".Trash", Path.home() / ".local/share/Trash/files"]
    for folder in bins:
        try:
            found = [folder / to.name] + [Path(e.path) for e in os.scandir(folder)]
        except OSError:
            found = [folder / to.name]           # macOS may refuse the list, not the file
        for p in found:
            try:
                if inode and p.stat().st_ino == inode:
                    to.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(p), str(to))
                    (folder.parent / "info" / f"{p.name}.trashinfo").unlink(missing_ok=True)
                    return f"'{to.name}' is back in {to.parent.name}/."
            except OSError:
                continue
    raise NotUndone(f"I could not get '{to.name}' out of the trash. Look for it there by hand: "
                    "unless the trash was emptied, it is still in it.")


def push_undo(label: str, undo_fn: Callable[[], str], back: dict | None = None) -> None:
    """Record that `label` just happened and `undo_fn()` reverses it.

    Called from action handlers, which run in executor threads — hence the
    lock. Never raises: a broken undo registration must not take down the
    action that actually succeeded."""
    if not callable(undo_fn):
        return
    try:
        with _lock:
            _load()
            if back and back["do"] in ("remove", "restore"):
                back = {**back, "stamp": _stamp(Path(back["at"]))}
            if back and back["do"] != "untrash":      # the same checks now as after a restart
                undo_fn = lambda b=back: _reverse(b)  # noqa: E731
            _stack.append(_Entry(label=str(label)[:120], undo=undo_fn, back=back))
            # Drop the oldest rather than refusing the newest: the recent past
            # is what people ask to undo.
            while len(_stack) > MAX_DEPTH:
                _stack.pop(0)
            _save()
    except Exception as e:                                  # pragma: no cover
        print(f"[Undo] push failed: {e}")


def can_undo() -> bool:
    with _lock:
        _load()
        return bool(_stack)


def peek() -> str:
    """Label of the operation that `undo_last()` would reverse, or ''."""
    with _lock:
        _load()
        return _next().label if _stack else ""


def _next() -> _Entry:
    return next((e for e in reversed(_stack) if not e.failed), _stack[-1])


def history() -> list[str]:
    """Most recent first — used by the UI panel and the `undo` tool's list mode."""
    with _lock:
        _load()
        return [e.label + (f" ({time.strftime('%d %b %H:%M', time.localtime(e.at))})"
                           if time.time() - e.at > 3600 else "") for e in reversed(_stack)]


def undo_last() -> str:
    """Reverse the most recent reversible operation.

    The entry is taken out *before* running. One that did not work goes back
    marked as failed: it does not stand in the way of older ones, and can be
    tried again when nothing else is left."""
    with _lock:
        _load()
        entry = _next() if _stack else None
        if entry:
            _stack.remove(entry)
        _save()

    if entry is None:
        return ("There is nothing to undo. I only track things I changed myself — "
                "files I moved or wrote, and settings I adjusted.")

    try:
        detail = entry.undo() or ""
    except Exception as e:
        with _lock:
            entry.failed = True
            _stack.append(entry)
            _stack.sort(key=lambda x: x.at)
            _save()
        return f"NOT undone: {entry.label}. {e}"

    return f"Undone: {entry.label}." + (f" {detail}" if detail else "")


def clear() -> None:
    """Forget the stack, also what was kept for after a restart."""
    global _loaded
    with _lock:
        _loaded = True
        _stack.clear()
        _save()
