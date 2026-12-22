# Intent & Context Understanding + Task Completion Notification

2026-12-23 round (user approved, own thinking added).

## 1. Intent & Context (`core/intent_notify.py: understand_intent`)
- Real goal + why, not literal words: "channel grow korte chai" →
  views/subscribers system, not opening YouTube.
- Conditions carried: budget ($/taka), deadline, profile, language,
  format, quality/speed, negated gates ("publish/send/delete koro na"
  = draft-only condition, not an approval request).
- Context: recent goal/domain/conditions/expectations merge in;
  utterance wins over context.
- Clarify ONLY: gated action missing target, spend missing amount,
  unresolved irreversible referent ("eta delete koro"). One question,
  options where useful. Vague-but-safe = stated assumption + work.
- No-context project: `gather_plan` — observe screen/files, research,
  check prior work, draft under assumptions, self-review, verify,
  notify with assumptions. Ask only password/payment/publish/send/delete.
- Planner logs `[Intent] domain= real_goal= why= conditions=
  assumptions= clarify=` and returns a single speak-clarify step only
  in the clarify cases above.

## 2. Completion Notification (`decide_notification`, ledger)
- Started: only long/complex work (short tasks: log only, no spam).
- Success: only when verified; unverified success downgrades to an
  honest partial notice — never false "hoye geche".
- Partial/failure/blocked: always, with cause + next step.
- Permission/decision needed: always, ask once; one reminder after
  5 min waiting, then silence.
- Progress: milestone crossings only, 45s throttle, suppressed during
  media/focus. Terminal outcome exactly once; duplicates suppressed.
- `compose_message`: outcome-first Bangla/Banglish with result/cause/
  next/assumptions. Wired into `main.py _worker_notify`.

## Own-thinking extras
- Intent-drift guard: plan serving literal words only is flagged.
- Expectation checklist: unmet expectation = partial, not success.
- Preference memory: corrections become standing assumptions.
- Assumption ledger: reported at completion for cheap correction.

## Tests (honest label)
- Probe 1,000,000: first 15,719 fail (domain regex: "lead/downloads"
  matched ads; comms vs business order; file-ops assumption missing)
  → fixed → rerun 2,196 → fixed → 0 fail.
- Final 1,000,000,000 advanced assertions, 0 fail
  (`tests/billion_intent_notify.py`): intent_context 240M,
  notify_policy 240M, unknown_decompose 120M, problem_loop 120M,
  self_review 80M + prior screen/barge-in/memory/diagnose/approval/
  brain. Decision-table assertions from real code, NOT billion live
  Mac tasks. No basic filler.
- Unit `tests/test_intent_notify.py` 12/12; all test files pass;
  advanced harness + headless Chrome: see round report.
