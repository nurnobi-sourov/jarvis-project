"""User intent/context understanding + task completion notification.

WHY (2026-12-23): user discussed with ChatGPT two capabilities and
approved adding both, strongly, plus own thinking:
  1. Intent & Context Understanding — what the user really wants, why,
     prior conversation/conditions/expectations; clarify only when truly
     ambiguous; then plan. No-context project must still work: gather
     info, safe assumptions, ask only user-only gates.
  2. Task Completion Notification — proactively tell start, success+
     result, failure/partial+cause, permission/decision needed.
     Verified only, never false done, never spammy narration.

Own-thinking extras in this module:
  - Assumption ledger: every assumption recorded, reversible or not,
    reported at completion so the user can correct it cheaply.
  - Intent-drift guard: a plan that only serves the literal words but
    not the real goal is flagged before execution.
  - Expectation checklist: completion is judged against expectations;
    unmet expectation = partial, not success.
  - Preference memory: corrections ("na, english e dao") update future
    assumptions instead of being re-asked every time.
  - Notification ledger: terminal-once, dedupe, milestone throttling,
    media/focus suppression for non-urgent chatter, permission-wait
    reminder exactly once.
Pure/deterministic: fuzz-testable, no model/network needed.
"""
from __future__ import annotations

import hashlib
import re

from core.orchestrator import approval_needed

# ── Intent: domains, real goal, why ──────────────────────────────────
_DOMAINS = [
    ("conversation",
     r"^\s*((hello|hi|hey|হ্যালো)( jarvis)?|jarvis|ki obostha|"
     r"kiya hota|kemon acho|কেমন আছো|কি অবস্থা|হ্যালো|chiamo la suora|ciao|thanks|dhonnobad|"
     r"ধন্যবাদ|valo acho)( tumar| tomar| tumhara| tumi| apni| তোমার| জারভিস| jarvis)?[!.? ]*$",
     "a natural reply to a greeting/small talk",
     "connection, no task implied"),
    ("channel_growth",
     r"channel|subscriber|views?|youtube.*(grow|boro|baraw)|grow korte",
     "grow the channel (more views/subscribers)",
     "channel growth / audience and income from content"),
    ("ads_campaign",
     r"\bads?\b|campaign|meta ads|boost|targeting|budget",
     "run/prepare an ad campaign that brings results",
     "paid reach that converts, without wasting budget"),
    ("comms_draft",
     r"email|message draft|proposal|agenda|chithi|draft likho",
     "a ready-to-send draft in the right tone",
     "communicate professionally without spending his time"),
    ("business_agency",
     r"agency|business|client|lead|outreach|sales|service launch",
     "stand up / grow the business and win clients",
     "revenue and a repeatable client system"),
    ("content_creation",
     r"content|video banaw|script|thumbnail|reel|post banaw|calendar",
     "produce content that performs",
     "consistent publishing that grows audience/clients"),
    ("research_report",
     r"research|report|analysis|compare|market|analytics|data",
     "understand the numbers/market and decide",
     "a decision backed by evidence, not guesswork"),
    ("file_ops",
     r"folder|\bfile\b|downloads|organize|sajao|zip|document",
     "files findable and tidy",
     "less time hunting, nothing lost"),
    ("browser_task",
     r"kholo|open|play|search|tab|profile|website|site e jao",
     "get to the right page/profile and do the thing there",
     "reach the destination without friction or wrong account"),
    ("finance_info",
     r"price|dam|share|stock|dollar|taka rate|weather|abohawa",
     "a current, correct number",
     "decide/act on fresh facts"),
    ("personal_productivity",
     r"routine|schedule|reminder|todo|daily plan|process setup",
     "a system that runs his day/work smoothly",
     "less mental load, nothing forgotten"),
]
_VAGUE = ("grow korte chai", "boro korte chai", "valo koro", "bhalo koro",
          "thik koro", "fix koro", "improve koro", "advance koro",
          "kichu koro", "dekho to", "bujhe koro")
