"""
Goal → steps planner.

Calls a Gemini SMART model with the live tool catalogue and asks for a short
JSON plan. The plan is validated against the catalogue (no made-up tools, no
dependency cycles) before being committed to the task store.

Every step is one tool call. The worker picks them up in dependency order,
runs them, verifies, and marks done. The planner itself never runs tools.
"""
from __future__ import annotations

import json
from typing import Any, Callable, Iterable

from core import gemini as _gem
from core import tasks as _tasks


# How many steps a single plan may contain. Guard against runaway plans; a
# goal that needs more is better split by the user into separate asks.
_MAX_STEPS = 40


_SYSTEM_PROMPT = """\
You are the planning brain of a voice assistant.

Your only job: take the user's goal and produce a JSON plan that is a list of
1 to {max_steps} concrete, single-tool steps. The worker will execute each
step with the named tool and arguments. You do NOT execute anything yourself.

Rules:
  1. Every step must use a tool that appears in the TOOL CATALOGUE below. Do
     not invent tools. Do not merge several actions into one step.
  2. Each step is an object with keys: id (1-based integer), verb (3-6 word
     human label), tool (tool name, exact), args (object, may be empty),
     deps (list of step ids this depends on, empty for independent steps),
     verify (optional short spec — see VERIFIER SPEC).
  3. Order the array in dependency order. A step may only depend on steps
     with smaller id.
  4. Prefer parallelism where it is safe — leave deps empty when steps do
     not read each other's output.
  5. For any job of several steps on a website (forms, bookings, orders, account
     switchers, dashboards, comparing, an ALREADY OPEN web app), use a SINGLE step with tool \"browser_autopilot\" and args
     {{\"action\": \"run\", \"goal\": \"<the full user goal, every detail>\"}}!
     NEVER navigate away from the user's open web app (for example, if Chrome is
     already on adsmanager.facebook.com, NEVER go_to admanager.google.com!).
     Never call open_app for websites — use browser_control go_to instead.
  6. Keep it short. Do not plan verifications of verifications. If a step's
     outcome is self-evident (e.g. closing a tab), omit verify. Browser
     navigation/type/play steps MUST carry a verify (url_contains the
     domain, page_contains the typed text, url_contains "/watch").
  6b. COMPOUND GOALS ARE ONE JOB: "incognito khule ChatGPT te hello likhe
     send koro" = go_to chatgpt.com with incognito=true, then type, then
     press Enter — every clause, in order, deps chained. Never drop the
     tail of a goal. A known site (ChatGPT, Facebook, Gmail, YouTube...)
     opens by DIRECT URL — never Google-search the site name. Typing into
     a chat box: type with a placeholder selector hint (e.g. "Ask
     ChatGPT"), then press Enter only if the user said send/pathao.
  7. If the goal is a single request that fits one tool call, return a
     one-step plan — that is still a valid plan.
  8. NEVER give up on the first reading. If no single tool obviously fits,
     think like an operator: search/research for how it is done, inspect the
     current state first (browser get_state, screen, files), break the goal
     into smaller steps, or use a general tool (browser_autopilot,
     computer_control, shell, python_exec, web_search, research) to find a
     way. A missing dedicated tool is NOT impossibility.
     Only if the goal truly cannot be done with any tool or combination —
     it needs a secret/password/payment only the user can give, a physical
     action, or something outside this machine — return a single \"speak\"
     step naming exactly that blocker and what you would need. (The worker
     treats speak as a no-op that just logs.)

VERIFIER SPEC (optional per step):
  {{\"kind\": \"result_contains\", \"text\": \"<substring\">}}
  {{\"kind\": \"result_not_empty\"}}
  {{\"kind\": \"stdout_contains\", \"text\": \"<substring>\"}}   (shell/python_exec — stdout only)
  {{\"kind\": \"exit_zero\"}}                                     (shell/python_exec)
  {{\"kind\": \"url_contains\", \"text\": \"<substring>\"}}      (browser)
  {{\"kind\": \"url_changed\"}}                                   (browser)
  {{\"kind\": \"page_contains\", \"text\": \"<substring>\"}}      (browser)
  {{\"kind\": \"file_exists\", \"path\": \"<path>\", \"non_empty\": true}}

OUTPUT FORMAT
Return ONLY a JSON object of the form:
  {{\"plan\": [ {{step}}, {{step}}, ... ]}}
No prose. No markdown fences. No commentary.
"""


