"""Skydive-style in-page multi-step workflows (advance-next round).

Skydive demo pattern: voice -> Figma mood board, YouTube analytics ->
Google Sheets, CapCut edit, website build. Jarvis had generic autopilot
improvisation for these: one model decision per step, no playbook, no
per-step verify, stall on first surprise.

This module is the playbook layer, in code: parse a workflow goal
(Banglish/Bengali/English/garbled) into a deterministic step plan where
every step carries its verify rule and its recovery alternative. Pure
functions, no network/model, so the billion-assertion harness can trace
every case to real code.

Step shape matches worker plan steps: id/verb/tool/args/deps/verify.
Tools named are existing catalogue tools (browser_control,
browser_autopilot, work_product, data_ops, speak). Approval-gated
endings (publish/export-send/share) become a speak checkpoint, never
an executed step.
"""
from __future__ import annotations

import re

_WORKFLOWS = (
    ("sheets_data", ("google sheet", "sheets e", "sheet e data",
                     "analytics sheet", "sheet e bosao", "sheet e tul",
                     "স্প্রেডশিট", "শিটে")),
    ("figma_moodboard", ("figma", "mood board", "moodboard", "মুড বোর্ড")),
    ("capcut_edit", ("capcut", "video edit", "ভিডিও এডিট", "edit koro video")),
    ("form_fill", ("form fill", "form puron", "form ta fill",
                   "ফর্ম পূরণ", "form e bosao")),
    ("table_extract", ("table theke", "table extract", "data tul",
                       "টেবিল থেকে", "list banaw page theke")),
    ("analytics_report", ("analytics report", "channel analytics",
                          "youtube analytics", "অ্যানালিটিক্স")),
)

_GATED_END = re.compile(
    r"\b(publish|share koro|send koro|pathao|live koro|post koro)\b"
    r"(?![^.,;]{0,20}\bna\b)", re.I)


def classify_workflow(goal: str) -> str | None:
    low = (goal or "").lower()
    if not low.strip():
        return None
    # Typing INTO a chat about figma/sheets is not the workflow.
    if re.search(r"(chatgpt|gemini|whatsapp)[^.]{0,50}(likhe|type|লিখে)",
                 low):
        return None
    for name, keys in _WORKFLOWS:
        if any(k in low for k in keys):
            return name
    return None


def rows_to_tsv(rows: list[list]) -> str:
    """Sheets-ready TSV: tabs/newlines inside cells escaped by quoting
    rule Sheets understands (double-quote wrap, quotes doubled)."""
    out = []
    for row in rows or []:
        cells = []
        for c in row:
            s = "" if c is None else str(c)
            if any(ch in s for ch in "\t\n\""):
                s = '"' + s.replace('"', '""') + '"'
            cells.append(s)
        out.append("\t".join(cells))
    return "\n".join(out)


def verify_grid(expected: list[list], actual: list[list]) -> dict:
    """Cell-by-cell grid verify. Numeric strings compare numerically
    (Sheets reformats 5.00 -> 5), currency symbols ignored ONLY when
    both sides carry the same currency marker (24-bag lesson)."""
    mismatches = []
    for r, row in enumerate(expected or []):
        for c, exp in enumerate(row):
            act = ""
            if r < len(actual or []) and c < len(actual[r]):
                act = actual[r][c]
            if not _cell_match(str(exp), str(act)):
                mismatches.append({"row": r, "col": c,
                                   "expected": str(exp), "actual": str(act)})
    return {"ok": not mismatches, "mismatches": mismatches,
            "cells": sum(len(r) for r in (expected or []))}


def _cell_match(exp: str, act: str) -> bool:
    e, a = exp.strip(), act.strip()
    if e == a:
        return True
    e_cur = "$" if "$" in e else ("৳" if "৳" in e or "tk" in e.lower() else "")
    a_cur = "$" if "$" in a else ("৳" if "৳" in a or "tk" in a.lower() else "")
    if e_cur != a_cur:
        return False
    try:
        return abs(float(re.sub(r"[^0-9.\-]", "", e)) -
                   float(re.sub(r"[^0-9.\-]", "", a))) < 0.005
    except ValueError:
        return e.lower() == a.lower()


def _step(sid, verb, tool, args, deps, verify, recovery):
    return {"id": sid, "verb": verb[:80], "tool": tool, "args": args,
            "deps": list(deps), "verify": verify, "recovery": recovery,
            "timeout_s": 1900 if tool == "browser_autopilot" else 60}


