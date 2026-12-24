"""Find a file by name or by what is written in it, and say honestly where it looked.

A search that ran out of time is not "no such file". The result carries what was not seen.
"""
from __future__ import annotations

import os
import platform
import re
import subprocess
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

_JUNK = {"node_modules", "__pycache__", "site-packages", "venv", "env", "library", "appdata",
         "caches", "cache", "$recycle.bin", "windows", "program files", "program files (x86)",
         "programdata", "system volume information", "snap", "go", "build", "dist"}
_BUNDLES = (".app", ".photoslibrary", ".framework", ".xcodeproj", ".musiclibrary", ".tvlibrary")
_FIRST = ("Desktop", "Documents", "Downloads", "JarvisWork", "Pictures", "Movies", "Videos",
          "Music", "OneDrive", "Dropbox", "Google Drive")
_TEXT = {".txt", ".md", ".csv", ".tsv", ".json", ".html", ".htm", ".xml", ".rtf", ".log", ".py",
         ".js", ".ts", ".css", ".yml", ".yaml", ".ini", ".srt", ".tex"}
_ZIPPED = {".docx": r"word/(document|header|footer)", ".pptx": r"ppt/slides/slide",
           ".xlsx": r"xl/(sharedStrings|worksheets/)", ".odt": r"content\.xml",
           ".ods": r"content\.xml", ".odp": r"content\.xml"}
_CLOSED = {".doc", ".xls", ".ppt", ".pages", ".numbers", ".key", ".epub", ".jpg", ".jpeg", ".png",
           ".heic", ".tif", ".tiff"}                    # may hold the words, but not for me
_PAGES = 60
_MAX_BYTES = 25_000_000


@dataclass
class Found:
    files: list[Path] = field(default_factory=list)     # best first, the first `limit`
    total: int = 0
    folders: int = 0
    unseen: list[str] = field(default_factory=list)     # why the search was not complete


def norm(text: str) -> str:
    return re.sub(r"[\s_\-.]+", " ", unicodedata.normalize("NFC", text).lower()).strip()


def text_of(path: Path, cut: list | None = None) -> str | None:
    """The words in a file, '' when it has none, None when they cannot be read. A long PDF is
    read in part and then named in `cut`."""
    ext = path.suffix.lower()
    try:
        if path.stat().st_size > _MAX_BYTES:
            return None
        if ext in _TEXT:
            return path.read_text(encoding="utf-8", errors="ignore")
        if ext in _ZIPPED:
            out, size = [], 0
            with zipfile.ZipFile(path) as z:
                for info in z.infolist():
                    if re.match(_ZIPPED[ext], info.filename):
                        size += info.file_size
                        if size > 4 * _MAX_BYTES:        # a zip can unpack to anything
                            return None
                        raw = z.read(info).decode("utf-8", "ignore")
                        out.append(re.sub(r"<[^>]+>", "", re.sub(
                            r"</(?:w:p|a:p|si|text:p|c)>", " ", raw)))
            return " ".join(out)
        if ext == ".pdf":
            from pypdf import PdfReader
            pages = PdfReader(str(path)).pages
            if len(pages) > _PAGES and cut is not None:
                cut.append(path)
            return " ".join((p.extract_text() or "") for p in pages[:_PAGES]).strip() or None
    except Exception:
        return None
    return None


def _mac_index(words: list[str], content: list[str], root: Path) -> list[Path]:
    """Spotlight has already read everything; ask it first."""
    def esc(w):
        return re.sub(r'["\\*]', "", w)
    q = [f'kMDItemFSName == "*{esc(w)}*"cd' for w in words]
    q += [f'kMDItemTextContent == "*{esc(w)}*"cd' for w in content]
    try:
        r = subprocess.run(["mdfind", "-onlyin", str(root), " && ".join(q)],
                           capture_output=True, text=True, timeout=12)
    except (OSError, subprocess.SubprocessError):
        return []
    return [Path(x) for x in r.stdout.splitlines()[:3000]]


def _hidden(path: Path, root: Path) -> bool:
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return True
    return any(p.startswith(".") or p.lower() in _JUNK or p.lower().endswith(_BUNDLES)
               for p in parts[:-1]) or path.name.startswith((".", "~$"))


def search(name: str = "", content: str = "", ext: str = "", root: Path | None = None,
           days: int = 0, limit: int = 20, seconds: float = 20.0) -> Found:
    root = root or Path.home()
    words, inside = norm(name).split(), norm(content).split()
    ext = "." + ext.lower().lstrip(".") if ext else ""
    newest = time.time() - days * 86400 if days else 0
    out, seen, end = Found(), {}, time.monotonic() + seconds
    unread, closed, cut = 0, 0, []

    def fits(p: Path) -> bool:
        if ext and p.suffix.lower() != ext:
            return False
        return all(w in norm(p.name) for w in words)

    def keep(p: Path) -> None:
        try:
            when = p.stat().st_mtime
        except OSError:
            return
        if when >= newest:
            seen[p] = when

    if platform.system() == "Darwin" and (words or inside):
        for p in _mac_index(words, inside, root):
            if fits(p) and not _hidden(p, root) and p.is_file():
                keep(p)

    todo = [root / d for d in _FIRST if (root / d).is_dir()] if root == Path.home() else []
    tops, stack = {str(p) for p in todo}, [root, *reversed(todo)]
    denied, late = 0, False
    while stack:
        if time.monotonic() > end:
            late = True
            break
        folder = stack.pop()
        out.folders += 1
        try:
            entries = list(os.scandir(folder))
        except OSError:
            denied += 1
            continue
        for e in entries:
            try:
                if e.is_dir(follow_symlinks=False):
                    low = e.name.lower()
                    if not (e.name.startswith(".") or low in _JUNK or low.endswith(_BUNDLES)
                            or (folder == root and e.path in tops)):
                        stack.append(Path(e.path))
                    continue
                if not e.is_file() or e.name.startswith((".", "~$")):
                    continue
            except OSError:
                continue
            p = Path(e.path)
            if p in seen or not fits(p):
                continue
            if inside:
                if p.suffix.lower() not in _TEXT | set(_ZIPPED) | {".pdf"}:
                    closed += p.suffix.lower() in _CLOSED
                    continue
                if time.monotonic() > end:
                    late = True
                    break
                part: list = []
                text = text_of(p, part)
                if text is None:
                    unread += 1
                    continue
                if not all(w in norm(text) for w in inside):
                    cut += part
                    continue
            keep(p)
    if late:
        out.unseen.append(f"time ran out after {out.folders} folders")
    if denied:
        out.unseen.append(f"{denied} folders are closed to me")
    if unread:
        out.unseen.append(f"{unread} documents could not be read (too big, scanned or locked)")
    if closed:
        out.unseen.append(f"{closed} pictures and files of kinds I cannot read inside (.doc, .pages, "
                          ".jpg and the like)")
    if cut:
        out.unseen.append(f"of {len(cut)} long PDFs only the first {_PAGES} pages")
    whole = norm(name)

    def rank(item):
        p, when = item
        stem = norm(p.stem)
        return (0 if whole and stem in (whole, norm(Path(name).stem)) else 1, -when)
    out.total = len(seen)
    out.files = [p for p, _w in sorted(seen.items(), key=rank)][:limit]
    return out
