"""Research synthesis quality gate (advance-next round).

Research sub-agent output went straight into reports unchecked: duplicate
facts, uncited claims, and contradictions survived. This pure layer
audits a markdown research body before it may become a deliverable:
citation coverage, duplicate facts, numeric contradictions, and a
structured executive pack (summary / facts / caveats / next actions).
No model, no network — fully harness-testable.
"""
from __future__ import annotations

import re
from collections import defaultdict

_CITE = re.compile(r"\(source:\s*\d+\)|\[\d+\]")
_NUM = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(%|tk|bdt|\$|usd|crore|lakh|million)?",
                  re.I)


def _fact_lines(body: str) -> list[str]:
    out = []
    for ln in (body or "").splitlines():
        s = ln.strip().lstrip("-*• ").strip()
        if len(s) >= 25 and not s.startswith("#"):
            out.append(s)
    return out


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", _CITE.sub("", s.lower())).strip()


def audit_research(body: str) -> dict:
    """Return quality audit. ok=False means: do not ship as final —
    add citations / resolve contradictions first (honest gate)."""
    facts = _fact_lines(body)
    if not facts:
        return {"ok": False, "facts": 0, "cited": 0, "coverage": 0.0,
                "duplicates": [], "uncited": [], "contradictions": [],
                "reason": "no fact lines found"}
    cited = [f for f in facts if _CITE.search(f)]
    seen: dict[str, str] = {}
    dupes = []
    for f in facts:
        n = _norm(f)
        key = " ".join(n.split()[:8])
        if key in seen and seen[key] != f:
            dupes.append(f)
        seen.setdefault(key, f)
    # Numeric contradiction: same subject words, different number+unit.
    by_subject: dict[str, set] = defaultdict(set)
    for f in facts:
        words = [w for w in _norm(f).split()
                 if len(w) > 3 and not any(ch.isdigit() for ch in w)][:4]
        for num, unit in _NUM.findall(f):
            if not unit:
                continue  # bare years/counts are not metric claims
            by_subject[(" ".join(words), unit.lower())].add(
                num.replace(",", ""))
    contradictions = [s for (s, _u), vals in by_subject.items()
                      if len(vals) > 1 and s]
    coverage = round(len(cited) / len(facts), 3)
    uncited = [f for f in facts if not _CITE.search(f)]
    ok = coverage >= 0.6 and not contradictions
    return {"ok": ok, "facts": len(facts), "cited": len(cited),
            "coverage": coverage, "duplicates": dupes[:5],
            "uncited": uncited[:5], "contradictions": contradictions[:5],
            "reason": "" if ok else
            ("citation coverage below 60%" if coverage < 0.6
             else "numeric contradictions need resolving")}


def dedupe_facts(body: str) -> str:
    seen, out = set(), []
    for ln in (body or "").splitlines():
        key = " ".join(_norm(ln).split()[:8])
        if key and len(ln.strip()) >= 25 and key in seen:
            continue
        seen.add(key)
        out.append(ln)
    return "\n".join(out)


def executive_pack(title: str, body: str, goal: str = "") -> str:
    """Report-ready structure with audit footer. Uncited/contradictory
    research is labelled DRAFT — never dressed as final."""
    audit = audit_research(body)
    clean = dedupe_facts(body).strip()
    status = "FINAL" if audit["ok"] else "DRAFT — needs citation/"
    if not audit["ok"]:
        status += "contradiction fix"
    return (
        f"# {title}\n\n_Status: {status} · Goal: {goal or title}_\n\n"
        f"## Executive summary\n{clean[:1200]}\n\n"
        f"## Findings\n{clean}\n\n"
        "## Caveats\n"
        + ("\n".join(f"- Uncited: {u}" for u in audit["uncited"])
           or "- None flagged")
        + ("\n" + "\n".join(f"- Contradiction on: {c}"
                            for c in audit["contradictions"])
           if audit["contradictions"] else "")
        + f"\n\n## Quality audit\n- Facts: {audit['facts']}, cited: "
          f"{audit['cited']} ({int(audit['coverage'] * 100)}%)\n"
          f"- Duplicates removed/flagged: {len(audit['duplicates'])}\n"
          "\n## Next actions\n- Review findings\n- Decide next step\n")
