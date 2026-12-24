"""Trust layer (2026-12-24 live-test round).

Live evidence that forced this module (Muse instructed Jarvis aloud,
user watched the real screen and reported ground truth):

- Overlapping systems: worker / verifier / apology / previous-session
  voices all spoke over each other on one simple task.
- Status opposite to reality in BOTH directions: new tab already open
  while Jarvis said "not done, retrying"; YouTube tab NOT restored
  while Jarvis said "it came back".
- No profile/tab identity lock: worked in the front profile instead of
  'trial ai'; opening Facebook in a "new tab" lost the YouTube tab.
- Search box held the wrong text ("Jarvis") and the first video read
  back was from the wrong results page; Jarvis never caught it.
- Narration loop instead of work; stale-session continue/cancel
  questions mid-task; approval asked for opening Facebook but nothing
  stopped a tab from being lost.
- Apology instead of recovery.

Rules implemented here, in code (not prompt):

A. ONE MOUTH. While work runs, Jarvis is silent. Speech is allowed
   only for: a verified terminal result, a specific blocked question,
   or a risky-action approval (publish/send/spend/delete/password).
   Narration, filler, apology-loops and previous-session announcements
   are suppressed. Workers never speak to the user directly.
B. PROOF BEFORE "DONE". Browser claims require read-back identity:
   profile match (unknown != success), tab ids before/after (previous
   tabs must survive a new-tab open), exact search-box/query text and
   result URL. Missing proof = not done.
C. ONE TASK, ONE LEDGER. Each task records goal/profile/tab/steps with
   a done-definition and evidence per step; checkpointed to disk;
   a previous session's unfinished task never leaks into a new task
   and is never announced as continue/cancel.
D. APPROVAL ONLY FOR RISK (see core/approval.py + worker gate).
E. RECOVERY BEFORE APOLOGY. A lost tab is restored/reopened first;
   only a genuinely stuck step is reported, once, with the cause.
F. BIG WORK = many small verified steps under one head; one failed
   step does not destroy the finished ones.

Pure logic + JSON checkpointing; no I/O beyond the ledger file.
"""
from __future__ import annotations

import json
import os
import re
import time
from urllib.parse import parse_qs, unquote_plus, urlparse

# ── A. One mouth: speech policy ─────────────────────────────────────

# Narration/filler shapes heard live on 2026-12-24 (Bengali, Banglish,
# English). Any of these = chatter, never a result.
_NARRATION = re.compile(
    r"(কাজ শুরু|শুরু করা হয়েছে|শুরু হয়েছে|ধাপে ধাপে জানা|জানানো হবে|"
    r"worker|ওয়ার্কার|অপেক্ষা করুন|অপেক্ষা করো|একটু অপেক্ষা|"
    r"আবার চেষ্টা|retry|trying again|প্রস্তুত ছিলাম না|not fully prepared|"
    r"দুঃখিত.*চেষ্টা|sorry.*try|verify করছি|verifying|checking|"
    r"কাজ চলছে|in progress|processing|loading|working on it|"
    r"previous session|আগের session|আগের সেশন|continue or cancel|"
    r"করব নাকি বাতিল|বাতিল করে দেব|পরে কথা হবে|"
    r"kaj shuru|shuru korechi|dhape|janano hobe|opekkha|"
    r"abar chesta|prostut chilam na|kaj cholche)",
    re.I)

_RISKY = re.compile(
    r"\b(publish|send|spend|pay|payment|delete|password|otp|"
    r"পাঠা|প্রকাশ|টাকা|খরচ|মুছে|পাসওয়ার্ড)\b", re.I)

_TERMINAL_OK = re.compile(
    r"(verified\s*[:—-]|completed\s*&|task #\d+.*\bdone\b|"
    r"result\s*[:—-]|outcome\s*[:—-])", re.I)
_BLOCKED = re.compile(
    r"\b(blocked|failed|stuck|আটকে|ব্যর্থ|পারিনি|parini|atke)\b", re.I)