# Always offered to the planner, whatever the goal wording: the general
# tools that let it find a way when no dedicated tool fits.
_CORE_TOOLS = {
    "browser_control", "browser_autopilot", "computer_control", "open_app",
    "web_search", "research", "shell", "python_exec", "file_controller",
    "screen_process", "send_message", "todo", "reminder",
    "work_product", "business_ops", "mac_ops", "comms_draft", "data_ops",
    "self_diagnose", "pc_info", "pc_control", "pc_operator",
    "phone", "solve", "memory", "activity", "routine", "scam_check", "backup",
}
_STOP = {"the", "a", "an", "to", "of", "in", "on", "for", "and", "or",
         "my", "me", "please", "jarvis", "koro", "kore", "dao", "ta", "te"}


def _select_declarations(declarations, goal: str, limit: int = 28):
    """Keep the catalogue the planner must read small and relevant.

    Sending every tool (~70, with descriptions) on every plan/replan is
    slow and makes routing worse. Score by goal-word overlap, always keep
    the general-purpose core tools, cap the list. Short/vague goals keep
    everything rather than risk hiding the one tool that fits.
    """
    decls = list(declarations or ())
    words = {w.strip(".,!?").lower() for w in str(goal or "").split()}
    words = {w for w in words if len(w) > 2 and w not in _STOP}
    if len(decls) <= limit or len(words) < 2:
        return decls
    def name_of(d):
        return d.get("name") if isinstance(d, dict) else getattr(d, "name", "")
    def score(d):
        name = str(name_of(d) or "")
        desc = d.get("description") if isinstance(d, dict) else getattr(d, "description", "")
        hay = (name.replace("_", " ") + " " + str(desc or "")).lower()
        return sum(3 if w in name else 1 for w in words if w in hay)
    ranked = sorted(decls, key=score, reverse=True)
    keep, seen = [], set()
    for d in ranked:
        n = name_of(d)
        if n in _CORE_TOOLS or score(d) > 0:
            if n not in seen:
                keep.append(d); seen.add(n)
        if len(keep) >= limit:
            break
    for d in decls:  # core tools even if they scored zero / ranked low
        n = name_of(d)
        if n in _CORE_TOOLS and n not in seen:
            keep.append(d); seen.add(n)
    return keep or decls


def _describe_catalogue(declarations: Iterable[dict | Any]) -> str:
    """Render the tool catalogue as a short string the planner can scan,
    including parameter names so the planner never invents fake args."""
    lines: list[str] = []
    for d in declarations or ():
        try:
            name = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
            desc = (d.get("description") if isinstance(d, dict)
                    else getattr(d, "description", "")) or ""
            params = (d.get("parameters") if isinstance(d, dict)
                      else getattr(d, "parameters", None))
            props = {}
            if isinstance(params, dict):
                props = params.get("properties") or {}
            elif params is not None:
                props = getattr(params, "properties", None) or {}
            arg_keys = ", ".join(list(props.keys())[:10]) if isinstance(props, dict) else ""
        except Exception:
            continue
        if not name:
            continue
        desc = " ".join(str(desc).split())
        arg_tag = f" [args: {arg_keys}]" if arg_keys else ""
        lines.append(f"- {name}{arg_tag}: {desc[:110]}")
    return "\n".join(lines)


