"""Subprocess helpers shared by every core.pc backend.

Two rules hold everywhere:

* Script text is constant. Anything that came from the user or the model
  travels as an osascript argument or a PowerShell environment variable, so it
  can never be parsed as code.
* Nothing here raises. A missing tool or a timeout is a Result with ok=False,
  because "could not read" must stay different from "there are none".
"""
from __future__ import annotations

import base64
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

OS = platform.system()          # "Darwin" | "Windows" | "Linux"
MAC, WIN, LINUX = OS == "Darwin", OS == "Windows", OS == "Linux"
ROOT = Path(__file__).resolve().parents[2]

_HIDE = {"creationflags": 0x08000000} if WIN else {}   # CREATE_NO_WINDOW


@dataclass
class Result:
    rc: int
    out: str = ""
    err: str = ""

    @property
    def ok(self) -> bool:
        return self.rc == 0

    @property
    def why(self) -> str:
        """Short reason for a failure, for showing to the user."""
        text = (self.err or self.out).strip().splitlines()
        return text[-1][:200] if text else f"exit code {self.rc}"


@dataclass
class Section:
    """What a reader returns. `error` set means the count is unknown."""
    items: list = field(default_factory=list)
    error: str = ""
    note: str = ""


@dataclass
class Outcome:
    """What a changer returns. `verified` means the new state was read back."""
    ok: bool
    message: str
    verified: bool = False

    def __str__(self) -> str:
        if not self.ok:
            return f"Failed: {self.message}"
        return f"Verified: {self.message}" if self.verified else \
            f"Requested, NOT verified: {self.message}"


def fail(message: str) -> Outcome:
    return Outcome(False, message)


def run(argv: list[str], timeout: float = 12.0, env: dict | None = None,
        stdin: str | None = None) -> Result:
    try:
        p = subprocess.run(
            [str(a) for a in argv], capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, input=stdin,
            env={**os.environ, **env} if env else None, **_HIDE)
        return Result(p.returncode, p.stdout or "", p.stderr or "")
    except FileNotFoundError:
        return Result(127, "", f"{argv[0]} is not installed")
    except subprocess.TimeoutExpired:
        return Result(124, "", f"{Path(str(argv[0])).name} timed out after {timeout:.0f}s")
    except (OSError, ValueError) as e:
        return Result(126, "", str(e))


def spawn(argv: list[str]) -> subprocess.Popen | None:
    """Start something that outlives the call. None when it cannot start."""
    try:
        return subprocess.Popen(
            [str(a) for a in argv], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **_HIDE)
    except OSError:
        return None


def have(tool: str) -> str | None:
    return shutil.which(tool)


def osascript(script: str, *args, timeout: float = 12.0) -> Result:
    """Run constant AppleScript; read `args` with `on run argv`."""
    return run(["osascript", "-e", script, *map(str, args)], timeout)


_PS_HEAD = ("$ProgressPreference='SilentlyContinue';"
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8;")


def powershell(script: str, timeout: float = 20.0, **values) -> Result:
    """Run constant PowerShell; read values as $env:JV_NAME.

    Windows PowerShell 5.1 on purpose: PowerShell 7 dropped the WinRT
    projection that the Bluetooth and radio scripts rely on.
    """
    blob = base64.b64encode((_PS_HEAD + script).encode("utf-16-le")).decode()
    env = {f"JV_{k.upper()}": str(v) for k, v in values.items()}
    return run(["powershell.exe", "-NoProfile", "-NonInteractive",
                "-ExecutionPolicy", "Bypass", "-EncodedCommand", blob],
               timeout, env=env)


def ps_json(script: str, timeout: float = 25.0, **values) -> tuple[list, str]:
    """Rows from a script that ends in ConvertTo-Json, and an error string."""
    r = powershell(script, timeout, **values)
    if not r.ok:
        return [], r.why
    text = r.out.strip()
    if not text:
        return [], ""
    try:
        data = json.loads(text)
    except ValueError:
        return [], f"unreadable output: {text[:120]}"
    return (data if isinstance(data, list) else [data]), ""


def child_python(code: str, *args, timeout: float = 12.0) -> Result:
    """Run constant Python in a child, for APIs that can abort the process."""
    return run([sys.executable, "-c", code, *map(str, args)], timeout)


def pick(items: list[dict], wanted, *keys) -> dict | None:
    """The one item `wanted` names: a 1-based number, an exact value, or a
    fragment. An ambiguous fragment returns None instead of a guess."""
    text = str(wanted if wanted is not None else "").strip().lower()
    if not text:
        return None
    if text.isdigit():
        n = int(text)
        for it in items:
            if it.get("index") == n:
                return it
    for key in keys:
        same = [it for it in items if str(it.get(key) or "").lower() == text]
        if len(same) == 1:
            return same[0]
    hits = [it for it in items
            if any(text in str(it.get(k) or "").lower() for k in keys)]
    return hits[0] if len(hits) == 1 else None