def workflow_plan(goal: str, rows: list[list] | None = None,
                  fields: dict | None = None) -> list[dict] | None:
    """Deterministic playbook plan, or None if not an in-page workflow.
    Every step: verify + recovery. Gated ending -> approval speak step,
    gated action itself is NEVER a step."""
    kind = classify_workflow(goal)
    if not kind:
        return None
    steps: list[dict] = []
    nid = [0]

    def add(verb, tool, args, deps=(), verify=None, recovery=""):
        nid[0] += 1
        steps.append(_step(nid[0], verb, tool, args, deps,
                           verify or {"kind": "result_not_empty"}, recovery))
        return nid[0]

    if kind == "sheets_data":
        tsv = rows_to_tsv(rows) if rows else ""
        open_id = add("open Google Sheets (logged-in profile)",
                      "browser_control",
                      {"action": "open", "url": "https://sheets.google.com"},
                      verify={"kind": "result_contains", "text": "sheets"},
                      recovery="reuse already-open Sheets tab; never "
                               "incognito/login wall")
        new_id = add("create/open spreadsheet, name it from goal",
                     "browser_autopilot",
                     {"action": "run", "browser": "chrome",
                      "goal": f"Open a blank spreadsheet for: {goal}. "
                              "Rename it to the goal topic. Report title."},
                     deps=[open_id],
                     recovery="if blank template missing, use first "
                              "template and clear it")
        paste_id = add("paste data grid as TSV at A1",
                       "browser_autopilot",
                       {"action": "run", "browser": "chrome",
                        "goal": "Click cell A1, paste this TSV exactly, "
                                f"then read back the grid:\n{tsv}"},
                       deps=[new_id],
                       verify={"kind": "result_not_empty"},
                       recovery="paste failed -> type row by row with Tab/"
                                "Enter; verify each row")
        add("verify grid cells match expected",
            "data_ops",
            {"action": "verify_grid", "rows": rows or []},
            deps=[paste_id],
            verify={"kind": "result_contains", "text": "Verified"},
            recovery="mismatch cells -> re-paste only those cells, "
                     "re-verify; never claim done on mismatch")
    elif kind == "figma_moodboard":
        open_id = add("open Figma (logged-in profile)", "browser_control",
                      {"action": "open", "url": "https://www.figma.com"},
                      recovery="reuse open Figma tab; login wall = stop "
                               "and tell user, never type credentials")
        add("create frame + title + palette + reference placeholders",
            "browser_autopilot",
            {"action": "run", "browser": "chrome",
             "goal": f"Mood board for: {goal}. Create a frame, add a "
                     "title text, 5 colour swatch rectangles, and "
                     "labelled placeholder rectangles for references. "
                     "Report each element created."},
            deps=[open_id],
            recovery="canvas not DOM-readable -> keyboard shortcuts "
                     "(F frame, T text, R rectangle), screenshot verify")
        add("screenshot-verify mood board elements",
            "browser_autopilot",
            {"action": "run", "browser": "chrome",
             "goal": "Screenshot the frame; list visible title, "
                     "swatches, placeholders. Missing element = create "
                     "it, then re-check."},
            deps=[nid[0]],
            recovery="element missing -> create only the missing one")
    elif kind == "capcut_edit":
        add("open CapCut project", "browser_autopilot",
            {"action": "run", "browser": "chrome",
             "goal": f"Open CapCut for: {goal}. Report project/timeline "
                     "state before changing anything."},
            recovery="app not open -> open it; project missing -> stop "
                     "and ask which project, never edit wrong project")
        add("apply edit checklist (trim, captions, audio, export draft)",
            "browser_autopilot",
            {"action": "run", "browser": "chrome",
             "goal": "Apply in order: trim silences, auto captions, "
                     "normalise audio, add title. Verify timeline after "
                     "each. Export as DRAFT only."},
            deps=[nid[0]],
            recovery="step fails -> undo that step only, retry once, "
                     "then report exact failing step")
    elif kind == "form_fill":
        fill_id = add("fill every form field from supplied values",
                      "browser_autopilot",
                      {"action": "run", "browser": "chrome",
                       "goal": f"Fill the open form for: {goal}. Values: "
                               f"{fields or {}}. Fill known fields first; "
                               "read validation errors and fix them; "
                               "do NOT submit."},
                      recovery="field not found -> DOM snapshot, fuzzy "
                               "label match; validation error -> fix "
                               "value (currency/minimum) before Next")
        add("verify filled values read back", "browser_autopilot",
            {"action": "run", "browser": "chrome",
             "goal": "Read back every filled field value and list them. "
                     "Any empty required field = fill it now."},
            deps=[fill_id],
            recovery="mismatch -> refill only mismatched field")
    elif kind == "table_extract":
        ext_id = add("extract visible table/list from page",
                     "browser_autopilot",
                     {"action": "run", "browser": "chrome",
                      "goal": f"Extract the table/list for: {goal}. "
                              "Return rows as TSV, header first."},
                     recovery="table paginated -> next page until done "
                              "or 10 pages, note truncation honestly")
        add("clean + save extracted data as verified CSV", "data_ops",
            {"action": "clean_csv", "goal": goal}, deps=[ext_id],
            verify={"kind": "result_contains", "text": "Saved"},
            recovery="parse fails -> save raw TSV, report parse error")
    else:  # analytics_report
        src_id = add("read analytics from source page",
                     "browser_autopilot",
                     {"action": "run", "browser": "chrome",
                      "goal": f"Read analytics numbers for: {goal}. "
                              "Return metric/value rows exactly as shown, "
                              "no invented numbers."},
                     recovery="metric missing -> mark 'not shown', "
                              "never fabricate")
        add("build analytics sheet + summary", "data_ops",
            {"action": "analytics_pack", "goal": goal}, deps=[src_id],
            verify={"kind": "result_contains", "text": "Saved"},
            recovery="no rows -> honest FAILED, no fake sheet")

    if _GATED_END.search(goal or ""):
        add("APPROVAL NEEDED before publish/share/send", "speak",
            {"text": "Prepared everything. Publish/share/send korar age "
                     "tomar explicit approval lagbe — 'approve koro' bolo."},
            deps=[nid[0]] if steps else [],
            verify=None, recovery="")
        steps[-1]["approval"] = "publish/share/send"
    return steps
