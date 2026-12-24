"""Have the system start the reminder stand-in every minute, also after a restart.

It is only put in when the user sets a reminder, a routine's time or an event, the user is
told, and "background off" takes it out for good.

One job on each system, for all reminders. It runs a copy that lives next to the store:
macOS does not let background jobs read the Desktop, where this project may be.
"""
from __future__ import annotations

import os
import platform
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

from core import reminders

LABEL = "com.jarvis.reminders"
UNIT = "jarvis-reminders"
_CNW = {"creationflags": 0x08000000} if platform.system() == "Windows" else {}


def _python() -> str:
    """The real interpreter: a virtual environment may sit where the job cannot read."""
    return getattr(sys, "_base_executable", "") or sys.executable


def _run(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, timeout=20, input=stdin, **_CNW)


def _copy() -> Path:
    target = reminders.folder() / "stand_in.py"
    target.parent.mkdir(parents=True, exist_ok=True)
    source = Path(reminders.__file__).read_bytes()
    if not target.exists() or target.read_bytes() != source:
        target.write_bytes(source)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    return target


def mac_plist(python: str, script: Path) -> bytes:
    return plistlib.dumps({"Label": LABEL, "ProgramArguments": [python, "-I", str(script)],
                           "StartInterval": 60, "RunAtLoad": True})


def windows_xml(python: str, script: Path) -> str:
    from xml.sax.saxutils import escape
    exe = Path(python)
    quiet = exe.with_name("pythonw.exe")
    name = "\\".join(x for x in (os.environ.get("USERDOMAIN"), os.environ.get("USERNAME")) if x)
    user = f"<UserId>{escape(name)}</UserId>" if os.environ.get("USERNAME") else ""
    return ('<?xml version="1.0" encoding="UTF-16"?>\n'
            '<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">'
            '<Triggers><TimeTrigger><Repetition><Interval>PT1M</Interval>'
            '<StopAtDurationEnd>false</StopAtDurationEnd></Repetition>'
            '<StartBoundary>2026-01-01T00:00:00</StartBoundary><Enabled>true</Enabled>'
            '</TimeTrigger></Triggers>'
            f'<Principals><Principal id="Author">{user}<LogonType>InteractiveToken</LogonType>'
            '<RunLevel>LeastPrivilege</RunLevel></Principal></Principals><Settings>'
            '<MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>'
            '<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>'
            '<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>'
            '<StartWhenAvailable>true</StartWhenAvailable>'
            '<ExecutionTimeLimit>PT2H</ExecutionTimeLimit><Enabled>true</Enabled></Settings>'
            f'<Actions Context="Author"><Exec><Command>{escape(str(quiet if quiet.exists() else exe))}'
            f'</Command><Arguments>-I "{escape(str(script))}"</Arguments></Exec></Actions></Task>')


def linux_units(python: str, script: Path) -> dict[str, str]:
    return {f"{UNIT}.service": "[Unit]\nDescription=Jarvis reminders\n\n[Service]\nType=oneshot\n"
                               f'ExecStart="{python}" -I "{script}"\n',
            f"{UNIT}.timer": "[Unit]\nDescription=Jarvis reminders\n\n[Timer]\n"
                             "OnCalendar=minutely\nAccuracySec=5s\nPersistent=true\n\n"
                             "[Install]\nWantedBy=timers.target\n"}


def _cron_line(python: str, script: Path) -> str:
    return (f'* * * * * DISPLAY=:0 DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/{os.getuid()}/bus '
            f'"{python}" -I "{script}" # {UNIT}')


NEWS = (" (New: a small background job now shows reminders when Jarvis is closed. Tell the user; "
        "'background off' removes it.)")


def _off() -> Path:
    return reminders.folder() / "background_off"


def refresh() -> None:
    """After an update of Jarvis: renew the job if the user has it, never add it."""
    if (reminders.folder() / "stand_in.py").exists():
        ensure()


