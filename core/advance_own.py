"""Own-judgment advance round (2026-12-23): gaps beyond the user's list.

1. Screen-state recovery — login wall / captcha / cookie popup /
   permission / paywall / blank / error / crash dialog classified from
   page+screen text, each with a deterministic recovery playbook.
   Password/OTP/payment are NEVER entered; the playbook routes around
   (correct profile, direct URL, search tool) or stops honestly.
2. Barge-in — user interrupts mid-task: stop / pause / redirect /
   add-to-queue decided in code, so "thamo, age eta koro" works even
   while Jarvis is talking/working.
3. Long-task memory — goal, entities, last verified step, pending
   tail survive interruption; "ager kajta continue koro" resumes
   from the verified point, pronouns ("ota", "sheta") resolve.
4. New-capability routing — file/code ops and email/calendar/doc
   drafting parsed deterministically (Banglish/Bengali/English),
   brain-reflex fast, verify-before-done on every step.
Pure functions, no I/O except TaskMemory's optional JSON persistence.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

# ── 1. Screen-state recovery ────────────────────────────────────────────
_STATES = [
    ("captcha", ("captcha", "recaptcha", "i'm not a robot", "verify you are human",
                 "unusual traffic")),
    ("login_wall", ("sign in to continue", "log in to continue", "login required",
                    "please log in", "session expired", "you must log in",
                    "লগইন করুন")),
    ("otp_wall", ("verification code", "one-time code", "otp", "two-factor",
                  "2-step verification", "authenticator code")),
    ("paywall", ("subscribe to continue", "payment required", "upgrade to pro",
                 "billing", "card declined")),
    ("cookie_popup", ("we use cookies", "accept cookies", "cookie policy",
                      "accept all", "কুকি")),
    ("permission_dialog", ("allow notifications", "allow location",
                           "wants to access", "permission required",
                           "allow access to")),
    ("crash_dialog", ("quit unexpectedly", "has crashed", "not responding",
                      "force quit", "application error")),
    ("not_found", ("404", "page not found", "no results found",
                   "this page isn't available", "content isn't available")),
    ("blank", ("about:blank",)),
    ("error_page", ("something went wrong", "error occurred", "try again later",
                    "server error", "502", "503", "connection refused")),
]
_RECOVERY = {
    "captcha": ["stop_captcha_attempts", "use_web_search_tool",
                "open_direct_url_normal_profile", "report_honest_blocker"],
    "login_wall": ["check_correct_profile", "open_in_logged_in_profile",
                   "never_enter_password", "report_if_still_blocked"],
    "otp_wall": ["stop_for_user_code", "never_guess_code"],
    "paywall": ["stop_for_user_payment", "find_free_alternative",
                "draft_what_is_possible"],
    "cookie_popup": ["dismiss_accept_essential", "verify_content_visible",
                     "continue_original_task"],
    "permission_dialog": ["deny_unless_task_needs_it", "verify_content_visible",
                          "continue_original_task"],
    "crash_dialog": ["dismiss_dialog", "relaunch_app", "restore_session",
                     "resume_from_last_verified"],
    "not_found": ["correct_query_or_url", "retry_once_corrected",
                  "search_alternative_source"],
    "blank": ["reload_once", "open_direct_url", "verify_content"],
    "error_page": ["wait_and_reload_once", "alternative_source",
                   "resume_from_last_verified"],
    "ok": ["continue_original_task"],
}
_USER_ONLY = {"otp_wall", "paywall"}


def classify_screen(text: str, url: str = "") -> dict:
    t = f"{url} {text or ''}".lower()
    if not t.strip() or t.strip() in ("about:blank",):
        state = "blank"
    else:
        state = "ok"
        for name, needles in _STATES:
            if any(n in t for n in needles):
                state = name
                break
        # A page with real content + a cookie banner is recoverable-inline,
        # not blocked: keep cookie_popup (dismiss then continue).
    return {"state": state, "recovery": list(_RECOVERY[state]),
            "user_only": state in _USER_ONLY,
            "blocked": state in ("captcha", "login_wall", "otp_wall",
                                 "paywall", "crash_dialog"),
            "never": ["enter_password", "guess_otp", "pay", "publish",
                      "send", "delete"]}


def recovery_decision(text: str, url: str = "", attempts: int = 0) -> dict:
    """After 2 failed recoveries: switch route, never loop (24-bag)."""
    c = classify_screen(text, url)
    if c["state"] == "ok":
        return {**c, "action": "continue"}
    if c["user_only"]:
        return {**c, "action": "stop_for_user"}
    if attempts >= 2:
        return {**c, "action": "alternative_route",
                "recovery": ["use_web_search_tool", "open_direct_url",
                             "report_honest_blocker"]}
    return {**c, "action": "recover_inline"}


# ── 2. Barge-in / interruption ──────────────────────────────────────────
_STOP = ("thamo", "থামো", "stop", "bondho koro", "বন্ধ করো", "cancel koro",
         "batil", "বাদ দাও", "bad dao", "chup", "চুপ")
_PAUSE = ("pause koro", "ekto wait", "একটু দাঁড়াও", "darao", "hold on",
          "wait koro")
_RESUME = ("continue koro", "chaliye jao", "চালিয়ে যাও", "ager kaj",
           "আগের কাজ", "resume koro", "jekhane chilam")
_REDIRECT = ("age eta", "আগে এটা", "eta age", "na na", "না না",
             "oitana", "oita na", "instead", "borong", "বরং")


def barge_in(text: str, busy: bool = True) -> dict:
    """Decide what an interruption means. Negation guard: 'thamo na' /
    'stop koro na' is NOT a stop. Redirect keeps the old task queued."""
    t = f" {(text or '').lower().strip()} "
    negated = bool(re.search(r"\b(thamo|stop|bondho|pause)\b[^.]{0,12}\bna\b"
                             r"|থামো\s*না|বন্ধ\s*করো\s*না", t))
    if not busy:
        return {"action": "normal_command", "keep_task": False}
    if any(w in t for w in _RESUME):
        return {"action": "resume", "keep_task": True}
    if any(w in t for w in _REDIRECT):
        return {"action": "redirect", "keep_task": True,
                "queue_old": True}
    if not negated and any(w in t for w in _STOP):
        return {"action": "stop", "keep_task": False, "ack": "Thamlam."}
    if not negated and any(w in t for w in _PAUSE):
        return {"action": "pause", "keep_task": True}
    return {"action": "queue_after_current", "keep_task": True}


# ── 3. Long-task memory ─────────────────────────────────────────────────
class TaskMemory:
    """Goal/entities/verified-progress that survives interruption."""

    def __init__(self, path: str | None = None):
        self.path = Path(path) if path else None
        self.goal = ""
        self.entities: dict = {}
        self.verified: list[str] = []
        self.pending: list[str] = []
        self.updated = 0.0
        if self.path and self.path.exists():
            try:
                d = json.loads(self.path.read_text())
                self.goal = d.get("goal", "")
                self.entities = d.get("entities", {})
                self.verified = d.get("verified", [])
                self.pending = d.get("pending", [])
            except Exception:
                pass

    def start(self, goal: str, pending: list[str] | None = None):
        self.goal, self.verified = goal, []
        self.pending = list(pending or [])
        self.entities = extract_entities(goal)
        self._save()

    def mark_verified(self, step: str):
        if step not in self.verified:
            self.verified.append(step)
        if step in self.pending:
            self.pending.remove(step)
        self._save()

    def resume_plan(self) -> dict:
        if not self.goal:
            return {"ok": False, "reason": "no_task_remembered"}
        return {"ok": True, "goal": self.goal,
                "skip_verified": list(self.verified),
                "do_next": list(self.pending) or ["verify_end_state"],
                "entities": dict(self.entities)}

    def resolve_pronoun(self, text: str) -> str:
        """'ota kholo' / 'sheta pathao' -> last entity substituted."""
        ent = (self.entities.get("site") or self.entities.get("file")
               or self.entities.get("topic") or "")
        if ent and re.search(r"\b(ota|sheta|seta|oita|it|that)\b|ওটা|সেটা",
                             (text or "").lower()):
            return re.sub(r"\b(ota|sheta|seta|oita|it|that)\b|ওটা|সেটা",
                          ent, text, count=1, flags=re.IGNORECASE)
        return text

    def _save(self):
        self.updated = time.time()
        if self.path:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(
                    {"goal": self.goal, "entities": self.entities,
                     "verified": self.verified, "pending": self.pending}))
            except Exception:
                pass


_SITES = ("youtube", "facebook", "gmail", "chatgpt", "github", "figma",
          "sheets", "drive", "notion", "capcut", "ads manager")


def extract_entities(goal: str) -> dict:
    t = (goal or "").lower()
    ent = {}
    for s in _SITES:
        if s in t:
            ent["site"] = s
            break
    m = re.search(r"([\w\- ]+\.(?:pdf|docx|xlsx|csv|png|jpg|mp4|zip|py|md))\b", t)
    if m:
        ent["file"] = m.group(1).strip()
    m = re.search(r"(\d+(?:\.\d+)?)\s*(%|percent|dollar|\$|taka|৳)", t)
    if m:
        ent["amount"] = m.group(0)
    return ent


# ── 4. New-capability routing ───────────────────────────────────────────
def _step(verb, tool, args):
    return {"id": 1, "verb": verb, "tool": tool, "args": args, "deps": [],
            "timeout_s": None,
            "verify": {"kind": "result_contains", "text": "Verified"}}


def parse_advance_own(goal: str) -> list[dict] | None:
    """Deterministic plans for file/code + drafting workflows.
    Drafts never send; organize never deletes; negation never acts."""
    g = (goal or "").strip()
    t = g.lower()
    if not g or re.search(r"\b(koro na|korona|don't|do not)\b|করো\s*না", t):
        return None
    # Self-diagnosis first: sound/voice/mic problem or "ki problem"
    # must trigger Jarvis checking ITSELF, not silence/text-only.
    try:
        from core.self_diagnose import wants_diagnosis
        if wants_diagnosis(g):
            return [_step("self diagnose verified", "self_diagnose",
                          {"goal": g})]
    except Exception:
        pass
    # Email / message draft (never send)
    if re.search(r"(email|mail|ইমেইল|মেইল).{0,30}(draft|likho|lekho|banaw|"
                 r"লেখো|বানাও|write)", t) or \
       re.search(r"(draft|likhe dao).{0,20}(email|mail)", t):
        return [_step("draft email verified", "comms_draft",
                      {"action": "email_draft", "goal": g})]
    if re.search(r"(meeting|মিটিং).{0,25}(agenda|plan|সাজাও|sajao)", t) or \
       "agenda banaw" in t or "agenda banao" in t:
        return [_step("meeting agenda verified", "comms_draft",
                      {"action": "meeting_agenda", "goal": g})]
    if re.search(r"(doc|document|proposal|প্রস্তাব).{0,25}(outline|draft|"
                 r"banaw|likho|সাজাও)", t):
        return [_step("doc outline verified", "comms_draft",
                      {"action": "doc_outline", "goal": g})]
    if re.search(r"(follow.?up|reminder).{0,20}(draft|likho|message)", t):
        return [_step("followup draft verified", "comms_draft",
                      {"action": "followup_draft", "goal": g})]
    # File / code ops
    if re.search(r"(downloads?|desktop|folder|ফোল্ডার).{0,30}"
                 r"(organize|sajao|সাজাও|guchao|গোছাও|clean)", t) or \
       re.search(r"(organize|sajiye dao).{0,20}(downloads?|folder|files?)", t):
        folder = "Desktop" if "desktop" in t else "Downloads"
        return [_step("organize files verified", "mac_ops",
                      {"action": "organize", "folder": folder, "goal": g})]
    if re.search(r"(file|ফাইল).{0,20}(khujo|khuj|find|search|খুঁজ)", t) or \
       re.search(r"(khuje dao|find).{0,25}file", t):
        q = re.sub(r".*?(khujo|khuj|find|search|খুঁজো|খুঁজ)\s*", "", t)
        q = re.sub(r"\b(file|files|ফাইল|koro|dao|please)\b", "", q).strip()
        return [_step("find files verified", "mac_ops",
                      {"action": "find_files", "query": q or g, "goal": g})]
    if re.search(r"\bzip\b.{0,25}(koro|banaw|folder|file)", t) or \
       re.search(r"(folder|file).{0,15}zip", t):
        return [_step("zip verified", "mac_ops",
                      {"action": "zip", "goal": g})]
    if re.search(r"(code|project).{0,25}(search|khujo|grep|খুঁজ)", t):
        return [_step("code search verified", "mac_ops",
                      {"action": "code_search", "goal": g})]
    if re.search(r"git.{0,20}(status|ki obostha|অবস্থা|check)", t):
        return [_step("git summary verified", "mac_ops",
                      {"action": "git_summary", "goal": g})]
    if re.search(r"(recent|shesh|last).{0,15}(file|files|document)", t):
        return [_step("recent files verified", "mac_ops",
                      {"action": "recent_files", "goal": g})]
    return None
