"""Freefall-pattern execution layer (adopted architecture, MIT-inspired
patterns only — no Freefall code copied; see freefall-review report).

Why: Jarvis was slow because the path was long — 65k-char prompt, ~88
tools, guard/reflex after turn end + 1.2s grace, planner round-trip for
obvious commands. Freefall is fast because the path is short: ~15
command verbs, line-by-line streaming dispatch, model-free instant
commands (exact phrase or nothing), a fast decider for small
judgements, and latency clocks so speed is measured, not claimed.

Guardrail (user condition 2026-12-24: improvement must not make it
worse): everything here is additive with fallback. If the flag is off
(JARVIS_FREEFALL_EXEC=0), a parse is not exact/whole, a verb is
unknown, or a dispatch callback raises, callers fall back to the
existing planner/reflex path unchanged. Bengali/profile/business
layers above this stay exactly as they were.
"""
from __future__ import annotations

import json
import os
import re
import time

# ~15 verbs. The model/code only ever emits these; each maps to an
# existing Jarvis tool, so no capability is lost or duplicated.
VERBS = ("open", "close", "click", "type", "press", "scroll", "search",
         "play", "pause", "resize", "switch", "transfer", "wait",
         "verify", "done")
MAX_COMMANDS_PER_TURN = 6


def enabled() -> bool:
    return os.environ.get("JARVIS_FREEFALL_EXEC", "1") != "0"


# ── Command grammar ───────────────────────────────────────────────────
# One command per line:  verb <target...> [key=value ...]
# e.g.  open youtube profile=trial_ai new_tab=1
#       scroll down
#       type hello world submit=1
_KV = re.compile(r"(\w+)=([^\s]+)")


def parse_command_line(line: str) -> dict | None:
    """Parse one grammar line; None (whole-or-none) on anything odd."""
    s = (line or "").strip().strip("`")
    if not s or s.startswith("#"):
        return None
    parts = s.split(None, 1)
    verb = parts[0].lower().rstrip(":")
    if verb not in VERBS:
        return None
    rest = parts[1] if len(parts) > 1 else ""
    opts = dict(_KV.findall(rest))
    target = _KV.sub("", rest).strip(" \"'")
    return {"verb": verb, "target": target, "opts": opts}


_SITES = {"youtube": "https://www.youtube.com",
          "facebook": "https://www.facebook.com",
          "gmail": "https://mail.google.com",
          "chatgpt": "https://chatgpt.com",
          "google": "https://www.google.com",
          "github": "https://github.com",
          "whatsapp": "https://web.whatsapp.com",
          "instagram": "https://www.instagram.com"}


