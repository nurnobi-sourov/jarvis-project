"""
Agent worker loop.

Lives as a long-running asyncio task inside the main Live session TaskGroup.
Polls the task store for ready steps, dispatches each to the registered
action handler (or the inline tool dispatcher passed in), verifies the
result, and advances or fails the step. Reports progress through a notify
callback — in production that is `JarvisLive.plugin_say` + `ui.write_log`,
so the user hears the agent finishing a task without having to ask.

Resilience:
  - A tool raising just fails that step; other tasks keep moving.
  - On startup, any step left in 'running' from a prior crash is reset
    back to 'planned' — the worker tries again rather than leaving zombies.
"""
from __future__ import annotations

import asyncio
import json
import sqlite3
import time
import traceback
from typing import Any, Awaitable, Callable

from core import tasks as _tasks
from core import journal as _journal
from core import gemini as _gem
from core import planner as _planner
from core import killswitch as _killswitch
from core.resource_gate import OPEN_GATE


# How often to poll for ready work. The main loop is event-driven for users
# utterances; the worker is a background heartbeat, so a modest tick is fine.
_POLL_SECONDS = 0.5

# Max concurrent step dispatches per tick. The tool handlers are mostly
# executor-bound (sync), so running many at once mainly costs threads; three
# is plenty for a single human user.
_MAX_INFLIGHT = 3

# Each step may be repaired at most this many times before it is left as
# failed. One repair covers "tool arg was slightly wrong"; two covers a
# chain of retries; three stops an infinite loop.
_MAX_REPAIRS = 3

# Upper bound on strategic replans per task. Replanning is coarser than
# arg-level repair: on terminal failure, the SMART model is asked to amend
# the remaining plan. Two attempts is enough to escape a dead end without
# risking an infinite loop of replans that all fail the same way.
_MAX_REPLANS = 3


Dispatcher = Callable[[str, dict], Awaitable[str]]
Notifier = Callable[[str], None]
DeclarationProvider = Callable[[], list[dict]]


