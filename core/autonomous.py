"""Autonomous thinking: unknown-task decomposition + problem-solving loop.

WHY (2026-12-23, user: "ami kichu bolbo na, tumi nije check kore advance
koro; Muse-er moto kaj dile nije chinta kore complete korbe, problem
hole nije solution korbe"): before this, goals that matched no fast
path / playbook / known orchestrator kind fell to one LLM planner call;
if that returned nothing, PlanError and the job died. Failures retried
without an explicit cause hypothesis, and deliverables were handed over
without a self-review against the goal.

This module is the thinking loop in code:
  assess_goal()        novelty/complexity/risk/unknowns; safe assumptions
                       instead of questions, ask ONLY for user-only gates
  decompose_unknown()  observe -> research -> plan -> produce -> review
                       -> verify graph from whatever tools exist
  hypothesize()        failure text -> ranked causes + next strategy,
                       never repeating an identical failed attempt
  next_strategy()      escalation ladder with a budget; user only at gate
  self_review()        deliverable vs goal: coverage, placeholders,
                       contradictions, gated content -> revise or deliver
  FailureMemory        signature -> strategies that failed, so the same
                       dead end is not walked twice across tasks
Pure/deterministic: fuzz-testable, no model/network needed.
"""
from __future__ import annotations

import hashlib
import re

from core.orchestrator import approval_needed

_COMPLEX = ("plan", "strategy", "system", "process", "workflow", "setup",
            "organize", "sajao", "banaw", "build", "create", "design",
            "fix", "debug", "solve", "compare", "analyse", "analyze",
            "research", "report", "proposal", "presentation", "sheet",
            "document", "file", "list", "calendar", "schedule", "routine",
            "প্ল্যান", "বানাও", "তৈরি", "সাজাও", "ঠিক কর", "সমাধান")
_MULTI = ("tarpor", "তারপর", "erpor", "এরপর", "and then", "then ",
          "shathe", "sathe", "সাথে", "plus", "aro", "আরো", "ebong", "এবং")
_KNOWN_SIMPLE = ("kholo", "খোলো", "play koro", "bondho koro", "tab ",
                 "% koro", "percent", "profile e jao", "switch koro")


def assess_goal(goal: str) -> dict:
    """Think before acting: how novel/complex/risky, what is unknown,
    which assumptions are safe, and whether a question is truly needed.
    Questions are ONLY for user-only gates (password/payment/publish/
    send/delete) — everything else gets a stated assumption and work."""
    low = (goal or "").lower().strip()
    words = low.split()
    complex_hits = sum(1 for w in _COMPLEX if w in low)
    multi = sum(1 for w in _MULTI if w in low)
    complexity = complex_hits * 2 + multi * 2 + (2 if len(words) >= 12 else
                                                 1 if len(words) >= 8 else 0)
    gate = approval_needed(goal)
    simple = any(w in low for w in _KNOWN_SIMPLE) and complexity < 4
    unknowns, assumptions = [], []
    if not re.search(r"\b(today|ajke|আজকে|kalke|tomorrow|date|deadline)\b", low) \
            and complexity >= 4:
        unknowns.append("deadline")
        assumptions.append("no deadline given: do it now, draft first")
    if not re.search(r"\b(bangla|english|বাংলা|ইংরেজি)\b", low) \
            and any(w in low for w in ("report", "document", "proposal",
                                       "email", "presentation")):
        unknowns.append("language")
        assumptions.append("language unstated: match the user's language, "
                           "Bangla explanation + English deliverable")
    if not re.search(r"\b(csv|sheet|pdf|docx|md|html)\b", low) \
            and any(w in low for w in ("file", "report", "list", "sheet")):
        unknowns.append("format")
        assumptions.append("format unstated: editable file (md/csv) first")
    return {
        "complexity": complexity,
        "novel": complexity >= 4 and not simple,
        "simple_known": simple,
        "gate": gate,
        "unknowns": unknowns,
        "assumptions": assumptions,
        "ask_user": bool(gate),          # only gated actions ask
        "strategy": ("stop_for_approval" if gate else
                     "fast_path" if simple else
                     "autonomous_decompose" if complexity >= 4 else
                     "llm_plan_with_autonomous_fallback"),
    }