def command_to_step(cmd: dict, sid: int) -> dict | None:
    """Map a grammar command to an existing-tool plan step (planner
    shape). Unknown/unsafe mapping -> None so the caller falls back."""
    verb, target, opts = cmd["verb"], cmd["target"], cmd["opts"]
    profile = (opts.get("profile") or "").replace("_", " ")
    step = {"id": sid, "verb": f"{verb} {target}".strip()[:80],
            "deps": [sid - 1] if sid > 1 else [], "verify": None,
            "timeout_s": None, "recovery": "", "approval": ""}
    if verb == "open":
        url = _SITES.get(target.lower()) or (
            target if target.startswith("http") else "")
        if url:
            args = {"action": "go_to", "url": url, "browser": "chrome"}
            if profile:
                args["profile"] = profile
            if opts.get("new_tab") in ("1", "true", "yes"):
                args["new_tab"] = True
            step.update(tool="browser_control", args=args,
                        verify={"kind": "url_contains",
                                "value": url.split("//")[-1].split("/")[0]})
        elif target:
            step.update(tool="open_app", args={"app_name": target})
        else:
            return None
    elif verb == "close":
        if target.lower() not in ("tab", "window", ""):
            return None
        step.update(tool="browser_control",
                    args={"action": "close_tab", "browser": "chrome"})
    elif verb == "scroll":
        direction = "up" if target.lower().startswith("up") else "down"
        step.update(tool="browser_control",
                    args={"action": "scroll", "direction": direction,
                          "browser": "chrome"})
    elif verb == "search":
        if not target:
            return None
        step.update(tool="web_search", args={"query": target})
    elif verb == "click":
        if not target:
            return None
        step.update(tool="browser_control",
                    args={"action": "click", "target": target,
                          "browser": "chrome"})
    elif verb == "type":
        if not target:
            return None
        args = {"action": "type", "text": target, "browser": "chrome"}
        if opts.get("submit") in ("1", "true", "yes"):
            args["submit"] = True
        step.update(tool="browser_control", args=args)
    elif verb == "press":
        if not target:
            return None
        step.update(tool="browser_control",
                    args={"action": "press_key", "key": target,
                          "browser": "chrome"})
    elif verb in ("play", "pause"):
        step.update(tool="browser_control",
                    args={"action": "media", "playback_action": verb,
                          "browser": "chrome"})
    elif verb == "resize":
        if not target:
            return None
        step.update(tool="browser_control",
                    args={"action": "resize_window", "size": target,
                          "browser": "chrome"})
    elif verb == "switch":
        # next/prev tab, or a named Chrome profile (identity preserved)
        low = target.lower()
        if low in ("next tab", "next", "porer tab"):
            step.update(tool="browser_control",
                        args={"action": "next_tab", "browser": "chrome"})
        elif low in ("prev tab", "previous tab", "ager tab"):
            step.update(tool="browser_control",
                        args={"action": "prev_tab", "browser": "chrome"})
        elif target:
            step.update(tool="browser_control",
                        args={"action": "open_profile", "profile": target,
                              "browser": "chrome"},
                        verify={"kind": "profile", "value": target})
        else:
            return None
    elif verb == "transfer":
        src = (opts.get("source") or "").replace("_", " ")
        dst = (opts.get("dest") or target).replace("_", " ")
        if not src or not dst:
            return None
        step.update(tool="browser_control",
                    args={"action": "transfer_tabs", "source": src,
                          "profile": dst, "browser": "chrome"})
    elif verb == "wait":
        step.update(tool="speak", args={"text": ""})
    elif verb == "verify":
        step.update(tool="browser_control",
                    args={"action": "verify_profile",
                          "profile": profile or target, "browser": "chrome"})
    elif verb == "done":
        step.update(tool="speak", args={"text": target})
    else:  # pragma: no cover - VERBS is closed
        return None
    return step


def grammar_to_steps(lines, tool_names=None) -> list[dict] | None:
    """Whole-or-none: any bad line / missing tool / over cap -> None,
    caller falls back to the existing planner unchanged."""
    cmds = []
    for line in lines or []:
        if not str(line).strip():
            continue
        cmd = parse_command_line(str(line))
        if cmd is None:
            return None
        cmds.append(cmd)
    if not cmds or len(cmds) > MAX_COMMANDS_PER_TURN:
        return None
    steps = []
    for i, cmd in enumerate(cmds, 1):
        step = command_to_step(cmd, i)
        if step is None:
            return None
        if tool_names is not None and step["tool"] != "speak" \
                and step["tool"] not in tool_names:
            return None
        steps.append(step)
    return steps


# ── Streaming dispatch ────────────────────────────────────────────────
class StreamingDispatcher:
    """Execute each complete line as it arrives (Freefall loop pattern)
    instead of waiting for the whole reply/turn. Single ordered
    callback, hard cap per turn; a callback failure stops dispatch and
    flags fallback — it never retries into a worse state."""

    def __init__(self, callback, cap: int = MAX_COMMANDS_PER_TURN):
        self.callback = callback
        self.cap = cap
        self._buf = ""
        self.executed = 0
        self.overflow = 0
        self.failed = False

    def feed(self, chunk: str) -> int:
        """Feed a text chunk; returns commands executed from it."""
        if self.failed or not enabled():
            return 0
        self._buf += chunk or ""
        ran = 0
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            ran += self._dispatch(line)
            if self.failed:
                break
        return ran

    def finish(self) -> int:
        line, self._buf = self._buf, ""
        return self._dispatch(line) if line.strip() else 0

    def _dispatch(self, line: str) -> int:
        if not line.strip():
            return 0
        if self.executed >= self.cap:
            self.overflow += 1
            return 0
        cmd = parse_command_line(line)
        if cmd is None:
            self.failed = True   # not grammar -> caller falls back
            return 0
        try:
            self.callback(cmd)
        except Exception:
            self.failed = True
            return 0
        self.executed += 1
        return 1