def speech_decision(text: str, *, verified: bool = False,
                    internal: bool = False) -> dict:
    """{speak: bool, reason}. The single gate every non-model voice
    (worker, plugin, guard correction) must pass before reaching the
    user. Internal corrections to the model are not user speech."""
    t = (text or "").strip()
    if not t:
        return {"speak": False, "reason": "empty"}
    if internal:
        return {"speak": True, "reason": "internal_correction"}
    low = t.lower()
    # Previous-session announcements never reach the user mid-task.
    if re.search(r"(previous session|আগের session|আগের সেশন|"
                 r"continue or cancel|করব নাকি বাতিল)", low):
        return {"speak": False, "reason": "stale_session_announcement"}
    # Approval speech only for genuinely risky actions. Opening a tab /
    # searching / reading a page must never ask approval.
    if "approval" in low or "approve" in low or "অনুমতি" in t:
        if _RISKY.search(t):
            return {"speak": True, "reason": "risky_approval"}
        return {"speak": False, "reason": "approval_for_safe_action"}
    if _NARRATION.search(t) and not verified:
        return {"speak": False, "reason": "narration"}
    if verified or _TERMINAL_OK.search(t):
        # Even a "verified" line that is mostly narration stays quiet
        # unless it carries an actual result.
        if _NARRATION.search(t) and not _TERMINAL_OK.search(t):
            return {"speak": False, "reason": "narration"}
        return {"speak": True, "reason": "verified_result"}
    if _BLOCKED.search(t):
        return {"speak": True, "reason": "blocked_report"}
    # Default while work runs: silence. A result must prove itself.
    return {"speak": False, "reason": "unverified_progress"}


# ── B. Proof before done: browser identity verification ─────────────

def _tab_key(tab: dict) -> str:
    """Stable identity for a tab: real tab id when available, else
    window+url (weaker, but still catches a replaced tab)."""
    tid = tab.get("id")
    if tid not in (None, "", 0):
        return f"id:{tid}"
    return f"w{tab.get('window', '?')}:{tab.get('url', '')}"


def verify_tabs_preserved(before: list[dict], after: list[dict],
                          *, new_url_contains: str = "") -> dict:
    """After 'open X in a NEW tab': every before-tab must still exist
    (by identity), tab count must grow, and the new page must be
    present. Returns {ok, lost:[tabs], reason}. This is the exact
    Facebook-opened-YouTube-tab-lost failure from the live test."""
    before_keys = {_tab_key(t): t for t in before}
    after_keys = {_tab_key(t): t for t in after}
    lost = [t for k, t in before_keys.items() if k not in after_keys]
    if lost:
        return {"ok": False, "lost": lost,
                "reason": "previous tab(s) lost: "
                          + ", ".join(t.get("url", "?") for t in lost)}
    if len(after) <= len(before):
        return {"ok": False, "lost": [],
                "reason": f"tab count did not grow ({len(before)}->{len(after)})"}
    if new_url_contains:
        needle = new_url_contains.lower()
        if not any(needle in (t.get("url") or "").lower() for t in after):
            return {"ok": False, "lost": [],
                    "reason": f"no tab at {new_url_contains!r} after open"}
    return {"ok": True, "lost": [],
            "reason": f"tabs {len(before)}->{len(after)}, all previous kept"}


def recovery_plan(lost_tabs: list[dict], attempts: int = 0) -> list[str]:
    """E. Recovery before apology: restore first, reopen second,
    report only when both strategies are exhausted."""
    if not lost_tabs:
        return []
    if attempts <= 0:
        return ["reopen_closed_tab"]          # Cmd+Shift+T equivalent
    if attempts == 1:
        return [f"open_new_tab:{t.get('url', '')}" for t in lost_tabs
                if t.get("url")]
    return ["report_blocked"]