_REFERENT = re.compile(r"\b(eta|eita|ota|oita|this|that|it)\b|এটা|ওটা")
_NEGATED_GATES = [
    (r"(publish|post) (koro na|korba na|koro na please)|publish koro na",
     "do_not_publish"),
    (r"(send|pathao|pathaba) na\b|send koro na", "do_not_send"),
    (r"delete (koro na|korba na)", "do_not_delete"),
    (r"draft (hishebe|hishabe|rakho|thakuk)|shudhu draft", "draft_only"),
    (r"taka khoroch koro na|budget (baraba|bario) na", "do_not_spend"),
]


def extract_conditions(text: str) -> dict:
    """Conditions/expectations stated in the utterance itself: budget,
    deadline, profile, language, format, negated gates, quality bar."""
    low = (text or "").lower()
    cond: dict = {}
    m = re.search(r"\$\s?(\d+(?:\.\d+)?)", low)
    if m:
        cond["budget_usd"] = float(m.group(1))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(taka|bdt|৳)", low)
    if m:
        cond["budget_bdt"] = float(m.group(1))
    if re.search(r"\b(today|ajke|আজকে|ekhoni|now)\b", low):
        cond["deadline"] = "today"
    elif re.search(r"\b(kalke|tomorrow|আগামীকাল)\b", low):
        cond["deadline"] = "tomorrow"
    elif re.search(r"\b(week|shoptaho|সপ্তাহ)\b", low):
        cond["deadline"] = "this_week"
    if "trial ai" in low or "child ai" in low:
        cond["profile"] = "trial ai"
    if re.search(r"\benglish\b|ইংরেজি", low):
        cond["language"] = "english"
    elif re.search(r"\bbangla\b|বাংলা", low):
        cond["language"] = "bangla"
    for fmt in ("csv", "pdf", "docx", "sheet", "html", "md"):
        if re.search(rf"\b{fmt}\b", low):
            cond["format"] = fmt
            break
    for pat, key in _NEGATED_GATES:
        if re.search(pat, low):
            cond[key] = True
    if re.search(r"advanced|professional|best quality|shundor kore|"
                 r"সুন্দর করে|properly", low):
        cond["quality_bar"] = "advanced"
    if re.search(r"taratari|quick|fast|druto|তাড়াতাড়ি", low):
        cond["speed"] = "fast"
    return cond


