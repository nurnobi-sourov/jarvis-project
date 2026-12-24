"""Copies of the owner's files on another disk. Copies only: nothing is ever deleted, and an
older version of a changed file is kept next to the new one.

Every copy is read back and compared before it counts.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable

_SKIP = {"node_modules", "__pycache__", ".venv", "venv", ".cache", ".Trash", ".DS_Store",
         "Thumbs.db", "desktop.ini"}
WORK, OLDER = "_jarvis_unfinished", "_older"      # beside the copied folders
DEFAULT = ("Desktop", "Documents", "Pictures")


@dataclass
class Report:
    copied: int = 0
    same: int = 0
    bytes: int = 0
    failed: list[str] = field(default_factory=list)
    stopped: str = ""


def _record() -> Path:
    return Path(os.environ.get("JARVIS_HOME") or Path.home() / ".jarvis") / "backup.json"


def last() -> dict | None:
    try:
        return json.loads(_record().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def system_backup() -> str:
    """What the system's own backup says, or that it cannot be read."""
    if platform.system() != "Darwin":
        return "The system's own backup cannot be read here."
    try:
        r = subprocess.run(["tmutil", "destinationinfo"], capture_output=True, text=True, timeout=10)
        if "No destinations" in r.stdout + r.stderr:
            return "Time Machine is NOT set up."
        r = subprocess.run(["tmutil", "latestbackup"], capture_output=True, text=True, timeout=20)
        name = r.stdout.strip().rsplit("/", 1)[-1]
        return f"Time Machine is set up, last backup {name[:17]}." if name and not r.returncode \
            else "Time Machine is set up, but its disk is not connected, so the last date is unknown."
    except (OSError, subprocess.SubprocessError) as e:
        return f"Time Machine could not be read ({e})."


def drives() -> list[Path]:
    """Connected disks other than the one the owner's files are on."""
    system, found = platform.system(), []
    if system == "Darwin":
        found = [p for p in Path("/Volumes").iterdir() if p.is_dir()]
    elif system == "Windows":
        found = [Path(f"{c}:/") for c in "DEFGHIJKLMNOPQRSTUVWXYZ"]
    else:
        for base in (Path("/media") / os.environ.get("USER", ""), Path("/run/media")
                     / os.environ.get("USER", ""), Path("/mnt")):
            found += [p for p in base.iterdir() if p.is_dir()] if base.is_dir() else []
    home, out = os.stat(Path.home()).st_dev, []
    for p in found:
        try:
            if os.stat(p).st_dev != home and os.access(p, os.W_OK):
                out.append(p)
        except OSError:
            continue
    return out


def _files(source: Path, closed: list[str] | None = None):
    """Every file. Folders that cannot be opened are named in `closed`."""
    def note(e: OSError):
        if closed is not None:
            closed.append(f"{e.filename}: {e.strerror or e}")
    for folder, dirs, names in os.walk(source, onerror=note):
        dirs[:] = [d for d in dirs if d not in _SKIP and not d.endswith((".app",))]
        for n in names:
            p = Path(folder) / n
            if n not in _SKIP and not n.startswith("~$") and p.is_file() and not p.is_symlink():
                yield p


def _hash(path: Path) -> str:
    h = hashlib.blake2b()
    with open(path, "rb") as f:
        while block := f.read(1 << 20):
            h.update(block)
    return h.hexdigest()


def _same(a: Path, b: Path) -> bool:
    x, y = a.stat(), b.stat()
    return x.st_size == y.st_size and abs(x.st_mtime - y.st_mtime) <= 2     # FAT keeps 2 s


def place(target: Path) -> Path:
    return target / "Jarvis backup" / (platform.node().split(".")[0] or "computer")


def run(sources: list[Path], target: Path, full: bool = False,
        halted: Callable[[], object] = lambda: False,
        tell: Callable[[str], None] = lambda _t: None) -> Report:
    """`full` compares every file by content, also the ones that look unchanged."""
    out, root, today = Report(), place(target), datetime.now().strftime("%Y-%m-%d %H%M%S")
    todo = [(s, p) for s in sources for p in _files(s, out.failed)]
    if not todo:
        out.stopped = "there was no file to copy" + (
            f" ({len(out.failed)} folders could not be opened)" if out.failed else "")
        return out
    need = 0
    for s, p in todo:
        dst = root / s.name / p.relative_to(s)
        try:
            if not (dst.exists() and _same(p, dst)):
                need += p.stat().st_size
        except OSError:
            pass
    root.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(root).free
    if need > free * 0.98:
        out.stopped = f"not enough room: {need / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free"
        return out
    work = root / WORK                                   # no name in here can be the owner's
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir()
    told = time.monotonic()
    for i, (s, p) in enumerate(todo):
        if halted():
            out.stopped = "stopped by the user"
            break
        dst = root / s.name / p.relative_to(s)
        part = work / uuid.uuid4().hex
        try:
            if dst.exists() and _same(p, dst) and not (full and _hash(p) != _hash(dst)):
                out.same += 1
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            before = p.stat()
            shutil.copy2(p, part)
            if _hash(part) != _hash(p):
                part.unlink(missing_ok=True)
                now = p.stat()
                out.failed.append(f"{p}: " + ("it changed while being copied"
                                  if now.st_mtime_ns != before.st_mtime_ns
                                  else "the copy differs from the original"))
                continue
            if dst.exists():
                old = root / OLDER / today / s.name / p.relative_to(s)
                old.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(old))
            os.replace(part, dst)
            out.copied += 1
            out.bytes += before.st_size
        except OSError as e:
            out.failed.append(f"{p}: {e.strerror or e}")
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
            if not target.exists():
                out.stopped = "the backup disk went away"
                break
        if time.monotonic() - told > 20:
            told = time.monotonic()
            tell(f"Backup: {i + 1} of {len(todo)} files")
    shutil.rmtree(work, ignore_errors=True)
    path = _record()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "at": time.time(), "target": str(target), "sources": [str(s) for s in sources],
        "copied": out.copied, "same": out.same, "failed": len(out.failed),
        "complete": not out.failed and not out.stopped}), encoding="utf-8")
    return out


def restore(name: str, target: Path, into: Path) -> list[Path]:
    """Copy the files with this name back into a new folder, never over the present ones."""
    root, words, out = place(target), name.lower().split(), []
    if not words:
        return []
    for p in _files(root):
        if WORK not in p.parts and all(w in p.name.lower() for w in words):
            dst = into / p.relative_to(root)
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
            if _hash(p) == _hash(dst):
                out.append(dst)
            if len(out) >= 200:
                break
    return out
