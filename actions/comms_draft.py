"""Email/calendar/doc drafting workflows (own-judgment round).

Drafts ONLY — never sends, never books, never publishes. Missing facts
become [PLACEHOLDER]s, never invented names/prices/dates. Output is a
verified file under ~/JarvisWork (read-back), Bangla+English where apt.
"""
from __future__ import annotations

import re
from typing import Any

from actions.work_product import _slug, _unique, _write_verified, work_dir


def _topic(goal: str) -> str:
    t = re.sub(r"\b(email|mail|draft|likho|lekho|banaw|banao|write|koro|"
               r"dao|please|jarvis|agenda|meeting|doc|document|outline|"
               r"followup|follow-up|message|ইমেইল|লেখো|বানাও)\b",
               " ", (goal or "").lower())
    t = re.sub(r"\s+", " ", t).strip(" -:,")
    return t or "[TOPIC]"


def build_draft(action: str, goal: str) -> str:
    topic = _topic(goal)
    if action == "email_draft":
        return (f"# Email draft — {topic}\n\n"
                f"To: [RECIPIENT]\nSubject: {topic}\n\n"
                f"Assalamu alaikum [NAME],\n\n"
                f"I am writing about {topic}. [KEY POINT 1]. "
                f"[KEY POINT 2 / what you need from them].\n\n"
                f"Please let me know a convenient time to discuss. "
                f"Thank you for your time.\n\n"
                f"Best regards,\n[YOUR NAME]\n[PHONE]\n\n"
                f"---\nBangla version:\n\n"
                f"আসসালামু আলাইকুম [NAME],\n\n{topic} নিয়ে লিখছি। "
                f"[মূল কথা ১]। [মূল কথা ২ / আপনার কাছে যা দরকার]।\n\n"
                f"সুবিধামতো সময় জানালে কৃতজ্ঞ থাকব। ধন্যবাদ।\n\n"
                f"[আপনার নাম]\n\n"
                f"NOTE: draft only — not sent. Fill [ ] placeholders first.\n")
    if action == "meeting_agenda":
        return (f"# Meeting agenda — {topic}\n\n"
                f"When: [DATE TIME]  Who: [ATTENDEES]\n\n"
                f"## Goal\nOne clear outcome for {topic}: [OUTCOME]\n\n"
                f"## Agenda\n1. Recap since last time (5 min)\n"
                f"2. Main discussion: {topic} (20 min)\n"
                f"3. Decisions needed: [DECISION 1], [DECISION 2] (10 min)\n"
                f"4. Action items + owners + deadlines (5 min)\n\n"
                f"## Before the meeting\n- [ ] Share [DOC/LINK] with attendees\n"
                f"- [ ] Confirm time with everyone\n\n"
                f"NOTE: draft only — no invite sent/booked.\n")
    if action == "doc_outline":
        return (f"# {topic.title()}\n\n"
                f"## 1. Background\nWhy this matters: [CONTEXT]\n\n"
                f"## 2. Goal\nWhat success looks like: [OUTCOME]\n\n"
                f"## 3. Plan\n- Step 1: [ ]\n- Step 2: [ ]\n- Step 3: [ ]\n\n"
                f"## 4. Cost / time\n[AMOUNT — fill real number, never guess]\n\n"
                f"## 5. Risks + fallback\n[RISK] -> [FALLBACK]\n\n"
                f"## 6. Next step\n[ONE clear next action + owner + date]\n")
    # followup_draft
    return (f"# Follow-up draft — {topic}\n\n"
            f"Assalamu alaikum [NAME], just following up on {topic}. "
            f"Did you get a chance to look at [DOC/LINK]? "
            f"Happy to answer any question — [YOUR NAME].\n\n"
            f"Bangla: আসসালামু আলাইকুম [NAME], {topic} নিয়ে একটু "
            f"খোঁজ নিচ্ছিলাম। [DOC/LINK] দেখার সুযোগ হয়েছে কি?\n\n"
            f"NOTE: draft only — not sent.\n")


def comms_draft(parameters: dict | None = None, response: Any = None,
                player: Any = None, session_memory: Any = None) -> str:
    p = parameters or {}
    action = str(p.get("action") or "email_draft").lower().strip()
    if action not in ("email_draft", "meeting_agenda", "doc_outline",
                      "followup_draft"):
        return f"comms_draft: unknown action {action!r}"
    goal = str(p.get("goal") or p.get("topic") or "")
    text = build_draft(action, goal)
    path = _unique(work_dir() / f"{_slug(action + '-' + _topic(goal))}.md")
    saved = _write_verified(path, text.encode("utf-8"))
    return (f"{saved} Draft only — nothing sent/booked. "
            f"Placeholders to fill: {text.count('[')}.\n\n{text[:600]}")


TOOL = {
    "name": "comms_draft",
    "description": ("Draft email / meeting agenda / doc outline / "
                    "follow-up as a verified file. NEVER sends or books; "
                    "missing facts are [PLACEHOLDER]s."),
    "parameters": {"type": "OBJECT", "properties": {
        "action": {"type": "STRING", "description":
                   "email_draft|meeting_agenda|doc_outline|followup_draft"},
        "goal": {"type": "STRING", "description": "Original goal"}},
        "required": ["action"]},
    "handler": comms_draft,
}