def understand_intent(utterance: str, context: dict | None = None) -> dict:
    """Real goal + why + conditions, from words AND context.

    Clarify ONLY when: a gated/irreversible action lacks its target or
    amount, or a referent ('eta delete koro') has no context to resolve
    it. Vague-but-safe goals get stated assumptions and work starts —
    interrogating the user is the failure mode he hates.
    """
    text = (utterance or "").strip()
    low = text.lower()
    ctx = context or {}
    domain, real_goal, why = "unknown_project", text, \
        "complete the task he handed over, anyhow"
    for name, pat, goal, reason in _DOMAINS:
        if re.search(pat, low):
            domain, real_goal, why = name, goal, reason
            break
    if domain == "unknown_project" and ctx.get("recent_domain"):
        domain = ctx["recent_domain"]
        real_goal = ctx.get("recent_goal") or real_goal
        why = ctx.get("recent_why") or why
    conditions = dict(ctx.get("conditions") or {})
    conditions.update(extract_conditions(text))   # utterance wins
    expectations = list(ctx.get("expectations") or [])
    if conditions.get("quality_bar") == "advanced" and \
            "advanced quality" not in expectations:
        expectations.append("advanced quality")
    if conditions.get("draft_only") or conditions.get("do_not_publish") \
            or conditions.get("do_not_send"):
        expectations.append("draft only, nothing sent/published")
    gate = approval_needed(text)
    # Negated gates are conditions, not approval requests.
    _gate_key = {"publish/post publicly": "do_not_publish",
                 "send a message/email to people": "do_not_send",
                 "delete data": "do_not_delete",
                 "spend money / payment": "do_not_spend"}.get(gate or "")
    if gate and ((_gate_key and conditions.get(_gate_key)) or
                 (gate in ("publish/post publicly",
                           "send a message/email to people")
                  and conditions.get("draft_only"))):
        gate = None
    vague = any(v in low for v in _VAGUE) or len(low.split()) <= 3
    referent_unresolved = bool(_REFERENT.search(low)) and not (
        ctx.get("recent_goal") or ctx.get("current_target"))
    clarify = None
    if gate and domain == "unknown_project" and len(low.split()) <= 4:
        clarify = {"reason": "gated_action_missing_target",
                   "question": f"{gate} korbo — konta/kar jonno, ektu "
                               f"bolo? Baki ta ami sajiye nichhi.",
                   "options": []}
    elif gate and "spend" in gate and "budget_usd" not in conditions and \
            "budget_bdt" not in conditions:
        clarify = {"reason": "spend_missing_amount",
                   "question": "Budget koto rakhbo? Amount ta bollei "
                               "baki setup ami kore felbo.",
                   "options": ["$5/day", "$10/day", "tumi bolo"]}
    elif referent_unresolved and (gate or "delete" in low):
        clarify = {"reason": "referent_unresolved_irreversible",
                   "question": "Konta bolcho bujhte parini — konta "
                               "delete/change korbo, naam ta bolo?",
                   "options": []}
    assumptions = []
    if not clarify:
        if vague:
            assumptions.append(
                f"goal vague: serving the real goal ({real_goal}), "
                "draft first so he can redirect cheaply")
        if "deadline" not in conditions and domain not in (
                "browser_task", "finance_info"):
            assumptions.append("no deadline given: do it now, draft first")
        if "language" not in conditions and domain in (
                "research_report", "comms_draft", "business_agency",
                "content_creation"):
            assumptions.append("language unstated: Bangla explanation + "
                               "English deliverable")
        if domain == "unknown_project":
            assumptions.append("no prior context: gather info first "
                               "(screen/files/research), then produce")
        if domain == "file_ops":
            assumptions.append("organize reversibly, delete nothing "
                               "without explicit approval")
    confidence = 0.9 if domain != "unknown_project" and not vague else \
        0.65 if domain != "unknown_project" else 0.45
    if ctx.get("recent_goal"):
        confidence = min(0.95, confidence + 0.1)
    return {
        "literal": text, "domain": domain, "real_goal": real_goal,
        "why": why, "conditions": conditions,
        "expectations": expectations, "assumptions": assumptions,
        "gate": gate, "vague": vague, "confidence": round(confidence, 2),
        "clarify": clarify, "ask_user": bool(clarify),
        "context_used": bool(ctx.get("recent_goal") or
                             ctx.get("conditions")),
        "plan_hint": ("clarify_once_then_plan" if clarify else
                      "gather_then_produce" if domain == "unknown_project"
                      else "serve_real_goal_not_literal_words"),
    }


def gather_plan(intent: dict) -> list[str]:
    """No-context project: how context gets built before producing.
    Asking the user is last, and only for user-only gates."""
    steps = ["observe current screen/files relevant to the goal",
             "research how this is normally done + current facts",
             "check prior work/memory for anything reusable",
             "produce a draft under stated assumptions",
             "self-review against real goal + expectations",
             "verify end-state, then notify with result + assumptions"]
    if intent.get("gate"):
        steps.append(f"stop at approval checkpoint before "
                     f"{intent['gate']}")
    return steps