def _live_browser_context() -> str:
    """Snapshot open Chrome windows/tabs (incl. incognito) so the planner
    acts on real state instead of guessing which tab is front (20-bag:
    Jarvis claimed YouTube was on screen while ChatGPT was)."""
    try:
        from actions import _mac_chrome as _mc
        if _mc.available() and _mc.is_running("chrome"):
            # Freefall pattern: one osascript fork for url+title
            # (was two), state reused; old reads remain the fallback.
            try:
                _st = _mc.browser_state("chrome")
                url, title = _st.get("url",""), _st.get("title","")
            except Exception:
                url = _mc.active_url("chrome") or ""
                title = _mc.active_title("chrome") or ""
            lines = []
            if url:
                lines.append(
                    f"LIVE BROWSER STATE: front tab is {url} "
                    f"(title: {title[:90]}). Stay on this site unless the "
                    "goal explicitly asks for a different URL.")
            try:
                tabs = _mc.list_tabs("chrome")[:14]
            except Exception:
                tabs = []
            for t in tabs:
                mark = "*" if t.get("active") else " "
                mode = t.get("mode") or ""
                lines.append(
                    f" {mark} win{t.get('window')} tab{t.get('tab')} "
                    f"[{mode}] {str(t.get('title',''))[:60]} "
                    f"{str(t.get('url',''))[:90]}")
            if lines:
                lines.append(
                    "Reuse/switch to an existing matching tab instead of "
                    "opening duplicates; incognito windows are separate "
                    "from normal windows.")
                return "\n".join(lines) + "\n\n"
    except Exception:
        pass
    return ""


class PlanError(RuntimeError):
    pass


def _auto_verify(tool: str, args: dict) -> dict | None:
    """Attach a real verifier when the planner omitted one.

    Maturity = no step is 'done' on faith. Navigation must land on the
    domain, typing must report Typed, a video must reach /watch, a search
    must return something. Unknown shapes stay unverified (worker still
    failure-checks the result string)."""
    if tool == "web_search":
        return {"kind": "result_not_empty"}
    if tool in ("work_product", "business_ops"):
        act = str(args.get("action") or "").lower()
        if act in ("verify", "verify_pack"):
            return {"kind": "result_contains", "text": "Verified"}
        return {"kind": "result_contains", "text": "Saved:"}
    if tool != "browser_control":
        return None
    action = str(args.get("action") or "").lower()
    if action in ("go_to", "navigate", "new_tab"):
        url = str(args.get("url") or "")
        m = __import__("re").search(r"https?://(?:www\.)?([^/]+)", url)
        if args.get("incognito") and not url:
            return {"kind": "result_contains", "text": "incognito"}
        if m:
            return {"kind": "url_contains", "text": m.group(1)}
    if action == "search":
        eng = str(args.get("engine") or "google").lower()
        return {"kind": "url_contains",
                "text": "youtube.com" if eng == "youtube" else "google."}
    if action in ("type", "smart_type", "dom_type"):
        return {"kind": "result_contains", "text": "Typed"}
    if action in ("click", "smart_click", "dom_click"):
        return {"kind": "result_contains", "text": "Clicked"}
    if action == "dom_select":
        return {"kind": "result_contains", "text": "Selected"}
    if action == "dom_wait":
        return {"kind": "result_contains", "text": "Found"}
    if action == "click_video":
        return {"kind": "url_contains", "text": "/watch"}
    if action == "press" and str(args.get("key", "")).lower() == "enter":
        return None  # page_contains needs the typed text; planner sets it
    if action in ("transfer_tabs", "resize_window", "arrange_windows",
                  "window_layout", "open_profile", "switch_profile",
                  "arrange_profiles"):
        return {"kind": "result_contains", "text": "Verified"}
    if action in ("close_tab", "close_all_tabs"):
        return {"kind": "result_contains", "text": "Closed"}
    if action in ("scroll", "back", "forward", "reload", "next_tab",
                  "prev_tab", "switch_tab", "reopen_tab"):
        return {"kind": "result_not_empty"}
    return None