# ── Instant commands (exact whole utterance, else model) ─────────────
_NEGATION = re.compile(
    r"\b(na|nah|no|not|don't|dont|never|korona|koro na|kholo na|"
    r"bondho koro na)\b|না|নাই|করো না|খোলো না|বন্ধ করো না", re.I)
_COMPOUND = re.compile(
    r"\b(ar|and|then|tarpor|erpor|pore)\b|আর|তারপর|এরপর", re.I)
_FILLER = re.compile(
    r"^(jarvis[ ,]*)?(please |plz |একটু |ektu )?", re.I)

_INSTANT = [
    (re.compile(r"^(scroll down|niche scroll( koro)?|scroll koro|"
                r"নিচে স্ক্রল( করো)?|স্ক্রল করো)$", re.I), "scroll down"),
    (re.compile(r"^(scroll up|upore scroll( koro)?|"
                r"উপরে স্ক্রল( করো)?)$", re.I), "scroll up"),
    (re.compile(r"^(next tab|porer tab( e jao)?|পরের ট্যাব)$", re.I),
     "switch next tab"),
    (re.compile(r"^(prev(ious)? tab|ager tab( e jao)?|আগের ট্যাব)$", re.I),
     "switch prev tab"),
    (re.compile(r"^(new tab|notun tab( kholo)?|নতুন ট্যাব( খোলো)?)$", re.I),
     "press ctrl+t"),
    (re.compile(r"^(close (the )?tab|tab(ta)? close koro|"
                r"ট্যাব(টা)? বন্ধ করো)$", re.I), "close tab"),
    (re.compile(r"^(pause( the)?( video)?|video(ta)? pause koro|"
                r"ভিডিও(টা)? পজ করো)$", re.I), "pause"),
    (re.compile(r"^(play( the)?( video)?|video(ta)? chalao|"
                r"ভিডিও(টা)? চালাও)$", re.I), "play"),
]
_OPEN_INSTANT = re.compile(
    r"^(youtube|facebook|gmail|chatgpt|google|github|whatsapp|"
    r"instagram|ইউটিউব|ফেসবুক|জিমেইল)( kholo| khulo| open( koro)?|"
    r" খোলো| খুলো)?$|^(open|kholo) (youtube|facebook|gmail|chatgpt|"
    r"google|github|whatsapp|instagram)$", re.I)
_BN_SITE = {"ইউটিউব": "youtube", "ফেসবুক": "facebook", "জিমেইল": "gmail"}


def instant_command(text: str) -> dict | None:
    """Exact whole-utterance command -> grammar cmd, else None.

    Negation or a compound tail returns None (model owns it) — the
    fast path must never hijack: 'facebook kholo na' opens nothing,
    'facebook ar gmail kholo' is not half-executed here.
    """
    if not enabled():
        return None
    s = _FILLER.sub("", (text or "").strip().strip(".!?।")).strip()
    if not s or len(s) > 60 or _NEGATION.search(s) or _COMPOUND.search(s):
        return None
    for pattern, line in _INSTANT:
        if pattern.match(s):
            return parse_command_line(line)
    m = _OPEN_INSTANT.match(s)
    if m:
        site = (m.group(1) or m.group(4) or "").lower()
        site = _BN_SITE.get(site, site)
        if site in _SITES:
            return parse_command_line(f"open {site}")
    return None