def _args_key(tool: str, args: dict | None) -> str:
    """Stable fingerprint of a tool call used to block identical retries."""
    try:
        payload = json.dumps(args or {}, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        payload = repr(sorted((args or {}).items(), key=lambda kv: str(kv[0])))
    return f"{tool}::{payload}"


class TaskWorker:
    """Owns one asyncio task that drains ready steps from the SQLite store.

    Parameters
    ----------
    dispatch : Dispatcher
        async callable (tool_name, args) → result string. Should raise on
        failure; the worker catches and records the exception. Caller wires
        this to whatever can actually run a tool — in JARVIS that is a thin
        shim that routes through TOOL_DECLARATIONS, action_registry and
        plugin_registry.
    notify : Notifier
        Called with human-readable progress lines. Non-blocking, best-effort.
    """

    def __init__(self, dispatch: Dispatcher,
                 notify: Notifier | None = None,
                 declarations: DeclarationProvider | None = None,
                 resource_gate: Any | None = None,
                 notify_queue: Any | None = None):
        self._dispatch = dispatch
        self._notify = notify or (lambda _m: None)
        # Declaration provider is read lazily on each replan so plugins that
        # hot-register tools are reflected without a worker restart. Absent
        # provider disables replanning (worker still runs the arg-level repair
        # path exactly as before).
        self._declarations = declarations
        # Gate defaults to the always-open sentinel, so existing callers get
        # exactly the old behavior. Pass a real ResourceGate() when the
        # host might be loaded.
        self._gate = resource_gate if resource_gate is not None else OPEN_GATE
        # Optional durable notification queue. When set, terminal task
        # transitions (done/failed/cancelled) are enqueued for sink fan-out
        # with a dedup key `task:<id>:<status>`. The voice/UI _notify path
        # still fires in parallel for immediacy.
        self._notify_queue = notify_queue
        self._stop = asyncio.Event()
        # Event-driven wake — tasks.subscribe hands us a thread-safe setter so
        # user turns and step completions kick the loop immediately rather
        # than waiting for the next poll tick. The 0.5s sleep below is the
        # fallback heartbeat when nothing fired.
        self._nudge = asyncio.Event()
        self._inflight: dict[int, asyncio.Task] = {}
        # Audit P0-6 (partial): browser hands act on "front window /
        # active tab" with no identity lock, and 3 steps ran parallel —
        # a front-window change mid-flight sent clicks to the wrong
        # profile/tab. Until identity is threaded through every hand,
        # at most ONE browser/desktop actor runs at a time (lease).
        self._browser_lease = asyncio.Semaphore(1)

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        """Main loop. Awaits until stop() is called or cancelled.

        Wake pattern: block on `self._nudge` with a `_POLL_SECONDS` timeout.
        Any task-store mutation sets the nudge from any thread via
        `loop.call_soon_threadsafe`, so new work is picked up with near-zero
        latency; the timeout is just the safety heartbeat.
        """
        loop = asyncio.get_event_loop()
        def _wake():
            try:
                loop.call_soon_threadsafe(self._nudge.set)
            except RuntimeError:
                pass   # loop already closed
        _tasks.subscribe(_wake)
        self._rehydrate()
        self._notify("SYS: Agent worker online.")
        try:
            while not self._stop.is_set():
                try:
                    await self._tick()
                except Exception as e:
                    print(f"[Worker] tick error: {e}")
                    traceback.print_exc()
                try:
                    await asyncio.wait_for(self._nudge.wait(),
                                           timeout=_POLL_SECONDS)
                except asyncio.TimeoutError:
                    pass
                self._nudge.clear()
        finally:
            _tasks.unsubscribe(_wake)
            for t in list(self._inflight.values()):
                t.cancel()

    def _rehydrate(self) -> None:
        """Any step left 'running' from a prior crash is reset to 'planned'
        so the next tick will retry it. Tasks whose status is 'running'
        stay that way — we have no way to know if they finished, so let the
        step state dictate truth."""
        for s in _tasks.list_tasks(status="running"):
            for step in _tasks.task_steps(s["id"]):
                if step["status"] == "running":
                    _tasks.set_step_status(
                        step["id"], "planned",
                        error="(restarted after crash)",
                    )

    async def _tick(self) -> None:
        # Honor the emergency stop before anything else.
        if _killswitch.is_active():
            for t in list(self._inflight.values()):
                t.cancel()
            self._stop.set()
            return
        # Reap finished dispatches.
        for sid in list(self._inflight):
            t = self._inflight[sid]
            if t.done():
                self._inflight.pop(sid, None)
                # Any uncaught exception is already stored by _run_step; log
                # anything that slipped past.
                try:
                    t.result()
                except asyncio.CancelledError:
                    pass
                except Exception as e:  # defensive
                    print(f"[Worker] step {sid} dispatch lost: {e}")

        free = _MAX_INFLIGHT - len(self._inflight)
        if free <= 0:
            return
        # Resource gate — pause new dequeues under heavy load. In-flight
        # steps keep running; only new work is deferred for one tick.
        if not self._gate.allow():
            return
        ready = _tasks.ready_steps(limit=free)
        for step in ready:
            if step["id"] in self._inflight:
                continue
            _tasks.set_step_status(step["id"], "running")
            # First running step promotes its parent task.
            parent = _tasks.get_task(step["task_id"])
            if parent and parent["status"] == "planned":
                _tasks.set_task_status(step["task_id"], "running")
                self._notify(f"SYS: Task #{step['task_id']} started — {parent['goal'][:60]}")
            self._inflight[step["id"]] = asyncio.create_task(self._run_step(step))

    async def _run_step(self, step: dict) -> None:
        sid = step["id"]
        tool = step["tool"]
        args = dict(step["args"] or {})
        verb = step["verb"]
        verify = step.get("verify") or {}
        task_id = step["task_id"]
        args = _resolve_placeholders(task_id, args)
        repairs = 0
        attempted_keys: set[str] = {_args_key(tool, args)}
        # Approval gate (2026-12-23 Minimax round): a planned step that
        # spends, publishes, sends, deletes or needs a password waits for
        # the user on the HUD. The planner already marked those steps with
        # an "approval" reason; this is where it is actually enforced, so
        # an irreversible action cannot slip through as "done".
        _gate_reason = str(step.get("approval") or "").strip()
        if _gate_reason and not step.get("approved"):
            try:
                from core import approval as _approval
                _lvl = _approval.classify(tool, args)
                if True:
                    _tasks.set_step_status(sid, "awaiting_user",
                                           error=f"approval required: {_gate_reason}")
                    _tasks.set_task_status(task_id, "awaiting_user")
                    _journal.write("step_awaiting_approval", task_id=task_id,
                                   step_id=sid, tool=tool, reason=_gate_reason)
                    self._notify(f"SYS: ⏸ {verb} — needs your approval "
                                 f"({_gate_reason}). Say 'approve koro' "
                                 f"to proceed, or 'cancel koro'.")
                    return
            except Exception as _gate_err:
                # Fail closed: an approval-marked step never runs because
                # the gate itself broke.
                print(f"[Worker] approval gate note: {_gate_err}")
                _tasks.set_step_status(sid, "awaiting_user",
                                       error=f"approval required: {_gate_reason}")
                _tasks.set_task_status(task_id, "awaiting_user")
                self._notify(f"SYS: ⏸ {verb} — needs your approval "
                             f"({_gate_reason}). Say 'approve koro' "
                             f"to proceed, or 'cancel koro'.")
                return
        _journal.write("step_start", task_id=task_id, step_id=sid,
                       tool=tool, verb=verb, args=args)
        try:
            while True:
                pre_url = (_browser_url()
                           if verify.get("kind") == "url_changed" else None)
                if tool == "speak":
                    text = str(args.get("text", ""))
                    if _gate_reason and step.get("approved"):
                        # Approval checkpoint cleared by the user. The
                        # checkpoint itself performs no publish/send/
                        # spend — claiming the gated act happened would
                        # be the audit's false-done. Say exactly that.
                        text = (f"Approved by user ({_gate_reason}). "
                                f"Checkpoint cleared; the gated action "
                                f"itself was not auto-executed by this "
                                f"checkpoint step.")
                    self._notify(f"SYS: {verb}: {text}")
                    _tasks.set_step_status(sid, "done", result=text)
                    _journal.write("step_done", step_id=sid, verb=verb,
                                   tool=tool, result=text, repairs=repairs)
                    return
                timeout_s = step.get("timeout_s") or _default_timeout_s(tool)
                try:
                    _browser_actor = tool in (
                        "browser_control", "browser_autopilot",
                        "computer_control", "pc_operator", "desktop_control")
                    if _browser_actor:
                        async with self._browser_lease:
                            result = await self._dispatch_timed(
                                tool, args, timeout_s)
                    else:
                        result = await self._dispatch_timed(
                            tool, args, timeout_s)
                except asyncio.TimeoutError:
                    err = f"timeout after {timeout_s}s"
                    _journal.write("step_timeout", step_id=sid, tool=tool,
                                   args=args, timeout_s=timeout_s,
                                   repairs=repairs)
                    _tasks.set_step_status(sid, "failed", error=err)
                    if await self._attempt_replan(task_id, step, err):
                        return
                    self._notify(f"SYS: ✗ {verb} — {err}")
                    return
                except Exception as e:
                    err = f"{type(e).__name__}: {str(e)[:200]}"
                    _journal.write("step_error", step_id=sid, tool=tool,
                                   args=args, error=err, repairs=repairs)
                    if repairs < _MAX_REPAIRS:
                        patched = self._deterministic_recovery(
                            step, args, err, attempted_keys) or \
                            await self._repair(
                                step, args, err,
                                attempted_keys=attempted_keys)
                        if patched is not None:
                            args = patched
                            attempted_keys.add(_args_key(tool, args))
                            repairs += 1
                            continue
                    _tasks.set_step_status(sid, "failed", error=err)
                    if await self._attempt_replan(task_id, step, err):
                        return
                    self._notify(f"SYS: ✗ {verb} — {err}")
                    return
                from core import pending as _pend
                if _pend.is_pending(result):
                    # Not a result yet. Judging it now would start the job twice.
                    result = await asyncio.to_thread(_pend.settle, tool, str(result))
                    # A browser job that waits for the user, or may have sent something
                    # already, is never run a second time to "repair" it.
                    if result.startswith("Declined:") or tool == "browser_autopilot" and (
                            "SUBMISSION ATTEMPTED" in result or result.startswith(
                                ("NEEDS_INPUT:", "Stopped:", "Requested, NOT verified:"))):
                        _tasks.set_step_status(sid, "failed", result=result, error=result)
                        _journal.write("step_declined", step_id=sid, tool=tool)
                        self._notify(f"SYS: ✗ {verb} — {result}")
                        return
                ok, why = await _verify_settled(
                    verify or None, result, tool, args, pre_url=pre_url)
                if ok:
                    _tasks.set_step_status(sid, "done", result=str(result)[:4000])
                    self._notify(f"SYS: ✓ {verb}")
                    _journal.write("step_done", step_id=sid, verb=verb,
                                   tool=tool,
                                   result=str(result)[:600], repairs=repairs)
                    return
                _journal.write("step_verify_fail", step_id=sid, tool=tool,
                               verify=verify, result=str(result)[:400],
                               why=why, repairs=repairs)
                if tool == "browser_autopilot" and "sent with your yes" in str(result):
                    # It is out. Another try would send it twice.
                    _tasks.set_step_status(sid, "failed", result=str(result)[:4000], error=why)
                    self._notify(f"SYS: ✗ {verb} — {why}. Not repeated: {str(result)[:300]}")
                    return
                if repairs < _MAX_REPAIRS:
                    patched = self._deterministic_recovery(
                        step, args, why, attempted_keys) or \
                        await self._repair(
                            step, args, why,
                            last_result=str(result)[:400],
                            attempted_keys=attempted_keys)
                    if patched is not None:
                        args = patched
                        attempted_keys.add(_args_key(tool, args))
                        repairs += 1
                        continue
                _tasks.set_step_status(sid, "failed",
                                       result=str(result)[:4000],
                                       error=why)
                if await self._attempt_replan(task_id, step, why):
                    return
                self._notify(f"SYS: ✗ {verb} — {why}")
                return
        except asyncio.CancelledError:
            _tasks.set_step_status(sid, "cancelled")
            _journal.write("step_cancel", step_id=sid)
            raise
        finally:
            self._maybe_finalise_task(task_id)

    async def _dispatch_timed(self, tool: str, args: dict, timeout_s):
        if timeout_s and float(timeout_s) > 0:
            return await asyncio.wait_for(
                self._dispatch(tool, args), timeout=float(timeout_s))
        return await self._dispatch(tool, args)

    def _deterministic_recovery(self, step: dict, args: dict,
                                error: str,
                                attempted_keys: set[str] | None = None
                                ) -> dict | None:
        """Code-bound recovery BEFORE asking any model (core rebuild).

        The brain loop must not depend on model mood for obvious moves:
        a failed guessy click/type retries through the deterministic DOM
        core (identity + verification); a failed navigation retries once
        after settle; a failed video click retries by title identity.
        Returns replacement args or None. Identical attempted args are
        never repeated."""
        tool = step.get("tool", "")
        if tool != "browser_control":
            return None
        action = str(args.get("action", "")).lower()
        verb = str(step.get("verb", "")).lower()
        candidate: dict | None = None
        if action in ("type", "smart_type"):
            candidate = {
                "action": "dom_type",
                "text": args.get("text", ""),
                "selector": args.get("selector") or args.get("description") or "",
                "browser": args.get("browser", "chrome"),
                "clear_first": args.get("clear_first", True),
                "submit": bool(args.get("submit") or "send" in verb),
            }
        elif action in ("click", "smart_click"):
            q = args.get("text") or args.get("description") or ""
            if q:
                candidate = {"action": "dom_click", "text": q,
                             "browser": args.get("browser", "chrome")}
        elif action == "click_video":
            q = args.get("text") or args.get("query") or ""
            if q:
                candidate = {"action": "dom_click", "text": q,
                             "browser": args.get("browser", "chrome")}
        elif action in ("go_to", "navigate", "search"):
            candidate = dict(args)
            candidate["_retry"] = int(args.get("_retry", 0)) + 1
            if candidate["_retry"] > 1:
                candidate = None
        elif action == "press" and str(args.get("key", "")).lower() == "enter":
            # Send failed: re-type is dangerous (duplicate), so verify the
            # message landed instead of pressing blindly again.
            candidate = {"action": "dom_wait",
                         "text": str(step.get("verb", ""))[:60],
                         "browser": args.get("browser", "chrome"),
                         "timeout_s": 5.0}
        if candidate is None:
            return None
        if attempted_keys is not None and \
                _args_key(tool, candidate) in attempted_keys:
            return None
        _journal.write("step_deterministic_recovery", step_id=step["id"],
                       tool=tool, old=args, new=candidate,
                       reason=str(error)[:200])
        self._notify(f"SYS: ↻ recovering {step.get('verb')} via DOM core")
        return candidate

    async def _repair(self, step: dict, last_args: dict, error: str,
                      last_result: str | None = None,
                      attempted_keys: set[str] | None = None) -> dict | None:
        """Ask the SMART model for a single retry with adjusted args.
        Returns a replacement `args` dict, or None when repair is not
        appropriate. Never calls another tool itself — just rewrites args.
        Identical args that were already attempted are rejected so the loop
        cannot spin on the same failing call."""
        try:
            from core.autonomous import hypothesize
            _hyp = hypothesize(error or "")
            _journal.write("step_hypothesis", step_id=step["id"],
                           cause=_hyp["cause"], strategy=_hyp["strategy"])
        except Exception:
            _hyp = {"cause": "unknown", "strategy": "alternative_tool"}
        prompt = (
            f"Cause hypothesis: {_hyp['cause']}; strategy: "
            f"{_hyp['strategy']}. Never repeat an identical attempt.\n"
            "You are the repair brain of a voice-assistant agent. A tool call "
            "failed. Decide if a SINGLE retry with adjusted arguments might "
            "work. Respond with JSON: either {\"retry\": true, \"args\": {...}} "
            "with the full replacement args object, or {\"retry\": false, "
            "\"reason\": \"<short>\"}. Never invent a different tool.\n\n"
            f"Step: {step.get('verb')}\n"
            f"Tool: {step.get('tool')}\n"
            f"Previous args: {json.dumps(last_args)}\n"
            f"Error / verifier message: {error}\n"
            f"Last tool result (if any): {last_result or '(none)'}\n"
        )
        loop = asyncio.get_event_loop()
        try:
            resp = await loop.run_in_executor(
                None,
                lambda: _gem.as_json([prompt], tier=_gem.FAST,
                                     timeout_ms=8_000, default=None),
            )
        except Exception as e:
            print(f"[Worker] repair llm err: {e}")
            return None
        if not isinstance(resp, dict) or not resp.get("retry"):
            return None
        new_args = resp.get("args")
        if not isinstance(new_args, dict):
            return None
        if attempted_keys is not None:
            key = _args_key(step.get("tool", ""), new_args)
            if key in attempted_keys:
                _journal.write("step_repair_skip", step_id=step["id"],
                               tool=step["tool"], args=new_args,
                               reason="identical args already attempted")
                return None
        _journal.write("step_repair", step_id=step["id"],
                       tool=step["tool"], old=last_args, new=new_args)
        self._notify(f"SYS: ↻ retrying {step.get('verb')} with repair")
        return new_args

    async def _attempt_replan(self, task_id: int, failed_step: dict,
                              reason: str) -> bool:
        """When arg-level repair is exhausted, ask the planner to amend the
        remaining plan. Returns True if a new plan was committed (the task
        stays alive and the worker will pick up the new steps); False if
        replanning is disabled, over its budget, or produced no steps."""
        if self._declarations is None:
            return False
        try:
            used = _tasks.get_replan_count(task_id)
        except Exception as e:
            print(f"[Worker] replan count read failed: {e}")
            return False
        if used >= _MAX_REPLANS:
            return False
        task = _tasks.get_task(task_id)
        if not task:
            return False
        all_steps = _tasks.task_steps(task_id)
        done_steps = [s for s in all_steps if s.get("status") == "done"]
        failed_history = [
            {
                "verb": s.get("verb", "?"),
                "tool": s.get("tool", "?"),
                "args": s.get("args") or {},
                "error": s.get("error") or "",
            }
            for s in all_steps
            if s.get("status") == "failed"
        ]
        failed_keys = {
            _args_key(f["tool"], f["args"]) for f in failed_history
        }
        failed_keys.add(_args_key(
            failed_step.get("tool", ""), failed_step.get("args") or {},
        ))
        try:
            declarations = list(self._declarations() or [])
        except Exception as e:
            print(f"[Worker] declaration provider failed: {e}")
            return False
        loop = asyncio.get_event_loop()
        try:
            new_steps = await loop.run_in_executor(
                None,
                lambda: _planner.replan_from(
                    task_id=task_id,
                    goal=task["goal"],
                    done_steps=done_steps,
                    failed_step=failed_step,
                    failure_reason=reason,
                    declarations=declarations,
                    log=lambda m: print(m),
                    failed_steps=failed_history,
                ),
            )
        except _planner.PlanError as e:
            _journal.write("replan_fail", task_id=task_id,
                           step_id=failed_step["id"], error=str(e))
            return False
        except Exception as e:
            _journal.write("replan_fail", task_id=task_id,
                           step_id=failed_step["id"],
                           error=f"{type(e).__name__}: {e}")
            return False
        if not new_steps:
            return False
        # Never accept an identical failed tool+args step again — that is the
        # replan re-loop. Filter duplicates and prune deps pointing at them.
        kept_steps: list[dict] = []
        dropped_ids: set[int] = set()
        for s in new_steps:
            tool_name = str(s.get("tool") or "")
            if (tool_name != "speak"
                    and _args_key(tool_name, s.get("args") or {}) in failed_keys):
                dropped_ids.add(int(s.get("id", 0)))
                _journal.write("replan_duplicate_dropped", task_id=task_id,
                               step_id=failed_step["id"], tool=tool_name,
                               args=s.get("args") or {})
                continue
            kept_steps.append(s)
        if not kept_steps:
            _journal.write("replan_rejected", task_id=task_id,
                           step_id=failed_step["id"],
                           reason="replanner only proposed already-failed steps")
            return False
        if dropped_ids:
            for s in kept_steps:
                s["deps"] = [d for d in (s.get("deps") or [])
                             if int(d) not in dropped_ids]
        new_steps = kept_steps
        try:
            row_ids = _planner.commit_replan(task_id, new_steps)
        except Exception as e:
            print(f"[Worker] replan commit failed: {e}")
            return False
        _tasks.bump_replan_count(task_id)
        _journal.write("replan_ok", task_id=task_id,
                       step_id=failed_step["id"], reason=reason[:300],
                       new_step_ids=row_ids)
        self._notify(
            f"SYS: ↻ Replanned task #{task_id} after '{failed_step.get('verb','?')}' "
            f"— {len(new_steps)} new step(s)."
        )
        return True

    def _maybe_finalise_task(self, task_id: int) -> None:
        task = _tasks.get_task(task_id)
        # A task explicitly cancelled/superseded by a newer task must never be
        # resurrected as done/failed by a late-finishing in-flight step.
        if task and task.get("status") == "cancelled":
            return
        steps = _tasks.task_steps(task_id)
        if not steps:
            return
        statuses = {s["status"] for s in steps}
        if "awaiting_user" in statuses:
            # Audit P0-1: a gated step waiting on the user means the
            # TASK is waiting too — never done, never silently running.
            if task and task.get("status") != "awaiting_user":
                _tasks.set_task_status(task_id, "awaiting_user")
            return
        if statuses & {"planned", "ready", "running"}:
            return
        # Everything is terminal. Decide the task's final state.
        if "failed" in statuses:
            _tasks.set_task_status(task_id, "failed")
            t = _tasks.get_task(task_id)
            if t:
                self._notify(f"SYS: Task #{task_id} failed — {t['goal'][:60]}")
                self._enqueue_terminal(task_id, "failed", t["goal"])
        elif all(s.get("tool") == "speak" for s in steps):
            # An excuse-only plan ("speak: I cannot") is NOT a done task.
            _tasks.set_task_status(task_id, "failed")
            t = _tasks.get_task(task_id)
            if t:
                self._notify(f"SYS: Task #{task_id} blocked — {t['goal'][:60]}")
                self._enqueue_terminal(task_id, "failed", t["goal"])
        elif "cancelled" in statuses and "done" not in statuses:
            _tasks.set_task_status(task_id, "cancelled")
            t = _tasks.get_task(task_id)
            if t:
                self._enqueue_terminal(task_id, "cancelled", t["goal"])
        else:
            _tasks.set_task_status(task_id, "done")
            t = _tasks.get_task(task_id)
            if t:
                self._notify(f"SYS: ✓ Task #{task_id} done — {t['goal'][:60]}")
                self._enqueue_terminal(task_id, "done", t["goal"])

    def _enqueue_terminal(self, task_id: int, status: str, goal: str) -> None:
        """Best-effort enqueue into the durable notification queue. Silent
        when no queue is wired — the voice/UI path has already fired."""
        q = self._notify_queue
        if q is None:
            return
        try:
            q.enqueue(
                {
                    "kind": f"task_{status}",
                    "task_id": task_id,
                    "goal": goal[:160],
                    "title": "JARVIS",
                    "message": f"Task #{task_id} {status} — {goal[:60]}",
                },
                dedup_key=f"task:{task_id}:{status}",
            )
        except Exception as e:
            print(f"[Worker] notify enqueue failed: {e}")


# Generous per-tool ceilings so a hung handler cannot stall a task forever
# (planner steps historically carried no timeout at all). Long jobs get
# long ceilings; everything else still gets minutes, not seconds.
_LONG_TOOLS = {"browser_autopilot", "research", "downloader", "dev_agent",
               "market_research", "report_gen"}


def _resolve_placeholders(task_id: int, args: dict) -> dict:
    """Sub-agent state passing: {{step<idx>.result}} in args is replaced
    with that step's stored result, so research findings actually reach
    the writer/business step instead of a generic shell file."""
    import re as _re
    try:
        by_idx = {s["idx"]: (s.get("result") or "")
                  for s in _tasks.task_steps(task_id)}
    except Exception:
        return args
    def sub(v):
        if isinstance(v, str):
            return _re.sub(r"\{\{step(\d+)\.result\}\}",
                           lambda m: by_idx.get(int(m.group(1)), "")[:6000], v)
        if isinstance(v, dict):
            return {k: sub(x) for k, x in v.items()}
        if isinstance(v, list):
            return [sub(x) for x in v]
        return v
    return sub(dict(args or {}))


def _default_timeout_s(tool: str) -> float:
    # browser_control steps are single actions: 90s ceiling, not 600s of
    # silence on a hung step (core rebuild audit). Autopilot/research keep
    # long ceilings because they are whole jobs.
    if tool == "browser_control":
        return 90.0
    return 600.0 if tool in _LONG_TOOLS else 120.0


_FAILURE_PREFIXES = (
    "error", "failed", "failure", "timeout", "timed out", "not found",
    "could not", "cannot", "can't", "unable to", "no such", "permission denied",
    "needs_input", "incomplete_checkpoint", "paused after", "blocked",
    "captcha", "no results found", "search failed", "unknown autopilot",
    "invalid bbox", "empty url", "not available", "is not running",
    # 20-bag maturity: these plainly-failed results were marked done.
    "unknown action", "empty search", "no text", "no open tabs",
    "field cannot", "partial:", "agent plan failed", "agent plan error",
    "browser_autopilot: provide", "specify action", "provide '",
    "do not claim", "not verified", "verification failed",
)


def _looks_failed(result: Any) -> str:
    """Return a reason if a tool result plainly reports failure, else ''.

    Handlers return error *strings* instead of raising (action_loader.run
    catches exceptions), so without this check a failed step with no
    verifier was marked done and neither repair nor replan ever ran.
    Patterns are anchored/conservative so content that merely mentions
    errors (a search result, a log file) is not misread as failure.
    """
    text = str(result or "").strip()
    if not text:
        return "empty result"
    low = text.lower()
    head = low[:120]
    if head.startswith("tool '") and "failed" in head:
        return text[:160]
    if "is not available" in head or "(did not" in low[:200]:
        return text[:160]
    if "element not found" in head or "could not find" in head:
        return text[:160]
    if "do not claim" in low[:300] or "did not click" in low[:300]:
        return text[:160]
    # Audit P0-7: failure phrases anywhere in the head, not only as a
    # prefix — "Clicked, opened wrong profile, video not playing" and
    # "Not Typed" both used to verify as success.
    for _bad in ("wrong profile", "not playing", "not typed",
                 "not clicked", "not opened", "not verified",
                 "unverified", "verification failed", "did not type",
                 "did not open", "login wall"):
        if _bad in low[:400]:
            return text[:160]
    if low.startswith(_FAILURE_PREFIXES):
        return text[:160]
    import re as _re
    m = _re.match(r"exit=(-?\d+)", low)
    if m and m.group(1) != "0":
        return f"exit={m.group(1)}"
    return ""


def _verify(spec: dict | None, result: Any, tool: str, args: dict,
            pre_url: str | None = None) -> tuple[bool, str]:
    """Check a step's declared verifier against its result. Returns (ok, why).

    `pre_url` is the browser's active URL captured BEFORE this step ran, for
    the `url_changed` verifier. Modes:
      result_contains   — tool returned string contains text
      result_not_empty  — tool returned a non-blank string
      url_contains      — current browser URL contains text
      url_changed       — browser URL differs from pre_url
      page_contains     — current page body text contains text
      file_exists       — a filesystem path exists (and non_empty when set)
    """
    failed = _looks_failed(result)
    if failed:
        return False, f"tool reported failure: {failed}"
    if not spec:
        # Verify-before-answer (2026-12-23): no verifier != done.
        from core.verify_gate import classify_result
        gate = classify_result(result, tool=tool, args=args)
        return gate["done_allowed"], gate["reason"]
    kind = str(spec.get("kind", "")).lower()
    text = str(result or "")
    if kind == "result_contains":
        needle = str(spec.get("text", ""))
        if needle and needle in text:
            # "Not Typed" contains "Typed"; "not verified" contains
            # "verified". A negated match is a failure, not a pass.
            import re as _re2
            if _re2.search(r"\b(not|no|never|failed to)\s+"
                           + _re2.escape(needle), text, _re2.I):
                return False, f"negated result for {needle!r}: {text[:120]!r}"
            return True, ""
        return False, f"missing substring {needle!r}"
    if kind == "result_not_empty":
        return (bool(text.strip()), "empty result")
    if kind == "exit_zero":
        # For shell / python_exec: the handler reports "exit=N" at the head.
        import re as _re
        m = _re.search(r"exit=(-?\d+)", text)
        if not m:
            return (False, "no exit code reported")
        return (m.group(1) == "0", f"exit={m.group(1)}")
    if kind == "stdout_contains":
        # Narrow version of result_contains that only looks at the stdout
        # region of shell / python_exec output.
        needle = str(spec.get("text", ""))
        parts = text.split("--- stdout ---", 1)
        if len(parts) < 2:
            return (needle in text, f"missing substring {needle!r}")
        stdout = parts[1].split("--- stderr ---", 1)[0]
        return (needle in stdout, f"stdout did not contain {needle!r}")
    if kind == "url_contains":
        needle = str(spec.get("text", ""))
        now = _browser_url() or ""
        # Audit P0-7: domain substring passed on the wrong profile, an
        # incognito window, a login wall, even evilfacebook.com. Check
        # host identity (exact or subdomain), reject login/checkpoint
        # walls, and when a profile was requested require the tool
        # result to carry a verified profile read-back.
        from urllib.parse import urlparse as _up
        host = (_up(now).hostname or "").lower()
        want = needle.lower().strip("/")
        if "/" in want:  # path needle like /watch: path must match
            path_ok = want in (_up(now).path or "").lower()
            if not path_ok:
                return False, f"url is {now[:120]!r}; wanted path {needle!r}"
        elif "." in want:
            if not (host == want or host.endswith("." + want)):
                return False, (f"url host is {host!r}; wanted {want!r} "
                               f"(full url {now[:120]!r})")
        elif want not in now.lower():
            return False, f"url is {now[:120]!r}; wanted {needle!r}"
        if any(w in now.lower() for w in ("/login", "/checkpoint",
                                          "accounts.google.com/signin")) \
                and "login" not in want:
            return False, f"login wall at {now[:120]!r}, not the target page"
        _prof = str((args or {}).get("profile") or "").strip()
        if _prof and "verified" not in text.lower():
            return False, (f"profile {_prof!r} requested but result has "
                           f"no verified profile read-back: {text[:120]!r}")
        return True, ""
    if kind == "url_changed":
        now = _browser_url() or ""
        if pre_url is None:
            return (bool(now), "no URL observable")
        return (now and now != pre_url,
                f"url still {now[:120]!r}")
    if kind == "page_contains":
        needle = str(spec.get("text", ""))
        page = _browser_text()
        return (needle.lower() in page.lower(),
                f"page {len(page)} chars did not contain {needle!r}")
    if kind == "file_exists":
        from pathlib import Path as _P
        p = _P(str(spec.get("path", "")))
        non_empty = bool(spec.get("non_empty", False))
        ok = p.exists() and (not non_empty or p.stat().st_size > 0)
        return (ok, f"missing path {p}")
    # Unknown verifier kind = a planner bug. Fail loudly so repair/replan
    # runs — silently passing was a false-done door (core rebuild audit).
    return False, f"unknown verifier kind {kind!r}"



async def _verify_settled(spec, result, tool, args, pre_url=None,
                          wait_s: float = 6.0):
    """Verify, giving async browser navigation time to land first.

    A go_to/type+Enter step returns before the SPA URL/page text updates;
    verifying instantly false-fails and triggers a repair that re-types or
    re-clicks (duplicate harm). Poll url/page verifiers briefly; result
    verifiers are instant. A tool that plainly failed never waits.
    """
    ok, why = _verify(spec, result, tool, args, pre_url=pre_url)
    if ok or not spec:
        return ok, why
    if _looks_failed(result):
        return ok, why
    if str(spec.get("kind", "")).lower() not in (
            "url_contains", "url_changed", "page_contains"):
        return ok, why
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        await asyncio.sleep(0.25)
        ok, why = _verify(spec, result, tool, args, pre_url=pre_url)
        if ok:
            return ok, ""
    return ok, why

def _browser_url() -> str | None:
    """Current active URL via the macOS AppleScript bridge, None if unavailable."""
    try:
        from actions import _mac_chrome as _mc
        if not _mc.available() or not _mc.is_running("chrome"):
            return None
        return _mc.active_url("chrome")
    except Exception:
        return None


def _browser_text() -> str:
    try:
        from actions import _mac_chrome as _mc
        if not _mc.available() or not _mc.is_running("chrome"):
            return ""
        return _mc.get_text("chrome", limit=20000)
    except Exception:
        return ""