def _validate(plan: dict, tool_names: set[str]) -> list[dict]:
    if not isinstance(plan, dict) or "plan" not in plan:
        raise PlanError("plan missing 'plan' key")
    raw = plan["plan"]
    if not isinstance(raw, list) or not raw:
        raise PlanError("plan must be a non-empty list")
    if len(raw) > _MAX_STEPS:
        raise PlanError(f"plan too long ({len(raw)} > {_MAX_STEPS})")
    seen_ids: set[int] = set()
    cleaned: list[dict] = []
    for i, step in enumerate(raw, start=1):
        if not isinstance(step, dict):
            raise PlanError(f"step {i} is not an object")
        sid = int(step.get("id", i))
        if sid in seen_ids:
            raise PlanError(f"duplicate step id {sid}")
        seen_ids.add(sid)
        tool = str(step.get("tool", "")).strip()
        if tool != "speak" and tool not in tool_names:
            raise PlanError(f"step {sid} uses unknown tool {tool!r}")
        deps = step.get("deps") or []
        if not isinstance(deps, list):
            raise PlanError(f"step {sid} deps is not a list")
        for d in deps:
            if int(d) >= sid:
                raise PlanError(f"step {sid} depends on later/self id {d}")
            if int(d) not in seen_ids:
                raise PlanError(f"step {sid} depends on unknown id {d}")
        try:
            timeout_s = int(step.get("timeout_s") or 0) or None
        except Exception:
            timeout_s = None
        if timeout_s is not None:
            timeout_s = max(10, min(900, timeout_s))
        args = dict(step.get("args") or {})
        verify = step.get("verify") or _auto_verify(tool, args)
        # Audit P0-1: a gated step must carry its approval reason even
        # when the planner model forgot to mark it. Derived in code from
        # the tool/args/verb — publish/spend/send/delete/password and
        # LVL3 tools stop for the user, drafts/preparation do not.
        _approval = str(step.get("approval") or "")
        if not _approval and tool != "speak":
            try:
                from core.approval import live_gate_reason as _lgr
                _approval = _lgr(tool, args,
                                 str(step.get("verb") or ""))
            except Exception:
                _approval = ""
        cleaned.append({
            "id":     sid,
            "verb":   str(step.get("verb", f"step {sid}"))[:80],
            "tool":   tool,
            "args":   args,
            "deps":   [int(d) for d in deps],
            "verify": verify,
            "timeout_s": timeout_s,
            "recovery": str(step.get("recovery") or ""),
            "approval": _approval,
        })
    return cleaned