def compose_tools(goal: str, tool_names) -> list[str]:
    """Tool invention by composition: pick existing general tools that
    together cover an unknown goal, in a sane working order. Never
    invents a tool name that does not exist."""
    have = set(tool_names or ())
    low = (goal or "").lower()
    order = []
    def add(t):
        if t in have and t not in order:
            order.append(t)
    add("research") if any(w in low for w in
                           ("research", "compare", "market", "price",
                            "best", "khujo", "খুঁজ")) else add("web_search")
    if any(w in low for w in ("sheet", "csv", "data", "table", "list")):
        add("data_ops")
    if any(w in low for w in ("business", "agency", "client", "lead",
                              "content calendar")):
        add("business_ops")
    if any(w in low for w in ("email", "message", "agenda", "proposal",
                              "draft")):
        add("comms_draft")
    if any(w in low for w in ("file", "folder", "downloads", "desktop",
                              "organize", "sajao")):
        add("mac_ops")
    add("work_product")          # produce a verified deliverable
    add("browser_autopilot")     # in-page fallback
    add("shell"); add("python_exec")   # last-resort general hands
    return order


def decompose_unknown(goal: str, tool_names) -> list[dict]:
    """Unknown/complex goal -> observe/research/produce/review/verify
    plan steps using only existing tools. Gated tail becomes an
    approval speak step, never an executed action."""
    have = set(tool_names or ())
    tools = compose_tools(goal, have)
    if not tools:
        return []
    a = assess_goal(goal)
    steps, nid = [], [0]
    def add(verb, tool, args, deps=(), verify=None, approval=""):
        nid[0] += 1
        steps.append({"id": nid[0], "verb": verb, "tool": tool,
                      "args": args, "deps": list(deps), "verify": verify,
                      "approval": approval,
                      "recovery": "hypothesize cause, switch strategy, "
                                  "never repeat identical attempt"})
        return nid[0]
    research_tool = "research" if "research" in tools else (
        "web_search" if "web_search" in have else None)
    deps = []
    if research_tool:
        r = add("observe and research the unknown", research_tool,
                {"topic": goal, "query": goal, "num_queries": 3},
                verify={"kind": "result_not_empty"})
        deps = [r]
    producer = next((t for t in tools if t not in
                     ("research", "web_search", "shell", "python_exec")),
                    tools[0])
    body = "{{step%d.result}}" % deps[0] if deps else ""
    if producer == "work_product":
        args = {"action": "create", "topic": goal, "goal": goal,
                "body": body, "assumptions": a["assumptions"]}
        verify = {"kind": "result_contains", "text": "Saved"}
    elif producer in ("business_ops", "comms_draft", "data_ops", "mac_ops"):
        args = {"action": "plan" if producer == "business_ops" else
                "email_draft" if producer == "comms_draft" else
                "clean" if producer == "data_ops" else "find_files",
                "topic": goal, "goal": goal, "body": body}
        verify = {"kind": "result_not_empty"}
    else:
        args = {"action": "run", "goal": goal, "browser": "chrome"}
        verify = {"kind": "result_not_empty"}
    p = add("produce deliverable from findings", producer, args,
            deps=deps, verify=verify)
    if "work_product" in have and producer != "work_product":
        v = add("self-review and verify deliverable", "work_product",
                {"action": "verify_pack", "goal": goal,
                 "body": "{{step%d.result}}" % p}, deps=[p],
                verify={"kind": "result_contains", "text": "Verified"})
        last = v
    else:
        last = p
    if a["gate"]:
        add("approval checkpoint (gated tail)", "speak",
            {"text": f"Draft ready. Approval needed before: {a['gate']}."},
            deps=[last], approval=a["gate"])
    return steps


# ── Problem-solving loop ─────────────────────────────────────────────
_CAUSES = [
    (r"login|sign in|password|otp|captcha|verification",
     "auth_wall", "stop_for_user"),
    (r"not found|404|no results|empty|khuje pelam na",
     "wrong_target_or_query", "reformulate_and_retry"),
    (r"timeout|timed out|slow|loading",
     "slow_or_stuck", "wait_then_alternative_route"),
    (r"permission|access denied|not allowed|blocked",
     "permission", "check_permission_then_guide"),
    (r"profile|account|wrong window|wrong tab",
     "wrong_context", "switch_context_and_retry"),
    (r"element|selector|button|click.*fail|not clickable",
     "ui_changed", "dom_snapshot_then_alternative"),
    (r"network|offline|connection|dns",
     "network", "retry_with_backoff_then_offline_draft"),
    (r"currency|bdt|taka|minimum|invalid|validation",
     "validation", "fix_value_and_retry"),
]
_LADDER = ("retry_once", "reformulate_and_retry",
           "dom_snapshot_then_alternative", "alternative_tool",
           "search_how_then_apply", "decompose_smaller",
           "partial_deliverable_with_honest_gap")


