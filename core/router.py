"""Code router: who owns this goal — decided in code, not Live-model mood.

22-bag root cause class: the deterministic brain (fast_intent / planner /
worker) only runs IF the Live model chooses the `agent` tool. When it
improvises single browser_control calls instead, context is lost, steps
stall, and the user repeats himself — child behaviour. This router lets
main.py intercept: compound / long-horizon goals are FORCED into the agent
worker with the user's exact goal, whatever tool the Live model picked.

Routes:
  agent      — compound browser sequence or long-horizon work
               (business/report/outreach/campaign/research+file)
  autopilot  — complex in-page web UI (Ads/forms/dashboards)
  direct     — single action / factual question / conversation
"""
from __future__ import annotations

import re

from core.orchestrator import classify_goal, is_long_horizon

_COMPOUND_MARKERS = (
    "tarpor", "তারপর", "erpor", "এরপর", "and then", "then ",
    "khule ", "খুলে", "search kore", "সার্চ করে", "likhe send",
    "লিখে সেন্ড", "likhe pathao", "profile e", "প্রোফাইলে",
)
_BROWSER_VERBS = ("kholo", "khulo", "খোলো", "খুলো", "open", "chalao", "chalaw",
                  "চালাও", "play", "scroll", "স্ক্রল", "search", "সার্চ",
                  "likho", "likhe", "লিখো", "লিখে", "type", "click", "ক্লিক",
                  "jao", "যাও", "send", "pathao", "পাঠাও", "incognito",
                  "ইনকগনিটো")
_AUTOPILOT_MARKERS = ("ads manager", "campaign", "ক্যাম্পেইন", "form fill",
                      "ফর্ম", "dashboard", "ড্যাশবোর্ড", "dropdown",
                      "account switch", "settings e giye", "সেটিংসে গিয়ে")
# Never force-route these: conversation, single facts, session control.
_NEVER = ("hello", "হ্যালো", "hi jarvis", "kemon acho", "কেমন আছো",
          "bondho koro jarvis", "shutdown", "chup thako", "চুপ থাকো",
          "camera", "ক্যামেরা", "screen e ki", "স্ক্রিনে কি",
          "volume", "sound baraw", "sound komaw", "pause koro",
          "পজ করো", "thamaw", "থামাও")


def route(goal: str) -> str:
    low = f" {(goal or '').lower().strip()} "
    if len(low.strip()) < 4:
        return "direct"
    # "hello" inside a compound goal is message text, not a greeting.
    # Greetings only block routing when they ARE the utterance (start);
    # session-control phrases block anywhere.
    stripped = low.strip()
    _greeting = stripped.startswith(("hello", "hi ", "hi jarvis",
                                     "হ্যালো", "kemon acho", "কেমন আছো"))
    _control = any(w in low for w in _NEVER
                   if w not in ("hello", "হ্যালো", "hi jarvis",
                                "kemon acho", "কেমন আছো"))
    if ((_greeting and len(low.split()) <= 6) or _control) \
            and not is_long_horizon(goal):
        # Compound markers override a greeting prefix ("hello, facebook
        # kholo tarpor scroll koro" is still a compound job).
        if not any(w in low for w in _COMPOUND_MARKERS):
            return "direct"
    if is_long_horizon(goal):
        # Campaign draft inside Ads Manager is autopilot-shaped, but the
        # orchestrator graph wraps it with an approval gate — agent wins.
        return "agent"
    if any(w in low for w in _AUTOPILOT_MARKERS):
        # "Meta Ads Manager kholo" is a simple open: agent fast-plan goes
        # straight to the logged-in Ads URL (22-bag: Live model opened
        # Activity Monitor instead). Campaign work also agent (approval gate).
        return "agent"
    # "phone e youtube kholo" names the phone as the place; the fast plan sends
    # the whole sentence there instead of opening a site on this computer.
    from core.pc.intent import parse as _pc_parse
    if (_pc_parse(goal) or ("",))[0] == "phone":
        return "agent"
    # Known-site open/go MUST go through agent fast-plan (22-bag: "ChatGPT-te
    # jao" -> incognito Ads login wall). Deterministic direct URL, normal
    # logged-in profile, no incognito unless explicitly asked.
    _known = ("youtube", "yutub", "facebook", "facebok", "chatgpt",
              "chatgtp", "gmail", "gamil", "google drive",
              "instagram", "whatsapp", "github", "linkedin", "twitter",
              "ইউটিউব", "ফেসবুক", "চ্যাটজিপিটি", "জিমেইল")
    if any(w in low for w in _known) and any(
            w in low for w in ("kholo", "khulo", "open", "jao", "যাও",
                               "খোলো", "খুলো", "chol", "visit", "profile",
                               "chalao", "chalaw", "চালাও", "search",
                               "সার্চ")):
        return "agent"
    # "<name> er video chalaw" is a search+play job, not conversation.
    if ("video" in low or "ভিডিও" in low) and any(
            w in low for w in ("chalao", "chalaw", "চালাও", "play")):
        return "agent"
    verbs = sum(1 for w in _BROWSER_VERBS if w in low)
    if any(w in low for w in _COMPOUND_MARKERS) and verbs >= 1:
        return "agent"
    if verbs >= 3:
        return "agent"
    return "direct"


def force_agent(goal: str) -> bool:
    """True when main.py must redirect whatever the Live model picked into
    agent(action='plan', goal=<exact user goal>)."""
    return route(goal) == "agent"


def explain(goal: str) -> str:
    return (f"route={route(goal)} kind={classify_goal(goal)} "
            f"goal={goal[:80]!r}")