def plan_goal(goal: str,
              declarations: Iterable[dict | Any],
              log: Callable[[str], None] | None = None) -> list[dict]:
    """Ask the model for a plan, validate it, return the cleaned steps.
    Raises PlanError on structural problems. Caller commits to the task store."""
    tool_names = set()
    for d in declarations or ():
        try:
            n = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
        except Exception:
            n = None
        if n:
            tool_names.add(n)

    # Intent & context first (2026-12-23): real goal/why/conditions
    # before literal words. Clarify ONLY gated-missing-target/amount or
    # unresolved irreversible referent; vague-but-safe gets assumptions
    # and work starts. The INTENT log line is the visible thinking.
    try:
        from core.intent_notify import understand_intent
        _intent = understand_intent(goal)
        if log:
            log(f"[Intent] domain={_intent['domain']} "
                f"real_goal={_intent['real_goal'][:70]} "
                f"why={_intent['why'][:50]} "
                f"conditions={_intent['conditions']} "
                f"assumptions={len(_intent['assumptions'])} "
                f"clarify={bool(_intent['clarify'])}")
        if _intent["clarify"]:
            q = _intent["clarify"]["question"]
            opts = _intent["clarify"].get("options") or []
            if opts:
                q += " Options: " + " / ".join(opts)
            return _validate({"plan": [{
                "id": 1, "verb": "ask one clarifying question",
                "tool": "speak", "args": {"text": q}, "deps": [],
                "verify": None, "approval": _intent["gate"] or "",
                "recovery": "answer resolves target/amount, then plan",
            }]}, tool_names)
    except Exception:
        pass

    # Fast-path brain: obvious daily commands (share price, incognito,
    # YouTube search/play, open a known site) get a ready plan locally in
    # microseconds instead of paying a Gemini planner round-trip. Anything
    # ambiguous falls through to the LLM planner unchanged.
    # Freefall execution layer: exact instant command or grammar
    # lines dispatch locally in microseconds, streaming line-by-line,
    # max 6/turn. Anything inexact falls through to fast_plan/LLM
    # unchanged (whole-or-none, negation-safe, flag-gated).
    try:
        from core.freefall_exec import (decide as _ff_decide,
                                        grammar_to_steps as _ff_steps,
                                        StreamingDispatcher as _ff_disp)
        _ff = _ff_decide(goal)
        if log:
            log(f"[Decider] tier={_ff['tier']} instant="
                f"{bool(_ff['instant'])} risky={_ff['risky']}")
        _ff_lines = None
        if _ff["instant"] is not None:
            _c = _ff["instant"]
            _ff_lines = [_c["verb"] + (" " + _c["target"] if _c["target"] else "")]
        elif "\n" in goal.strip():
            _ff_lines = goal.strip().splitlines()
        if _ff_lines:
            _collected = []
            _disp = _ff_disp(_collected.append)
            for _ln in _ff_lines:      # stream: line complete -> dispatch
                _disp.feed(_ln + "\n")
            _disp.finish()
            if not _disp.failed and _collected:
                _steps = _ff_steps(
                    [c["verb"] + (" " + c["target"] if c["target"] else "")
                     + "".join(f" {k}={v}" for k, v in c["opts"].items())
                     for c in _collected], tool_names)
                if _steps:
                    if log:
                        log(f"[Planner] freefall instant/grammar plan "
                            f"({len(_steps)} step) for: {goal[:80]}")
                    return _validate({"plan": _steps}, tool_names)
    except Exception:
        pass
    try:
        from core.fast_intent import fast_plan
        from core.orchestrator import is_long_horizon as _lh
        # Long-horizon goals must never be half-eaten by the fast path
        # (22-bag class: 'campaign banaw...' -> bare go_to, tail dropped).
        ready = None if _lh(goal) else fast_plan(goal, tool_names)
        if ready:
            if log:
                log(f"[Planner] fast-path plan ({len(ready)} step) for: {goal[:80]}")
            return _validate({"plan": ready}, tool_names)
    except Exception:
        pass

    # In-page workflow playbooks (Skydive pattern: Sheets/Figma/CapCut/
    # form/table/analytics): deterministic steps with per-step verify +
    # recovery, before generic orchestrator/LLM improvisation.
    try:
        from core.inpage_workflows import workflow_plan
        wf = workflow_plan(goal)
        if wf and all(s["tool"] == "speak" or s["tool"] in tool_names
                      for s in wf):
            if log:
                log(f"[Planner] in-page workflow ({len(wf)} steps): "
                    f"{goal[:80]}")
            return _validate({"plan": wf}, tool_names)
    except Exception:
        pass

    # Long-horizon orchestrator: business/report/outreach/campaign goals
    # decompose into a sub-agent graph in code (researcher/analyst/writer/
    # outreach/verifier + approval gate) instead of hoping one LLM plan
    # invents that structure. Falls through if tools are missing.
    try:
        from core.orchestrator import decompose, to_plan_steps
        graph_steps = to_plan_steps(decompose(goal), tool_names)
        if graph_steps:
            if log:
                log(f"[Planner] orchestrator graph ({len(graph_steps)} "
                    f"sub-agents) for: {goal[:80]}")
            return _validate({"plan": graph_steps}, tool_names)
    except Exception:
        pass

    # Autonomous thinking: novel/complex goals with no known playbook
    # decompose in code (observe/research/produce/review/verify) instead
    # of depending on one LLM plan; LLM remains for the rest, with this
    # as fallback so planner failure never kills the job.
    try:
        from core.autonomous import assess_goal, decompose_unknown
        if assess_goal(goal)["strategy"] == "autonomous_decompose":
            steps = decompose_unknown(goal, tool_names)
            if steps:
                if log:
                    log(f"[Planner] autonomous decompose ({len(steps)} "
                        f"steps): {goal[:80]}")
                return _validate({"plan": steps}, tool_names)
    except Exception:
        pass

    system = _SYSTEM_PROMPT.format(max_steps=_MAX_STEPS)
    catalogue = _describe_catalogue(_select_declarations(declarations, goal))
    browser_ctx = _live_browser_context()
    user = (
        f"TOOL CATALOGUE:\n{catalogue}\n\n"
        f"{browser_ctx}"
        f"GOAL: {goal}\n\n"
        "Return only the JSON object."
    )

    if log:
        log(f"[Planner] planning goal: {goal[:80]}")

    # Model routing: short/simple goals plan on the FAST tier (lite models
    # measured ~0.6s vs ~1.1s+ and the plan is 1-3 obvious steps); long or
    # multi-step goals keep SMART. Replanning (recovery) always SMART —
    # that is where reasoning quality actually decides success. Live voice
    # stays on the Live Flash model either way: its job is hearing/speaking
    # and tool choice, and a bigger Live model would add latency to every
    # syllable without fixing tool/network waits.
    from core.model_router import difficulty as _diff
    _level = _diff(goal, steps=6 if len(goal) > 220 else 0)
    _hard = _level == "hard"
    if log:
        log(f"[Router] difficulty={_level} tier="
            f"{'hard' if _hard else 'fast/smart'}")
    # Model router (2026-12-23 Minimax round): the tier is decided by the
    # router from the goal's difficulty, and the provider chain actually
    # runs (Gemini first, then any free provider the user configured).
    from core.model_router import call_json as _mr_json
    raw, _prov = _mr_json(
        "\n\n".join([system, user]), goal=goal, steps=6 if len(goal) > 220 else 0,
        timeout_s=20.0,
        gemini_call=lambda pr, tier: _gem.as_json(
            [pr], tier=tier, timeout_ms=12_000, default=None),
    )
    if log and _prov:
        log(f"[Router] provider={_prov}")
    if raw is None and not _hard:
        # FAST produced nothing usable — one SMART attempt before failing.
        raw = _gem.as_json(
            [system, user], tier=_gem.SMART, timeout_ms=12_000, default=None)
    if raw is None:
        try:
            from core.autonomous import decompose_unknown
            steps = decompose_unknown(goal, tool_names)
            if steps:
                if log:
                    log("[Planner] LLM empty -> autonomous fallback")
                return _validate({"plan": steps}, tool_names)
        except Exception:
            pass
        raise PlanError("planner returned nothing")
    try:
        return _validate(raw, tool_names)
    except Exception as _ve:
        if _hard:
            raise
        raw2 = _gem.as_json(
            [system, user + f"\nPrevious plan invalid: {_ve}. "
             "Return a valid plan only."],
            tier=_gem.HARD, timeout_ms=20_000, default=None)
        if raw2 is None:
            raise
        return _validate(raw2, tool_names)


