"""Business-ops playbooks: plan, calendar, leads, outreach drafts, verify.

"Run my business" cannot be one tool call. These are the reusable operator
playbooks the orchestrator delegates to sub-agents: each produces a real,
verified file under ~/JarvisWork/<business-slug>/. Outreach is DRAFTS ONLY
— sending is approval-gated in core.orchestrator and never happens here.
"""
from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from actions.work_product import work_dir, _slug, _unique, _write_verified


def _pack_dir(topic: str) -> Path:
    d = work_dir() / _slug(topic)
    d.mkdir(parents=True, exist_ok=True)
    return d


def _csv(rows: list[list]) -> bytes:
    buf = io.StringIO()
    csv.writer(buf).writerows(rows)
    return buf.getvalue().encode("utf-8")


def _plan_md(topic: str, goal: str, body: str = "") -> str:
    return f"""# Business Plan — {topic.title()}

_Created: {datetime.now().strftime('%Y-%m-%d')} · Goal: {goal or topic}_

## 1. Offer
- What we sell: {topic}
- Who it is for: (fill from research step — target customer)
- Why they buy: outcome, not features (orders / revenue / less headache)
- Price anchor: (from pricing research; test one clear package first)

## 2. Market & competitors
- Direct competitors: (from research step)
- Our angle: faster, clearer, Bangla+English support, proof-first

## 3. Acquisition (first 30 days)
- Content: daily short posts/reels (see content calendar)
- Outreach: lead list + drafts prepared (send only after approval)
- Ads: draft campaign only; publish/spend needs explicit approval

## 4. Operations
- Lead tracking: lead-list.csv (status column updated daily)
- Follow-up: day 1 / day 3 / day 7 touches, tracked in the same sheet
- Delivery checklist per client; weekly review of numbers

## 5. Numbers to watch
- Leads/day, reply rate, calls booked, close rate, revenue, ad spend
- Kill rule: channel with zero replies in 7 days gets replaced

## Research findings (from researcher sub-agents)
{body.strip() or "(research step output pending)"}

## 6. Risks & approval gates
- No publishing, spending, or sending outreach without user approval
- No fabricated proof/stats — real screenshots and numbers only
"""


def _calendar_rows(topic: str, days: int) -> list[list]:
    themes = ["problem hook", "before/after proof", "how-to tip",
              "myth vs fact", "client question answered",
              "behind the scenes", "offer reminder"]
    rows = [["day", "date", "theme", "hook", "format", "cta", "status"]]
    start = datetime.now()
    for i in range(1, days + 1):
        theme = themes[(i - 1) % len(themes)]
        rows.append([i, (start + timedelta(days=i - 1)).strftime("%Y-%m-%d"),
                     theme, f"{topic}: {theme} #{i}",
                     "reel" if i % 2 else "post",
                     "message us / comment", "draft"])
    return rows


def _lead_rows(topic: str) -> list[list]:
    return [["name", "business", "niche", "contact", "source", "status",
             "last_touch", "next_follow_up", "notes"],
            ["(example) Rahim Store", "Rahim Store", topic, "",
             "Facebook page", "new", "", "", "replace with real leads"],
            ["", "", topic, "", "", "new", "", "", ""]]


def _drafts_md(topic: str) -> str:
    return f"""# Outreach Drafts — {topic.title()}  (DRAFTS ONLY — NOT SENT)

> Sending needs explicit user approval. Personalise [name]/[business]
> per lead before any send.

## Short DM (Bangla)
আসসালামু আলাইকুম [name] ভাই, [business]-এর জন্য {topic} নিয়ে একটা
ছোট আইডিয়া আছে — ২ মিনিটে দেখিয়ে দিতে পারি কীভাবে অর্ডার বাড়ানো যায়।
সময় হলে বলবেন, আমি নিজে বুঝিয়ে দেব।

## Short DM (English)
Hi [name], I help businesses like [business] grow with {topic}.
I made a quick idea for your page — want me to share it here?

## Follow-up (day 3)
আগের মেসেজটা দেখেছেন কিনা জানতে চাইলাম — আইডিয়াটা এখনো রেডি আছে,
চাইলে আজই পাঠিয়ে দিই।

## Follow-up (day 7, last)
শেষবার জানাচ্ছি — দরকার হলে যেকোনো সময় মেসেজ দিলেই হবে। ধন্যবাদ।
"""


def business_ops(parameters: dict | None = None, response: Any = None,
                 player: Any = None, session_memory: Any = None) -> str:
    params = parameters or {}
    action = str(params.get("action") or "plan").lower().strip()
    topic = str(params.get("topic") or "business").strip()
    goal = str(params.get("goal") or "")
    pack = _pack_dir(topic)

    if action == "plan":
        path = _unique(pack / "business-plan.md")
        return _write_verified(path, _plan_md(topic, goal, str(params.get("body") or "")).encode())
    if action == "content_calendar":
        try:
            days = max(1, min(90, int(params.get("days") or 30)))
        except (TypeError, ValueError):
            days = 30
        path = _unique(pack / "content-calendar.csv")
        return _write_verified(path, _csv(_calendar_rows(topic, days)))
    if action == "lead_list":
        path = _unique(pack / "lead-list.csv")
        return _write_verified(path, _csv(_lead_rows(topic)))
    if action == "outreach_drafts":
        path = _unique(pack / "outreach-drafts.md")
        return _write_verified(path, _drafts_md(topic).encode())
    if action == "verify_pack":
        files = [p for p in sorted(pack.iterdir())
                 if p.is_file() and p.stat().st_size > 0]
        if not files:
            return f"FAILED: business pack {pack} is empty"
        listing = ", ".join(f"{p.name} ({p.stat().st_size}B)" for p in files)
        return f"Verified: {len(files)} deliverable(s) in {pack}: {listing}"
    return (f"business_ops: unknown action {action!r} "
            "(plan|content_calendar|lead_list|outreach_drafts|verify_pack)")


TOOL = {
    "name": "business_ops",
    "description": (
        "Business operator playbooks producing verified files under "
        "~/JarvisWork/<topic>/: action=plan (business plan), "
        "content_calendar (30-day CSV), lead_list (lead tracker CSV), "
        "outreach_drafts (Bangla+English DM drafts — NEVER sent here), "
        "verify_pack (check deliverables exist). Use inside agent plans "
        "for business/client/marketing goals."
    ),
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "action": {"type": "STRING",
                       "description": "plan|content_calendar|lead_list|"
                                      "outreach_drafts|verify_pack"},
            "topic": {"type": "STRING", "description": "Business/topic name"},
            "goal": {"type": "STRING", "description": "Original user goal"},
            "days": {"type": "INTEGER", "description": "Calendar days"},
        },
        "required": ["action", "topic"],
    },
    "handler": business_ops,
}
