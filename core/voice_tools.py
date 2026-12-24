"""Voice-path tool filter (audit 2026-12-24 P0-8).

The Live session used to receive all ~88 tool declarations (~103k
chars) plus a 913-line prompt before the user said a word; the
planner already capped its catalogue at 28 because "sending every
tool is slow and makes routing worse" — but the voice path, where
the user actually talks, had no filter at all.

The voice model now gets a core set (~30): direct single actions,
browser hands, facts, memory, session control, and the `agent`
escape hatch. Everything else still exists — the agent planner's
catalogue is unfiltered, so a goal needing a specialist tool goes
through agent(action="plan") exactly as the prompt's routing
authority says. Nothing is deleted; it is routed.
"""
from __future__ import annotations

VOICE_CORE_TOOLS = (
    # escape hatch + session
    "agent", "system_status", "shutdown_jarvis", "undo",
    # browser hands (single action vs complex UI vs compound)
    "browser_control", "browser_autopilot", "computer_control",
    "open_app",
    # facts / research
    "web_search", "research", "weather_report", "finance",
    # seeing
    "screen_process", "vision_stream", "close_camera", "manage_monitor",
    # memory
    "save_memory", "recall_memory", "semantic_recall", "memory",
    # daily work
    "todo", "reminder", "work_product", "business_ops", "mac_ops",
    "file_controller", "comms_draft", "data_ops",
    # machine / phone / solver
    "pc_info", "pc_control", "phone", "solve", "self_diagnose",
)


def select_voice_declarations(declarations, limit: int = 32) -> list:
    """Core declarations only, in core order, capped at `limit`.

    Unknown/plugin tools are not voice-direct; they remain reachable
    through the agent planner. If filtering would leave almost
    nothing (broken registry), return everything rather than a
    voiceless assistant.
    """
    decls = list(declarations or ())
    def name_of(d):
        return d.get("name") if isinstance(d, dict) else getattr(d, "name", "")
    by_name = {}
    for d in decls:
        n = name_of(d)
        if n and n not in by_name:
            by_name[n] = d
    picked = [by_name[n] for n in VOICE_CORE_TOOLS if n in by_name]
    if len(picked) < 8:
        return decls
    return picked[:limit]