def commit_plan(goal: str, steps: list[dict]) -> int:
    """Insert a plan into the task store, return the new task id."""
    task_id = _tasks.create_task(goal)
    # step id in plan → sqlite row id, so deps can be rewritten
    id_map: dict[int, int] = {}
    for s in steps:
        row_id = _tasks.add_step(
            task_id=task_id,
            idx=s["id"],
            verb=s["verb"],
            tool=s["tool"],
            args=s["args"],
            deps=[id_map[d] for d in s["deps"]],
            verify=s["verify"],
            timeout_s=s.get("timeout_s"),
            approval=s.get("approval") or None,
        )
        id_map[s["id"]] = row_id
    _tasks.set_task_status(task_id, "planned")
    return task_id


# ── Replanner ────────────────────────────────────────────────────────────────

_REPLAN_SYSTEM = """\
You are the replanning brain of a voice assistant. An earlier plan is partway
through. One step just failed in a way the arg-level repair pass could not
fix. Your job: return a NEW short plan for the REMAINING work only.

You will receive:
  - the original goal
  - the steps that already completed (and their short results)
  - the step that failed (with tool, args, and why it failed)

Rules:
  1. Return 1 to {max_steps} concrete, single-tool steps that finish the
     goal from where things stand. Never repeat work already marked done.
  2. If the failed step is retryable with a different approach (different
     tool, different args, different sequence), include that approach.
  3. If the failed step was non-essential, you may skip it and continue.
  4. Do not give up because one approach failed. Try a genuinely different
     route first: another tool, inspecting state before acting, searching
     for how it is done, or a general tool (browser_autopilot,
     computer_control, shell, python_exec, web_search, research). Only if
     every route is truly blocked (needs a secret/payment only the user can
     give, a physical action, or something outside this machine) return a
     one-step "speak" plan naming that exact blocker.
  5. Every step must use a tool from the TOOL CATALOGUE. Same JSON shape as
     the forward planner: {{"id": int, "verb": str, "tool": str, "args": {{}},
     "deps": [ids], "verify": {{...}}|null}}. Dependencies reference only
     ids within this new plan, 1-based.
  6. NEVER repeat an exact tool + args combination that already failed (see
     FAILED / REJECTED ATTEMPTS). Repeating it will fail the same way and
     cause a loop; choose a genuinely different tool, arguments, or approach.
  7. Keep it short. Prefer fewer, bigger steps over many micro-steps.

Return ONLY a JSON object:
  {{"plan": [ {{step}}, ... ]}}
No prose, no markdown fences.
"""