def ensure() -> str:
    """'' when the job is in place, NEWS when it was put in just now, else why it is not."""
    if os.environ.get("JARVIS_HOME"):
        return ""                                     # tests keep their hands off the system
    if _off().exists():
        return " (Only while Jarvis is running: the user switched the background job off.)"
    new = not (reminders.folder() / "stand_in.py").exists()
    problem = _put_in()
    if problem and new:                               # leave no half of it: a later try would
        try:                                          # finish it without the user being told
            remove()
        except (OSError, subprocess.SubprocessError) as e:
            problem += f"; {e}"
    if problem:
        return f" (Only while Jarvis is running: the background job could not be set up: {problem})"
    return NEWS if new else ""


def _put_in() -> str:
    try:
        script, python, system = _copy(), _python(), platform.system()
        if system == "Darwin":
            path = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
            want, me = mac_plist(python, script), f"gui/{os.getuid()}"
            same = path.exists() and path.read_bytes() == want
            if same and _run("launchctl", "print", f"{me}/{LABEL}").returncode == 0:
                return ""
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(want)
            _run("launchctl", "bootout", f"{me}/{LABEL}")
            r = _run("launchctl", "bootstrap", me, str(path))
            ok = _run("launchctl", "print", f"{me}/{LABEL}").returncode == 0
            return "" if ok else (r.stderr or r.stdout).strip() or "launchctl refused it"
        if system == "Windows":
            mark = reminders.folder() / "job.xml"
            want = windows_xml(python, script)
            there = _run("schtasks", "/Query", "/TN", "Jarvis reminders").returncode == 0
            if there and mark.exists() and mark.read_text(encoding="utf-16") == want:
                return ""
            mark.write_text(want, encoding="utf-16")
            r = _run("schtasks", "/Create", "/TN", "Jarvis reminders", "/XML", str(mark), "/F")
            return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()
        why = "systemd is not there"
        if shutil.which("systemctl"):
            d = Path.home() / ".config/systemd/user"
            d.mkdir(parents=True, exist_ok=True)
            for name, text in linux_units(python, script).items():
                if not (d / name).exists() or (d / name).read_text() != text:
                    (d / name).write_text(text)
                    _run("systemctl", "--user", "daemon-reload")
            r = _run("systemctl", "--user", "enable", "--now", f"{UNIT}.timer")
            if r.returncode == 0:
                return ""
            why = (r.stderr or r.stdout).strip()
        if shutil.which("crontab"):
            now = _run("crontab", "-l")
            table, line = now.stdout if now.returncode == 0 else "", _cron_line(python, script)
            if line in table.splitlines():
                return ""
            keep = [x for x in table.splitlines() if not x.endswith(f"# {UNIT}")]
            r = _run("crontab", "-", stdin="\n".join(keep + [line]) + "\n")
            return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()
        return why
    except (OSError, subprocess.SubprocessError) as e:
        return str(e)


def switch(on: bool) -> str:
    """The user's own decision; it lasts."""
    if on:
        _off().unlink(missing_ok=True)
        return ensure()
    _off().parent.mkdir(parents=True, exist_ok=True)
    _off().touch()
    remove()
    return ""


def remove() -> None:
    """Take the job out again. The reminders stay."""
    if os.environ.get("JARVIS_HOME"):
        return
    system = platform.system()
    if system == "Darwin":
        _run("launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}")
        (Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist").unlink(missing_ok=True)
    elif system == "Windows":
        _run("schtasks", "/Delete", "/TN", "Jarvis reminders", "/F")
    else:
        if shutil.which("systemctl"):
            _run("systemctl", "--user", "disable", "--now", f"{UNIT}.timer")
        if shutil.which("crontab"):
            now = _run("crontab", "-l")
            if now.returncode == 0 and f"# {UNIT}" in now.stdout:
                keep = [x for x in now.stdout.splitlines() if not x.endswith(f"# {UNIT}")]
                _run("crontab", "-", stdin="\n".join(keep) + "\n")
    (reminders.folder() / "stand_in.py").unlink(missing_ok=True)
