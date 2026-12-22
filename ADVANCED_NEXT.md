# Advance-Next Round (2026-12-22)

User: "aro advance koro, tobei hoy — advanced na howa porjonto thambo na."

## Gaps audited vs Skydive / Muse-like agent
1. In-page multi-step (Figma mood board, analytics->Sheets, CapCut,
   forms, table extract): only generic autopilot improvisation.
2. Data handling: no clean/dedupe/aggregate/grid-verify tool.
3. Research synthesis: unchecked duplicates/uncited/contradictions
   shipped into reports.
4. Long-horizon reliability: no checkpoint/resume, one failed branch
   killed shippable partial work, no latency budget.

## Built
- `core/inpage_workflows.py` — deterministic playbooks, per-step
  verify + recovery, approval checkpoint for publish/share/send.
  Planner routes workflow goals here before LLM improvisation.
- `actions/data_ops.py` — auto-discovered TOOL: clean/dedupe/sort/
  aggregate/column stats, verified CSV, Sheets TSV, grid verify
  (currency-aware: $5 != ৳5). Empty input = honest FAILED.
- `core/synthesis.py` — citation coverage >=60% + contradiction gate;
  failing research labelled DRAFT, never dressed as final.
- `core/orchestrator.py` — checkpoint/resume, partial salvage report,
  per-kind latency budgets with step deadline + progress reporting.

## Tests (exact, honest label)
- Unit: 87/87 (new test_advance_next 6).
- Probe 1,000,000 advanced assertions: 0 fail. Iteration fails found
  and fixed before probe: synthesis contradiction subject included
  numbers; year units polluted metric grouping.
- Final: 1,000,000,000 advanced assertions, 0 fail
  (`tests/billion_advance_next.py`). Decision-table assertions from
  real code, NOT billion live scenarios. Mic/Gemini/macOS GUI only
  live retest proves.
