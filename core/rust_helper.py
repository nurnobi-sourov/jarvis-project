"""Optional Rust helper (rust/jarvis_fast) with pure-Python fallback.

Where Rust genuinely helps Jarvis: scanning large local file trees and
logs (agent file search, "ei project e X kothay ache"). Where it does
not: Gemini Live/planner latency, web search, browser page loads — those
are network/model waits, identical in any language. So Jarvis stays
Python; this one hot path can use a small Rust binary IF the user builds
it (scripts/build_rust_helper.sh). Absent binary -> Python fallback,
same results, slower on huge trees. Nothing breaks either way.
"""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

_BASE = Path(__file__).resolve().parent.parent
_CANDIDATES = (
    _BASE / "rust" / "jarvis_fast" / "target" / "release" / "jarvis_fast",
    _BASE / "bin" / "jarvis_fast",
)
_SKIP = {".git", "node_modules", "__pycache__", ".venv", "venv", "target"}
_MAX_BYTES = 4 * 1024 * 1024


def helper_path() -> Path | None:
    env = os.environ.get("JARVIS_FAST_BIN")
    if env and Path(env).is_file():
        return Path(env)
    for c in _CANDIDATES:
        if c.is_file():
            return c
    return None


def _scan_python(root: Path, query: str, max_results: int) -> list[str]:
    q = query.lower()
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(
            d for d in dirnames if d not in _SKIP and not d.startswith("."))
        for fn in sorted(filenames):
            if len(out) >= max_results:
                return out
            path = Path(dirpath) / fn
            if q in fn.lower():
                out.append(f"{path}\t0\t(filename match)")
                if len(out) >= max_results:
                    return out
            try:
                if path.stat().st_size > _MAX_BYTES:
                    continue
                data = path.read_bytes()
            except OSError:
                continue
            if b"\x00" in data[:1024]:
                continue
            for i, line in enumerate(
                    data.decode("utf-8", "replace").splitlines(), 1):
                if q in line.lower():
                    out.append(f"{path}\t{i}\t{line.strip()[:200]}")
                    break
    return out


def scan_files(root: str, query: str, max_results: int = 50) -> list[str]:
    """Find files under `root` whose name/content contains `query`.
    Returns 'path<TAB>line_no<TAB>line' rows (Rust if built, else Python)."""
    max_results = max(1, min(500, int(max_results or 50)))
    if not query.strip():
        return []
    binary = helper_path()
    if binary is not None:
        try:
            r = subprocess.run(
                [str(binary), "scan", root, query, str(max_results)],
                capture_output=True, text=True, timeout=30)
            if r.returncode == 0:
                return [ln for ln in r.stdout.splitlines() if ln.strip()]
        except Exception:
            pass  # fall through to Python — helper must never break Jarvis
    return _scan_python(Path(root), query, max_results)