# ── Decider split ─────────────────────────────────────────────────────
def decide(text: str, *, media_playing: bool = False) -> dict:
    """Small judgements locally in microseconds; only genuinely hard
    planning goes to the stronger router tier. No model call here."""
    s = (text or "").strip()
    instant = instant_command(s)
    try:
        from core.model_router import difficulty
        tier = difficulty(s)
    except Exception:
        tier = "hard" if len(s) > 220 else "easy"
    return {
        "instant": instant,                 # act now, no planner
        "tier": tier,                       # easy|standard|hard
        "needs_planner": instant is None and tier != "easy",
        "risky": bool(re.search(
            r"\b(publish|send|pay|delete|spend|password|otp)\b|"
            r"পাঠাও|ডিলিট|পেমেন্ট", s, re.I)),
        "media_playing": bool(media_playing),
    }


# ── Latency clocks ────────────────────────────────────────────────────
class LatencyClock:
    """hear -> decide -> act -> verify -> speak, panel-visible.
    Speed is measured per turn, not claimed from test counts."""

    STAGES = ("hear", "decide", "act", "verify", "speak")

    def __init__(self):
        self.t0 = time.monotonic()
        self.marks: dict[str, float] = {}

    def mark(self, stage: str) -> float:
        if stage in self.STAGES and stage not in self.marks:
            self.marks[stage] = time.monotonic() - self.t0
        return self.marks.get(stage, 0.0)

    def line(self) -> str:
        parts = [f"{s}={self.marks[s]*1000:.0f}ms"
                 for s in self.STAGES if s in self.marks]
        total = (time.monotonic() - self.t0) * 1000
        return "LATENCY " + " ".join(parts) + f" total={total:.0f}ms"

    def log_jsonl(self, path: str | None = None) -> None:
        try:
            p = path or os.path.expanduser("~/.jarvis_latency.jsonl")
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(
                    {"ts": time.time(),
                     **{k: round(v * 1000) for k, v in self.marks.items()}}
                ) + "\n")
        except Exception:
            pass


# ── Compact voice prompt ──────────────────────────────────────────────
# The 26.8k-char [BROWSER_AGENT] catalogue duplicates tool descriptions
# the model already receives; Freefall's planner prompt is a few
# thousand chars total. Replace that one section with the grammar +
# the rules that exist nowhere else (profile identity, verify, honest
# failure, approval). Every other section — Bengali/language, routing
# authority, evidence, hard rules — is kept verbatim. If the markers
# are absent, return the prompt unchanged (fallback, never worse).
_COMPACT_BROWSER = """[BROWSER_AGENT — COMPACT GRAMMAR]
Browser work uses a small command grammar, one command per line,
max 6 per turn: open/close/click/type/press/scroll/search/play/pause/
resize/switch/transfer/wait/verify/done. Example lines:
open youtube profile=trial_ai new_tab=1
scroll down
type hello submit=1
Rules that override everything else in browser work:
- Named Chrome profile = identity: open/verify in THAT profile only;
  unreadable profile is unknown, never "verified"; wrong profile =
  admit, repair in the right profile, re-verify. Never claim correct
  when the user says it is wrong — check real state first.
- New tab means a tab in the same profile window, no extra windows.
- Verify from real read-back (URL + profile/tab identity), not from
  your own claim; empty/unknown result is FAILED, say so plainly.
- Negation is literal: "kholo na" opens nothing. Compound goals are
  done whole, in order, no silent tail-dropping.
- Publish/send/spend/delete/password: stop and ask approval first.
- Exact sizes (70%/30%, 1200x800) are literal; read back bounds.
- Speak little while working: one short line, then the verified
  result. No apology loops, no premature "done".
"""


def compact_prompt(prompt: str) -> str:
    if not enabled() or not prompt:
        return prompt
    start = prompt.find("[BROWSER_AGENT]")
    end = prompt.find("[TASK_LIFECYCLE]")
    if start < 0 or end < 0 or end <= start:
        return prompt
    return prompt[:start] + _COMPACT_BROWSER + "\n" + prompt[end:]
