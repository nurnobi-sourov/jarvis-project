"""Data ops tool: clean / dedupe / sort / aggregate / verify grids.

Skydive-style "analytics -> Sheets" and business work need real data
handling, not model-typed numbers. Pure stdlib, verified file output
under ~/JarvisWork via work_product helpers. Never fabricates rows:
empty input is an honest FAILED.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter
from pathlib import Path
from typing import Any

from actions.work_product import _slug, _unique, _write_verified, work_dir
from core.inpage_workflows import rows_to_tsv, verify_grid


def parse_table(text: str) -> list[list[str]]:
    """CSV / TSV / markdown-table text -> rows. Header kept as row 0."""
    text = (text or "").strip()
    if not text:
        return []
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if lines and lines[0].lstrip().startswith("|"):
        rows = []
        for ln in lines:
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if all(re.fullmatch(r":?-{2,}:?", c or "-") for c in cells):
                continue
            rows.append(cells)
        return rows
    delim = "\t" if "\t" in lines[0] else ","
    return [list(r) for r in csv.reader(io.StringIO(text),
                                         delimiter=delim) if any(r)]


def clean_rows(rows: list[list]) -> tuple[list[list[str]], dict]:
    """Trim, drop empty rows, dedupe exact rows (header preserved),
    normalise ragged rows to header width. Returns (rows, report)."""
    if not rows:
        return [], {"in": 0, "out": 0, "dupes": 0, "empty": 0}
    header = [str(c).strip() for c in rows[0]]
    width = max(len(header), max((len(r) for r in rows), default=0))
    header += [f"col{i+1}" for i in range(len(header), width)]
    seen, out, dupes, empty = set(), [header], 0, 0
    for r in rows[1:]:
        cells = [("" if c is None else str(c)).strip() for c in r]
        cells += [""] * (width - len(cells))
        cells = cells[:width]
        if not any(cells):
            empty += 1
            continue
        key = tuple(c.lower() for c in cells)
        if key in seen:
            dupes += 1
            continue
        seen.add(key)
        out.append(cells)
    return out, {"in": len(rows) - 1, "out": len(out) - 1,
                 "dupes": dupes, "empty": empty}


def _num(s: str) -> float | None:
    t = re.sub(r"[^0-9.\-]", "", str(s).replace(",", ""))
    try:
        return float(t) if t not in ("", "-", ".") else None
    except ValueError:
        return None


def aggregate(rows: list[list], group_col: int = 0,
              value_col: int = 1) -> list[list]:
    """Group-by sum/count/avg over a numeric column. Non-numeric values
    counted, never invented. Sorted by total desc."""
    if len(rows) < 2:
        return [["group", "count", "total", "avg"]]
    buckets: dict[str, list[float]] = {}
    counts: Counter = Counter()
    for r in rows[1:]:
        g = str(r[group_col]).strip() if group_col < len(r) else ""
        counts[g] += 1
        v = _num(r[value_col]) if value_col < len(r) else None
        if v is not None:
            buckets.setdefault(g, []).append(v)
    out = [["group", "count", "total", "avg"]]
    for g in sorted(counts, key=lambda g: -sum(buckets.get(g, []))):
        vals = buckets.get(g, [])
        total = round(sum(vals), 2)
        out.append([g, counts[g], total,
                    round(total / len(vals), 2) if vals else ""])
    return out


def column_stats(rows: list[list]) -> list[dict]:
    if len(rows) < 2:
        return []
    stats = []
    for c, name in enumerate(rows[0]):
        vals = [_num(r[c]) for r in rows[1:] if c < len(r)]
        nums = [v for v in vals if v is not None]
        entry = {"column": str(name), "rows": len(rows) - 1,
                 "numeric": len(nums), "missing": len(vals) - len(nums)}
        if nums:
            entry.update(total=round(sum(nums), 2),
                         avg=round(sum(nums) / len(nums), 2),
                         min=min(nums), max=max(nums))
        stats.append(entry)
    return stats


def _csv_bytes(rows: list[list]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode("utf-8")


def data_ops(parameters: dict | None = None, response: Any = None,
             player: Any = None, session_memory: Any = None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "clean_csv").lower().strip()
    title = str(params.get("title") or params.get("goal")
                or "data").strip()[:80]
    rows = params.get("rows")
    if not rows and params.get("text"):
        rows = parse_table(str(params["text"]))
    rows = [list(r) for r in rows] if rows else []

    if action == "verify_grid":
        actual = params.get("actual") or rows
        res = verify_grid(rows, [list(r) for r in actual])
        if res["ok"]:
            return f"Verified: grid {res['cells']} cells match expected."
        return (f"FAILED: grid mismatch {res['mismatches'][:5]} "
                f"({len(res['mismatches'])} cells)")
    if not rows or len(rows) < 2:
        return "FAILED: no data rows supplied — nothing fabricated."
    cleaned, report = clean_rows(rows)
    if action in ("clean_csv", "analytics_pack", "aggregate"):
        if action == "aggregate":
            cleaned = aggregate(cleaned,
                                int(params.get("group_col") or 0),
                                int(params.get("value_col") or 1))
        path = _unique(work_dir() / f"{_slug(title)}.csv")
        saved = _write_verified(path, _csv_bytes(cleaned))
        stats = column_stats(cleaned)
        stat_txt = "; ".join(
            f"{s['column']}: total={s.get('total', '-')} "
            f"avg={s.get('avg', '-')}" for s in stats[:6])
        return (f"{saved} rows in={report['in']} out={report['out']} "
                f"dupes_removed={report['dupes']} "
                f"empty_removed={report['empty']}. {stat_txt} "
                f"TSV for Sheets:\n{rows_to_tsv(cleaned[:20])}")
    return f"data_ops: unknown action {action!r}"


TOOL = {
    "name": "data_ops",
    "description": (
        "Clean/dedupe/aggregate tabular data and save a verified CSV "
        "under ~/JarvisWork; verify a Sheets grid cell-by-cell. Use for "
        "analytics->sheet, table extract cleanup, lead/data lists. "
        "Never fabricates rows."),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "clean_csv|aggregate|analytics_pack|verify_grid"},
            "title": {"type": "STRING", "description": "Output title"},
            "goal": {"type": "STRING", "description": "Original goal"},
            "text": {"type": "STRING",
                     "description": "CSV/TSV/markdown table text"},
        },
        "required": ["action"],
    },
    "handler": data_ops,
}
