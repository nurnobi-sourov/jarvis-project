"""Mac file/code operations (own-judgment round).

Find files, organize a folder by type, zip, code search, git summary,
recent files. Safety: NEVER deletes; organize only moves into typed
subfolders with collision-safe names and read-back verification;
paths confined to the user's home; git is read-only summary.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import zipfile
from pathlib import Path
from typing import Any

_CATEGORIES = {
    "Images": {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".heic"},
    "Videos": {".mp4", ".mov", ".mkv", ".webm"},
    "Documents": {".pdf", ".docx", ".doc", ".xlsx", ".pptx", ".txt", ".md", ".csv"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Code": {".py", ".js", ".ts", ".tsx", ".html", ".css", ".json"},
    "Audio": {".mp3", ".wav", ".m4a"},
    "Installers": {".dmg", ".pkg", ".apk"},
}


def _home() -> Path:
    return Path.home()


def _safe(path: str | Path) -> Path | None:
    try:
        p = Path(path).expanduser().resolve()
        return p if str(p).startswith(str(_home().resolve())) else None
    except Exception:
        return None


def categorize(name: str) -> str:
    ext = Path(name).suffix.lower()
    for cat, exts in _CATEGORIES.items():
        if ext in exts:
            return cat
    return "Others"


def organize_plan(folder: Path) -> list[tuple[Path, Path]]:
    """(src, dest) moves; dest collision gets ' (2)' suffix, never overwrite."""
    moves, taken = [], set()
    for src in sorted(folder.iterdir()):
        if not src.is_file() or src.name.startswith("."):
            continue
        dest_dir = folder / categorize(src.name)
        dest = dest_dir / src.name
        n = 2
        while dest.exists() or str(dest) in taken:
            dest = dest_dir / f"{src.stem} ({n}){src.suffix}"
            n += 1
        taken.add(str(dest))
        moves.append((src, dest))
    return moves


def find_files(query: str, roots: list[Path] | None = None,
               limit: int = 30) -> list[Path]:
    q = (query or "").lower().strip()
    if not q:
        return []
    roots = roots or [_home() / d for d in
                      ("Downloads", "Desktop", "Documents")]
    hits = []
    for root in roots:
        if not root.exists():
            continue
        for dirpath, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith(".")
                       and d not in ("node_modules", "__pycache__")]
            if Path(dirpath).relative_to(root).parts.__len__() > 4:
                dirs[:] = []
            for f in files:
                if q in f.lower():
                    hits.append(Path(dirpath) / f)
                    if len(hits) >= limit:
                        return hits
    return hits


def mac_ops(parameters: dict | None = None, response: Any = None,
            player: Any = None, session_memory: Any = None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "").lower().strip()
    goal = str(p.get("goal") or "")
    if action == "organize":
        folder = _safe(_home() / str(p.get("folder") or "Downloads"))
        if not folder or not folder.is_dir():
            return f"FAILED: folder not found under home: {p.get('folder')}"
        moves = organize_plan(folder)
        if not moves:
            return f"Verified: {folder.name} already organized, 0 files to move."
        done = []
        for src, dest in moves:
            dest.parent.mkdir(exist_ok=True)
            shutil.move(str(src), str(dest))
            if dest.exists() and not src.exists():
                done.append(dest)
        if len(done) != len(moves):
            return (f"FAILED: moved {len(done)}/{len(moves)} in "
                    f"{folder.name}; nothing deleted.")
        cats = {}
        for d in done:
            cats[d.parent.name] = cats.get(d.parent.name, 0) + 1
        return (f"Verified: organized {len(done)} files in {folder.name} "
                f"-> {cats}. Nothing deleted.")
    if action == "find_files":
        hits = find_files(str(p.get("query") or goal))
        if not hits:
            return "FAILED: no matching file found in Downloads/Desktop/Documents."
        lines = "\n".join(str(h) for h in hits[:15])
        return f"Verified: found {len(hits)} file(s):\n{lines}"
    if action == "recent_files":
        files = []
        for d in ("Downloads", "Desktop", "Documents"):
            root = _home() / d
            if root.exists():
                files += [f for f in root.iterdir() if f.is_file()]
        files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        if not files:
            return "FAILED: no recent files found."
        return ("Verified: recent files:\n"
                + "\n".join(str(f) for f in files[:15]))
    if action == "zip":
        m = re.search(r"([\w\- ]+?)(?:\s+folder)?\s+zip", goal.lower())
        name = (m.group(1).strip() if m else str(p.get("folder") or ""))
        src = _safe(_home() / name) if name else None
        if not src or not src.exists():
            return "FAILED: tell me which folder under home to zip."
        out = src.with_suffix(".zip")
        n = 2
        while out.exists():
            out = src.parent / f"{src.name} ({n}).zip"
            n += 1
        count = 0
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for f in src.rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(src.parent))
                    count += 1
        if not out.exists() or out.stat().st_size == 0:
            return "FAILED: zip not created."
        return f"Verified: zipped {count} files -> {out} ({out.stat().st_size} bytes)."
    if action == "code_search":
        q = re.sub(r".*?(search|khujo|grep)\s*", "", goal.lower()).strip()
        q = q or str(p.get("query") or "")
        if not q:
            return "FAILED: what text should I search in code?"
        hits = []
        for root in (_home() / "Documents", _home() / "Desktop"):
            if not root.exists():
                continue
            for dirpath, dirs, files in os.walk(root):
                dirs[:] = [d for d in dirs if d not in
                           ("node_modules", ".git", "__pycache__")]
                for f in files:
                    if Path(f).suffix.lower() in _CATEGORIES["Code"]:
                        fp = Path(dirpath) / f
                        try:
                            if q.lower() in fp.read_text(
                                    errors="ignore").lower():
                                hits.append(str(fp))
                        except Exception:
                            pass
                if len(hits) >= 20:
                    break
        if not hits:
            return f"FAILED: '{q}' not found in code under Documents/Desktop."
        return f"Verified: '{q}' in {len(hits)} file(s):\n" + "\n".join(hits[:15])
    if action == "git_summary":
        repo = _safe(p.get("path") or _home() / "Documents")
        if not repo:
            return "FAILED: path outside home."
        try:
            out = subprocess.run(
                ["git", "-C", str(repo), "status", "--short", "--branch"],
                capture_output=True, text=True, timeout=15)
        except Exception as e:
            return f"FAILED: git summary error {e}"
        if out.returncode != 0:
            return "FAILED: not a git repo (or git unavailable) there."
        lines = out.stdout.strip().splitlines()
        changed = max(0, len(lines) - 1)
        return (f"Verified: git {lines[0] if lines else ''} "
                f"changed_files={changed}. Read-only, nothing pushed.")
    return f"mac_ops: unknown action {action!r}"


TOOL = {
    "name": "mac_ops",
    "description": ("Mac file/code ops: find_files, organize Downloads/"
                    "Desktop by type (never deletes), zip a folder, "
                    "code_search, git_summary (read-only), recent_files. "
                    "Verified read-back on every action."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description":
                   "organize|find_files|recent_files|zip|code_search|git_summary"},
        "folder": {"type": "STRING", "description": "Downloads|Desktop"},
        "query": {"type": "STRING", "description": "Search text"},
        "goal": {"type": "STRING", "description": "Original goal"}},
        "required": ["action"]},
    "handler": mac_ops,
}
