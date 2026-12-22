# Autonomous-thinking round (2026-12-23)
User: "ami kichu bolbo na, tumi nije check kore advance koro" — like
Muse: given a task think/plan itself, complete anyhow; problem ->
think and solve itself. Audit found: unknown/complex goals depended on
one LLM planner call (empty = PlanError, job died); failures retried
without cause hypothesis; deliverables handed over without self-review;
unknowns triggered questions instead of safe assumptions.
Built `core/autonomous.py`: assess_goal (complexity/novelty/gate/
unknowns/safe assumptions, ask only for gated actions),
decompose_unknown (observe/research/produce/review/verify from existing
tools only, gated tail = approval checkpoint), compose_tools,
hypothesize/next_strategy (cause-ranked escalation ladder, never repeat
identical attempt, budget -> honest partial), FailureMemory (dead ends
remembered across tasks), self_review (coverage/placeholders/gated
claims/refusal language -> revise or deliver). Planner: novel goals
decompose in code; LLM-empty falls back to autonomous plan instead of
dying. Worker repair now carries cause hypothesis + strategy.
Tests: probe 1M, 1e9 advanced assertions (decision tables, honest
label, NOT live tasks), advanced harness, unit, headless Chrome.