def verify_search(query: str, *, search_box_text: str = "",
                  result_url: str = "") -> dict:
    """Search is done only when the exact query is what was searched:
    search-box text (when readable) AND the result URL's query param
    must both match. Live failure: box held 'Jarvis', results were
    read as if they answered 'MrBeast'."""
    want = " ".join((query or "").split()).lower()
    if not want:
        return {"ok": False, "reason": "empty query"}
    box = " ".join((search_box_text or "").split()).lower()
    if box and box != want:
        return {"ok": False,
                "reason": f"search box holds {search_box_text!r}, "
                          f"not {query!r}"}
    url_q = ""
    try:
        qs = parse_qs(urlparse(result_url or "").query)
        for key in ("search_query", "q", "query", "text"):
            if qs.get(key):
                url_q = unquote_plus(qs[key][0])
                break
    except Exception:
        url_q = ""
    if url_q:
        if " ".join(url_q.split()).lower() != want:
            return {"ok": False,
                    "reason": f"result URL searched {url_q!r}, "
                              f"not {query!r}"}
    elif not box:
        return {"ok": False,
                "reason": "no search-box text and no query in result "
                          "URL — search is unverified"}
    return {"ok": True, "reason": f"query {query!r} verified in "
                                  f"{'search box' if box else 'result URL'}"}


def profile_verdict(state: str) -> dict:
    """Unknown profile identity is NEVER success."""
    if state == "match":
        return {"ok": True, "reason": "profile identity read back: match"}
    if state == "mismatch":
        return {"ok": False, "reason": "front window is a different profile"}
    return {"ok": False, "reason": "profile identity unreadable (unknown)"}


# ── C/F. One task, one ledger ───────────────────────────────────────

class TaskLedger:
    """Goal + steps, each with a done-definition and evidence.
    Checkpointed to JSON so a restart resumes from the ledger, not
    from a stale-session question. A failed step never erases the
    verified ones."""

    def __init__(self, goal: str, *, profile: str = "",
                 path: str = "") -> None:
        self.goal = goal
        self.profile = profile
        self.path = path
        self.created = time.time()
        self.steps: list[dict] = []

    def add_step(self, name: str, done_definition: str) -> int:
        self.steps.append({"name": name, "done_when": done_definition,
                           "status": "pending", "evidence": "",
                           "attempts": 0})
        self._save()
        return len(self.steps) - 1

    def complete_step(self, idx: int, evidence: str) -> dict:
        """A step completes ONLY with evidence. No evidence, no done —
        the code-level form of 'proof before done'."""
        step = self.steps[idx]
        if not (evidence or "").strip():
            step["status"] = "blocked"
            self._save()
            return {"ok": False,
                    "reason": f"step {step['name']!r} has no evidence"}
        step["status"] = "verified"
        step["evidence"] = evidence.strip()
        self._save()
        return {"ok": True, "reason": "evidence recorded"}

    def fail_step(self, idx: int, cause: str) -> dict:
        step = self.steps[idx]
        step["attempts"] += 1
        # Limited retry with strategy change, then honest blocked.
        step["status"] = "retry" if step["attempts"] < 2 else "blocked"
        step["evidence"] = (cause or "").strip()
        self._save()
        return {"ok": False, "status": step["status"],
                "reason": cause}

    def next_step(self) -> dict | None:
        for s in self.steps:
            if s["status"] in ("pending", "retry"):
                return s
        return None

    def report(self) -> str:
        done = [s for s in self.steps if s["status"] == "verified"]
        blocked = [s for s in self.steps if s["status"] == "blocked"]
        lines = [f"Goal: {self.goal}"]
        for s in self.steps:
            lines.append(f"  [{s['status']}] {s['name']} — "
                         f"{s['evidence'] or s['done_when']}")
        lines.append(f"{len(done)}/{len(self.steps)} steps verified"
                     + (f", {len(blocked)} blocked" if blocked else ""))
        return "\n".join(lines)

    def _save(self) -> None:
        if not self.path:
            return
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"goal": self.goal, "profile": self.profile,
                           "created": self.created,
                           "steps": self.steps}, f, ensure_ascii=False)
            os.replace(tmp, self.path)
        except Exception:
            pass

    @classmethod
    def load(cls, path: str) -> "TaskLedger | None":
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None
        led = cls(data.get("goal", ""), profile=data.get("profile", ""),
                  path=path)
        led.created = data.get("created", led.created)
        led.steps = data.get("steps", [])
        return led


def archive_stale_ledger(path: str) -> bool:
    """A previous session's unfinished ledger is archived silently at
    startup — never announced, never asked about, never resumed into
    a new task. Returns True if one was archived."""
    if not path or not os.path.exists(path):
        return False
    try:
        os.replace(path, path + f".archived-{int(time.time())}")
        return True
    except Exception:
        return False