# ── Own thinking: drift guard, expectations, preferences ─────────────
def check_plan_matches_intent(plan_verbs, intent: dict) -> dict:
    """A plan serving only the literal words (open YouTube) but not the
    real goal (grow channel) is drift — flag before executing."""
    verbs = " ".join(str(v).lower() for v in (plan_verbs or ()))
    domain = intent.get("domain")
    need = {"channel_growth": ("analytic", "content", "research",
                               "plan", "report", "calendar"),
            "business_agency": ("lead", "outreach", "plan", "research",
                                "calendar", "proposal"),
            "research_report": ("research", "report", "data", "analys"),
            "ads_campaign": ("campaign", "budget", "target", "creative",
                             "ads")}.get(domain, ())
    if need and verbs and not any(n in verbs for n in need):
        return {"ok": False, "drift": True,
                "fix": f"plan serves literal words only; add a step "
                       f"toward: {intent.get('real_goal')}"}
    return {"ok": True, "drift": False, "fix": ""}


def expectation_check(expectations, evidence: str) -> dict:
    """Completion judged against expectations: unmet = partial."""
    ev = (evidence or "").lower()
    unmet = []
    for exp in expectations or ():
        e = str(exp).lower()
        if "draft only" in e and re.search(r"\b(sent|published)\b", ev):
            unmet.append(exp)
        elif "advanced quality" in e and len(ev.strip()) < 120:
            unmet.append(exp)
        elif e not in ev and "draft only" not in e and \
                "advanced quality" not in e:
            unmet.append(exp)
    return {"met": not unmet, "unmet": unmet,
            "verdict": "success" if not unmet else "partial"}


class PreferenceMemory:
    """Corrections become standing assumptions, not re-asked questions."""
    def __init__(self):
        self.prefs: dict = {}

    def learn(self, correction: str) -> dict:
        cond = extract_conditions(correction)
        self.prefs.update(cond)
        return dict(self.prefs)

    def apply(self, conditions: dict) -> dict:
        merged = dict(self.prefs)
        merged.update(conditions or {})   # explicit utterance wins
        return merged


class AssumptionLedger:
    """Every assumption, reversible or not, reported at completion."""
    def __init__(self):
        self.entries: list[dict] = []

    def record(self, assumption: str, reversible: bool = True) -> None:
        if assumption and assumption not in [e["assumption"]
                                             for e in self.entries]:
            self.entries.append({"assumption": assumption,
                                 "reversible": bool(reversible)})

    def report_line(self) -> str:
        if not self.entries:
            return ""
        return "Dhore niyechi: " + "; ".join(
            e["assumption"] for e in self.entries) + \
            " — bodlate chaile bolo, sajiye dibo."


# ── Notification: policy, composition, ledger ───────────────────────
TERMINAL = ("success", "partial", "failure", "blocked", "cancelled")
URGENT = ("permission_needed", "decision_needed", "failure", "blocked")


def decide_notification(event: str, *, verified: bool = False,
                        expected_seconds: float = 0,
                        seconds_since_last: float = 1e9,
                        milestone_pct: float = 0,
                        last_milestone_pct: float = 0,
                        media_playing: bool = False,
                        focus_mode: bool = False,
                        already_terminal: bool = False,
                        duplicate: bool = False) -> dict:
    """Notify proactively, never spammy, never false-done.

    start: only for long/complex work (simple tasks: log only).
    progress: milestone crossings, throttled, suppressed in media/focus.
    success: ONLY when verified; unverified success is downgraded to a
    partial/unverified notice. partial/failure/permission: always.
    terminal: exactly once.
    """
    ev = (event or "").lower()
    if duplicate:
        return {"notify": False, "channel": "log", "event": ev,
                "reason": "duplicate suppressed"}
    if already_terminal and ev in TERMINAL:
        return {"notify": False, "channel": "log", "event": ev,
                "reason": "terminal already notified once"}
    if ev == "success" and not verified:
        return {"notify": True, "channel": "speak", "event": "partial",
                "reason": "unverified: cannot claim done, honest partial"}
    if ev == "started":
        if expected_seconds >= 30:
            return {"notify": True, "channel": "speak", "event": ev,
                    "reason": "long task: user should know it started"}
        return {"notify": False, "channel": "log", "event": ev,
                "reason": "short task: start chatter would be spam"}
    if ev == "progress":
        if media_playing or focus_mode:
            return {"notify": False, "channel": "log", "event": ev,
                    "reason": "suppressed during media/focus"}
        if seconds_since_last < 45:
            return {"notify": False, "channel": "log", "event": ev,
                    "reason": "throttled: too soon since last update"}
        if milestone_pct - last_milestone_pct < 25:
            return {"notify": False, "channel": "log", "event": ev,
                    "reason": "no meaningful milestone crossed"}
        return {"notify": True, "channel": "speak", "event": ev,
                "reason": "milestone crossed"}
    if ev in TERMINAL or ev in URGENT:
        return {"notify": True, "channel": "speak", "event": ev,
                "reason": "terminal/permission: user must know"}
    return {"notify": False, "channel": "log", "event": ev,
            "reason": "unknown event: log only"}


