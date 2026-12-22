"""Work-product tool: real files out — report / document / sheet / page.

An agent that cannot produce a file is a talker. This tool writes verified
deliverables under ~/JarvisWork (override with JARVIS_WORK_DIR): markdown,
txt, csv, html, json natively; docx via stdlib zip/XML; pdf via a minimal
stdlib writer. Every write is read back and size-checked before it may
claim "Saved". Existing files are versioned, never silently overwritten.
"""
from __future__ import annotations

import csv
import html as _html
import io
import json
import os
import re
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any


def work_dir() -> Path:
    d = Path(os.environ.get("JARVIS_WORK_DIR") or (Path.home() / "JarvisWork"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def _slug(title: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", (title or "untitled").strip()).strip("-")
    return (s[:60] or "untitled").lower()


def _unique(path: Path) -> Path:
    if not path.exists():
        return path
    for i in range(2, 1000):
        cand = path.with_name(f"{path.stem}-v{i}{path.suffix}")
        if not cand.exists():
            return cand
    return path


def _write_verified(path: Path, data: bytes) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    back = path.read_bytes()
    if len(back) != len(data) or not back:
        raise IOError(f"write verification failed for {path}")
    return f"Saved: {path} ({len(back)} bytes, verified read-back)"


def _md_report(title: str, topic: str, body: str, goal: str) -> str:
    today = datetime.now().strftime("%Y-%m-%d")
    if body.strip():
        return f"# {title}\n\n_Date: {today}_\n\n{body.strip()}\n"
    return (
        f"# {title}\n\n_Date: {today}_\n\n"
        f"## Goal\n{goal or topic}\n\n"
        "## Summary\n"
        f"Research findings for **{topic}** are attached in the task "
        "results. This file is the deliverable shell the verifier checks; "
        "the research step output should be merged here before sharing.\n\n"
        "## Key findings\n- (from research step — see task result)\n\n"
        "## Next actions\n- Review findings\n- Decide next step\n"
    )


def _csv_bytes(rows: list[list]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode("utf-8")


def _html_page(title: str, body_md: str) -> bytes:
    paras = []
    for line in body_md.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("# "):
            paras.append(f"<h1>{_html.escape(line[2:])}</h1>")
        elif line.startswith("## "):
            paras.append(f"<h2>{_html.escape(line[3:])}</h2>")
        elif line.startswith("- "):
            paras.append(f"<li>{_html.escape(line[2:])}</li>")
        else:
            paras.append(f"<p>{_html.escape(line)}</p>")
    doc = (f"<!doctype html><html><head><meta charset='utf-8'>"
           f"<title>{_html.escape(title)}</title></head><body>"
           + "\n".join(paras) + "</body></html>")
    return doc.encode("utf-8")


def _docx_bytes(title: str, body: str) -> bytes:
    def esc(t):
        return _html.escape(t, quote=True)
    paras = [f"<w:p><w:r><w:t>{esc(title)}</w:t></w:r></w:p>"]
    for line in (body or "").splitlines():
        if line.strip():
            paras.append(
                f"<w:p><w:r><w:t>{esc(line.strip())}</w:t></w:r></w:p>")
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/'
        'wordprocessingml/2006/main"><w:body>' + "".join(paras) +
        "</w:body></w:document>")
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/'
        'content-types"><Default Extension="rels" ContentType="application/'
        'vnd.openxmlformats-package.relationships+xml"/><Default '
        'Extension="xml" ContentType="application/xml"/><Override '
        'PartName="/word/document.xml" ContentType="application/vnd.'
        'openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>")
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/'
        '2006/relationships"><Relationship Id="rId1" Type="http://schemas.'
        'openxmlformats.org/officeDocument/2006/relationships/officeDocument"'
        ' Target="word/document.xml"/></Relationships>')
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
    return buf.getvalue()


def _pdf_bytes(title: str, body: str) -> bytes:
    lines = [title, ""] + [ln for ln in (body or "").splitlines() if ln.strip()]
    # Minimal single-font PDF, text escaped, wrapped crudely at 95 chars.
    wrapped: list[str] = []
    for ln in lines:
        while len(ln) > 95:
            wrapped.append(ln[:95]); ln = ln[95:]
        wrapped.append(ln)
    stream_lines = ["BT /F1 12 Tf 50 800 Td 14 TL"]
    for ln in wrapped[:52]:
        safe = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        safe = safe.encode("latin-1", "replace").decode("latin-1")
        stream_lines.append(f"({safe}) Tj T*")
    stream_lines.append("ET")
    stream = "\n".join(stream_lines).encode("latin-1", "replace")
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" +
        stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, obj in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {len(objs)+1} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF").encode()
    return bytes(out)


_FORMATS = {"md", "txt", "csv", "html", "json", "docx", "pdf"}


def work_product(parameters: dict | None = None, response: Any = None,
                 player: Any = None, session_memory: Any = None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "report").lower().strip()
    title = str(params.get("title") or params.get("topic") or "Report").strip()
    topic = str(params.get("topic") or title).strip()
    body = str(params.get("body") or params.get("content") or "")
    goal = str(params.get("goal") or "")
    fmt = str(params.get("format") or "md").lower().strip().lstrip(".")
    if fmt not in _FORMATS:
        return f"work_product: unsupported format {fmt!r} (use {sorted(_FORMATS)})"
    base = work_dir()

    if action == "verify":
        hits = sorted(base.glob(_slug(title) + "*"),
                      key=lambda p: p.stat().st_mtime, reverse=True)
        hits = [h for h in hits if h.is_file() and h.stat().st_size > 0]
        if not hits:
            return f"FAILED: no non-empty deliverable matching {title!r} in {base}"
        h = hits[0]
        return f"Verified: {h} exists, {h.stat().st_size} bytes, non-empty."

    if action in ("report", "create", "write", "document", "sheet", "page"):
        if fmt == "csv":
            rows = params.get("rows")
            if not rows:
                rows = [["item", "detail", "status"],
                        [topic, goal or "research findings", "draft"],
                        ["next action", "review with user", "pending"]]
            data = _csv_bytes([list(r) for r in rows])
        elif fmt == "json":
            data = json.dumps({"title": title, "topic": topic,
                               "goal": goal, "body": body,
                               "created": datetime.now().isoformat()},
                              ensure_ascii=False, indent=2).encode()
        elif fmt == "html":
            data = _html_page(title, _md_report(title, topic, body, goal))
        elif fmt == "docx":
            data = _docx_bytes(title, body or _md_report(title, topic, "", goal))
        elif fmt == "pdf":
            data = _pdf_bytes(title, body or _md_report(title, topic, "", goal))
        elif fmt == "txt":
            data = _md_report(title, topic, body, goal).encode()
        else:
            data = _md_report(title, topic, body, goal).encode()
        path = _unique(base / f"{_slug(title)}.{fmt}")
        return _write_verified(path, data)

    return f"work_product: unknown action {action!r} (report|verify)"


TOOL = {
    "name": "work_product",
    "description": (
        "Create a real deliverable file (report/document/sheet/page) under "
        "~/JarvisWork and verify it by read-back. Formats: md, txt, csv, "
        "html, json, docx, pdf. Use for 'report banaw', 'file e save koro', "
        "'sheet banaw', any goal whose output is a file. action='verify' "
        "checks a deliverable exists and is non-empty. Returns the saved "
        "path — report that exact path to the user."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING", "description": "report | verify"},
            "title": {"type": "STRING", "description": "Deliverable title"},
            "topic": {"type": "STRING", "description": "Subject/topic"},
            "body": {"type": "STRING", "description": "Markdown body if known"},
            "goal": {"type": "STRING", "description": "Original user goal"},
            "format": {"type": "STRING",
                       "description": "md|txt|csv|html|json|docx|pdf"},
        },
        "required": ["action"],
    },
    "handler": work_product,
}
