"""backup: is there one, make one, get something back from it."""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from core import backup as bk

_running = threading.Lock()
_last = ""


def report() -> str:
    """For whoever must wait for the end (core/pending.py)."""
    return "Still working on the backup" if _running.locked() else _last


def _age(at: float) -> str:
    days = int((time.time() - at) // 86400)
    return "today" if days == 0 else "yesterday" if days == 1 else f"{days} days ago"


def _status() -> str:
    out, l, found = [bk.system_backup()], bk.last(), bk.drives()
    if l:
        state = "complete" if l["complete"] else f"INCOMPLETE, {l['failed']} files failed"
        out.append(f"Jarvis's last backup: {_age(l['at'])}, {state}, to {l['target']}.")
    else:
        out.append("Jarvis has never made a backup.")
    out.append("Connected disks: " + ", ".join(map(str, found)) if found else
               "No other disk is connected. A copy on the same disk does not survive a broken or "
               "stolen computer.")
    return "\n".join(out)


def _target(p: dict) -> tuple[Path | None, str]:
    said = str(p.get("target") or "").strip()
    found = bk.drives()
    if said:
        hit = [d for d in found if said.lower() in str(d).lower()]
        t = hit[0] if hit else Path(said).expanduser()
        return (t, "") if t.is_dir() else (None, f"Failed: there is no disk or folder '{said}'.")
    if len(found) == 1:
        return found[0], ""
    return None, ("Which disk? Ask the user: " + ", ".join(map(str, found)) if found else
                  "Failed: no other disk is connected. Ask the user to plug in a USB disk, or for "
                  "a folder that a cloud app keeps in sync.")


def _run(p: dict, player, speak) -> str:
    target, err = _target(p)
    if err:
        return err
    home = Path.home()
    names = [x.strip() for x in str(p.get("folders") or "").split(",") if x.strip()]
    sources = [Path(n).expanduser() if "/" in n or "\\" in n or n.startswith("~") else home / n
               for n in names or bk.DEFAULT]
    missing = [str(s) for s in sources if not s.is_dir()]
    if missing and (names or len(missing) == len(sources)):
        return "Failed: no such folder: " + ", ".join(missing) + (
            "" if names else ". Ask the user where their files are, then give folders.")
    sources = [s.resolve() for s in sources if s.is_dir()]
    if any(target.resolve() == s or s in target.resolve().parents for s in sources):
        return "Failed: the backup cannot be inside a folder that it copies."
    if any(s.name in (bk.WORK, bk.OLDER) for s in sources):
        return f"Failed: a folder cannot be called {bk.WORK} or {bk.OLDER}."
    if len({s.name for s in sources}) < len(sources):
        return "Failed: two of these folders have the same name; back them up one at a time."
    if not _running.acquire(blocking=False):
        return "A backup is already running."
    here = os.stat(target).st_dev == os.stat(home).st_dev

    def log(text):
        if player:
            player.write_log(f"SYS: {text}")

    def work() -> str:
        from core import killswitch
        try:
            r = bk.run(sources, target, str(p.get("full")).lower() == "true",
                       killswitch.is_active, log)
        except OSError as e:
            return f"Failed: the backup broke off: {e}"
        finally:
            _running.release()
        what = f"{r.copied} new or changed files ({r.bytes / 1e6:,.0f} MB), {r.same} already there"
        note = (" NOTE: this is the same disk, so it does not protect against a broken or stolen "
                "computer." if here else "")
        if missing:
            note += " NOT copied, because they are not there: " + ", ".join(missing) + "."
        if r.stopped:
            return f"Failed: backup not complete, {r.stopped}. {what}."
        if r.failed:
            return (f"Partly done: {what}, {len(r.failed)} files or folders FAILED:\n"
                    + "\n".join(r.failed[:8]) + note)
        return (f"Verified: backup complete in {bk.place(target)}. {what}; every new copy was read "
                f"back and matches.{note}")

    done: list[str] = []

    def job():
        global _last
        done.append(work())
        _last = done[0]
        log(done[0].splitlines()[0])
        if speak and not waiting.is_set():
            speak(f"[BACKUP] {done[0]}")
    waiting = threading.Event()
    waiting.set()
    th = threading.Thread(target=job, daemon=True)
    th.start()
    th.join(15 if speak else None)
    if done:
        return done[0]
    waiting.clear()
    if done:                                     # it ended in this very moment
        return done[0]
    return "[WORKING] The backup is running; I say when it is finished. Not done yet."


def _restore(p: dict) -> str:
    name, l = str(p.get("name") or "").strip(), bk.last()
    if not name:
        return "Failed: say which file to bring back."
    target, err = _target(p) if p.get("target") else (Path(l["target"]), "") if l else _target(p)
    if err:
        return err
    if not bk.place(target).is_dir():
        return f"Failed: there is no Jarvis backup on {target}. Is the disk connected?"
    into = Path.home() / "Desktop" / time.strftime("Restored %Y-%m-%d %H%M%S")
    got = bk.restore(name, target, into)
    return (f"Verified: {len(got)} file(s) brought back to {into}:\n" + "\n".join(
        str(g.relative_to(into)) for g in got[:20])) if got else \
        f"No file like '{name}' is in the backup on {target}."


def backup(parameters: dict | None = None, response=None, player=None, speak=None,
           session_memory=None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "status").lower().strip()
    if action == "status":
        return _status()
    if action in ("run", "start"):
        return _run(p, player, speak)
    if action == "restore":
        return _restore(p)
    return "Failed: action must be status, run or restore."


TOOL = {
    "name": "backup",
    "description": (
        "Keep the user's files safe. status: is there a backup, how old, which disks are "
        "connected. run: copy Desktop, Documents and Pictures (or the named folders) to another "
        "disk, compare every copy, keep older versions, delete nothing. restore: bring a file "
        "back from it. Use status when the user fears losing files, before risky changes, or "
        "asks whether they are backed up."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "status | run | restore"},
            "target": {"type": "STRING", "description": "Disk name or folder to copy to. Leave "
                                                        "out if only one disk is connected"},
            "folders": {"type": "STRING", "description": "Instead of the usual ones, with commas"},
            "full": {"type": "BOOLEAN", "description": "Compare every file by content, slower"},
            "name": {"type": "STRING", "description": "restore: words from the file's name"},
        },
        "required": ["action"],
    },
    "handler": backup,
}
