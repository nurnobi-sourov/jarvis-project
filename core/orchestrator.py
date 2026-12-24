"""Long-horizon orchestrator: goal -> sub-agent task graph -> verified outcome.

WHY (22-bag verdict): Jarvis behaved like a child because every goal was
either (a) improvised one tool call per voice turn by the Live model, or
(b) a short flat plan with no notion of sub-agents, deliverables, state, or
approval gates. A real operator given "run this business" / "make a report
and outreach list" decomposes the goal, delegates scoped sub-jobs
(researcher / analyst / writer / operator / outreach / verifier), carries
state between them, verifies each subgoal, recovers, and stops ONLY for
user-only approvals (password, payment, publish, spend, send).

This module is that decomposition + execution engine, in code — not prompt
hope. It is pure/deterministic where possible so it can be fuzz-tested by
the thousand: classify_goal() and decompose() need no model and no network.
run_graph() executes a graph through an injected executor, in parallel
where dependencies allow, with retry-with-alternative, per-subgoal
verification, a shared state dict, and a budget. The planner turns a graph
into worker steps (to_plan_steps) so the existing TaskWorker runs it with
its own verify/repair/replan machinery on top.
"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field

# ── Approval gates: irreversible / external / money actions ─────────────────
# These NEVER auto-execute. The graph emits an approval checkpoint instead;
# drafts and preparation proceed, the send/publish/spend waits for the user.
_APPROVAL_PATTERNS = (
    (r"\b(publish|post\s+(it|koro|kor|dao)|live\s+koro|launch\s+koro)\b|পাবলিশ|পোস্ট\s*কর",
     "publish/post publicly"),
    (r"\b(spend|budget\s+(set|dao|baraw)|payment|pay\s+koro|kine\s+dao|buy)\b|পেমেন্ট|টাকা\s*দাও",
     "spend money / payment"),
    (r"\b(send|pathao|pathiye\s+dao)\b.*\b(email|mail|message|whatsapp|outreach|sms)\b|"
     r"\b(email|mail|message)\b.*\b(send|pathao)\b|ইমেইল\s*পাঠাও|মেসেজ\s*পাঠাও",
     "send a message/email to people"),
    (r"\b(password|otp|verification\s+code)\b|পাসওয়ার্ড",
     "enter password/OTP (user-only)"),
    (r"\b(delete|remove|muche\s+dao)\b|সব\s*মুছে|মুছে\s*দাও",
     "delete data"),
)


def approval_needed(goal: str) -> str | None:
    """Return the approval reason if the goal contains a gated action.

    Negated actions ("publish koro na", "send koro na", "delete koro na")
    and how/where questions about a gated thing ("delete button kothay",
    "password change korar niyom") are NOT gated actions — advanced-test
    round found these false positives (70k cases)."""
    low = (goal or "").lower()
    # Strip negated gated clauses before matching.
    low = re.sub(r"\b(publish|post|send|pathao|delete|payment|pay|live|"
                 r"message|email|outreach)\b[^.,;]{0,30}?\bna\b",
                 " ", low)
    low = re.sub(r"(পাবলিশ|পাঠাও|মুছে|সেন্ড)[^।.,;]{0,20}?না\b", " ", low)
    # How/where questions about UI/password rules are information asks.
    if re.search(r"\b(kothay|niyam|niyom|ki kore|kivabe|how|where)\b",
                 low) and not re.search(
                     r"\b(koro|kor|dao|pathao|send|publish|delete koro)\b",
                     re.sub(r"\b(delete|publish|send) button\b", " ", low)):
        return None
    for pat, reason in _APPROVAL_PATTERNS:
        if re.search(pat, low):
            return reason
    return None


# ── Goal classification ──────────────────────────────────────────────────────
_KIND_PATTERNS: list[tuple[str, tuple[str, ...]]] = [
    ("business", ("business", "বিজনেস", "ব্যবসা", "byabsa", "startup", "agency",
                  "client", "ক্লায়েন্ট", "sales", "marketing plan",
                  "content calendar", "lead", "outreach", "আউটরিচ",
                  "competitor", "প্রতিযোগী")),
    ("report", ("report", "রিপোর্ট", "analysis", "বিশ্লেষণ", "research",
                "গবেষণা", "compare", "তুলনা", "summary", "সারসংক্ষেপ",
                "document", "ডকুমেন্ট", "file banaw", "file বানাও",
                "spreadsheet", "sheet banaw", "csv", "presentation",
                "proposal", "প্রপোজাল")),
    ("outreach", ("outreach", "আউটরিচ", "email list", "lead list",
                  "message draft", "dm draft")),
    ("campaign", ("campaign", "ক্যাম্পেইন", "ads manager", "ad banaw",
                  "বিজ্ঞাপন")),
    ("compound_browser", ("tarpor", "তারপর", "erpor", "এরপর", "and then",
                          "then ")),
]

_LONG_WORDS = ("business", "বিজনেস", "report", "রিপোর্ট", "research",
               "outreach", "আউটরিচ", "campaign", "ক্যাম্পেইন", "plan",
               "প্ল্যান", "strategy", "কৌশল", "build", "banaw", "বানাও",
               "stand up", "dar koraw", "দাঁড় করাও", "run koro", "চালাও")


def classify_goal(goal: str) -> str:
    """business | report | outreach | campaign | compound_browser | simple

    Audit 2026-12-24 P0-4: a bare keyword used to hijack ordinary
    commands — "amar client er website kholo" built a 7-step business
    graph, "campaign ta bondho koro" drafted a campaign, "report ta
    kholo" built a report graph. A long-horizon graph now needs an
    explicit CREATION/RUN intent for that kind of work; opening,
    closing, stopping or showing a thing is a simple browser job.
    """
    low = (goal or "").lower()
    if not low.strip():
        return "simple"
    # Typing a phrase INTO a chat site is a browser job, not a business
    # goal, even if the message text says "business plan banaw".
    if re.search(r"(chatgpt|chat gpt|gemini|whatsapp|messenger|"
                 r"চ্যাটজিপিটি)[^.]{0,60}(likhe|likho|type|write|লিখে|লিখো)",
                 low):
        return "compound_browser"
    _create = bool(re.search(
        r"\b(banaw|banao|baniye|make|create|build|setup|set up|"
        r"chalaw|chalao|run koro|dar koraw|start koro|shuru koro|"
        r"plan koro|strategy|grow|baraw)\b|বানাও|বানিয়ে|চালাও|"
        r"দাঁড় করাও|শুরু করো|তৈরি", low))
    _simple_verb = bool(re.search(
        r"\b(kholo|khulo|khule|open|bondho|close|stop|pause|"
        r"dekhao|dekho|show|jao|switch)\b|খোলো|খুলো|বন্ধ|দেখাও|দেখো|যাও",
        low))
    # Campaign: only creation/setup is a campaign graph. Stopping,
    # pausing or opening one is a simple (autopilot/browser) job —
    # never draft a new campaign because the word appeared.
    if "campaign" in low or "ক্যাম্পেইন" in low:
        if re.search(r"\b(bondho|close|stop|pause|delete|off)\b|বন্ধ",
                     low) and not _create:
            return "simple"
        if _create or re.search(
                r"\b(run koro|launch|setup|traffic|ads manager e)\b",
                low):
            return "campaign"
        return "simple"
    # Business: needs the business itself as the work (build/run/plan/
    # grow it, marketing/content/lead system), not a person/thing that
    # merely belongs to a client.
    _business_thing = bool(re.search(
        r"\b(business|startup|agency|byabsa)\b|বিজনেস|ব্যবসা", low))
    _business_system = bool(re.search(
        r"marketing plan|content calendar|lead (list|generation|gen)|"
        r"sales (plan|strategy|funnel)|client (pao|paowa|khujo|ano)|"
        r"competitor (analysis|research)", low))
    if (_business_thing and (_create or re.search(
            r"\b(plan|strategy|grow|marketing|sales)\b", low))) \
            or _business_system:
        return "business"
    # Outreach: explicit outreach work, not the word in passing.
    if re.search(r"\boutreach\b|আউটরিচ", low) and (
            _create or re.search(r"\b(koro|kor|dao|list|draft)\b", low)):
        return "outreach"
    if re.search(r"(email|lead) list\b.*\b(banaw|make|create|koro)\b|"
                 r"\b(banaw|make|create)\b.*(email|lead) list", low):
        return "outreach"
    # Report/research: creation or research intent required. Opening or
    # showing an existing report is simple.
    _report_thing = bool(re.search(
        r"\b(report|analysis|research|summary|document|spreadsheet|"
        r"proposal|presentation|csv)\b|রিপোর্ট|বিশ্লেষণ|গবেষণা|"
        r"সারসংক্ষেপ|ডকুমেন্ট|প্রপোজাল", low))
    _research_verb = bool(re.search(
        r"\b(research|analysis|compare|summary)\b[^.]{0,30}"
        r"\b(koro|kor|dao|banaw|make)\b|\b(koro|banaw)\b[^.]{0,30}"
        r"\b(research|analysis|compare)\b|গবেষণা\s*কর|তুলনা\s*কর",
        low))
    if _report_thing and (_create or _research_verb or re.search(
            r"\b(file|sheet|csv)\s+(banaw|banao|make|save)\b|"
            r"research kore|analysis kore", low)):
        if _simple_verb and not (_create or _research_verb):
            return "simple"
        return "report"
    if any(w in low for w in ("tarpor", "তারপর", "erpor", "এরপর",
                              "and then", "then ")):
        return "compound_browser"
    if len(low.split()) >= 14 and _create and any(
            w in low for w in _LONG_WORDS):
        return "report"
    return "simple"


def is_long_horizon(goal: str) -> bool:
    return classify_goal(goal) in ("business", "report", "outreach",
                                   "campaign")


# ── Task graph ───────────────────────────────────────────────────────────────
@dataclass
class SubGoal:
    id: int
    role: str            # researcher|analyst|writer|operator|outreach|verifier|approval
    verb: str
    tool: str
    args: dict = field(default_factory=dict)
    deps: list[int] = field(default_factory=list)
    verify: dict | None = None
    deliverable: str = ""   # what this subgoal must produce
    approval: str = ""      # non-empty = gated, never auto-run


def _topic(goal: str) -> str:
    """Strip command filler, keep the subject. Never empty."""
    t = re.sub(r"\b(jarvis|please|plz|koro|kor|dao|banaw|banao|make|create|"
               r"build|run|start|ekta|ekhon|ajke|amake|amar|jonno|the|a|an)\b",
               " ", (goal or "").lower())
    t = re.sub(r"(জারভিস|প্লিজ|করো|দাও|বানাও|একটা|এখন|আজকে|আমাকে|আমার|জন্য)",
               " ", t)
    t = re.sub(r"\s+", " ", t).strip(" ,.!?")
    return t or (goal or "task").strip()


def decompose(goal: str) -> list[SubGoal]:
    """Deterministic sub-agent graph for long-horizon goals.

    Every graph: research (parallel angles) -> analyse -> produce
    deliverable(s) -> verify -> approval checkpoint if gated. Independent
    research angles have no deps, so the worker runs them in parallel.
    Returns [] for simple goals (fast path / LLM planner owns those).
    """
    kind = classify_goal(goal)
    if kind in ("simple", "compound_browser"):
        return []
    topic = _topic(goal)
    gate = approval_needed(goal)
    g: list[SubGoal] = []
    nid = [0]

    def add(role, verb, tool, args, deps=(), verify=None,
            deliverable="", approval=""):
        nid[0] += 1
        g.append(SubGoal(id=nid[0], role=role, verb=verb, tool=tool,
                         args=args, deps=list(deps), verify=verify,
                         deliverable=deliverable, approval=approval))
        return nid[0]

    if kind == "business":
        r1 = add("researcher", "research market and competitors", "research",
                 {"topic": f"{topic} market competitors Bangladesh",
                  "num_queries": 3},
                 verify={"kind": "result_not_empty"},
                 deliverable="market + competitor findings")
        r2 = add("researcher", "research customers and pricing", "research",
                 {"topic": f"{topic} target customers pricing offers",
                  "num_queries": 2},
                 verify={"kind": "result_not_empty"},
                 deliverable="customer + pricing findings")
        plan = add("analyst", "build business plan file", "business_ops",
                   {"action": "plan", "topic": topic, "goal": goal,
                    "body": "{{step1.result}}\n\n{{step2.result}}"},
                   deps=[r1, r2],
                   verify={"kind": "result_contains", "text": "Saved"},
                   deliverable="business plan file")
        cal = add("writer", "build 30-day content calendar", "business_ops",
                  {"action": "content_calendar", "topic": topic, "days": 30},
                  deps=[plan],
                  verify={"kind": "result_contains", "text": "Saved"},
                  deliverable="content calendar CSV")
        leads = add("outreach", "build lead list template", "business_ops",
                    {"action": "lead_list", "topic": topic},
                    deps=[plan],
                    verify={"kind": "result_contains", "text": "Saved"},
                    deliverable="lead list CSV")
        drafts = add("outreach", "draft outreach messages", "business_ops",
                     {"action": "outreach_drafts", "topic": topic},
                     deps=[leads],
                     verify={"kind": "result_contains", "text": "Saved"},
                     deliverable="outreach drafts (NOT sent)")
        add("verifier", "verify all business deliverables", "business_ops",
            {"action": "verify_pack", "topic": topic},
            deps=[cal, drafts],
            verify={"kind": "result_contains", "text": "Verified"},
            deliverable="verification summary")
    elif kind == "outreach":
        r1 = add("researcher", "research outreach targets", "research",
                 {"topic": f"{topic} potential clients leads",
                  "num_queries": 2},
                 verify={"kind": "result_not_empty"},
                 deliverable="target findings")
        leads = add("outreach", "build lead list", "business_ops",
                    {"action": "lead_list", "topic": topic}, deps=[r1],
                    verify={"kind": "result_contains", "text": "Saved"},
                    deliverable="lead list CSV")
        drafts = add("outreach", "draft outreach messages", "business_ops",
                     {"action": "outreach_drafts", "topic": topic},
                     deps=[leads],
                     verify={"kind": "result_contains", "text": "Saved"},
                     deliverable="outreach drafts (NOT sent)")
        add("verifier", "verify outreach pack", "business_ops",
            {"action": "verify_pack", "topic": topic}, deps=[drafts],
            verify={"kind": "result_contains", "text": "Verified"},
            deliverable="verification summary")
    elif kind == "campaign":
        add("operator", "draft campaign in Ads Manager (stop before publish)",
            "browser_autopilot",
            {"action": "run", "goal": goal + " — DRAFT ONLY, stop before "
             "Publish, report every field set. Stay in the already-open "
             "logged-in Ads Manager tab; never incognito/new profile/"
             "login page. Fix validation errors (currency/minimum) "
             "before Next.", "browser": "chrome"},
            verify={"kind": "result_not_empty"},
            deliverable="draft campaign, unpublished")
        gate = gate or "publish campaign / spend"
    else:  # report
        r1 = add("researcher", "research the topic", "research",
                 {"topic": topic, "num_queries": 3},
                 verify={"kind": "result_not_empty"},
                 deliverable="cited research findings")
        fmt = "csv" if any(w in goal.lower() for w in
                           ("csv", "sheet", "spreadsheet", "table", "টেবিল")) \
            else "md"
        rep = add("writer", "write report file", "work_product",
                  {"action": "report", "title": topic.title()[:80],
                   "topic": topic, "format": fmt, "goal": goal,
                   "body": "{{step1.result}}"},
                  deps=[r1],
                  verify={"kind": "result_contains", "text": "Saved"},
                  deliverable=f"report file ({fmt})")
        add("verifier", "verify report file", "work_product",
            {"action": "verify", "title": topic.title()[:80]},
            deps=[rep],
            verify={"kind": "result_contains", "text": "Verified"},
            deliverable="verification summary")

    if gate:
        last = g[-1].id if g else 0
        add("approval", f"APPROVAL NEEDED: {gate}", "speak",
            {"text": f"Prepared everything. Before I {gate}, I need your "
                     f"explicit approval — say 'approve koro' to proceed."},
            deps=[last] if last else [],
            deliverable="user approval", approval=gate)
    return g


def to_plan_steps(graph: list[SubGoal],
                  tool_names: set[str] | None = None) -> list[dict] | None:
    """Graph -> worker plan steps. None if a required tool is missing
    (caller falls back to LLM planner rather than half-running)."""
    if not graph:
        return None
    if tool_names is not None:
        for s in graph:
            if s.tool != "speak" and s.tool not in tool_names:
                return None
    return [{
        "id": s.id,
        "verb": f"[{s.role}] {s.verb}"[:80],
        "tool": s.tool,
        "args": dict(s.args),
        "deps": list(s.deps),
        "verify": s.verify,
        # Audit P0-1: approval was dropped here, so the checkpoint ran
        # as a plain speak step and the task was marked done.
        "approval": s.approval,
        "timeout_s": 1900 if s.tool == "browser_autopilot" else 180 if s.tool in ("research",)
                     else 90,
    } for s in graph]


# ── Execution engine (used by tests + any direct caller) ────────────────────
@dataclass
class GraphResult:
    done: list[int] = field(default_factory=list)
    failed: list[int] = field(default_factory=list)
    blocked_approval: list[int] = field(default_factory=list)
    state: dict = field(default_factory=dict)
    elapsed_s: float = 0.0

    @property
    def ok(self) -> bool:
        return not self.failed


def run_graph(graph: list[SubGoal], executor, *,
              max_parallel: int = 3, budget_s: float = 600.0,
              verify_fn=None, progress=None) -> GraphResult:
    """Execute subgoals respecting deps; parallel where safe.

    executor(subgoal, state) -> str result (raise on failure).
    Failed subgoal: one retry with state['retry']=True (alternative route
    signal), then marked failed; dependents of a failed subgoal are failed
    without running (never fake-complete). Approval subgoals never execute.
    """
    start = time.monotonic()
    res = GraphResult()
    by_id = {s.id: s for s in graph}
    status: dict[int, str] = {}
    lock = threading.Lock()

    def emit(msg):
        if progress:
            try:
                progress(msg)
            except Exception:
                pass

    def run_one(s: SubGoal) -> str:
        if s.approval:
            return "blocked"
        for attempt in (1, 2):
            try:
                with lock:
                    state = dict(res.state)
                state["retry"] = attempt == 2
                out = executor(s, state)
                if verify_fn and not verify_fn(s, out):
                    raise RuntimeError(f"verify failed: {str(out)[:120]}")
                with lock:
                    res.state[f"step{s.id}"] = str(out)[:2000]
                    res.state[s.role] = str(out)[:2000]
                emit(f"✓ [{s.role}] {s.verb}")
                return "done"
            except Exception as e:
                if attempt == 2:
                    emit(f"✗ [{s.role}] {s.verb}: {e}")
                    return "failed"
        return "failed"

    pending = set(by_id)
    while pending:
        if time.monotonic() - start > budget_s:
            for sid in pending:
                status[sid] = "failed"
            break
        ready = [by_id[sid] for sid in sorted(pending)
                 if all(status.get(d) == "done" for d in by_id[sid].deps)]
        # Dependents of failed/blocked: approval-blocked deps still let the
        # checkpoint itself surface; failed deps kill dependents honestly.
        doomed = [sid for sid in sorted(pending)
                  if any(status.get(d) == "failed" for d in by_id[sid].deps)]
        for sid in doomed:
            status[sid] = "failed"
            pending.discard(sid)
        if not ready:
            if doomed:
                continue
            for sid in pending:  # cycle / unsatisfiable
                status[sid] = "failed"
            break
        batch = ready[:max(1, max_parallel)]
        with ThreadPoolExecutor(max_workers=len(batch)) as pool:
            futs = {pool.submit(run_one, s): s.id for s in batch}
            for fut in as_completed(futs):
                sid = futs[fut]
                status[sid] = fut.result()
                pending.discard(sid)
    res.done = [i for i, s in status.items() if s == "done"]
    res.failed = [i for i, s in status.items() if s == "failed"]
    res.blocked_approval = [i for i, s in status.items() if s == "blocked"]
    res.elapsed_s = time.monotonic() - start
    return res


# ── Checkpoint / resume / partial salvage / latency budget ──────────────────
# Long-horizon reliability gap: a crash/restart mid-graph lost everything,
# and one failed branch killed deliverables that could have shipped as an
# honest partial pack. Checkpoint is plain JSON-able dict.

def checkpoint(graph: list[SubGoal], result: GraphResult,
               goal: str = "") -> dict:
    return {"goal": goal,
            "done": sorted(result.done), "failed": sorted(result.failed),
            "blocked_approval": sorted(result.blocked_approval),
            "state": {k: str(v)[:2000] for k, v in result.state.items()},
            "pending": [s.id for s in graph
                        if s.id not in result.done
                        and s.id not in result.failed
                        and s.id not in result.blocked_approval]}


def resume_graph(graph: list[SubGoal], ckpt: dict) -> list[SubGoal]:
    """Subgoals still to run after a checkpoint: pending + failed whose
    deps are done (retryable), never done, never approval-gated."""
    done = set(ckpt.get("done") or [])
    failed = set(ckpt.get("failed") or [])
    out = []
    for s in graph:
        if s.id in done or s.approval:
            continue
        if s.id in failed and not all(d in done for d in s.deps):
            continue  # dep failed: honestly dead, do not resurrect
        out.append(s)
    return out


def salvage_report(graph: list[SubGoal], result: GraphResult) -> str:
    """Honest partial-deliverable summary: what shipped, what failed,
    what waits on approval. Never calls a partial pack 'done'."""
    by_id = {s.id: s for s in graph}
    lines = []
    if result.done:
        lines.append("Delivered: " + "; ".join(
            by_id[i].deliverable or by_id[i].verb
            for i in sorted(result.done) if i in by_id))
    if result.failed:
        lines.append("Failed (not delivered): " + "; ".join(
            by_id[i].deliverable or by_id[i].verb
            for i in sorted(result.failed) if i in by_id))
    if result.blocked_approval:
        lines.append("Waiting your approval: " + "; ".join(
            by_id[i].approval for i in sorted(result.blocked_approval)
            if i in by_id))
    if result.failed and result.done:
        lines.append("PARTIAL pack — finished parts are real, failed "
                     "parts are listed above, nothing faked.")
    return "\n".join(lines) or "Nothing ran."


_LATENCY_BUDGETS = {  # seconds, per goal kind: fast first, escalate
    "simple": 20, "compound_browser": 90, "campaign": 240,
    "report": 300, "outreach": 300, "business": 600,
}


def latency_budget(goal: str) -> dict:
    """Per-kind wall-clock budget + per-step deadline. A step eating
    >40% of budget must report progress instead of silent stall."""
    kind = classify_goal(goal)
    total = _LATENCY_BUDGETS.get(kind, 120)
    return {"kind": kind, "total_s": total,
            "step_deadline_s": max(15, int(total * 0.4)),
            "progress_report_after_s": 10}