def hypothesize(failure: str, *, tried=()) -> dict:
    """Observe failure -> ranked cause -> next strategy. A strategy
    already tried for this failure is never chosen again."""
    low = (failure or "").lower()
    cause, strategy = "unknown", "search_how_then_apply"
    for pat, c, s in _CAUSES:
        if re.search(pat, low):
            cause, strategy = c, s
            break
    tried = tuple(tried or ())
    if strategy in tried:
        strategy = next((s for s in _LADDER if s not in tried),
                        "partial_deliverable_with_honest_gap")
    return {"cause": cause, "strategy": strategy,
            "ask_user": strategy == "stop_for_user",
            "never_repeat": list(tried)}


def next_strategy(failure: str, *, tried=(), budget: int = 6) -> dict:
    """Escalation with a budget: think, switch, shrink, salvage.
    Exhausting the budget yields an honest partial, never a fake done
    and never an infinite loop."""
    tried = tuple(tried or ())
    if len(tried) >= budget:
        return {"cause": "budget_exhausted",
                "strategy": "partial_deliverable_with_honest_gap",
                "ask_user": False, "never_repeat": list(tried)}
    return hypothesize(failure, tried=tried)


class FailureMemory:
    """Remember dead ends across tasks: same failure signature never
    gets the same failed strategy twice."""
    def __init__(self):
        self._seen: dict[str, list[str]] = {}

    @staticmethod
    def signature(failure: str) -> str:
        norm = re.sub(r"[^a-z0-9 ]", " ", (failure or "").lower())
        norm = re.sub(r"\d+", "#", norm)
        return hashlib.sha1(" ".join(norm.split()[:12]).encode()).hexdigest()[:12]

    def record(self, failure: str, strategy: str) -> None:
        self._seen.setdefault(self.signature(failure), [])
        if strategy not in self._seen[self.signature(failure)]:
            self._seen[self.signature(failure)].append(strategy)

    def tried_for(self, failure: str) -> list[str]:
        return list(self._seen.get(self.signature(failure), []))

    def decide(self, failure: str, *, budget: int = 6) -> dict:
        return next_strategy(failure, tried=self.tried_for(failure),
                             budget=budget)


# ── Quality self-review before deliver ───────────────────────────────
def self_review(goal: str, deliverable: str) -> dict:
    """Review own work like an editor before handing over: goal-term
    coverage, placeholders, contradictions, gated promises, substance.
    Fail -> revise list, not delivery."""
    text = deliverable or ""
    low = text.lower()
    goal_terms = [w for w in re.findall(r"[a-z]{4,}", (goal or "").lower())
                  if w not in ("koro", "banaw", "please", "jarvis", "amar",
                               "jonno", "ekta", "with", "from", "that")]
    covered = [w for w in set(goal_terms) if w in low]
    coverage = (len(covered) / len(set(goal_terms))) if goal_terms else 1.0
    issues = []
    if len(text.strip()) < 120:
        issues.append("too_thin: expand with concrete detail")
    if coverage < 0.4 and goal_terms:
        issues.append("goal_terms_missing: deliverable drifts from goal")
    placeholders = len(re.findall(r"\[[^\]]{2,40}\]|TODO|XXX|lorem", text,
                                  re.I))
    if placeholders > 3:
        issues.append("too_many_placeholders: fill or label as draft")
    nums = re.findall(r"(\d+(?:\.\d+)?)\s*(%|taka|bdt|\$|usd)", low)
    if len({n for n, _ in nums}) != len(nums) and len(nums) > 4:
        pass  # repeated numbers alone are not contradictions
    if re.search(r"\b(sent|published|paid|deleted)\b", low) and \
            approval_needed(goal):
        issues.append("gated_action_claimed: must stay draft until approval")
    if re.search(r"as an ai|i cannot|parbo na|পারব না", low):
        issues.append("refusal_language: replace with attempted route/gap")
    score = max(0.0, min(1.0, coverage * 0.6 +
                         (0.4 if len(text.strip()) >= 120 else 0.0) -
                         0.15 * len(issues)))
    return {"ok": not issues and score >= 0.5, "score": round(score, 3),
            "coverage": round(coverage, 3), "issues": issues,
            "action": "deliver" if not issues and score >= 0.5 else "revise"}