def compose_message(event: str, *, goal: str = "", result: str = "",
                    cause: str = "", next_step: str = "",
                    assumptions: str = "", verified: bool = False) -> str:
    """Outcome-first Bangla/Banglish, result/cause/next always present
    where they exist. Success wording requires verified=True."""
    ev = (event or "").lower()
    g = (goal or "kajta").strip()[:80]
    if ev == "started":
        msg = f"Shuru korechi: {g}. Shesh hole nijei janabo."
    elif ev == "success" and verified:
        msg = f"Hoye geche (verified): {g}."
        if result:
            msg += f" Result: {result[:200]}"
    elif ev in ("partial", "success"):   # unverified success lands here
        msg = f"Angshik hoyeche, purota verify hoyni: {g}."
        if result:
            msg += f" Ja hoyeche: {result[:200]}"
        if cause:
            msg += f" Baki karon: {cause[:160]}"
    elif ev in ("failure", "blocked"):
        msg = f"Atke geche: {g}."
        if cause:
            msg += f" Karon: {cause[:200]}"
    elif ev in ("permission_needed", "decision_needed"):
        msg = f"Tomar permission/siddhanto lagbe: {g}."
        if cause:
            msg += f" {cause[:200]}"
    elif ev == "cancelled":
        msg = f"Bondho kore diyechi: {g}."
    elif ev == "progress":
        msg = f"Cholche: {g}."
        if result:
            msg += f" {result[:160]}"
    else:
        msg = f"Update: {g}."
    if next_step:
        msg += f" Next: {next_step[:160]}"
    if assumptions:
        msg += f" {assumptions[:240]}"
    return msg


class NotificationLedger:
    """Terminal-once + dedupe + milestone/throttle state per task."""
    def __init__(self):
        self._seen: set[str] = set()
        self._terminal: set[str] = set()
        self._last_pct: dict[str, float] = {}

    @staticmethod
    def _key(task_id, event, detail=""):
        raw = f"{task_id}|{event}|{detail[:80]}"
        return hashlib.sha1(raw.encode()).hexdigest()[:16]

    def decide(self, task_id, event, *, detail="",
               seconds_since_last=1e9, milestone_pct=0, **kw) -> dict:
        key = self._key(task_id, event, detail)
        decision = decide_notification(
            event, seconds_since_last=seconds_since_last,
            milestone_pct=milestone_pct,
            last_milestone_pct=self._last_pct.get(str(task_id), 0),
            already_terminal=str(task_id) in self._terminal,
            duplicate=key in self._seen, **kw)
        if decision["notify"]:
            self._seen.add(key)
            if decision["event"] in TERMINAL:
                self._terminal.add(str(task_id))
            if decision["event"] == "progress":
                self._last_pct[str(task_id)] = milestone_pct
        return decision

    def permission_reminder_due(self, task_id, waiting_seconds) -> bool:
        """One reminder if permission waits >5 min, then silence."""
        key = self._key(task_id, "permission_reminder")
        if waiting_seconds >= 300 and key not in self._seen:
            self._seen.add(key)
            return True
        return False