def replan_from(task_id: int,
                goal: str,
                done_steps: list[dict],
                failed_step: dict,
                failure_reason: str,
                declarations: Iterable[dict | Any],
                log: Callable[[str], None] | None = None,
                failed_steps: list[dict] | None = None) -> list[dict]:
    """Produce an amended plan for the remaining work after a step failed.

    Returns cleaned step dicts in the same shape as `plan_goal`. Caller is
    responsible for splicing them into the task store (see tasks.add_step)
    and cancelling any now-stale planned steps."""
    tool_names: set[str] = set()
    for d in declarations or ():
        try:
            n = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
        except Exception:
            n = None
        if n:
            tool_names.add(n)

    system = _REPLAN_SYSTEM.format(max_steps=_MAX_STEPS)
    catalogue = _describe_catalogue(
        _select_declarations(declarations, f"{goal} {failure_reason}"))
    done_desc = "\n".join(
        f"- [{s.get('verb','?')}] tool={s.get('tool','?')} result={str(s.get('result',''))[:200]}"
        for s in done_steps
    ) or "(nothing finished yet)"
    failed_desc = ""
    if failed_steps:
        lines = []
        for fs in failed_steps[-8:]:
            lines.append(
                f"- tool={fs.get('tool','?')} args={json.dumps(fs.get('args') or {})} "
                f"error={str(fs.get('error') or '')[:160]}"
            )
        if lines:
            failed_desc = (
                "FAILED / REJECTED ATTEMPTS — NEVER propose the exact same tool + "
                "args again; use a different approach or return need/speak:\n"
                + "\n".join(lines) + "\n\n"
            )
    user = (
        f"TOOL CATALOGUE:\n{catalogue}\n\n"
        f"{_live_browser_context()}"
        f"ORIGINAL GOAL: {goal}\n\n"
        f"STEPS ALREADY DONE:\n{done_desc}\n\n"
        f"{failed_desc}"
        f"FAILED STEP:\n"
        f"  verb:   {failed_step.get('verb','?')}\n"
        f"  tool:   {failed_step.get('tool','?')}\n"
        f"  args:   {json.dumps(failed_step.get('args') or {})}\n"
        f"  reason: {failure_reason[:400]}\n\n"
        "Return only the JSON object for the new plan."
    )

    if log:
        log(f"[Replanner] task {task_id}: re-plan after '{failed_step.get('verb','?')}'")

    raw = _gem.as_json(
        [system, user], tier=_gem.SMART, timeout_ms=12_000, default=None,
    )
    if raw is None:
        raise PlanError("replanner returned nothing")
    return _validate(raw, tool_names)


def commit_replan(task_id: int, new_steps: list[dict]) -> list[int]:
    """Splice a replanner's output into an existing task.

    - Cancels all currently planned/ready steps on the task (they belonged to
      the stale plan).
    - Appends the new steps with fresh row ids; new-plan deps (1-based within
      the new plan) are rewritten to SQLite row ids.
    - Leaves done/failed/running/cancelled steps alone — they are history.
    Returns the list of new row ids in input order."""
    _tasks.cancel_pending_steps(task_id)
    start_idx = _tasks.next_step_idx(task_id)
    id_map: dict[int, int] = {}
    row_ids: list[int] = []
    for offset, s in enumerate(new_steps):
        row_id = _tasks.add_step(
            task_id=task_id,
            idx=start_idx + offset,
            verb=s["verb"],
            tool=s["tool"],
            args=s["args"],
            deps=[id_map[d] for d in s["deps"]],
            verify=s["verify"],
            timeout_s=s.get("timeout_s"),
            approval=s.get("approval") or None,
        )
        id_map[s["id"]] = row_id
        row_ids.append(row_id)
    # Task must stay 'running' so the worker picks the new steps up on the
    # next tick. _maybe_finalise_task will see the planned rows and wait.
    _tasks.set_task_status(task_id, "running")
    return row_ids
