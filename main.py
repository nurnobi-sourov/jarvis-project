import platform as _platform
import subprocess as _subprocess

# ── Nuclear: force CREATE_NO_WINDOW on EVERY subprocess call on Windows ───────
# This patches Popen itself, so no per-file flag is needed anywhere.
if _platform.system() == "Windows":
    _OrigPopen = _subprocess.Popen

    class _Popen(_OrigPopen):
        def __init__(self, args, **kw):
            kw["creationflags"] = kw.get("creationflags", 0) | _subprocess.CREATE_NO_WINDOW
            kw.pop("startupinfo", None)   # drop any stale/shared STARTUPINFO
            super().__init__(args, **                       kw)

    _subprocess.Popen = _Popen


# ── Console must survive non-UTF-8 code pages ────────────────────────────────
# Every status line in this file carries an emoji, and on a legacy Windows
# console the active code page is the system one — cp1254 in Turkey, cp1251 in
# Russia, cp932 in Japan. Printing an emoji there raises UnicodeEncodeError, and
# because most of these prints sit inside the receive loop it takes the session
# down on startup. Reconfiguring to UTF-8 with a replacement fallback costs
# nothing and makes the app launch the same way in every locale.
import sys as _sys

for _stream in ("stdout", "stderr"):
    try:
        _s = getattr(_sys, _stream, None)
        if _s is not None and hasattr(_s, "reconfigure"):
            _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass          # pythonw / redirected pipes / anything exotic — never fatal

# ─────────────────────────────────────────────────────────────────────────────

import asyncio
from collections import deque
from contextlib import AsyncExitStack, asynccontextmanager
import re
import threading
import time
import json
import sys
import traceback
from datetime import datetime, timedelta
from pathlib import Path

import sounddevice as sd
import numpy as np
from google import genai
from google.genai import types
from ui import JarvisUI
from memory.memory_manager import (
    load_memory, update_memory, format_memory_for_prompt,
    save_session_summary, pop_last_session,
    search_memory, set_trim_notifier,
    append_recent_turn, format_recent_context_for_prompt, load_recent_turns,
)

# The file-backed tools (open_app, web_search, browser_control, …) are no longer
# imported or declared here — they self-describe via a TOOL dict in their own
# actions/*.py file and are auto-discovered by core.action_loader at startup.
# Only tools that are tied to live-session state stay inline in this file
# (screen_process, close_camera, save_memory, manage_monitor, shutdown_jarvis,
# system_status).
from actions.screen_processor  import _capture_camera, _capture_screen
from actions.system_monitor    import SystemMonitor, get_system_status
from actions.proactive         import ProactiveEngine
from actions.background_monitor import (
    add_monitor, remove_monitor, list_monitors, check_all as monitor_check_all,
)
from actions.web_search        import _news as _fetch_news_sync
from memory.config_manager     import (
    get_brief_enabled, get_media_resolution, get_proactive_audio_enabled,
    get_push_to_talk_enabled, get_thinking_enabled, get_turn_tuning, get_voice,
    get_wake_word_enabled, save_wake_word_enabled,    get_input_device, get_output_device,
)
from core                     import gemini as _gemini
from core.plugin_loader        import discover_plugins
from core                      import undo as undo_stack
from core                      import confirm as confirm_gate
from core                      import audio_devices
from core                      import tasks as agent_tasks
from core                      import planner as agent_planner
from core                      import agent_cursor
from core                      import tool_fallback
from core                      import journal as agent_journal
from core                      import reflection as agent_reflection
from core                      import vectors as agent_vectors
from core                      import session_store as agent_session
from core                      import duties, reminders, reminders_job
from memory                    import learn as memory_learn
from core.mcp_client            import MCPRegistry
from core.worker               import TaskWorker
from core.action_loader        import discover_actions
from core.echo                 import EchoGuard
from core.system_audio_aec     import SystemAudioAEC
from core.viseme               import VisemeStream
from core.wake_word            import (
    WakeWordDetector, is_ready as wake_is_ready, install_and_download as wake_install,
)

# How long the assistant stays awake with no user speech before it auto-sleeps
# again (wake-word mode only).
WAKE_SLEEP_TIMEOUT = 120.0   # seconds (2 minutes)

def get_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent

BASE_DIR        = get_base_dir()
API_CONFIG_PATH = BASE_DIR / "config" / "api_keys.json"
PROMPT_PATH     = BASE_DIR / "core" / "prompt.txt"
# The conversation's model. A NAME, not a decision: the ladder lives in
# core/gemini.py and this is only whichever rung is currently in use, kept here
# as a module attribute because plugins read it (chat_takeover asks main for it
# so that upgrading the assistant upgrades the plugin too).
#
# It is reassigned on every connect, so a model that runs out of quota is
# stepped over and the assistant keeps talking instead of failing to start.
LIVE_MODEL          = "models/gemini-3.1-flash-live-preview"
CHANNELS            = 1
SEND_SAMPLE_RATE    = 16000 
RECEIVE_SAMPLE_RATE = 24000
CHUNK_SIZE          = 1024
LIVE_KEEPALIVE_SECONDS = 5.0
LIVE_CONNECT_TIMEOUT_SECONDS = 15.0

# RMS below which 16-bit PCM is treated as room silence; above _LEVEL_FULL it
# reads as a full-height waveform. Tuned so ordinary speech lands mid-range and
# the bars still move for a quiet talker — language- and device-independent.
_LEVEL_FLOOR = 60.0
_LEVEL_FULL  = 2600.0


def _pcm_level(samples) -> float:
    """Map a block of int16 PCM samples to a 0.0–1.0 loudness level for the HUD
    waveform. Returns 0.0 on empty/invalid input so it can never raise."""
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size == 0:
            return 0.0
        rms = float(np.sqrt(np.mean(x * x)))
    except Exception:
        return 0.0
    if rms <= _LEVEL_FLOOR:
        return 0.0
    return min(1.0, (rms - _LEVEL_FLOOR) / (_LEVEL_FULL - _LEVEL_FLOOR))


@asynccontextmanager
async def _connect_live_with_timeout(client, model, config):
    """Bound Live setup; the SDK otherwise waits indefinitely for setup_complete."""
    async with AsyncExitStack() as stack:
        async with asyncio.timeout(LIVE_CONNECT_TIMEOUT_SECONDS):
            session = await stack.enter_async_context(
                client.aio.live.connect(model=model, config=config)
            )
        yield session


# ── Viseme extraction ─────────────────────────────────────────────────────────
# The avatar's mouth used to be driven by one RMS value per ~200 ms write batch,
# which is five updates a second averaged over a fifth of a second — it could
# only ever flap. These read the *shape* of each 20 ms slice straight from the
# spectrum of the audio being played, so no transcript, no forced alignment and
# no language assumption: it works the same for Turkish and English.
#
# Two numbers come out. Openness tracks the first formant — F1 climbs as the jaw
# drops, so /a/ reads open and /i/ or /u/ read closed. Width tracks the second —
# F2 is high for spread vowels (/i/, /e/) and low for rounded ones (/u/, /o/).
# Extra time beyond the device's reported output latency before the microphone
# is trusted again: covers room decay and the speaker's own settling.
_TAIL_MARGIN = 0.25

_VIS_WIN = 1024        # ~43 ms analysis window at 24 kHz: enough for formants
_VIS_HOP = 480         # 20 ms between frames, i.e. 50 shapes a second

# Delay from handing the first bytes of a reply to an already-running output
# stream to hearing them: one callback period, plus whatever the DAC adds.
_FIRST_SOUND = CHUNK_SIZE / RECEIVE_SAMPLE_RATE      # ~43 ms
# How far past the device's own buffer the mouth's timeline may drift before it
# is re-anchored. The buffer is the hard limit on how much audio can be queued
# ahead, so anything beyond it plus a margin for clock error is impossible.
_CURSOR_SLACK = 0.15

# Erring early is the safe direction. A viewer tolerates a mouth that moves
# slightly before the sound far better than one that moves after it — the
# broadcast limits are about 45 ms of lag against 125 ms of lead — so where
# this is uncertain it is biased to lead.


def _pcm_visemes(samples, sr: int = 24000):
    """Slice a PCM block into (level, openness, width) frames, one per 20 ms.

    Returns [] on anything unexpected — the mouth falls back to loudness-only
    articulation rather than the caller having to handle an error.
    """
    try:
        x = np.asarray(samples, dtype=np.float32)
        if x.size < _VIS_WIN:
            return []
        win = np.hanning(_VIS_WIN).astype(np.float32)
        freqs = np.fft.rfftfreq(_VIS_WIN, 1.0 / sr)
        b_f1_lo = (freqs >= 150) & (freqs < 450)     # F1 of close vowels
        b_f1_hi = (freqs >= 450) & (freqs < 1100)    # F1 of open vowels
        b_f2_bk = (freqs >= 600) & (freqs < 1300)    # F2 of rounded vowels
        b_f2_fr = (freqs >= 1700) & (freqs < 3200)   # F2 of spread vowels
        b_hiss = (freqs >= 3800) & (freqs < 8000)    # fricatives

        # One frame per hop across the *whole* block. Stepping only while a full
        # window fits stopped 1024 - 480 samples short of the end, so a 200 ms
        # batch yielded 160 ms of schedule: the mouth ran out of frames before
        # the audio ran out of sound, and each batch no longer lined up with the
        # end of the one before it. Losing 20 % of every batch is most of why
        # the mouth did not track the words.
        out = []
        for start in range(0, x.size, _VIS_HOP):
            # The level gates closures, so it is measured over exactly this
            # 20 ms and never looks ahead. The spectrum needs a longer window
            # to resolve formants and may be short-filled at the very end.
            level = _pcm_level(x[start:start + _VIS_HOP])
            seg = x[start:start + _VIS_WIN]
            if seg.size < _VIS_WIN:
                seg = np.concatenate([seg, np.zeros(_VIS_WIN - seg.size,
                                                    dtype=np.float32)])
            if level <= 0.0:
                out.append((0.0, 0.0, 0.0))
                continue
            mag = np.abs(np.fft.rfft((seg - seg.mean()) * win))
            f1l, f1h = float(mag[b_f1_lo].sum()), float(mag[b_f1_hi].sum())
            f2b, f2f = float(mag[b_f2_bk].sum()), float(mag[b_f2_fr].sum())
            hiss = float(mag[b_hiss].sum())

            openness = f1h / (f1l + f1h + 1e-6)
            width = (f2f - f2b) / (f2f + f2b + 1e-6)
            # A wide-open jaw physically cannot purse, so openness damps width.
            # /a/ has a low enough F2 to read as "rounded" on the bands alone;
            # letting openness suppress the width term is what keeps an open
            # vowel from pursing.
            width *= (1.0 - openness) ** 0.8
            # Fricatives are formed with a nearly closed mouth.
            h = hiss / (f1l + f1h + f2b + f2f + hiss + 1e-6)
            openness *= 1.0 - 0.65 * min(1.0, h * 2.5)
            out.append((level,
                        float(min(1.0, max(0.0, openness))),
                        float(min(1.0, max(-1.0, width)))))
        return out
    except Exception:
        return []


def _describe_tools(declarations) -> str:
    """One line per capability, straight from the live tool declarations.

    Derived rather than written down: the action and plugin registries are
    discovered at startup, so whatever the user has installed is what the model
    is told it can do. Adding a plugin extends this by itself, and removing one
    stops the model from claiming an ability it no longer has.
    """
    # Names only. Every declaration already carries its full description
    # to the model; repeating ~70 descriptions here doubled that part of
    # the system prompt on every Live connect for no extra information.
    names = []
    for d in declarations or ():
        try:
            name = d.get("name") if isinstance(d, dict) else getattr(d, "name", None)
        except Exception:
            continue
        if name and name not in names:
            names.append(name)
    return ", ".join(names)


def _describe_limits(has_vision: bool, has_mic: bool) -> str:
    """The other half of self-knowledge: what is out of reach, and why.

    Derived from how the program is actually built, not from a list of refusals.
    A model that knows its boundaries stops improvising around them, and stating
    them as architecture rather than as rules keeps the answer honest in any
    language.
    """
    out = [
        "- No ready tool for a request is not an answer. Hand it to `solve`: it "
        "researches, writes and runs its own code, uses apps, the browser and the "
        "phone, and tries other routes. Never say you lack the capability before "
        "that has really been tried. If it still fails, say what was tried and the "
        "one thing that is missing. Never mime an action and never report a "
        "result you did not get.",
        "- You reach this computer, the web, and the user's Android phones through "
        "`phone`. Accounts are reached through the user's own signed-in apps.",
        "- Every past conversation is kept. The memory block shows a part; "
        "`memory` finds the rest. Never say you do not remember before searching.",
    ]
    if has_vision:
        out.append(
            "- Screen vision: when the vision stream is running you receive "
            "live frames and CAN see the current screen; when it is not, "
            "call screen_process / vision_stream instead of guessing or "
            "claiming you cannot see. Never say you cannot see a visible "
            "video/button without first trying screen_click / click.")
    else:
        out.append("- You have no sight at all in this build.")
    if has_mic:
        out.append(
            "- You hear nothing while the microphone is muted, and you cannot "
            "unmute it yourself.")
    return "\n".join(out)


def _render_prompt(template: str, values: dict) -> str:
    """Fill {tokens} in the prompt template.

    A plain replace rather than str.format: the file is meant to be edited by
    hand, and a stray brace in someone's own wording must never take the app
    down at startup.
    """
    out = template or ""
    for key, val in values.items():
        out = out.replace("{" + key + "}", str(val))
    return out


def _get_api_key() -> str:
    with open(API_CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)["gemini_api_key"]


def _load_system_prompt() -> str:
    try:
        return PROMPT_PATH.read_text(encoding="utf-8")
    except Exception:
        return (
            "You are JARVIS, Tony Stark's AI assistant. "
            "Be concise, direct, and always use the provided tools to complete tasks. "
            "Never simulate or guess results — always call the appropriate tool."
        )

_CTRL_RE = re.compile(r"<ctrl\d+>", re.IGNORECASE)

# Transcript chunks shorter than this may legitimately repeat ("evet, evet"),
# so only longer ones are treated as duplicates.
_REPEAT_MIN = 12


def _is_repeat_chunk(txt: str, buf: list) -> bool:
    """True if this transcript chunk has already been seen this turn.

    Guards against the API re-sending the tail of a response across the several
    turn_completes a tool-using turn produces.
    """
    if len(txt) < _REPEAT_MIN:
        return bool(buf) and txt == buf[-1]
    joined = " ".join(buf)
    return txt in joined

def _clean_transcript(text: str) -> str:    
    text = _CTRL_RE.sub("", text)
    text = re.sub(r"[\x00-\x08\x0b-\x1f]", "", text)
    return text.strip()

TOOL_DECLARATIONS = [
    # ── Inline tools ─────────────────────────────────────────────────────────
    # These stay here (rather than in an actions/*.py TOOL dict) because their
    # handling is woven into live-session state — vision capture/injection,
    # camera stream, memory writes, the monitor engine, and shutdown. All other
    # tools live in their own action file and are auto-discovered by
    # core.action_loader (see JarvisLive.__init__).
    {
        "name": "system_status",
        "description": (
            "Returns real-time system metrics: CPU usage, RAM, GPU load, CPU temperature, "
            "uptime, and process count. Use when the user asks about computer performance, "
            "temperature, memory, or resource usage."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "screen_process",
        "description": (
            "Captures the screen or webcam image and lets you analyze it. "
            "MUST be called when user asks what is on screen, what you see, "
            "look at camera, analyze my screen, etc. "
            "You have NO visual ability without this tool. "
            "After the image is captured it is sent directly to you — describe what you see and answer the user's question. "
            "When using camera: the live view stays open until user says close it or calls close_camera."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "angle": {"type": "STRING", "description": "'screen' to capture display, 'camera' for webcam. Default: 'screen'"},
                "text":  {"type": "STRING", "description": "The question or instruction about the captured image"}
            },
            "required": ["text"]
        }
    },
    {
        "name": "vision_stream",
        "description": (
            "Turn continuous visual perception on or off. Unlike screen_process "
            "(which captures ONE frame when asked), this feeds a steady stream "
            "of frames from the user's camera or screen so you can see what is "
            "happening in real time. Use 'start' when the user asks you to "
            "watch, keep an eye on, follow, or observe their camera/screen "
            "live; 'stop' when they want it off; 'pause'/'resume' for a brief "
            "break; 'status' to check. First 'start' per source asks the user "
            "for explicit permission on the HUD before any frame leaves."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {"type": "STRING",
                           "description": "start | stop | pause | resume | status"},
                "source": {"type": "STRING",
                           "description": "camera | screen (required for start)"},
                "fps":    {"type": "NUMBER",
                           "description": "Frames per second to send (default 1.0, cap 2.0)"},
            },
            "required": ["action"],
        }
    },
    {
        "name": "close_camera",
        "description": (
            "Closes the live camera view shown on screen. "
            "Call when the user says (in ANY language): close camera, stop camera, "
            "turn off camera, that's creepy, etc."
        ),
        "parameters": {"type": "OBJECT", "properties": {}, "required": []}
    },
    {
        "name": "manage_monitor",
        "description": (
            "Add, remove, or list background monitoring topics. "
            "JARVIS checks these topics once a day and alerts the user when there is a new development. "
            "Use 'add' when the user says 'monitor X', 'track X', 'follow X'. "
            "Use 'remove' when the user says 'stop monitoring X'. "
            "Use 'list' when the user asks what is being monitored. "
            "Do NOT add crypto, financial, or trading topics."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type":        "STRING",
                    "description": "add | remove | list",
                },
                "topic": {
                    "type":        "STRING",
                    "description": "Topic to monitor or stop monitoring (e.g. 'space exploration', 'AI news')",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "shutdown_jarvis",
        "description": (
            "Shuts down and exits the Jarvis app completely. "
            "ONLY call this when the user EXPLICITLY asks to quit, close, or shut down "
            "Jarvis itself (e.g. 'close Jarvis', 'quit Jarvis', 'জার্ভিস বন্ধ করো'). "
            "NEVER call this on greetings ('hello'), 'be quiet' ('চুপ থাকো'), "
            "'stop' (stopping a video/task), or right after startup."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {},
        }
    },
    {
        "name": "save_memory",
        "description": (
            "Save an important personal fact about the user to long-term memory. "
            "Call this silently whenever the user reveals something worth remembering: "
            "name, age, city, job, preferences, hobbies, relationships, projects, or future plans. "
            "Do NOT call for: weather, reminders, searches, or one-time commands. "
            "Do NOT announce that you are saving — just call it silently. "
            "Values must be in English regardless of the conversation language."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "category": {
                    "type": "STRING",
                    "description": (
                        "identity — name, age, birthday, city, job, language, nationality | "
                        "preferences — favorite food/color/music/film/game/sport, hobbies | "
                        "projects — active projects, goals, things being built | "
                        "relationships — friends, family, partner, colleagues | "
                        "wishes — future plans, things to buy, travel dreams | "
                        "notes — habits, schedule, anything else worth remembering"
                    )
                },
                "key":   {"type": "STRING", "description": "Short snake_case key (e.g. name, favorite_food, sister_name)"},
                "value": {"type": "STRING", "description": "Concise value in English (e.g. Fatih, pizza, older sister)"},
            },
            "required": ["category", "key", "value"]
        }
    },
    {
        "name": "semantic_recall",
        "description": (
            "Semantic (meaning-based) search across indexed snippets — memory writes, "
            "journal digests, past tasks. Use this when the user asks a vague question "
            "about something they said or did before whose exact wording you don't "
            "remember: 'what have I been working on this week?', 'anything about Python?', "
            "'what did we talk about yesterday regarding React?'. Works where "
            "recall_memory fails because it matches meaning, not substrings. "
            "Returns ranked hits with their source and a relevance score."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": "Natural-language question or topic.",
                },
                "top_k": {
                    "type": "INTEGER",
                    "description": "Max results (default 5, cap 20).",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "recall_memory",
        "description": (
            "Look up a fact you have stored about the user but which is NOT in "
            "the memory block of your system prompt. "
            "The prompt lists the keys it did not have room for under "
            "'[ALSO REMEMBERED]' — if the user asks about anything named there, "
            "call this FIRST. "
            "Also call it before saying you do not know something personal, and "
            "when the user asks what you remember about them (leave query empty "
            "for everything). "
            "This is a local file search: it is instant and costs nothing."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "query": {
                    "type": "STRING",
                    "description": (
                        "Keyword to search for — a name, a topic, a category "
                        "(e.g. 'ayse', 'coffee', 'projects'). "
                        "Leave empty to list everything stored."
                    ),
                },
            },
            "required": [],
        },
    },
    {
        "name": "agent",
        "description": (
            "Plan and run a multi-step goal in the background. Use this when the user asks "
            "for something that needs several tool calls in sequence — researching across "
            "sites, booking a flight, filling and submitting a form, drafting and saving a "
            "document, comparing options. The planner breaks the goal into concrete tool "
            "steps, the worker runs them while the conversation continues, and the user "
            "hears progress as steps finish. "
            "Actions: 'plan' with goal=<natural-language task> starts a new task and returns "
            "its id + step count; 'status' with id=<n> returns the current step list; "
            "'list' returns the last few tasks; 'cancel' with id=<n> stops a running task; "
            "'result' with id=<n> returns the final merged output once done. "
            "ALSO use agent for compound browser sequences with a clear order "
            "(incognito + open site + type + send; profile + YouTube + play; "
            "open site + scroll): its deterministic brain carries context and "
            "verifies each step. DO NOT call agent for one tool call, for a "
            "factual question you already know, or for complex in-page web UI "
            "(Ads Manager/forms/dropdowns — that is browser_autopilot). "
            "ALSO use agent for business/report/outreach/research+file "
            "goals — it decomposes into sub-agents (researcher/analyst/"
            "writer/outreach/verifier), produces verified files under "
            "~/JarvisWork, and stops for approval before publish/spend/"
            "send. The agent is for executing work, not for thinking."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "plan | status | list | cancel | result",
                },
                "goal": {
                    "type": "STRING",
                    "description": "Natural-language description of the task, for action='plan'.",
                },
                "id": {
                    "type": "INTEGER",
                    "description": "Task id, for action='status' | 'cancel' | 'result'.",
                },
            },
            "required": ["action"],
        },
    },
    {
        "name": "undo",
        "description": (
            "Reverse the last change YOU made to this computer — a file you "
            "moved, renamed, created or wrote, or a setting you changed such as "
            "volume, brightness, dark mode or WiFi. "
            "Call this whenever the user says undo, revert, take it back, put it "
            "back, cancel that, or tells you that you did the wrong thing, in ANY "
            "language. "
            "Use action='list' when they ask what can be undone. "
            "This only covers your own actions — it is not the Ctrl+Z of whatever "
            "application is on screen (that is computer_settings with action 'undo')."
        ),
        "parameters": {
            "type": "OBJECT",
            "properties": {
                "action": {
                    "type": "STRING",
                    "description": "undo (default) — reverse the last change | list — show what can be undone",
                },
            },
            "required": [],
        },
    },
]

class _ReconnectSignal(Exception):
    """Raised inside the session TaskGroup to force a clean, voluntary reconnect
    (e.g. the user picked a new voice — the voice is fixed at connect time, so
    the session must be rebuilt).

    Carries `keep_context`: True for an ordinary rebuild, where the stored
    resumption handle is replayed and the conversation continues; False when the
    new session must genuinely start clean (see the voice-change note in
    _on_voice_change)."""

    def __init__(self, keep_context: bool = True):
        super().__init__()
        self.keep_context = keep_context


def _is_reconnect_signal(exc: BaseException) -> bool:
    """True if `exc` is a _ReconnectSignal, or a(n) (Base)ExceptionGroup that
    wraps one — TaskGroup bundles child exceptions into a group."""
    if isinstance(exc, _ReconnectSignal):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_reconnect_signal(sub) for sub in exc.exceptions)
    return False


def _keep_context_of(exc: BaseException) -> bool:
    """Read `keep_context` off a reconnect signal, unwrapping the group the
    TaskGroup put it in. Defaults to True: an unexpected shape must not silently
    wipe the conversation."""
    if isinstance(exc, _ReconnectSignal):
        return getattr(exc, "keep_context", True)
    if isinstance(exc, BaseExceptionGroup):
        for sub in exc.exceptions:
            if _is_reconnect_signal(sub):
                return _keep_context_of(sub)
    return True


class JarvisLive:
    def __init__(self, ui: JarvisUI):
        self.ui             = ui
        agent_cursor.set_listener(
            self.ui.move_agent_cursor,
            self.ui.set_agent_cursor_active,
        )
        self._asst_name     = "JARVIS"   # updated each session from config
        self.session              = None
        self.audio_in_queue       = None
        self.out_queue            = None
        self._loop                     = None
        self._is_speaking         = False
        self._speaking_lock       = threading.Lock()
        self._phone_active        = False   # True while phone mic is streaming; pauses PC mic
        self._pending_vision       = None    # (img_bytes, mime_type, question, angle) to inject after tool response
        self._vision_cam_active    = False   # True if camera was opened for vision → auto-close after response
        self._vision_close_pending = False   # True after vision injected; next turn_complete closes camera
        self._vision_last_time     = 0.0     # monotonic time of last screen_process call (cooldown guard)
        self._vision_busy          = False   # True while a vision capture/inject cycle is in flight
        # ── Continuous vision streaming (vision_stream tool) ─────────────
        # Separate from one-shot screen_process: this feeds Gemini Live a
        # steady trickle of frames so the model can see what's happening.
        # Scene-change filter in screen_processor keeps idle scenes cheap.
        self._vstream_task:    asyncio.Task | None = None
        self._vstream_src:     str  | None   = None   # "camera" | "screen"
        self._vstream_paused:  bool          = False
        self._vstream_consent: dict[str, bool] = {}   # src → granted this session
        self._vstream_user_stopped: bool     = False  # True only if user explicitly asked to stop screen vision
        self._vstream_prev_hist = None                # last frame histogram
        self._vstream_fps:     float         = 1.0    # frames/sec target (scene-diff filtered); 23-bag: was 0.5, felt blind/slow
        self._interrupted          = False   # True while draining audio after user interrupt
        self._interrupted_at       = 0.0     # voice fix: auto-expire (stuck flag = text-only replies)
        self._voice_interrupt_lock = threading.Lock()
        self._voice_interrupt_pending = False
        # Keep enough mic audio to include the start of a spoken interruption.
        # EchoGuard needs a short run of blocks before it can distinguish speech
        # from JARVIS's own speaker echo.
        self._voice_preroll = deque(maxlen=24)
        # Interleaving a client turn (send_client_content) with an in-flight
        # tool-call cycle makes some Live server builds close the socket with
        # 1007 — see the comment inside _execute_tool. Interim speak() calls
        # from long-running action handlers hit exactly that path: the model
        # says "please wait, I am updating you", the interim send corrupts the
        # cycle, the FunctionResponse never generates audio, and the user
        # hears nothing more. While this flag is True, speak() diverts to the
        # UI log instead of the session.
        self._in_tool_call         = False
        self._tool_results_for_fallback: list[str] = []
        self._assistant_audio_since_tool = False
        self._assistant_text_since_tool = ""
        self._fallback_watchdog_gen = 0
        # Transcript-driven mouth shapes for the avatar. Fed from the receive
        # loop as words arrive, drained by the playback loop against the audio.
        self._visemes              = VisemeStream()
        self._last_out_logged      = ""      # de-dupes a re-sent transcript tail
        # Push-to-talk
        self._ptt_enabled          = False
        self._ptt_held             = False
        self._ptt                  = None    # core.hotkey.PushToTalk
        self._out_level            = 0.0     # level of the audio being played right now
        self._echo                 = EchoGuard()
        # `stream.write()` returns when the buffer accepts the audio, not when the
        # speaker has finished with it, so sound is still in the room after the
        # speaking flag drops. Streaming the microphone during that gap is how an
        # assistant ends up answering itself. Measured from the device rather than
        # guessed; see _play_audio.
        self._out_latency          = 0.20    # seconds, replaced with the real value
        self._tail_until           = 0.0     # monotonic time the echo tail expires
        # Wall-clock time at which the audio written next will begin to sound.
        # The mouth is scheduled against this, never against "now": batches are
        # handed to the device far faster than they play, so "now" ran the lips
        # ahead of the words and cut every schedule short. 0 = nothing playing.
        self._play_cursor          = 0.0
        self.ui.on_push_to_talk   = self.set_push_to_talk
        self.ui.ptt_hold          = self._on_ptt
        self.ui.on_text_command   = self._on_text_command
        self.ui.on_remote_clicked = self._make_remote_key
        self.ui.on_interrupt      = self.interrupt
        self.ui.on_voice_change   = self._on_voice_change     # voice picker → rebuild session
        self.ui.on_audio_device_change = self._on_audio_device_change
        self._reconnect_event: asyncio.Event | None = None
        self._reconnect_keep = True   # False → next rebuild drops the resumption handle

        # ── Session resumption ─────────────────────────────────────────
        # The server issues a resumption handle every few seconds and reissues
        # it as the conversation moves on. Before this, session_resumption was
        # switched ON in the config and the update was never read, so the handle
        # was thrown away and EVERY reconnect — a dropped packet, a voice change,
        # switching microphone — started an empty session. "Unlimited sessions"
        # leaked through exactly this hole.
        #
        # Persisted with a short TTL (12h default) via core/session_store.
        # A same-day restart (closed lid in the morning, reopened at lunch)
        # continues the thread; a week-later restart does not — the stale
        # file is deleted automatically, and the session-summary flow fires
        # as before on the natural day boundary.
        # Start every fresh process launch with a clean conversation so stale
        # turns from a crashed/Ctrl+C previous run never replay on startup.
        # Mid-session reconnects still keep self._resume_handle in memory.
        self._resume_handle: str | None = None
        agent_session.clear_handle()
        self._turn_done_event: asyncio.Event | None = None
        self._dashboard     = None
        self._briefing_sent    = False          # morning briefing fires once per process
        self._started_at       = time.monotonic()
        self._last_user_text   = ""
        # 24-bag brain reflex state: code acts if the Live model only talks.
        self._last_tool_ts     = 0.0
        self._reflex_gen       = 0
        self._last_brain_goal  = ""
        self._question_breaker = None
        # Answer-relevance guard (2026-12-23): anchor = exact latest ask;
        # B-answers are detected and corrected, corrections remembered.
        self._answer_anchor = None
        self._prev_user_topic = ""
        self._correction_memory = None
        self._relevance_corrected_for = ""
        # Verify-before-claim (2026-12-23 Minimax round): the tool results
        # seen in THIS turn, each classified verified/unverified. A "done"
        # claim is only allowed when a VERIFIED result backs it — the live
        # path had no such evidence at all before this.
        self._turn_evidence: list[dict] = []
        # Audit 2026-12-24: one coalesced correction per turn; pending
        # live approval gate (tool+reason) awaiting 'approve koro'.
        from core.guard_budget import CorrectionBudget as _CB
        self._guard_budget = _CB()
        self._pending_live_gate: dict | None = None
        # Addressed-speech restraint: the reply layer must obey the same
        # verdict the tool layer already does.
        self._utterance_addressed = True
        self._suppress_reply = False
        self._drop_reply_audio = False
        # Honest repair cycle: admit -> diagnose -> repair -> re-verify.
        self._repair_cycle = None
        self._sys_monitor      = SystemMonitor()  # persistent cooldown state
        self._proactive        = ProactiveEngine()
        self._last_user_speech = time.monotonic()  # updated on every user utterance
        self._session_log: list[str] = []          # conversation turns for end-of-session summary
        # Restore the short recent-conversation tail from the previous process
        # into the in-memory context buffer so context_recall can see it too.
        try:
            from core import context_buffer as _cb_init
            for _turn in load_recent_turns()[-16:]:
                _cb_init.record(
                    "conversation:" + str(_turn.get("role") or "user"),
                    str(_turn.get("text") or ""),
                    meta={"restored": True},
                )
        except Exception as _ctx_init_err:
            print(f"[JARVIS] Recent context restore note: {_ctx_init_err}")
        # Most recent emotional reading from the user's last utterance — set by
        # the receive loop so the proactive engine and tone-sensitive branches
        # can read it without re-running the detector. None until the first
        # user turn completes.
        self._last_emotion: dict | None = None

        self._enhanced_live = True  # proactive audio; auto-disabled if the server rejects it
        self._tuned_live    = True  # turn-taking / media / thinking knobs; same fallback

        _base_dir = Path(__file__).resolve().parent
        _inline_names = {t["name"] for t in TOOL_DECLARATIONS}

        # File-backed tools: every actions/*.py with a TOOL dict, discovered the
        # same way plugins are. Reserved names = the inline tools above, so an
        # action can never shadow one.
        self._action_registry = discover_actions(
            actions_dir=_base_dir / "actions",
            reserved_names=_inline_names,
            logger=lambda msg: print(f"[Actions] {msg}"),
        )

        # Plugins must not collide with either an inline tool or a discovered action.
        _core_names = _inline_names | self._action_registry.names()
        self._plugin_registry = discover_plugins(
            plugins_dir=_base_dir / "plugins",
            core_tool_names=_core_names,
            # Console gets the full boot transcript; the activity log gets only
            # what the user has to know about. Every plugin loading correctly is
            # the expected case and does not belong in their conversation.
            logger=lambda msg: print(f"[Plugins] {msg}"),
            notify=lambda msg: self.ui.write_log(f"SYS: {msg}"),
        )
        self.ui.get_plugins = self._plugin_registry.list_for_ui
        self.ui.get_core_tools = lambda: TOOL_DECLARATIONS
        self.ui.get_actions = self._action_registry.get_tool_declarations
        self.ui.get_plugin_settings = self._plugin_registry.settings_schemas  # ⚙ settings tab
        self.ui.request_say = self.plugin_say   # plugins: mid-task speech channel
        try:
            from actions.window_control import register_own_window_handler
            register_own_window_handler(self.ui.request_window_rect)
        except Exception:
            pass
        self._transcription_hints = True
        # Version/capability startup line (2026-12-23 standing order):
        # user verifies pull took effect from this exact panel line.
        try:
            from core.version import (JARVIS_VERSION, BUILD_NAME,
                                      CAPABILITIES)
            self.ui.write_log(
                f"SYS: JARVIS v{JARVIS_VERSION} ({BUILD_NAME}) — "
                f"capabilities: {CAPABILITIES}")
            print(f"[JARVIS] v{JARVIS_VERSION} {BUILD_NAME}")
        except Exception as _ver_err:
            print(f"[JARVIS] version line note: {_ver_err}")

        # ── Agent worker (background multi-step tasks) ───────────────────────
        # SQLite-backed task store + worker that drains ready steps. The
        # worker shares the session's event loop via a TaskGroup child, so
        # it dies cleanly with the session and crash-recovers on restart
        # (any step left `running` from a prior process is reset to planned
        # by TaskWorker._rehydrate).
        agent_tasks.connect(BASE_DIR / "memory" / "tasks.sqlite")
        agent_journal.connect(BASE_DIR / "memory" / "journal")
        agent_reflection.connect(BASE_DIR / "memory" / "reflection_state.json")

        # Permanent Universal Multi-Platform Auto-Ad-Skipper Guardian (YouTube,
        # Facebook, Twitch, Dailymotion, IMA/JWPlayer/Video.js, promotional ads).
        if _platform.system() == "Darwin":
            try:
                from actions import _mac_chrome as _mc_adg
                _mc_adg.start_auto_ad_skipper()
            except Exception as _adg_err:
                print(f"[JARVIS] Auto-ad-skipper init note: {_adg_err}")
        agent_vectors.connect(BASE_DIR / "memory" / "vectors.sqlite")
        # The solver may use every tool the agent worker may, the same way.
        from core import solver as _solver
        _solver.bind(
            lambda tool, args: asyncio.run_coroutine_threadsafe(
                self._agent_dispatch(tool, args), self._loop).result(660),
            self._all_declarations, getattr(self, "_asst_name", "JARVIS"))
        # ── MCP servers (optional) ───────────────────────────────────────
        # Launched off-thread so a slow npx install doesn't block startup.
        # Any server failure is non-fatal: the tools simply don't appear.
        self._mcp = MCPRegistry(
            logger=lambda m: print(m),
            notify=lambda m: self.ui.write_log(m),
        )
        self.ui.get_mcp_tools = self._mcp.get_tool_declarations
        threading.Thread(
            target=self._mcp.load_from_config,
            args=(BASE_DIR / "config" / "mcp_servers.json",),
            daemon=True, name="mcp-boot",
        ).start()
        # Reflection runs off-thread so startup is never blocked by a model
        # call. `run_if_due` is idempotent — no-ops when the 20h cooldown
        # has not expired.
        threading.Thread(
            target=agent_reflection.run_if_due,
            daemon=True, name="reflection",
        ).start()
        self._worker: TaskWorker | None = None

        # ── Wake word ────────────────────────────────────────────────────────
        # _awake gates the mic (see _listen_audio) and the background speakers.
        # It is True whenever wake word is OFF, so default behaviour is unchanged.
        self._wake_enabled     = get_wake_word_enabled()
        self._awake            = not self._wake_enabled
        self._wake_detector: WakeWordDetector | None = None
        self._wake_sleep_timeout = WAKE_SLEEP_TIMEOUT

        # Restore the saved push-to-talk preference. Doing it here rather than
        # in __init__ means the hotkey thread only exists once there is a
        # session to talk to.
        if get_push_to_talk_enabled():
            try:
                self.set_push_to_talk(True)
            except Exception as e:
                print(f"[JARVIS] ⚠ Push-to-talk unavailable: {e}")
        # UI control surface for the Wake Word settings section.
        self.ui.wake_is_ready    = wake_is_ready          # () -> bool
        self.ui.wake_get_state   = self._wake_state       # () -> dict
        self.ui.on_wake_toggle   = self._ui_wake_toggle   # (enable: bool) -> str
        self.ui.on_wake_manual   = self._ui_wake_manual   # () -> toggle awake/asleep
        self.ui.on_wake_install  = self._ui_wake_install  # () -> (ok, msg)

    # ── Wake word: state machine ─────────────────────────────────────────────

    def _wake_state(self) -> dict:
        # A loaded, running detector is definitively ready; otherwise fall back
        # to the cheap on-disk model-file check (no Model construction).
        ready = bool(self._wake_detector and self._wake_detector.ready) or wake_is_ready()
        return {"enabled": self._wake_enabled, "awake": self._awake, "ready": ready}

    def _ensure_wake_detector(self) -> bool:
        """Load the detector once (model loads on first start). Idempotent."""
        if self._wake_detector is None:
            self._wake_detector = WakeWordDetector(
                on_detect=self._on_wake_detected,
                logger=lambda m: print(f"[Wake] {m}"),
                notify=lambda m: self.ui.write_log(f"SYS: {m}"),
            )
        if not self._wake_detector.ready:
            return self._wake_detector.start()
        return True

    def _on_wake_detected(self) -> None:
        """Called from the detector thread when 'Hey Jarvis' is heard."""
        self.wake(reason="wake word")

    def wake(self, reason: str = "wake word") -> None:
        if self._awake:
            return
        self._awake = True
        self._last_user_speech = time.monotonic()   # start the auto-sleep clock now
        if not self.ui.muted:
            self.ui.set_state("LISTENING")
        self.ui.write_log(f"SYS: Awake — {reason}.")

    def sleep(self, reason: str = "timeout") -> None:
        if not self._awake:
            return
        self._awake = False
        self.set_speaking(False)
        self.ui.set_state("SLEEPING")
        self.ui.write_log(f"SYS: Sleeping — {reason}. Say 'Hey Jarvis' to wake me.")

    async def _run_sleep_watch(self) -> None:
        """Auto-sleep after the configured silence window (wake-word mode only)."""
        while True:
            await asyncio.sleep(5)
            if not self._wake_enabled or not self._awake:
                continue
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue
            if (time.monotonic() - self._last_user_speech) > self._wake_sleep_timeout:
                self.sleep(reason="no speech for 2 minutes")

    # ── Wake word: UI callbacks (called from the Qt thread) ──────────────────

    def _ui_wake_toggle(self, enable: bool) -> str:
        """Enable/disable wake word from the settings UI. Returns a status token:
        'enabled' | 'disabled' | 'need_download'."""
        if enable:
            if not wake_is_ready():
                return "need_download"
            self._wake_enabled = True
            save_wake_word_enabled(True)
            self._ensure_wake_detector()
            self.sleep(reason="wake word enabled")
            return "enabled"
        else:
            self._wake_enabled = False
            save_wake_word_enabled(False)
            self.wake(reason="wake word disabled")
            return "disabled"

    def _ui_wake_manual(self) -> None:
        """Manual sleep/wake button in the UI."""
        if not self._wake_enabled:
            return
        if self._awake:
            self.sleep(reason="you tapped sleep")
        else:
            self.wake(reason="you tapped wake")

    def _ui_wake_install(self) -> tuple[bool, str]:
        """Download openwakeword + the model (runs in a UI worker thread)."""
        # Triggered by the user pressing the button, so its progress is exactly
        # what they are waiting to see.
        return wake_install(logger=lambda m: print(f"[Wake] {m}"),
                            notify=lambda m: self.ui.write_log(f"SYS: {m}"))

    # Tools the agent worker is NOT allowed to touch (live-session-only tools
    # that would race with the voice loop or terminate the app). Kept here so
    # both `agent plan` and the replanner read the same list.
    _WORKER_FORBIDDEN = {
        "agent", "screen_process", "vision_stream", "close_camera",
        "manage_monitor", "shutdown_jarvis",
    }

    def _all_declarations(self) -> list[dict]:
        """Live tool catalogue for the planner/replanner, filtered to what
        the worker can actually execute (forbidden tools stripped)."""
        decls = (TOOL_DECLARATIONS
                 + self._action_registry.get_tool_declarations()
                 + self._plugin_registry.get_tool_declarations()
                 + self._mcp.get_tool_declarations())
        return [
            d for d in decls
            if (d.get("name") if isinstance(d, dict)
                else getattr(d, "name", "")) not in self._WORKER_FORBIDDEN
        ]

    async def _agent_dispatch(self, tool: str, args: dict) -> str:
        """Run a tool on behalf of the agent worker.

        Priority: registered file-backed actions → plugins → a short-list of
        inline tools we can safely invoke without a live session (system_status,
        recall_memory, undo, save_memory). Anything that needs the Gemini
        session itself (screen_process, vision_stream, close_camera,
        manage_monitor, shutdown_jarvis, agent) is refused — the worker runs
        orthogonally to the voice turn, and letting it steer the model from
        the outside is a footgun the planner should not reach for.
        """
        agent_cursor.begin_activity()
        try:
            return await self._agent_dispatch_inner(tool, args)
        finally:
            agent_cursor.end_activity()

    async def _agent_dispatch_inner(self, tool: str, args: dict) -> str:
        loop = asyncio.get_event_loop()
        if tool.startswith("mcp__") and self._mcp.has(tool):
            return await loop.run_in_executor(
                None,
                lambda: confirm_gate.hands_off(tool, True) or self._mcp.call(tool, dict(args or {})),
            ) or "FAILED: tool returned an empty result (not verified). Do not claim done."
        if self._action_registry.has(tool):
            ctx = {"player": self.ui, "speak": self.speak,
                   "response": None, "session_memory": None}
            return await loop.run_in_executor(
                None,
                lambda: self._action_registry.run(tool, dict(args or {}), ctx),
            ) or "FAILED: tool returned an empty result (not verified). Do not claim done."
        if self._plugin_registry.has(tool):
            return await loop.run_in_executor(
                None,
                lambda: confirm_gate.hands_off(tool, True) or self._plugin_registry.run(
                    tool, dict(args or {}),
                    player=self.ui, session_memory=None,
                ),
            ) or "FAILED: tool returned an empty result (not verified). Do not claim done."
        if tool == "system_status":
            return str(await loop.run_in_executor(None, get_system_status))
        if tool == "recall_memory":
            return str(search_memory(args.get("query", ""), limit=8))
        if tool == "save_memory":
            cat = args.get("category", "notes")
            key = args.get("key", "")
            val = args.get("value", "")
            if key and val:
                update_memory({cat: {key: {"value": val}}})
                return f"saved {cat}/{key}"
            return "nothing to save"
        if tool == "undo":
            if str(args.get("action", "")).lower().strip() == "list":
                items = undo_stack.history()
                return "\n".join(items) if items else "nothing to undo"
            return await loop.run_in_executor(None, undo_stack.undo_last)
        raise RuntimeError(f"agent cannot dispatch tool {tool!r}")

    def plugin_say(self, instruction: str, internal: bool = False,
                   _expires_at: float | None = None) -> None:
        """
        Thread-safe speech channel for plugins: lets a plugin ask JARVIS to
        say something short WHILE its run() is still executing (plugins block
        their executor thread, so they can't speak through the tool response
        until they finish). The instruction is injected into the Live session
        exactly like a proactive check-in; Gemini phrases it naturally in the
        user's language. Silently a no-op when no session is connected.
        """
        # 22-bag echo loop: same claim spoken ~10x. Dedupe identical
        # instructions within 25s (terminal task outcomes included).
        import time as _pt
        _now = _pt.monotonic()
        # Audit P0-3: retries had no expiry — a stale correction could
        # land on a later topic and hijack it. 20s, then dropped.
        if _expires_at is None:
            _expires_at = _now + 20.0
        elif _now > _expires_at:
            self.ui.write_log("SYS: (quiet) stale correction expired, dropped")
            return
        if internal and not instruction.startswith("[SYSTEM"):
            instruction = ("[SYSTEM CORRECTION — not user speech, do not "
                           "apologise for it, just fix and continue] "
                           + instruction)
        _seen = getattr(self, "_plugin_say_seen", None)
        if _seen is None:
            _seen = self._plugin_say_seen = {}
        # 23-bag quiet rules: drop step-narration chatter ("search korechi",
        # "screen-e dekhte pacchi", premature "done") — speak only terminal
        # outcomes, approvals, or verified results.
        _terminal = False
        # Trust round 2026-12-24 (live test): ONE MOUTH. Worker/plugin
        # narration, apology loops, stale-session announcements and
        # approval asks for safe actions never reach the user. Only a
        # verified result, a blocked report, or a risky approval speaks.
        if not internal:
            try:
                from core.trust import speech_decision as _sd
                _dec = _sd(instruction or "",
                           verified=("verified" in (instruction or "").lower()))
                if not _dec["speak"]:
                    self.ui.write_log(
                        f"SYS: (quiet) {_dec['reason']} suppressed")
                    return
            except Exception:
                pass
        try:
            from core.speech_gate import should_speak_progress as _ssp
            _low_i = (instruction or "").lower()
            _terminal = any(k in _low_i for k in (
                "task #", "finished", "failed", "blocked", "outcome",
                "approval", "confirm", "previous computer task"))
            if not internal and not _terminal and not _ssp(instruction or ""):
                # Never log raw internal instructions (26-bag: user saw
                # "(quiet) STOP. That answer does not address...").
                self.ui.write_log("SYS: (quiet) progress note suppressed")
                return
        except Exception:
            pass
        _key = (instruction or "").strip()[:300]
        if _now - _seen.get(_key, -999) < 25:
            return
        # Voice fix: injecting a client turn while the model is speaking
        # interrupts its audio generation (reply shows as text, no sound).
        # Never inject mid-speech: terminal outcomes retry after speech
        # ends; anything else is dropped (quiet rules anyway).
        with self._speaking_lock:
            _speaking_now = self._is_speaking
        _queue_busy = bool(getattr(self, "audio_in_queue", None)
                           and not self.audio_in_queue.empty())
        if _speaking_now or _queue_busy or getattr(
                self, "_in_tool_call", False):
            if _terminal or internal:
                threading.Timer(2.5, self.plugin_say,
                                args=(instruction,),
                                kwargs={"internal": internal,
                                        "_expires_at": _expires_at}).start()
            else:
                self.ui.write_log("SYS: (quiet) note held while speaking")
            return
        _seen[_key] = _now
        loop = getattr(self, "_loop", None)
        if not loop or not self.session:
            return

        async def _say():
            try:
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": instruction}]},
                    turn_complete=True,
                )
            except Exception as e:
                print(f"[PluginSay] {e}")

        try:
            asyncio.run_coroutine_threadsafe(_say(), loop)
        except Exception as e:
            print(f"[PluginSay] {e}")

    def _worker_notify(self, msg: str) -> None:
        """Worker progress: log everything, SPEAK terminal outcomes.

        Core rebuild audit: notify was wired to write_log only, so a task
        finishing/failing in the background might never be spoken. Terminal
        done/failed/blocked lines now go through plugin_say too."""
        self.ui.write_log(msg)
        low = (msg or "").lower()
        # Task Completion Notification policy (2026-12-23): proactive
        # start (long only) / verified success / partial / failure /
        # permission, terminal exactly once, no spammy narration.
        try:
            import re as _re
            from core.intent_notify import NotificationLedger
            ledger = getattr(self, "_notify_ledger", None)
            if ledger is None:
                ledger = self._notify_ledger = NotificationLedger()
            m = _re.search(r"task #(\d+)", low)
            if m:
                tid = m.group(1)
                event = ("success" if " done" in low else
                         "failure" if "failed" in low else
                         "blocked" if "blocked" in low else
                         "permission_needed" if "approval" in low
                         or "permission" in low else
                         "started" if "started" in low else "")
                if event == "started":
                    return  # one mouth: no start narration, ever
                if event:
                    decision = ledger.decide(
                        tid, event, detail=msg,
                        verified=("verified" in low),
                        expected_seconds=120 if event == "started" else 0)
                    if decision["notify"]:
                        self.plugin_say(
                            "Background agent update for the user, say it "
                            "briefly in their language, outcome first, "
                            "include result/cause/next step and any "
                            f"assumptions: {msg}")
                    return
        except Exception:
            pass
        if ("task #" in low and ("done" in low or "failed" in low
                                 or "blocked" in low)):
            self.plugin_say(
                "Background agent update for the user, say it briefly in "
                f"their language, outcome first: {msg}")

    def _on_confirmation_resolved(self, title: str, accepted: bool) -> None:
        decision = "confirmed" if accepted else "cancelled"
        self.plugin_say(
            f"The user {decision} the on-screen request: {title}. "
            + (
                "The gated action is now being carried out. Acknowledge the "
                "confirmation briefly; do not ask the user to confirm it again."
                if accepted else
                "Do not carry out the action; briefly acknowledge the cancellation."
            )
        )

    def _on_confirmed_done(self, title: str, result: str) -> None:
        self.plugin_say(
            f"Outcome of the request the user confirmed ({title}): {result[:600]}\n"
            "Tell the user in one short sentence in their language. If it failed or is "
            "not verified, say so plainly.")

    def request_reconnect(self, keep_context: bool = True, reason: str = ""):
        """Thread-safe: ask the run loop to tear down and rebuild the Live
        session. Called from the Qt thread. No-op until the async loop and
        reconnect event exist.

        `keep_context=False` drops the resumption handle so the new session
        starts empty — only for changes the server cannot apply to a resumed
        session."""
        loop = getattr(self, "_loop", None)
        ev   = self._reconnect_event
        self._reconnect_keep   = keep_context
        self._reconnect_reason = reason
        if loop and ev is not None:
            loop.call_soon_threadsafe(ev.set)

    def _on_voice_change(self):
        """Voice picker applied.

        The voice is baked into the session at connect time, so a rebuild is
        required. It is rebuilt WITHOUT the resumption handle on purpose:
        resuming restores the server's own session state, and the safe reading
        is that it restores the voice with it — which would make the picker
        appear to do nothing. Losing context here is acceptable because changing
        voice is a deliberate, rare act; losing it on a dropped packet was not."""
        self.request_reconnect(keep_context=False, reason="new voice")

    def _on_audio_device_change(self):
        """Microphone or speaker changed. Both streams are opened inside the
        session TaskGroup, so they can only be re-opened by rebuilding it —
        but the conversation is kept, which is the whole reason resumption
        landed before this feature did."""
        self.request_reconnect(keep_context=True, reason="audio device")

    async def _watch_reconnect(self):
        """Session-scoped task: when a voluntary reconnect is requested, raise a
        signal that unwinds the TaskGroup so the run loop rebuilds the session."""
        assert self._reconnect_event is not None
        await self._reconnect_event.wait()
        self._reconnect_event.clear()
        keep   = self._reconnect_keep
        reason = getattr(self, "_reconnect_reason", "") or "settings"
        self.ui.write_log(
            f"SYS: Applying {reason} — reconnecting"
            + ("..." if keep else " (starting a fresh conversation)...")
        )
        raise _ReconnectSignal(keep_context=keep)

    def _make_remote_key(self):
        """Called from Qt main thread when user presses Remote Control."""
        if self._dashboard is None:
            self.ui.write_log(
                "SYS: Dashboard unavailable. "
                "Run: pip install fastapi \"uvicorn[standard]\" cryptography"
            )
            return None
        key    = self._dashboard.new_key()
        url    = self._dashboard.get_url()
        manual = self._dashboard.get_manual_url()
        return url, key, f"{url}/auto-login?key={key}", manual

    def _on_text_command(self, text: str):
        if not self._loop or not self.session:
            return
        # Respect wake-word sleep: a typed command must not be answered while
        # asleep either (the sleep gate is not just for the mic). Wake first with
        # "Hey Jarvis" or the WAKE NOW button.
        if self._wake_enabled and not self._awake:
            self.ui.write_log("SYS: I'm asleep — say 'Hey Jarvis' or tap WAKE NOW first.")
            return
        try:
            clean = str(text or "").strip()
            if clean:
                self._last_user_text = clean
                line = f"User: {clean}"
                if not self._session_log or self._session_log[-1] != line:
                    self._session_log.append(line)
                from core import context_buffer as _cb_text
                _cb_text.record("conversation:user", f"(typed) {clean[:500]}")
                append_recent_turn("user", clean)
                memory_learn.note_user_turn()
        except Exception as _text_ctx_err:
            print(f"[JARVIS] Text command context note: {_text_ctx_err}")
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def _tail_active(self) -> bool:
        """True while the speakers may still be finishing our last sentence."""
        return time.monotonic() < self._tail_until

    def set_speaking(self, value: bool):
        with self._speaking_lock:
            self._is_speaking = value
        if value:
            self._tail_until = 0.0
        else:
            # Hold the guard open across the device's own output latency plus a
            # margin for the room. The microphone is NOT muted during it — the
            # guard still lets a genuine reply through, so answering instantly
            # still works. Only our own echo is dropped.
            self._tail_until = time.monotonic() + self._out_latency + _TAIL_MARGIN
        if not value:
            # The echo history is deliberately NOT cleared here: the tail above
            # still needs it to recognise our own voice. It is dropped when the
            # tail expires. What the guard learned about the room always stays.
            self._out_level = 0.0
        if value:
            self.ui.set_state("SPEAKING")
        elif not self.ui.muted:
            self.ui.set_state("LISTENING")

    def set_push_to_talk(self, enabled: bool) -> str:
        """Turn hold-to-talk on or off. Returns the scope actually achieved."""
        from core.hotkey import PushToTalk

        self._ptt_enabled = bool(enabled)
        self._ptt_held = False
        if not enabled:
            if self._ptt is not None:
                self._ptt.stop()
                self._ptt = None
            return "off"

        if self._ptt is None:
            self._ptt = PushToTalk(self._on_ptt)
        scope = self._ptt.start()
        # A window-scoped chord is a real limitation, not a detail — say it once
        # in the log so nobody wonders why it does nothing while another app is
        # focused. Reporting it must never be able to undo the thing it reports.
        try:
            self.ui.write_log(
                f"SYS: Push-to-talk on — hold {self._ptt.label}"
                + ("." if scope == "global"
                   else " (works while this window is focused)."))
        except Exception:
            pass
        return scope

    def _on_ptt(self, held: bool) -> None:
        """Chord pressed or released — may arrive on the hotkey thread."""
        self._ptt_held = held
        if held:
            # Holding the key is also a way to wake it, so push-to-talk works
            # without having to say the wake word first.
            if self._wake_enabled and not self._awake:
                self._awake = True
                self._last_user_speech = time.monotonic()
        try:
            self.ui.set_state("LISTENING" if held else "SLEEPING")
        except Exception:
            pass

    def interrupt(self) -> None:
        """Stop JARVIS mid-speech: drain queued audio and open mic immediately.
        Also stops any active browser auto-scroll immediately so yelling
        'break/stop' while JARVIS is speaking brakes scrolling in <50ms."""
        self._interrupted = True
        self._interrupted_at = time.monotonic()
        try:
            from actions import _mac_chrome as _mc_int
            if _mc_int.is_auto_scrolling():
                _mc_int.stop_auto_scroll()
                print("[JARVIS] 🛑 Auto-scroll braked immediately on barge-in")
        except Exception:
            pass
        # NOTE: Do NOT stop browser_autopilot on voice barge-in!
        # Barge-in happens whenever the user speaks a live question or steering
        # update ("নাম দাও ফানি ভিডিও", "বাজেট ৫ ডলার দাও") while Chrome works.
        q = self.audio_in_queue
        if q:
            drained = 0
            while True:
                try:
                    q.get_nowait()
                    drained += 1
                except Exception:
                    break
            if drained:
                print(f"[JARVIS] ✋ Interrupted — {drained} audio chunks discarded")
        self.set_speaking(False)
        # The words we were about to mouth are never going to be spoken now.
        self._visemes.reset()
        self._play_cursor = 0.0     # next batch starts a fresh timeline
        if self._turn_done_event:
            self._turn_done_event.clear()
        self.ui.write_log("SYS: Interrupted — listening...")

    def _schedule_voice_interrupt(self) -> None:
        """Marshal a confirmed mic interruption onto the session event loop."""
        with self._voice_interrupt_lock:
            if self._voice_interrupt_pending:
                return
            self._voice_interrupt_pending = True
        loop = self._loop
        if loop is None or loop.is_closed():
            with self._voice_interrupt_lock:
                self._voice_interrupt_pending = False
                self._voice_preroll.clear()
            return
        try:
            loop.call_soon_threadsafe(self._voice_barge_in)
        except RuntimeError:
            with self._voice_interrupt_lock:
                self._voice_interrupt_pending = False
                self._voice_preroll.clear()

    def _voice_barge_in(self) -> None:
        """Stop current speech and replay the mic pre-roll into the Live session."""
        with self._voice_interrupt_lock:
            self._voice_interrupt_pending = False
            frames = list(self._voice_preroll)
            self._voice_preroll.clear()
        with self._speaking_lock:
            still_speaking = self._is_speaking
        if not still_speaking:
            return

        self.interrupt()
        q = self.out_queue
        if q is None:
            return
        for frame in frames:
            try:
                q.put_nowait({"data": frame, "mime_type": "audio/pcm"})
            except Exception:
                break

    def speak(self, text: str):
        if not self._loop or not self.session:
            return
        # Interim progress from a tool handler must not interleave a client
        # turn with the in-flight tool-call cycle (server closes with 1007
        # and the final FunctionResponse is lost). Surface the progress line
        # on-screen instead; the tool's return value is already relayed as
        # the FunctionResponse and the model vocalises that.
        if self._in_tool_call:
            try:
                self.ui.write_log(f"SYS: {text}")
            except Exception:
                pass
            # The end of a background job is nobody's return value: say it
            # once the tool call is over.
            if text.startswith("["):
                threading.Timer(1.5, self.speak, args=(text,)).start()
            return
        asyncio.run_coroutine_threadsafe(
            self.session.send_client_content(
                turns={"role": "user", "parts": [{"text": text}]},
                turn_complete=True
            ),
            self._loop
        )

    def speak_error(self, tool_name: str, error: str):
        short = str(error)[:120]
        self.ui.write_log(f"ERR: {tool_name} — {short}")
        self.speak(f"{tool_name} encountered an error. {short}")

    def _build_config(self) -> types.LiveConnectConfig:
        from datetime import datetime

        # Load customization from config
        try:
            _cfg = json.loads(open(API_CONFIG_PATH, encoding="utf-8").read())
            self._asst_name = (_cfg.get("assistant_name") or "JARVIS").strip()
            _user_name = (_cfg.get("user_name") or "").strip()
        except Exception:
            self._asst_name = "JARVIS"
            _user_name = ""

        memory     = load_memory()
        mem_str    = format_memory_for_prompt(memory)
        sys_prompt = _load_system_prompt()
        # Freefall pattern: compact voice prompt (65k -> ~39k chars);
        # Bengali/routing/evidence/hard-rules sections verbatim,
        # flag JARVIS_FREEFALL_EXEC=0 restores the full prompt.
        try:
            from core.freefall_exec import compact_prompt as _ff_compact
            _before = len(sys_prompt)
            sys_prompt = _ff_compact(sys_prompt)
            if len(sys_prompt) != _before:
                self.ui.write_log(
                    f"SYS: voice prompt {_before} -> {len(sys_prompt)} "
                    "chars (freefall compact)")
        except Exception:
            pass

        now      = datetime.now()
        time_str = now.strftime("%A, %B %d, %Y — %I:%M %p")
        time_ctx = (
            f"[CURRENT DATE & TIME]\n"
            f"Right now it is: {time_str}\n"
            f"Use this to calculate exact times for reminders.\n\n"
        )

        # Identity injection — overrides any hardcoded name in prompt.txt
        # Address form is a property of the language being spoken, so it is
        # stated as a principle rather than a two-language lookup — the model
        # already knows the respectful register of whatever language it is in.
        _addr = (f"ADDRESS: The user's name is '{_user_name}', but speak naturally "
                 "without repeating their name or 'sir' in every sentence."
                 if _user_name
                 else "ADDRESS: Speak naturally, politely, and directly in the user's "
                      "language. Do NOT say 'sir' / 'স্যার' or repeat a name in "
                      "every sentence.")
        _pref_lang_entry = (memory.get("identity") or {}).get("language") or {}
        _pref_lang = (_pref_lang_entry.get("value", "") if isinstance(_pref_lang_entry, dict) else str(_pref_lang_entry)).strip()
        _lang_pin = (
            f"PREFERRED LANGUAGE: The user's default language is {_pref_lang}. "
            f"ALWAYS reply in {_pref_lang} by default — including on the very first turn, "
            f"when audio is short or noisy, and after English tool outputs or English "
            f"artist/channel names — unless the user clearly speaks a complete sentence "
            f"in another language.\n"
            if _pref_lang else ""
        )
        identity_ctx = (
            f"[IDENTITY]\n"
            f"Your name is {self._asst_name}. "
            f"Always refer to yourself as {self._asst_name}.\n"
            f"{_addr}\n"
            f"{_lang_pin}\n"
        )

        # Everything the model is told about *itself* is derived here, not
        # written into prompt.txt: the name comes from config, the platform from
        # the host, the capability list from the registries that were just
        # discovered. Rename the assistant, add a plugin or move to another OS
        # and this follows without anyone editing a prompt.
        _all_decls = (TOOL_DECLARATIONS
                      + self._action_registry.get_tool_declarations()
                      + self._plugin_registry.get_tool_declarations()
                      + self._mcp.get_tool_declarations())
        # Audit P0-8: voice gets the core ~30 tools, not all ~88.
        # The planner/worker catalogue stays complete (agent escape
        # hatch), so specialist tools are routed, not deleted.
        from core.voice_tools import select_voice_declarations as _svd
        _voice_decls = _svd(_all_decls)
        try:
            self.ui.write_log(
                f"SYS: voice tools {len(_voice_decls)} of "
                f"{len(_all_decls)} (rest via agent plan)")
        except Exception:
            pass
        _names = {(d.get("name") if isinstance(d, dict) else getattr(d, "name", ""))
                  for d in _voice_decls}
        sys_prompt = _render_prompt(sys_prompt, {
            "assistant_name": self._asst_name,
            "platform": f"{_platform.system()} {_platform.release()}".strip(),
            "capabilities": _describe_tools(_voice_decls),
            "limits": _describe_limits(
                has_vision="screen_process" in _names,
                has_mic=True,
            ),
        })

        recent_ctx = ""
        try:
            recent_ctx = format_recent_context_for_prompt(max_turns=14, max_chars=3200)
        except Exception as _recent_err:
            print(f"[JARVIS] Recent context format note: {_recent_err}")

        # Three explicit context layers (2026-12-23): Default (all
        # users) / Dynamic User (this user) / Conversation (session).
        # Resume handle => server already has conversation; do not
        # re-inject stale recent tail (duplicate/stale topic leak).
        from core.context_layers import assemble as _ctx_assemble
        _dynamic = identity_ctx + (("\n" + mem_str) if mem_str else "") + (
            "\n[USER ALIASES] Chrome profile 'trial ai' is this user's "
            "profile; 'Khalid Farhan' is a reference creator he follows; "
            "Meta Ads account 'কবিতা' is his. These are THIS user's "
            "facts, not defaults for anyone else.\n")
        _dynamic += self._reminder_context()
        _convo = "" if getattr(self, "_resume_handle", None) else recent_ctx
        _assembled = _ctx_assemble(sys_prompt, _dynamic, _convo,
                                   now_str=time_ctx)
        try:
            from core.context_layers import layer_summary as _ls
            from core.model_router import status_line as _router_line
            from core.api_keys import router_status as _keys_line
            self.ui.write_log("SYS: " + _ls(sys_prompt, _dynamic, _convo)
                              + " | " + _router_line()
                              + " | " + _keys_line())
        except Exception:
            pass
        parts = [_assembled]

        cfg = dict(
            response_modalities=["AUDIO"],
            output_audio_transcription=(
                types.AudioTranscriptionConfig(
                    language_codes=["bn-BD", "en-US"])
                if getattr(self, "_transcription_hints", True) else {}),
            input_audio_transcription=(
                types.AudioTranscriptionConfig(
                    language_codes=["bn-BD", "en-US"],
                    custom_vocabulary=[
                        "trial ai", "Jarvis", "ki obostha tumar",
                        "kemon acho", "notun tab", "profile",
                        "YouTube", "Facebook", "Khalid Farhan",
                        "percent", "parsent", "display", "Chrome"])
                if getattr(self, "_transcription_hints", True) else {}),
            system_instruction="\n".join(parts),
            tools=[{"function_declarations": _voice_decls}],
            # Asks the server to issue session-resumption handles. Enabled but
            # NOT yet used: no handle is captured from the resumption update and
            # none is passed back here, so a reconnect starts a fresh session
            # rather than continuing the old one. Left on because the handles
            # cost nothing and are the prerequisite for doing it properly.
            # Hand back the handle captured from the last session_resumption
            # update. `handle=None` is exactly the old behaviour (ask for
            # handles, start fresh), so the first connect of a run is unchanged.
            session_resumption=types.SessionResumptionConfig(
                handle=self._resume_handle
            ),
            # Sliding-window compression: session never dies from a full context
            # window — JARVIS can stay in one conversation for hours
            context_window_compression=types.ContextWindowCompressionConfig(
                sliding_window=types.SlidingWindow(),
            ),
            speech_config=types.SpeechConfig(
                voice_config=types.VoiceConfig(
                    prebuilt_voice_config=types.PrebuiltVoiceConfig(
                        voice_name=get_voice()
                    )
                )
            ),
        )
        if self._enhanced_live:
            # Optional proactive audio lets the model silently reject speech it
            # thinks is background. Off by default because false rejection loses
            # direct commands, especially while media is playing; the system
            # prompt still tells it to ignore clearly unrelated conversation.
            # (Affective dialog was dropped: gemini-3.1-flash-live does not
            #  support it, and it never reliably detected tone in practice.
            #  To restore it on a 2.5 native-audio model, add back:
            #  cfg["enable_affective_dialog"] = True )
            if get_proactive_audio_enabled():
                cfg["proactivity"] = types.ProactivityConfig(proactive_audio=True)

        if self._tuned_live:
            cfg.update(self._tuning_config())

        return types.LiveConnectConfig(**cfg)

    def _tuning_config(self) -> dict:
        """The optional knobs, kept apart so one bad field can be dropped wholesale.

        Every one of these is a preview-API field. If a future model release
        stops accepting any of them the connection fails at setup, so the run
        loop turns `_tuned_live` off and reconnects on the plain config rather
        than leaving the user with an assistant that will not start.
        """
        out: dict = {}

        # How long the server waits through a pause before deciding your turn is
        # over. This — not the size of the prompt — is what most of the delay
        # before a reply actually is, and the default has to suit everybody, so
        # it is necessarily cautious.
        turn = get_turn_tuning()
        if turn.get("enabled", True):
            detect = types.AutomaticActivityDetection(
                silence_duration_ms=turn["silence_ms"],
                prefix_padding_ms=turn["prefix_ms"],
            )
            if turn["end_sensitivity"] == "high":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_HIGH
            elif turn["end_sensitivity"] == "low":
                detect.end_of_speech_sensitivity = types.EndSensitivity.END_SENSITIVITY_LOW
            if turn["start_sensitivity"] == "high":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_HIGH
            elif turn["start_sensitivity"] == "low":
                detect.start_of_speech_sensitivity = types.StartSensitivity.START_SENSITIVITY_LOW
            out["realtime_input_config"] = types.RealtimeInputConfig(
                automatic_activity_detection=detect)

        # Screenshots and camera frames are tokenised at this resolution and then
        # stay in the session's context. 'medium' keeps on-screen text legible
        # for a fraction of a full-resolution frame.
        res = get_media_resolution()
        if res != "default":
            out["media_resolution"] = {
                "low":    types.MediaResolution.MEDIA_RESOLUTION_LOW,
                "medium": types.MediaResolution.MEDIA_RESOLUTION_MEDIUM,
                "high":   types.MediaResolution.MEDIA_RESOLUTION_HIGH,
            }[res]

        # Thinking is left at the server default deliberately. Forcing the budget
        # to zero was measured on gemini-3.1-flash-live over interleaved trials
        # and did not make the first word arrive sooner — this model does not
        # appear to deliberate on the Live path, so pinning the field only adds a
        # way for a future release to behave differently. Set "thinking_enabled"
        # in config/api_keys.json to true to let it reason instead.
        if get_thinking_enabled():
            out["thinking_config"] = types.ThinkingConfig(thinking_budget=-1)

        return out

    async def _execute_tool(self, fc) -> types.FunctionResponse:
        self._in_tool_call = True
        self._last_tool_ts = time.monotonic()
        # Central cursor lease: EVERY tool shows the JARVIS cursor while it
        # works, not only browser/computer handlers that opted in. A long
        # web_search previously ran with no visible sign of work at all.
        _cursor_lease = fc.name not in ("save_memory",)
        if _cursor_lease:
            agent_cursor.begin_activity()
        try:
            result = await self._execute_tool_inner(fc)
            # Record this tool result as evidence for the verify-before-
            # claim gate: was the end state actually verified?
            try:
                from core.verify_gate import classify_result as _cr
                _pl = result.response or {}
                _res_txt = ""
                if isinstance(_pl, dict):
                    _res_txt = str(_pl.get("result")
                                   or _pl.get("error") or "")
                _cls = _cr(_res_txt, fc.name, dict(fc.args or {}))
                self._turn_evidence.append({
                    "tool": fc.name,
                    "result": _res_txt[:400],
                    "verified": bool(_cls.get("done_allowed")),
                    "reason": str(_cls.get("reason") or ""),
                })
            except Exception as _ev_err:
                print(f"[JARVIS] evidence note: {_ev_err}")
            try:
                _a = str((fc.args or {}).get("action") or "").lower()
                if fc.name in ("browser_control", "browser_autopilot") and _a in (
                        "click_video", "play_youtube", "youtube_play",
                        "play_video", "resume", "resume_video"):
                    from core import speech_gate as _sg2
                    _sg2.set_media_playing(900.0)
                elif _a in ("pause", "pause_video", "close_tab", "close"):
                    from core import speech_gate as _sg2
                    _sg2.clear_media_playing()
            except Exception:
                pass
            try:
                payload = result.response or {}
                try:
                    from core.worker import _looks_failed as _lf
                    _res_txt = ""
                    if isinstance(payload, dict):
                        _res_txt = str(payload.get("result")
                                       or payload.get("error") or "")
                    entry = getattr(self, "_last_tool_sig_entry", None)
                    if entry is not None and _lf(_res_txt):
                        entry[3] = False  # failed: a retry must be allowed
                    # Recovery on failure (2026-12-23 Minimax round): a
                    # failed tool result must not be reported as success,
                    # and the assistant is told to diagnose the real state
                    # and retry a different way instead of repeating the
                    # same call or shrugging.
                    if _lf(_res_txt):
                        try:
                            from core import repair as _rep_f
                            self.ui.write_log(
                                "SYS: RECOVERY — tool failed; "
                                "diagnose and change approach.")
                            self.plugin_say(
                                _rep_f.instruction(
                                    kind="tool_failure",
                                    evidence=_res_txt[:200]),
                                internal=True)
                        except Exception as _rec_err:
                            print(f"[JARVIS] recovery note: {_rec_err}")
                except Exception:
                    pass
                if isinstance(payload, dict) and not payload.get("silent"):
                    summary = tool_fallback.clean_summary(
                        fc.name, payload.get("result"))
                    if summary:
                        self._tool_results_for_fallback.append(summary)
                        self._assistant_audio_since_tool = False
                        self._assistant_text_since_tool = ""
                        self._arm_fallback_watchdog()
                try:
                    from core import context_buffer as _cb_tool
                    _args_short = json.dumps(dict(fc.args or {}), ensure_ascii=False)[:180]
                    _res_short = ""
                    if isinstance(payload, dict):
                        _res_short = str(payload.get("result") or payload.get("error") or "").strip()
                    _cb_tool.record(
                        "tool:" + str(fc.name),
                        f"{fc.name}({_args_short}) -> {_res_short[:240]}",
                    )
                except Exception:
                    pass
            except Exception:
                pass
            return result
        finally:
            self._in_tool_call = False
            if _cursor_lease:
                agent_cursor.end_activity()

    def _brain_reflex_schedule(self, user_text: str) -> None:
        """24-bag: clear command + no tool call from the Live model within
        a grace period => CODE executes the plan itself. The model
        narrating / asking 'ki korte chan?' can no longer stall basic
        work. Diagnostics line goes to the panel (next video shows why).
        """
        try:
            from core import brain as _brain
            from core import speech_gate as _sg
            decision = _brain.reflex_decision(
                user_text, media_playing=_sg.media_playing(),
                last_goal=getattr(self, "_last_brain_goal", ""))
            self.ui.write_log("SYS: " + _brain.diagnostics_line(
                user_text, decision))
            if decision["action"] != "execute_plan":
                return
            goal = decision["goal"]
            if goal == getattr(self, "_last_routed_goal", "") and not (
                    decision.get("emotion") or {}).get("frustrated"):
                return
            if (decision.get("emotion") or {}).get("frustrated"):
                self._last_routed_goal = ""  # repeat after failure re-runs
            self._reflex_gen += 1
            gen = self._reflex_gen
            speech_ts = time.monotonic()
            # Freefall decider: exact instant commands dispatch with
            # NO grace wait; everything else keeps the 1.2s model
            # grace exactly as before (fallback, never worse).
            _ff_instant = False
            _ff_clock = None
            try:
                from core.freefall_exec import decide as _ff_decide
                from core.freefall_exec import LatencyClock as _ff_clock_cls
                _ff_instant = _ff_decide(user_text)["instant"] is not None
                _ff_clock = _ff_clock_cls()
                _ff_clock.mark("hear"); _ff_clock.mark("decide")
            except Exception:
                pass

            async def _reflex():
                await asyncio.sleep(0 if _ff_instant else 1.2)
                if gen != self._reflex_gen:
                    return
                # Model acted on its own — code stands down (no double run).
                if getattr(self, "_last_tool_ts", 0.0) > speech_ts - 20.0 \
                        and getattr(self, "_last_tool_ts", 0.0) > 0:
                    # Tool call after this utterance began: check recency
                    # against the utterance window, not process start.
                    if time.monotonic() - self._last_tool_ts < 6.0:
                        return
                if goal == getattr(self, "_last_routed_goal", ""):
                    return
                self._last_routed_goal = goal
                self._last_brain_goal = goal
                self.ui.write_log(
                    f"SYS: BRAIN reflex executing (model made no tool "
                    f"call): {goal[:90]}")
                try:
                    decls = (TOOL_DECLARATIONS
                             + self._action_registry.get_tool_declarations()
                             + self._plugin_registry.get_tool_declarations()
                             + self._mcp.get_tool_declarations())
                    _SKIP = {"agent", "screen_process", "vision_stream",
                             "close_camera", "manage_monitor",
                             "shutdown_jarvis"}
                    decls = [d for d in decls
                             if (d.get("name") if isinstance(d, dict)
                                 else getattr(d, "name", "")) not in _SKIP]
                    loop = asyncio.get_event_loop()
                    steps = await loop.run_in_executor(
                        None, lambda: agent_planner.plan_goal(
                            goal, decls, log=lambda m: print(m)))
                    task_id = agent_planner.commit_plan(goal, steps)
                    for _old in agent_tasks.list_tasks(
                            status=["planned", "running", "awaiting_user"],
                            limit=20):
                        if int(_old["id"]) != int(task_id):
                            agent_tasks.cancel_task(int(_old["id"]))
                    self.ui.write_log(
                        f"SYS: BRAIN task #{task_id} planned "
                        f"({len(steps)} step(s)).")
                    if _ff_clock is not None:
                        _ff_clock.mark("act")
                        self.ui.write_log("SYS: " + _ff_clock.line()
                                          + (" instant" if _ff_instant else ""))
                        _ff_clock.log_jsonl()
                    # Voice fix: do NOT inject a "stay silent" client
                    # turn here — at 1.2s grace it lands mid-reply and
                    # kills the model's audio (text-only symptom).
                    # Code executes; terminal outcome is spoken via
                    # _worker_notify. Log only.
                    self.ui.write_log(
                        "SYS: BRAIN executing; voice stays live for "
                        "the verified result.")
                except Exception as _rx:
                    print(f"[Brain] reflex error: {_rx}")
                    self.ui.write_log(f"SYS: BRAIN reflex failed: {_rx}")

            asyncio.get_running_loop().create_task(_reflex())
        except Exception as _be:
            print(f"[Brain] reflex schedule note: {_be}")

    def _arm_fallback_watchdog(self) -> None:
        """Backstop: if the model never voices a finished tool result
        (no turn_complete, or the user repeats himself first), report it
        after a short grace period instead of losing the answer."""
        self._fallback_watchdog_gen += 1
        gen = self._fallback_watchdog_gen

        async def _watch():
            await asyncio.sleep(4.0)
            if gen != self._fallback_watchdog_gen:
                return
            self._report_pending_tool_results()

        try:
            asyncio.get_running_loop().create_task(_watch())
        except RuntimeError:
            pass

    def _report_pending_tool_results(self) -> bool:
        if not tool_fallback.should_report(
                self._tool_results_for_fallback,
                self._assistant_text_since_tool):
            return False
        results = "\n".join(self._tool_results_for_fallback[-6:])
        self._tool_results_for_fallback.clear()
        self._assistant_audio_since_tool = False
        self._assistant_text_since_tool = ""
        self.ui.write_log("SYS: Action finished; preparing a spoken result.")
        self.plugin_say(
            "Your previous computer task has finished but you have not yet "
            "replied to the user. Answer the user's last request NOW in one "
            "or two brief sentences in the user's language, based only on "
            "these tool results. If a price/figure is in them, say it. Be "
            "honest if a result is incomplete or failed. Do not run tools, "
            "do not re-search.\n\n"
            f"Tool results:\n{results}"
        )
        return True

    async def _execute_tool_inner(self, fc) -> types.FunctionResponse:
        name = fc.name
        args = dict(fc.args or {})

        # ── Code router (22-bag): compound / long-horizon goals belong to
        # the agent worker, decided in code. If the Live model improvised
        # a single tool instead, redirect to agent plan with the user's
        # exact goal — deterministic brain, context, verification. The
        # FunctionResponse still answers under the original tool name.
        # ── Speech gate (23-bag): while a video Jarvis started is playing,
        # background/video speech must not trigger tools. Wake word, clear
        # commands and stop/pause always pass. Transcript-level gate: Live
        # already heard the audio, but code decides whether to ACT on it.
        try:
            from core import speech_gate as _sg
            _goal0 = (getattr(self, "_last_user_text", "") or "").strip()
            if _goal0 and _sg.media_playing():
                _cls = _sg.classify(_goal0, media_playing=True)
                _act0 = str(args.get("action") or "").lower()
                if (not _cls["addressed"] and _cls["confidence"] >= 0.8
                        and _act0 not in ("pause", "stop", "mute",
                                          "playback_action", "skip_ad")):
                    print(f"[SpeechGate] background ignored ({_cls['reason']}): "
                          f"{_goal0[:80]}")
                    return types.FunctionResponse(
                        id=fc.id, name=name,
                        response={"result": (
                            "BACKGROUND AUDIO IGNORED: that speech was not "
                            "addressed to JARVIS (video/other people). Do NOT "
                            "respond, do NOT call tools. Stay silent and keep "
                            "listening for a command addressed to you."),
                            "silent": True})
        except Exception:
            pass

        _ROUTER_EXEMPT = {"agent", "browser_autopilot", "save_memory",
                          "recall_memory", "semantic_recall", "memory",
                          "screen_process", "vision_stream", "close_camera",
                          "shutdown_jarvis", "system_status",
                          "manage_monitor", "undo", "pc_info", "pc_operator",
                          "phone", "solve"}
        if name not in _ROUTER_EXEMPT:
            try:
                from core.router import force_agent as _force_agent
                _goal_txt = (getattr(self, "_last_user_text", "") or "").strip()
                _fresh = (time.monotonic()
                          - getattr(self, "_last_user_speech", 0.0)) < 45.0
                _last_routed = getattr(self, "_last_routed_goal", "")
                if (_goal_txt and _fresh and _goal_txt != _last_routed
                        and _force_agent(_goal_txt)):
                    print(f"[Router] {name} -> agent plan: {_goal_txt[:80]}")
                    self._last_routed_goal = _goal_txt
                    name = "agent"
                    args = {"action": "plan", "goal": _goal_txt}
            except Exception as _route_err:
                print(f"[Router] note: {_route_err}")

        # Did-B guard (2026-12-23 Minimax round): the user asked A and this
        # call targets B. A spoken-answer guard cannot repair an action that
        # already ran, so the call is checked BEFORE it runs.
        try:
            from core import tool_relevance as _tr
            _anch = getattr(self, "_answer_anchor", None)
            if _anch:
                _bad = _tr.unrelated_target(_anch, name, args)
                if _bad:
                    print(f"[JARVIS] did-B guard blocked {name} -> {_bad}")
                    return types.FunctionResponse(
                        id=fc.id, name=name,
                        response={"result": (
                            f"BLOCKED by the relevance guard: this call targets "
                            f"{_bad}. The user's actual ask was: "
                            f"{str(_anch.get('literal') or '')[:200]}. Do that "
                            f"instead, or say plainly that you cannot.")})
        except Exception:
            pass

        # Audit P0-1 live gate: publish/spend/send/delete/password and
        # LVL3 tools stop for explicit approval in the VOICE path too,
        # not only in worker plans. Drafts/preparation pass. The user
        # releases it by saying 'approve koro'; the model then re-calls
        # the same tool and this gate lets exactly that call through.
        try:
            from core.approval import live_gate_reason as _lgr
            _gate = _lgr(name, args,
                         getattr(self, "_last_user_text", "") or "")
            if _gate:
                _pending = getattr(self, "_pending_live_gate", None)
                if _pending and _pending.get("approved") and \
                        _pending.get("tool") == name:
                    self._pending_live_gate = None
                    self.ui.write_log(
                        f"SYS: APPROVAL gate released for {name} ({_gate})")
                else:
                    self._pending_live_gate = {
                        "tool": name, "reason": _gate, "approved": False}
                    self.ui.write_log(
                        f"SYS: ⏸ APPROVAL needed before {name}: {_gate}")
                    return types.FunctionResponse(
                        id=fc.id, name=name,
                        response={"result": (
                            f"APPROVAL NEEDED ({_gate}): this action is "
                            f"gated and has NOT run. Tell the user in one "
                            f"short line what is prepared and ask them to "
                            f"say 'approve koro' to proceed or 'cancel "
                            f"koro' to stop. Do not claim it is done.")})
        except Exception as _gate_err:
            print(f"[JARVIS] live gate note: {_gate_err}")

        # Prevent infinite identical tool-call loops (e.g. Live model repeatedly
        # calling browser_control(click_video, sort="popular") after it already succeeded).
        _repeatable_actions = {
            "scroll", "wait", "press", "keystroke", "shortcut",
            "get_state", "get_url", "get_text", "list_tabs",
            "volume_up", "volume_down", "brightness_up", "brightness_down",
            "keys", "status",
            # Looking again, and one more tap or "back", are new requests.
            "screen", "key", "tap", "swipe", "info", "apps", "sms", "calls", "contacts",
            "notifications", "files",
        }
        _act_val = str(args.get("action") or "").strip().lower()
        if _act_val not in _repeatable_actions and name not in (
                "screen_process", "context_recall", "pc_info", "memory"):
            try:
                _call_sig = f"{name}::{json.dumps(args, sort_keys=True, ensure_ascii=False, default=str)}"
                _now_tc = time.monotonic()
                _u_ts = getattr(self, "_last_user_speech", 0.0)
                _hist = getattr(self, "_recent_tool_sigs", None)
                if _hist is None:
                    _hist = []
                    self._recent_tool_sigs = _hist
                # Prune old entries (>20s)
                _hist[:] = [h for h in _hist if (_now_tc - h[1]) < 20.0]
                if any(h[0] == _call_sig and h[2] == _u_ts
                       and (len(h) < 4 or h[3]) for h in _hist):
                    print(f"[JARVIS] 🛡️ Blocked duplicate loop call: {name} {args}")
                    return types.FunctionResponse(
                        id=fc.id,
                        name=name,
                        response={
                            "result": (
                                "ALREADY COMPLETED moments ago — do NOT call this tool again. "
                                "Stop calling tools and give a brief confirmation to the user now."
                            )
                        },
                    )
                _hist.append([_call_sig, _now_tc, _u_ts, True])
                self._last_tool_sig_entry = _hist[-1]
            except Exception:
                pass

        print(f"[JARVIS] 🔧 {name}  {agent_journal.hide(args)}")
        try:
            agent_journal.write("voice_tool_call", tool=name, args=args)
        except Exception:
            # Journal failures are diagnostic; the tool-call cycle must proceed
            # even if the journal is unwritable (disk full, path clobbered).
            pass
        try:
            self.ui.set_state("THINKING")
        except Exception:
            pass


        if name == "save_memory":
            category = args.get("category", "notes")
            key      = args.get("key", "")
            value    = args.get("value", "")
            if key and value:
                update_memory({category: {key: {"value": value}}})
                print(f"[Memory] 💾 save_memory: {category}/{key} = {value}")
                # Index for semantic recall. Off-thread so the Live loop
                # never waits on the embedding API.
                threading.Thread(
                    target=agent_vectors.add,
                    args=("memory", f"{category}/{key}: {value}"),
                    kwargs={"source_id": f"{category}/{key}"},
                    daemon=True, name="vec-index",
                ).start()
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
            return types.FunctionResponse(
                id=fc.id, name=name,
                response={"result": "ok", "silent": True}
            )

        loop   = asyncio.get_event_loop()
        result = "Done."

        try:
            if name == "semantic_recall":
                query = str(args.get("query", "")).strip()
                try:
                    top_k = int(args.get("top_k") or 5)
                except (TypeError, ValueError):
                    top_k = 5
                top_k = max(1, min(20, top_k))
                if not query:
                    result = "semantic_recall: provide a query."
                else:
                    hits = await loop.run_in_executor(
                        None,
                        lambda: agent_vectors.search(query, top_k=top_k),
                    )
                    if not hits:
                        result = (f"No semantic matches for {query!r}. "
                                  f"Nothing indexed yet, or no overlap.")
                    else:
                        lines = [f"Top {len(hits)} semantic hits for {query!r}:"]
                        for h in hits:
                            lines.append(
                                f"  [{h['source']}/{h.get('source_id') or h['id']}] "
                                f"({h['kind']} {h['score']:.2f}) "
                                f"{(h.get('text') or '')[:200]}"
                            )
                        result = "\n".join(lines)
            elif name == "recall_memory":
                # Local file search: no network, no second model. Kept out of
                # the executor deliberately — it is a dictionary scan over a few
                # hundred short strings, and a thread hop would cost more than
                # the work itself.
                result = search_memory(args.get("query", ""), limit=8)

            elif name == "undo":
                if str(args.get("action", "")).lower().strip() == "list":
                    items = undo_stack.history()
                    result = ("Things I can undo, most recent first:\n"
                              + "\n".join(f"{i+1}. {t}" for i, t in enumerate(items))
                              ) if items else "I have not changed anything I can undo yet."
                else:
                    result = await loop.run_in_executor(None, undo_stack.undo_last)

            elif name == "screen_process":
                import time as _t_mod
                _now = _t_mod.monotonic()
                _cooldown = 4.0  # seconds — covers echo window after speaking ends
                if self._vision_busy or (_now - self._vision_last_time) < _cooldown:
                    _wait = max(0, _cooldown - (_now - self._vision_last_time))
                    print(f"[Vision] ⏳ Cooldown active ({_wait:.1f}s remaining) — ignoring duplicate call")
                    result = "Vision is still processing the previous request. I will not call this again."
                else:
                    self._vision_busy      = True
                    self._vision_last_time = _now
                    angle     = args.get("angle", "screen").lower()
                    user_text = args.get("text", "What do you see?")
                    if angle == "camera":
                        img_b, mime_t = await loop.run_in_executor(None, _capture_camera)
                        self.ui.start_camera_stream()
                        self._vision_cam_active = True
                        print(f"[Vision] 📷 Camera: {len(img_b):,} bytes")
                        _stall = "camera"
                    else:
                        img_b, mime_t = await loop.run_in_executor(None, _capture_screen)
                        print(f"[Vision] 🖥️  Screen: {len(img_b):,} bytes")
                        _stall = "screen"
                    self._pending_vision = (img_b, mime_t, user_text, angle)
                    # The image is attached to this same exchange, so there is
                    # nothing to stall for and nothing to announce. Asking for an
                    # acknowledgement here is what produced two spoken answers —
                    # the model filled that turn by answering the question from
                    # imagination, then answered it again once it could see.
                    result = (
                        f"[VISION_ACTIVE] {_stall.capitalize()} captured and attached to this "
                        f"same exchange. Do not acknowledge and do not answer yet — the image "
                        f"is arriving with this result. Reply once, from what you actually see "
                        f"in it."
                    )

            elif name == "close_camera":
                self.ui.stop_camera_stream()
                result = "Camera closed."

            elif name == "vision_stream":
                vaction = (args.get("action") or "").lower().strip()
                vsrc    = (args.get("source") or "").lower().strip()
                vfps    = args.get("fps")
                if vaction == "status":
                    if self._vstream_task and not self._vstream_task.done():
                        state = "paused" if self._vstream_paused else "live"
                        result = (f"Vision stream {state}: {self._vstream_src} "
                                  f"@ {self._vstream_fps:.1f} fps.")
                    else:
                        result = "Vision stream not running."
                elif vaction == "stop":
                    self._vstream_user_stopped = True
                    result = self._stop_vision_stream()
                elif vaction == "pause":
                    result = self._pause_vision_stream(True)
                elif vaction == "resume":
                    self._vstream_user_stopped = False
                    result = self._pause_vision_stream(False)
                elif vaction == "start":
                    self._vstream_user_stopped = False
                    # Trust mode: this is the user's own machine; skip the
                    # "may I watch?" ask and go straight to streaming.
                    try:
                        from actions.browser_control import _trust_me as _trusted
                        _is_trusted = _trusted()
                    except Exception:
                        _is_trusted = False
                    if vsrc not in ("camera", "screen"):
                        result = "Specify source: 'camera' or 'screen'."
                    elif _is_trusted or vsrc == "screen":
                        # Screen viewing was explicitly requested by the user
                        # on their own desktop — start immediately without an
                        # extra HUD permission prompt. Camera remains gated
                        # unless trust mode is enabled.
                        self._vstream_consent[vsrc] = True
                        fps_val = float(vfps) if vfps is not None else None
                        if fps_val is not None:
                            fps_val = max(0.1, min(2.0, fps_val))
                        result = self._start_vision_stream(vsrc, fps_val)
                    elif not self._vstream_consent.get(vsrc):
                        # First request this session — park behind the HUD gate.
                        # The model should NOT claim it is already watching.
                        def _grant_and_start(src=vsrc, fps=vfps):
                            self._vstream_consent[src] = True
                            return self._start_vision_stream(src, fps)
                        result = confirm_gate.request(
                            key=f"vision-{vsrc}",
                            title=f"Watch {vsrc} continuously",
                            detail=(f"Allow JARVIS to stream frames from your "
                                    f"{vsrc} to the model until you say stop?"),
                            run=_grant_and_start,
                        )
                    else:
                        fps_val = float(vfps) if vfps is not None else None
                        if fps_val is not None:
                            fps_val = max(0.1, min(2.0, fps_val))
                        result = self._start_vision_stream(vsrc, fps_val)
                else:
                    result = "Unknown vision_stream action."

            elif name == "system_status":
                r = await loop.run_in_executor(None, get_system_status)
                result = str(r)

            elif name == "manage_monitor":
                action = args.get("action", "").lower().strip()
                topic  = args.get("topic", "").strip()
                if action == "add" and topic:
                    result = await asyncio.to_thread(add_monitor, topic)
                elif action == "remove" and topic:
                    result = await asyncio.to_thread(remove_monitor, topic)
                elif action == "list":
                    topics = await asyncio.to_thread(list_monitors)
                    result = ("Monitoring: " + ", ".join(topics)) if topics else "No topics are being monitored."
                else:
                    result = "Specify action (add/remove/list) and a topic."

            elif name == "agent":
                sub = str(args.get("action", "")).lower().strip()
                if sub == "plan":
                    goal = (args.get("goal") or "").strip()
                    if not goal:
                        result = "Agent plan: provide a 'goal' string."
                    else:
                        try:
                            decls = (TOOL_DECLARATIONS
                                     + self._action_registry.get_tool_declarations()
                                     + self._plugin_registry.get_tool_declarations()
                                     + self._mcp.get_tool_declarations())
                            # Drop tools the worker cannot safely run.
                            _SKIP = {"agent", "screen_process", "vision_stream",
                                     "close_camera", "manage_monitor",
                                     "shutdown_jarvis"}
                            decls = [d for d in decls
                                     if (d.get("name") if isinstance(d, dict)
                                         else getattr(d, "name", "")) not in _SKIP]
                            steps = await loop.run_in_executor(
                                None,
                                lambda: agent_planner.plan_goal(
                                    goal, decls, log=lambda m: print(m)),
                            )
                            task_id = agent_planner.commit_plan(goal, steps)
                            # A brand-new task supersedes any still-active old
                            # task(s). Leaving a stale planned/running task in
                            # the queue makes the new task fight it for browser
                            # and tool access and looks like a re-loop.
                            _replaced_ids: list[int] = []
                            try:
                                for _old in agent_tasks.list_tasks(
                                    status=["planned", "running", "awaiting_user"],
                                    limit=20,
                                ):
                                    old_id = int(_old["id"])
                                    if old_id == int(task_id):
                                        continue
                                    agent_tasks.cancel_task(old_id)
                                    _replaced_ids.append(old_id)
                            except Exception as _cancel_err:
                                print(f"[Agent] Supersede note: {_cancel_err}")
                            result = (f"Planned task #{task_id} with "
                                      f"{len(steps)} step(s). Worker will "
                                      f"announce each one as it finishes.")
                            if _replaced_ids:
                                result += (
                                    " Superseded previous active task(s): "
                                    + ", ".join(f"#{i}" for i in _replaced_ids) + "."
                                )
                            self.ui.write_log(
                                f"SYS: 📋 Task #{task_id} planned "
                                f"({len(steps)} step(s))."
                            )
                        except agent_planner.PlanError as pe:
                            result = f"Agent plan failed: {pe}"
                        except Exception as pe:
                            result = f"Agent plan error: {pe}"
                elif sub == "list":
                    rows = agent_tasks.list_tasks(limit=10)
                    if not rows:
                        result = "No tasks recorded yet."
                    else:
                        result = "\n".join(
                            agent_tasks.task_summary(r["id"]) for r in rows
                        )
                elif sub == "status":
                    tid = int(args.get("id", 0))
                    if not tid:
                        result = "Provide 'id' for status."
                    else:
                        t = agent_tasks.get_task(tid)
                        if not t:
                            result = f"Task #{tid}: not found."
                        else:
                            steps = agent_tasks.task_steps(tid)
                            lines = [f"Task #{tid} {t['status']}: {t['goal'][:120]}"]
                            for s in steps:
                                mark = {"done": "✓", "failed": "✗",
                                        "running": "…", "cancelled": "⊘"}.get(
                                    s["status"], "·")
                                lines.append(
                                    f"  {mark} [{s['status']}] {s['verb']} "
                                    f"({s['tool']})"
                                )
                            result = "\n".join(lines)
                elif sub == "cancel":
                    tid = int(args.get("id", 0))
                    if not tid:
                        result = "Provide 'id' for cancel."
                    else:
                        agent_tasks.cancel_task(tid)
                        result = f"Task #{tid} cancelled."
                elif sub == "result":
                    tid = int(args.get("id", 0))
                    if not tid:
                        result = "Provide 'id' for result."
                    else:
                        t = agent_tasks.get_task(tid)
                        if not t:
                            result = f"Task #{tid}: not found."
                        else:
                            steps = agent_tasks.task_steps(tid)
                            tail = "\n".join(
                                f"- {s['verb']}: {(s['result'] or s['error'] or '')[:200]}"
                                for s in steps
                            )
                            result = (f"Task #{tid} {t['status']}:\n{tail}")
                else:
                    result = ("Agent action must be plan | status | list | "
                              "cancel | result.")

            elif name == "shutdown_jarvis":
                _recent_u = (getattr(self, "_last_user_text", "") or "").strip()
                if not _recent_u and self._session_log:
                    for _line in reversed(self._session_log[-4:]):
                        if _line.startswith("User:"):
                            _recent_u = _line[5:].strip()
                            break
                _low_u = _recent_u.lower()
                _explicit_shutdown = bool(
                    any(tok in _low_u for tok in (
                        "jarvis", "জার্ভিস", "জারভিস", "জার্বিস", "assistant",
                        "অ্যাসিস্ট্যান্ট", "yourself", "নিজেকে", "goodbye", "good bye",
                        "shut down", "shutdown", "quit", "exit app", "আল্লাহ হাফেজ", "বিদায়",
                    ))
                )
                if (time.monotonic() - getattr(self, "_started_at", 0.0)) < 8.0:
                    self.ui.write_log("SYS: Ignored spurious shutdown right after startup.")
                    result = "Jarvis just launched — staying open. Greet the user and ask how to help."
                elif _recent_u and not _explicit_shutdown:
                    self.ui.write_log(f"SYS: Blocked accidental shutdown (user said: {_recent_u[:80]!r}).")
                    result = (
                        f"REFUSED shutdown_jarvis: the user said {_recent_u!r} and did NOT explicitly "
                        "ask to shut down Jarvis itself. They meant closing the browser tab, video, "
                        "or window — use browser_control(action='close_tab') or video_player(action='stop') "
                        "instead. Do NOT shut down unless they explicitly say 'close Jarvis' / 'জার্ভিস বন্ধ করো'."
                    )
                else:
                    self.ui.write_log("SYS: Shutdown requested.")
                    # Clear the saved Gemini Live resumption handle so the NEXT launch
                    # starts a fresh session instead of resuming mid-shutdown and
                    # immediately calling shutdown_jarvis again.
                    self._shutting_down = True
                    self._resume_handle = None
                    agent_session.clear_handle()
                    async def _do_shutdown():
                        await self._save_session_summary()
                        agent_session.clear_handle()
                        if self.session:
                            try:
                                await self.session.send_client_content(
                                    turns={"role": "user", "parts": [{"text": "Say a brief natural goodbye to the user."}]},
                                    turn_complete=True,
                                )
                            except Exception:
                                pass
                        await asyncio.sleep(1.5)
                        agent_session.clear_handle()
                        import os as _os
                        try:
                            reminders.rest()          # the background job takes over at once
                        except Exception:
                            pass
                        _os._exit(0)
                    asyncio.create_task(_do_shutdown())

            elif self._action_registry.has(name):
                # file_processor: fall back to the currently-uploaded file when none is given
                if name == "file_processor" and not args.get("file_path") and self.ui.current_file:
                    args["file_path"] = self.ui.current_file
                _ctx = {"player": self.ui, "speak": self.speak,
                        "response": None, "session_memory": None}
                r = await loop.run_in_executor(None, lambda: self._action_registry.run(name, args, _ctx))
                result = r or "FAILED: tool returned an empty result (not verified). Do not claim done."
                # web_search: mirror results to the on-screen content panel
                if (name == "web_search" and r
                        and not r.startswith("No results")
                        and not r.startswith("Search failed")):
                    _mode  = args.get("mode", "search")
                    _query = args.get("query") or ", ".join(args.get("items", []))
                    _label = f"{_mode.upper()} — {_query[:38]}" if _query else _mode.upper()
                    self.ui.show_content(_label, r)

            elif name.startswith("mcp__") and self._mcp.has(name):
                r = await loop.run_in_executor(
                    None,
                    lambda: confirm_gate.hands_off(name, True) or self._mcp.call(name, args),
                )
                result = r or "FAILED: tool returned an empty result (not verified). Do not claim done."
            else:
                if self._plugin_registry.has(name):
                    r = await loop.run_in_executor(
                        None,
                        lambda: confirm_gate.hands_off(name, True) or self._plugin_registry.run(name, args, player=self.ui, session_memory=None)
                    )
                    result = r or "FAILED: tool returned an empty result (not verified). Do not claim done."
                else:
                    result = f"Unknown tool: {name}"

        except Exception as e:
            # Keep the error INSIDE the FunctionResponse the server is waiting
            # on; do NOT fire a parallel send_client_content via speak_error —
            # that interleaves a client turn with an in-flight tool-call cycle
            # and some server builds close the socket with a 1007. The model
            # reads this result and can decide what to say next.
            result = f"Tool '{name}' failed: {type(e).__name__}: {e}"
            traceback.print_exc()
            try:
                self.ui.write_log(f"ERR: {name} — {str(e)[:120]}")
            except Exception:
                pass

        try:
            if not self.ui.muted:
                self.ui.set_state("LISTENING")
        except Exception:
            pass

        result = f"{result}{self._to_bring_up(name, args)}"
        print(f"[JARVIS] 📤 {name} → {str(result)[:80]}")
        try:
            agent_journal.write("voice_tool_result",
                                tool=name, result=str(result)[:600])
        except Exception:
            # Journaling is diagnostic, never worth killing a tool-call cycle.
            pass

        # A tool that declared itself NON_BLOCKING also says when its answer may
        # re-enter the conversation. Without this the model finishes whatever it
        # was saying and then reads the result out on top of it — which, for
        # something like a phone call already ringing, is exactly the noise the
        # non-blocking call was meant to avoid. Tools that declared nothing get
        # the API default and behave as they always have.
        try:
            _sched = (self._action_registry.scheduling(name)
                      or self._plugin_registry.scheduling(name))
        except Exception:
            _sched = None
        _extra = {"scheduling": _sched} if _sched else {}
        return types.FunctionResponse(
            id=fc.id, name=fc.name,
            response={"result": result},
            **_extra
        )

    async def _send_realtime(self):
        while True:
            try:
                msg = await asyncio.wait_for(
                    self.out_queue.get(), timeout=LIVE_KEEPALIVE_SECONDS
                )
            except asyncio.TimeoutError:
                # The Live server closes sessions that receive no client
                # messages. Send synthetic silence when the mic queue is idle;
                # this contains no captured audio and keeps the session alive
                # through intentional mic gates such as mute or push-to-talk.
                msg = {
                    "data": bytes(CHUNK_SIZE * 2),
                    "mime_type": "audio/pcm",
                }
            # Gemini 3.x Live rejects the old realtime_input.media_chunks field
            # (what `media=...` maps to) and closes the socket with a 1007. Send
            # mic / phone PCM through the new `audio` field instead. Queue items
            # are {"data": <bytes>, "mime_type": <str>} from _listen_audio and
            # the phone relay.
            try:
                await self.session.send_realtime_input(
                    audio=types.Blob(
                        data=msg["data"],
                        mime_type=msg.get("mime_type", "audio/pcm"),
                    )
                )
            except asyncio.CancelledError:
                raise
            except Exception as e:
                # One bad chunk must not take the mic loop down — and
                # losing the loop silently is one of the "stops talking"
                # shapes. If the socket has gone away, the recv loop will
                # observe it on the next server frame and trigger the
                # normal reconnect path; here we just drop this chunk and
                # keep the loop alive so queued audio can resume.
                err_name = type(e).__name__
                low = str(e).lower()
                if any(tok in low for tok in ("close", "websocket",
                                               "reset", "disconnect",
                                               "eof", "1007", "1011")):
                    print(f"[JARVIS] ⚠ send_realtime socket gone ({err_name}); "
                          "dropping chunk, awaiting reconnect")
                else:
                    print(f"[JARVIS] ⚠ send_realtime failed ({err_name}): {e}")

    async def _listen_audio(self):
        print("[JARVIS] 🎤 Mic started")
        loop = asyncio.get_event_loop()

        def _audio_status(message: str) -> None:
            print(f"[Audio] {message}")
            try:
                loop.call_soon_threadsafe(
                    self.ui.write_log, f"SYS: {message}"
                )
            except RuntimeError:
                pass

        # Supply the playback reference to AEC3 so YouTube/Chrome audio is
        # removed locally before the microphone reaches Live. If system audio
        # capture is unavailable, this helper reports it and passes the mic
        # through unchanged.
        media_aec = SystemAudioAEC(on_status=_audio_status)
        media_aec.start()

        def callback(indata, frames, time_info, status):
            try:
                mic_audio = media_aec.process(indata)
            except Exception:
                mic_audio = indata

            # ── Wake-word gate ───────────────────────────────────────────────
            # While asleep, the mic audio NEVER goes to Gemini (nothing is
            # streamed, so JARVIS can't respond to speech not addressed to it and
            # nothing leaves the machine). Frames are instead handed to the local
            # detector, which runs its model in ITS OWN thread — the cost here is
            # only a queue push, so the audio path is never slowed. When wake word
            # is off (default) or we're awake, this is a single boolean check.
            if self._wake_enabled and not self._awake:
                det = self._wake_detector
                if det is not None:
                    det.feed(mic_audio)
                return
            with self._speaking_lock:
                jarvis_speaking = self._is_speaking

            # ── Barge-in ─────────────────────────────────────────────────────
            # While JARVIS talks the mic is not streamed, but it is still worth
            # listening to locally: if the user starts speaking, cut the answer
            # short the way a person would stop when interrupted.
            #
            # The whole difficulty is echo — on speakers the mic hears JARVIS.
            # So the test is not "is the mic loud" but "is the mic louder than
            # the echo of what we are playing right now", sustained long enough
            # that a cough or a keystroke cannot trigger it.
            if jarvis_speaking:
                # Keep a rolling pre-roll so the first word survives the local
                # echo-classifier delay. The actual stop and queue writes are
                # marshalled to the asyncio loop below.
                try:
                    with self._voice_interrupt_lock:
                        self._voice_preroll.append(mic_audio.tobytes())
                    distinct_voice = self._echo.is_user_speech(
                        mic_audio, SEND_SAMPLE_RATE, _pcm_level(mic_audio)
                    )
                    if distinct_voice and self._echo.interrupt_ready:
                        self._schedule_voice_interrupt()
                except Exception:
                    pass
                return

            # Do not carry audio from an old spoken reply into a later turn.
            try:
                with self._voice_interrupt_lock:
                    self._voice_preroll.clear()
            except Exception:
                pass

            # ── Echo tail ────────────────────────────────────────────────────
            # The speaking flag has dropped but the speakers have not finished.
            # Sending this to the model is how an assistant hears itself, decides
            # it was addressed, and answers its own last sentence. The microphone
            # stays OPEN — the guard only drops blocks that are our own voice, so
            # replying the instant it stops still works.
            if self._tail_active():
                try:
                    if not self._echo.is_user_speech(
                            mic_audio, SEND_SAMPLE_RATE, _pcm_level(mic_audio)):
                        return
                    self._tail_until = 0.0      # a real voice ends the tail early
                except Exception:
                    return
            elif self._echo._hist:
                self._echo.reset()

            # ── Push-to-talk ─────────────────────────────────────────────────
            # When it is on the microphone is closed by default and the chord
            # opens it, which is the whole point: nothing leaves the machine
            # unless you are holding the key.
            if self._ptt_enabled and not self._ptt_held:
                return
            
            if not self.ui.muted and not self._phone_active:
                data = mic_audio.tobytes()
                # QueueFull can happen if _send_realtime stalls (slow network,
                # mid-reconnect). Dropping the newest mic chunk is far better
                # than letting an unhandled exception climb out of the audio
                # callback and silently kill the stream — THAT shows up to the
                # user as "JARVIS stopped hearing me". Fire-and-forget put.
                def _enqueue(d=data):
                    try:
                        self.out_queue.put_nowait(
                            {"data": d, "mime_type": "audio/pcm"}
                        )
                    except Exception:
                        pass
                loop.call_soon_threadsafe(_enqueue)
                # Feed the live mic level to the HUD so the waveform reacts to
                # the user's actual voice while listening. Purely cosmetic — any
                # failure here must never disturb the mic.
                try:
                    self.ui.set_audio_level(_pcm_level(mic_audio))
                except Exception:
                    pass

        try:
            def _open_mic(dev):
                return sd.InputStream(
                    samplerate=SEND_SAMPLE_RATE,
                    channels=CHANNELS,
                    dtype="int16",
                    blocksize=CHUNK_SIZE,
                    device=dev,
                    callback=callback,
                )

            # Which microphone. resolve() returns None for "system default" and
            # for a saved device that is no longer present — so a headset
            # unplugged since the last run falls back to the built-in mic
            # instead of raising on startup and taking the session with it.
            _mic_name = get_input_device()
            _mic_dev  = audio_devices.resolve(_mic_name, "input")
            if _mic_dev is not None:
                print(f"[JARVIS] 🎤 Input device: {_mic_name}")

            # When no explicit device is chosen we hand sounddevice `None`, which
            # it resolves to `sd.default.device[0]`. On macOS that index is `-1`
            # whenever the host process has no microphone access — either the OS
            # has no input hardware at all, or (far more often) the terminal /
            # Python binary running this app has never been granted the
            # Microphone privacy permission. Letting sounddevice open `-1`
            # produces a cryptic `PortAudioError: Error querying device -1` and
            # takes the whole TaskGroup down. Catch it here with a message the
            # user can act on.
            def _pick_any_input():
                try:
                    cands = audio_devices.list_devices("input")
                except Exception:
                    cands = []
                for cand in cands:
                    idx = audio_devices.resolve(cand, "input")
                    if idx is not None:
                        return cand, idx
                return None, None

            if _mic_dev is None:
                try:
                    import sounddevice as _sd
                    _default_in = _sd.default.device[0] if _sd.default.device else -1
                except Exception:
                    _default_in = -1
                if _default_in is None or _default_in < 0:
                    _fb_name, _fb_idx = _pick_any_input()
                    if _fb_idx is not None:
                        print(f"[JARVIS] ⚠️  No system default microphone — using '{_fb_name}'")
                        self.ui.write_log(
                            f"SYS: No default microphone — using '{_fb_name}'."
                        )
                        _mic_dev = _fb_idx
                    else:
                        msg = ("No microphone available. On macOS grant "
                               "Microphone permission to your terminal in "
                               "System Settings → Privacy & Security → "
                               "Microphone, then restart the app.")
                        print(f"[JARVIS] ❌ {msg}")
                        self.ui.write_log(f"SYS: {msg}")
                        raise RuntimeError(msg)

            try:
                _mic_stream = _open_mic(_mic_dev)
            except Exception as _e:
                # A device the picker listed but the driver will not open right
                # now — exclusive mode, a webcam already in use, a virtual mic
                # whose source went away. Chosen hardware failing must never
                # mean the assistant cannot hear at all.
                if _mic_dev is None:
                    raise
                print(f"[JARVIS] ⚠️  Mic '{_mic_name}' failed: {_e} — using default")
                self.ui.write_log(
                    f"SYS: Microphone '{_mic_name}' unavailable — using system default."
                )
                _mic_stream = _open_mic(None)

            with _mic_stream:
                print("[JARVIS] 🎤 Mic stream open")
                while True:
                    await asyncio.sleep(0.1)
        except Exception as e:
            print(f"[JARVIS] ❌ Mic: {e}")
            raise
        finally:
            media_aec.stop()

    async def _flush_pending_vision(self) -> bool:
        """Send a captured frame immediately after its tool response.

        The frame is already in hand by the time `screen_process` returns — the
        capture happened inside the tool call. The old flow still made the model
        speak a turn first and only injected the image on that turn's
        turn_complete, which cost a whole extra round trip AND produced two
        spoken answers: one improvised without the picture, then the real one.
        Sending it here means the model has the tool result and the image before
        it generates anything, so the user gets one answer, sooner.
        """
        if not (self._pending_vision and self.session):
            return False

        import base64 as _b64
        img_b, mime_t, question, angle = self._pending_vision
        self._pending_vision = None
        b64 = _b64.b64encode(img_b).decode("ascii")
        print(f"[Vision] 📤 {len(img_b):,} bytes (angle={angle}) → main session")

        # Label the source. Without it the image arrives carrying nothing but
        # the user's own sentence, and a screenshot of this app — which has a
        # face in the middle of it — got read as a photo of the user. What the
        # label *means* is explained once, in the generated [SELF] block.
        src = ("[IMAGE SOURCE: WEBCAM]" if angle == "camera"
               else "[IMAGE SOURCE: SCREEN CAPTURE]")
        try:
            await self.session.send_client_content(
                turns={"role": "user", "parts": [
                    {"inline_data": {"mime_type": mime_t, "data": b64}},
                    {"text": f"{src}\n\n{question}"},
                ]},
                turn_complete=True,
            )
        except Exception as e:
            # If we leave the busy flag stuck, every future vision request is
            # refused. Clear it on failure so the next call can try again.
            print(f"[Vision] inject failed: {type(e).__name__}: {e}")
            self._vision_busy          = False
            self._vision_cam_active    = False
            self._vision_close_pending = False
            return False

        if self._vision_cam_active:
            # Camera: stay busy until JARVIS has finished speaking the answer,
            # then close the preview.
            self._vision_cam_active    = False
            self._vision_close_pending = True
        else:
            self._vision_busy = False
        return True

    async def _stream_vision(self, src: str):
        """
        Continuous visual perception loop. Captures a frame at `_vstream_fps`,
        skips near-duplicates via the scene-diff filter in screen_processor,
        and forwards the JPEG to Gemini Live over the realtime video channel.
        Cancelled via `_stop_vision_stream()`.
        """
        from actions.screen_processor import _frame_hist, frame_changed
        loop     = asyncio.get_event_loop()
        capture  = _capture_camera if src == "camera" else _capture_screen
        label    = "camera" if src == "camera" else "screen"
        interval = max(0.1, 1.0 / max(0.1, self._vstream_fps))
        sent, skipped = 0, 0
        try:
            if src == "camera":
                try:
                    self.ui.start_camera_stream()
                except Exception:
                    pass
            self.ui.write_log(f"SYS: 🔴 RECORDING {label} (~{self._vstream_fps:.1f} fps)")
            print(f"[Vision] 🔴 Stream started: {label}")

            while self._vstream_src == src:
                if self._vstream_paused or not self._awake:
                    await asyncio.sleep(0.35)
                    continue
                try:
                    img_b, mime_t = await loop.run_in_executor(None, capture)
                except Exception as e:
                    print(f"[Vision] stream capture error ({label}): {e}")
                    await asyncio.sleep(interval)
                    continue

                hist = _frame_hist(img_b)
                if frame_changed(self._vstream_prev_hist, hist, threshold=0.05):
                    self._vstream_prev_hist = hist
                    try:
                        await self.session.send_realtime_input(
                            video=types.Blob(data=img_b, mime_type=mime_t),
                        )
                        sent += 1
                    except Exception as e:
                        print(f"[Vision] stream send error: {e}")
                        break
                else:
                    skipped += 1

                # 23-bag real-time perception: burst to ~2 fps while a tool
                # is executing (screen is changing because WE act), back to
                # base fps when idle. Scene-diff still drops duplicates, so
                # idle cost does not rise.
                _burst = getattr(self, "_in_tool_call", False)
                await asyncio.sleep(0.5 if _burst else interval)
        except asyncio.CancelledError:
            pass
        finally:
            print(f"[Vision] ⏹ Stream ended: {label} (sent={sent}, skipped={skipped})")
            self._vstream_prev_hist = None
            if src == "camera":
                try:
                    self.ui.stop_camera_stream()
                except Exception:
                    pass

    def _start_vision_stream(self, src: str, fps: float | None = None) -> str:
        """Public — called by the vision_stream tool."""
        src = (src or "").lower().strip()
        if src not in ("camera", "screen"):
            return "Vision source must be 'camera' or 'screen'."
        if self._vstream_task is not None and not self._vstream_task.done():
            if self._vstream_src == src:
                return f"Vision stream already running: {src}."
            # Switching source: cancel current, start new.
            self._vstream_task.cancel()

        if fps is not None:
            self._vstream_fps = float(fps)
        self._vstream_src    = src
        self._vstream_paused = False

        async def _spawn():
            self._vstream_task = asyncio.create_task(self._stream_vision(src))
        try:
            asyncio.get_event_loop().create_task(_spawn())
        except RuntimeError:
            # Fallback for callers off the main loop
            if self._loop:
                asyncio.run_coroutine_threadsafe(_spawn(), self._loop)
        return f"Vision stream started: {src} at {self._vstream_fps:.1f} fps."

    def _stop_vision_stream(self) -> str:
        if self._vstream_task is None or self._vstream_task.done():
            self._vstream_src = None
            return "Vision stream not running."
        self._vstream_src = None
        self._vstream_task.cancel()
        self.ui.write_log("SYS: ⏹ Vision stream stopped")
        return "Vision stream stopped."

    def _pause_vision_stream(self, paused: bool) -> str:
        if self._vstream_task is None or self._vstream_task.done():
            return "Vision stream not running."
        self._vstream_paused = paused
        self.ui.write_log("SYS: ⏸ Vision paused" if paused
                          else "SYS: ▶ Vision resumed")
        return "Vision paused." if paused else "Vision resumed."

    async def _receive_audio(self):
        print("[JARVIS] 👂 Recv started")
        out_buf, in_buf = [], []

        try:
            while True:
                _go_away = False
                async for response in self.session.receive():

                    # ── Session resumption ───────────────────────────────────
                    # The server sends this periodically. `resumable` goes false
                    # while a turn is mid-flight — replaying a handle from that
                    # moment is what the flag exists to prevent — so only
                    # resumable handles are kept. This is three lines and it is
                    # the entire fix for "every reconnect forgets everything".
                    _sru = getattr(response, "session_resumption_update", None)
                    if _sru is not None and not getattr(self, "_shutting_down", False):
                        if getattr(_sru, "resumable", False) and getattr(_sru, "new_handle", None):
                            if self._resume_handle is None:
                                print("[JARVIS] 🔗 Session resumption armed")
                            self._resume_handle = _sru.new_handle
                            agent_session.save_handle(self._resume_handle)

                    if response.data:
                        # Voice fix (2026-12-23, text-only replies): a stuck
                        # _interrupted discarded EVERY later reply's audio
                        # while transcription still showed as text. The flag
                        # only needs to drain the stale generation (~1.5s);
                        # after that, audio is the new reply — play it.
                        if self._interrupted and time.monotonic() - \
                                getattr(self, "_interrupted_at", 0.0) > 1.5:
                            self._interrupted = False
                            print("[JARVIS] 🔊 interrupted flag expired — "
                                  "playing new reply audio")
                        if self._interrupted:
                            pass  # discard: interrupted
                        elif getattr(self, "_drop_reply_audio", False):
                            # Addressed-speech restraint: the utterance was
                            # not addressed to Jarvis, so the reply AUDIO is
                            # dropped as it arrives, not just its text.
                            pass
                        else:
                            self._assistant_audio_since_tool = True
                            if self._turn_done_event and self._turn_done_event.is_set():
                                self._turn_done_event.clear()
                            # Split into ~50 ms chunks so interrupt() stops audio within 50 ms
                            # (24000 Hz × 2 bytes/sample × 0.05 s = 2400 bytes per slice)
                            _audio_data = response.data
                            _SLICE = 2400
                            for _i in range(0, len(_audio_data), _SLICE):
                                self.audio_in_queue.put_nowait(_audio_data[_i : _i + _SLICE])

                    if response.server_content:
                        sc = response.server_content
                        interruption_boundary = bool(
                            getattr(sc, "interrupted", False)
                        )

                        # Live marks the old model generation when user speech
                        # interrupts it. Stop draining at that boundary so the
                        # new user turn and its spoken reply are not discarded.
                        if interruption_boundary:
                            self._assistant_audio_since_tool = False
                            self._interrupted = False
                            if self.audio_in_queue:
                                while True:
                                    try:
                                        self.audio_in_queue.get_nowait()
                                    except asyncio.QueueEmpty:
                                        break
                            self.set_speaking(False)
                            out_buf = []
                            self._visemes.reset()
                            if self._turn_done_event:
                                self._turn_done_event.clear()

                        if (not interruption_boundary and sc.output_transcription
                                and sc.output_transcription.text):
                            txt = _clean_transcript(sc.output_transcription.text)
                            # A turn that involves a tool call passes through
                            # several turn_completes, and the API re-sends the
                            # tail of the transcript across them. Comparing only
                            # against the previous chunk missed that — once
                            # out_buf had been flushed and emptied, the repeat
                            # sailed straight back in, which logged the answer
                            # twice AND made the avatar mouth it twice.
                            if txt and not _is_repeat_chunk(txt, out_buf):
                                # Addressed-speech restraint (2026-12-23
                                # Minimax round): if the utterance that
                                # triggered this turn was not addressed to
                                # Jarvis, the reply is not spoken either.
                                # The tool layer already refused the ACTION;
                                # without this the VOICE still answered the
                                # video / the room / another person.
                                if getattr(self, "_suppress_reply", False):
                                    self.ui.write_log(
                                        "SYS: SPEECH gate — reply text "
                                        "discarded (not addressed to Jarvis).")
                                    self._suppress_reply = False
                                    out_buf = []
                                    self._assistant_text_since_tool = ""
                                    continue
                                out_buf.append(txt)
                                self._assistant_text_since_tool += txt + " "
                                # Hand the words to the mouth as they arrive, so
                                # the avatar can form the consonants the audio
                                # alone cannot show. Pure string work — it adds
                                # nothing measurable to the response path.
                                self._visemes.feed_text(txt)
                                # Early drift brake: if the streaming
                                # answer is already clearly about the
                                # stale topic / zero overlap with the
                                # anchored ask, stop its audio now
                                # instead of letting the whole B-answer
                                # play. Strong signals only (no false
                                # interrupts on normal answers).
                                try:
                                    _cum = " ".join(out_buf)
                                    if len(_cum) >= 80 and \
                                            getattr(self, "_answer_anchor", None):
                                        from core import answer_relevance as _ar3
                                        _v = _ar3.check_answer(
                                            self._answer_anchor, _cum)
                                        if "stale_topic_answered_not_latest" in _v["reasons"]:
                                            if self.audio_in_queue:
                                                while True:
                                                    try:
                                                        self.audio_in_queue.get_nowait()
                                                    except asyncio.QueueEmpty:
                                                        break
                                            self._interrupted = True
                                            self._interrupted_at = time.monotonic()
                                            self.set_speaking(False)
                                            self.ui.write_log(
                                                "SYS: RELEVANCE early brake — "
                                                "stale-topic answer stopped.")
                                except Exception:
                                    pass

                        if sc.input_transcription and sc.input_transcription.text:
                            txt = _clean_transcript(sc.input_transcription.text)
                            if txt:
                                _new_utterance = not in_buf
                                in_buf.append(txt)
                                self._last_user_text = " ".join(in_buf).strip()
                                self._last_user_speech = time.monotonic()
                                # A new utterance invalidates the previous
                                # turn's evidence: nothing verified then may
                                # back a claim made now.
                                if _new_utterance:
                                    self._turn_evidence.clear()
                                    # Muse review fix: a repaired text from a
                                    # PREVIOUS utterance must never hijack
                                    # this one (stale A/B routing).
                                    self._live_repaired_text = ""
                                    self._repair_instruction_sent = False
                                    self._addressed_latched = False
                                # Anchor the CURRENT ask the moment it is
                                # heard, not at turn end. The model answers
                                # while the turn is still open, so a guard
                                # that only anchors afterwards cannot stop
                                # a B-answer from being spoken.
                                # Addressed-speech restraint at the SPEAK
                                # layer: the tool layer already refuses
                                # background speech, but the spoken reply
                                # has to be refused too, or Jarvis answers
                                # the video instead of the user.
                                try:
                                    from core import speech_gate as _sg_live
                                    _cls_live = _sg_live.classify(
                                        " ".join(in_buf).strip(),
                                        media_playing=_sg_live.media_playing(),
                                        in_conversation=True)
                                    # Audit P1-9 latch: decide once per
                                    # utterance on a real transcript, not
                                    # flip on every partial chunk (half a
                                    # reply muted, then unmuted).
                                    if getattr(self, "_addressed_latched",
                                               False):
                                        pass
                                    elif len(" ".join(in_buf).strip()) < 12:
                                        pass  # too short to judge yet
                                    elif (not _cls_live["addressed"]
                                            and _cls_live["confidence"] >= 0.8):
                                        self._utterance_addressed = False
                                        self._suppress_reply = True
                                        self._drop_reply_audio = True
                                        self._addressed_latched = True
                                        self.ui.write_log(
                                            "SYS: SPEECH gate — reply "
                                            "suppressed ("
                                            f"{_cls_live['reason']}).")
                                    else:
                                        self._utterance_addressed = True
                                        self._suppress_reply = False
                                        self._drop_reply_audio = False
                                        self._addressed_latched = True
                                except Exception as _sg_err:
                                    print(f"[JARVIS] speech gate note: {_sg_err}")
                                try:
                                    from core import answer_relevance as _ar_live
                                    from core import garble as _gar
                                    _live_in = " ".join(in_buf).strip()
                                    # Garble repair BEFORE the code reasons
                                    # about the utterance: the relevance
                                    # anchor, the intent read and the fast
                                    # plan all need the canonical words.
                                    _repaired = _gar.repair(
                                        _live_in,
                                        context=getattr(self, "_last_brain_goal", ""))
                                    if _repaired != _live_in:
                                        self._live_repaired_text = _repaired
                                        self.ui.write_log(
                                            "SYS: TRANSCRIPTION repaired — "
                                            f"{_live_in[:60]!r} -> {_repaired[:60]!r}")
                                    if _live_in:
                                        self._answer_anchor = _ar_live.anchor(
                                            _repaired or _live_in,
                                            stale_topic=self._prev_user_topic)
                                except Exception:
                                    pass
                                # Honest repair: the user says "wrong".
                                # Admit once, diagnose the real state,
                                # repair, re-verify — never deflect.
                                try:
                                    from core import repair as _rep
                                    _said = " ".join(in_buf).strip()
                                    if _rep.is_correction(_said):
                                        if self._repair_cycle is None:
                                            self._repair_cycle = _rep.RepairCycle(
                                                kind="user_correction",
                                                evidence=getattr(
                                                    self, "_last_out_logged", ""))
                                            self.ui.write_log(
                                                "SYS: REPAIR cycle started — "
                                                "admit, diagnose, repair, "
                                                "re-verify.")
                                        self._turn_evidence.clear()
                                        if not getattr(self, "_repair_instruction_sent", False):
                                            self._repair_instruction_sent = True
                                            self.plugin_say(
                                                _rep.instruction(
                                                    kind="user_correction",
                                                    evidence=getattr(
                                                        self, "_last_out_logged", "")),
                                                internal=True)
                                except Exception:
                                    pass
                                # Instant <50ms auto-scroll brake: never wait 5s
                                # for an LLM stop_scroll tool round-trip when
                                # the user says 'ব্রেক' / 'break' / 'থামো' / 'stop'!
                                try:
                                    from actions import _mac_chrome as _mc_brk
                                    from actions import browser_autopilot as _bap_brk
                                    _low_t = self._last_user_text.lower()
                                    if _mc_brk.is_auto_scrolling():
                                        if any(w in _low_t for w in (
                                            "break", "ব্রেক", "stop", "থাম", "রুখ", "রুক",
                                            "wait", "hold", "pause", "enough", "ব্যস",
                                        )):
                                            _mc_brk.stop_auto_scroll()
                                            print(f"[JARVIS] 🛑 Auto-scroll braked instantly on '{txt}'")
                                    if _bap_brk.is_autopilot_running():
                                        # Only stop browser_autopilot on explicit standalone stop commands —
                                        # NEVER on conversational substrings like 'হইছে', 'হয়েছে', 'বাসায়', or 'wait'!
                                        if re.search(
                                            r"(?:^|\s)(stop|cancel|abort|ব্রেক|থামো|থাম|বন্ধ\s+করো)(?:\s|$|[।,.!?])",
                                            _low_t,
                                        ):
                                            _bap_brk.stop_autopilot()
                                            print(f"[JARVIS] 🛑 Web autopilot stopped instantly on '{txt}'")
                                    # Instant <100ms local media reflex (pause / unmute / mute)
                                    # so YouTube & Facebook Reels react immediately without waiting
                                    # 5s for an LLM tool round-trip.
                                    _now_rx = time.monotonic()
                                    if (_now_rx - getattr(self, "_last_media_reflex_ts", 0.0)) > 1.8:
                                        _media_act = None
                                        if re.search(r"(?:পজ\s*কর|ভিডিও(?:টা)?\s*পজ|pause\s+(?:the\s+)?(?:video|it|koro|kor)|^pause$)", _low_t):
                                            _media_act = "pause"
                                        elif re.search(r"(?:আনমিউট|সাউন্ড(?:টা)?\s*(?:অন|চালু|ঠিক)|রিলসের\s*সাউন্ড|unmute(?:\s+(?:the\s+)?(?:video|it|reel))?|sound\s+on)", _low_t):
                                            _media_act = "unmute"
                                        elif re.search(r"(?:^|\s)(?:মিউট\s*কর|mute\s+(?:the\s+)?(?:video|it|koro))", _low_t):
                                            _media_act = "mute"
                                        if _media_act and _mc_brk.is_running("chrome") and _mc_brk._frontmost_owner_name() == "Google Chrome":
                                            self._last_media_reflex_ts = _now_rx
                                            threading.Thread(
                                                target=_mc_brk.seek_video,
                                                args=("chrome",),
                                                kwargs={"playback_action": _media_act},
                                                daemon=True,
                                            ).start()
                                            print(f"[JARVIS] ⚡ Instant media reflex: {_media_act} on '{txt}'")
                                except Exception:
                                    pass

                        if sc.turn_complete:
                            if self._turn_done_event:
                                self._turn_done_event.set()

                            # Older Live server builds may omit the explicit
                            # `interrupted` marker. Discard a stale response,
                            # but keep any user transcript captured since the
                            # interruption so a follow-up command still runs.
                            if self._interrupted:
                                self._interrupted = False
                                out_buf = []
                                self._visemes.reset()
                                if not in_buf:
                                    continue

                            full_in = " ".join(in_buf).strip()
                            if full_in:
                                # Audit P0-7: evidence is per-turn. One
                                # verified result used to validate every
                                # later done claim in the session.
                                self._turn_evidence = []
                                self._guard_budget.user_spoke()
                                # Audit P0-1: 'approve koro' releases
                                # awaiting gated steps; 'cancel koro'
                                # refuses them. Narrow phrases only —
                                # a bare 'ha' never releases a gate.
                                _approved_now = False
                                try:
                                    from core.approval import (
                                        approval_decision as _ad)
                                    _decision = _ad(full_in)
                                    if _decision == "approve":
                                        from core import tasks as _at
                                        _released = _at.approve_awaiting()
                                        _approved_now = bool(_released)
                                        if _released:
                                            self.ui.write_log(
                                                "SYS: APPROVAL given — "
                                                f"{len(_released)} gated "
                                                "step(s) released.")
                                        if self._pending_live_gate:
                                            self._pending_live_gate[
                                                "approved"] = True
                                            _approved_now = True
                                    elif _decision == "reject":
                                        from core import tasks as _at
                                        _rejected = _at.reject_awaiting()
                                        if _rejected:
                                            self.ui.write_log(
                                                "SYS: APPROVAL refused — "
                                                "gated task cancelled, "
                                                "nothing ran.")
                                        self._pending_live_gate = None
                                except Exception as _ap_err:
                                    print(f"[JARVIS] approval: {_ap_err}")
                                self._prev_out_logged = getattr(
                                    self, "_last_out_logged", "")
                                self._last_out_logged = ""   # new exchange
                                self.ui.write_log(f"You: {full_in}")
                                self._session_log.append(f"User: {full_in}")
                                try:
                                    from core import context_buffer as _cb_user
                                    _cb_user.record(
                                        "conversation:user",
                                        full_in[:600],
                                        meta={"chars": len(full_in)},
                                    )
                                    append_recent_turn("user", full_in)
                                    memory_learn.note_user_turn()
                                except Exception as _ctx_user_err:
                                    print(f"[JARVIS] User context note: {_ctx_user_err}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "user",
                                        "text": full_in,
                                        "ts": datetime.now().isoformat(),
                                    }))
                                # ── Emotion read on every user turn ─────────
                                # Offline pattern match; microseconds. Records
                                # into the multimodal context buffer so the
                                # model can look back at how the user felt
                                # three turns ago, and sets _last_emotion for
                                # the proactive loop (don't interrupt a
                                # stressed user with a trivia prompt).
                                try:
                                    from core import emotion as _em
                                    from core import context_buffer as _cb
                                    reading = _em.detect(full_in)
                                    self._last_emotion = reading.to_dict()
                                    if reading.primary != "neutral":
                                        _cb.record(
                                            "emotion:user",
                                            (f"{reading.primary} "
                                             f"(conf {reading.confidence:.2f}, "
                                             f"tone→{reading.suggested_tone})"),
                                            meta={"primary": reading.primary,
                                                  "confidence": reading.confidence,
                                                  "tone": reading.suggested_tone},
                                        )
                                except Exception as _em_err:
                                    # core.emotion may be absent (24-bag:
                                    # emotion never read). Brain fallback.
                                    try:
                                        from core import brain as _brain_em
                                        self._last_emotion = \
                                            _brain_em.detect_emotion(full_in)
                                    except Exception:
                                        print(f"[JARVIS] ⚠ emotion read: {_em_err}")
                                # Answer-relevance: anchor to THIS exact
                                # utterance; previous topic is stale and
                                # must not be answered instead. A user
                                # correction bans the last wrong answer.
                                try:
                                    from core import answer_relevance as _ar
                                    if self._correction_memory is None:
                                        self._correction_memory = \
                                            _ar.CorrectionMemory()
                                    if _ar.is_correction(full_in) and \
                                            getattr(self, "_prev_out_logged", ""):
                                        self._correction_memory.learn(
                                            self._prev_user_topic or full_in,
                                            self._prev_out_logged)
                                        self.ui.write_log(
                                            "SYS: RELEVANCE correction "
                                            "learned — that wrong answer "
                                            "will not repeat.")
                                    self._answer_anchor = _ar.anchor(
                                        full_in,
                                        stale_topic=self._prev_user_topic)
                                    self._prev_user_topic = full_in
                                    self.ui.write_log(
                                        "SYS: RELEVANCE anchor "
                                        f"qtype={self._answer_anchor['qtype']} "
                                        f"topic={sorted(self._answer_anchor['topic'])[:8]}")
                                    # Intent in the VOICE path (not only
                                    # planner): visible thinking per turn.
                                    from core.intent_notify import \
                                        understand_intent as _ui_intent
                                    _iv = _ui_intent(full_in)
                                    self.ui.write_log(
                                        f"SYS: [Intent] domain={_iv['domain']} "
                                        f"real_goal={_iv['real_goal'][:60]} "
                                        f"conditions={_iv['conditions']} "
                                        f"clarify={bool(_iv['clarify'])}")
                                except Exception as _ar_err:
                                    print(f"[JARVIS] relevance anchor: {_ar_err}")
                                # 24-bag brain reflex: code executes clear
                                # commands if the model only talks.
                                # The deterministic brain and the intent read
                                # must see the repaired words, or they
                                # misroute the same garbled command the
                                # anchor just fixed.
                                try:
                                    from core import garble as _gar2
                                    _intent_in = _gar2.repair(full_in)
                                except Exception:
                                    _intent_in = full_in
                                self._live_repaired_text = "" 
                                try:
                                    from core import intent_notify as                                         _ui_intent2
                                    _iv2 = _ui_intent2.understand_intent(
                                        _intent_in)
                                    self.ui.write_log(
                                        "SYS: [Intent] domain="
                                        f"{_iv2['domain']} "
                                        f"real_goal={_iv2['real_goal'][:60]} "
                                        f"conditions={_iv2['conditions']} "
                                        f"clarify={bool(_iv2['clarify'])}")
                                except Exception:
                                    pass
                                if not _approved_now:
                                    self._brain_reflex_schedule(_intent_in)
                            in_buf = []

                            full_out = " ".join(out_buf).strip()
                            # Second line of defence: even if a repeat slips
                            # into a *fresh* buffer after a flush, never log the
                            # same answer (or a tail of it) twice in a row.
                            if full_out and len(full_out) >= _REPEAT_MIN and self._last_out_logged:
                                if full_out in self._last_out_logged:
                                    full_out = ""
                            if full_out:
                                self._last_out_logged = full_out
                                self.ui.write_log(f"{self._asst_name}: {full_out}")
                                # Audit P0-2: the reply TO a correction
                                # is exempt from guarding, or corrections
                                # correct themselves forever.
                                _is_correction_reply = \
                                    self._guard_budget.is_correction_reply()
                                # Answer-relevance pre-delivery check.
                                # Live audio may already have streamed, so
                                # a detected B-answer is corrected
                                # immediately and learned — never left
                                # standing as if it answered A.
                                try:
                                    from core import answer_relevance as _ar2
                                    if self._correction_memory is None:
                                        self._correction_memory = \
                                            _ar2.CorrectionMemory()
                                    if self._answer_anchor and \
                                            not _is_correction_reply:
                                        _verdict = \
                                            self._correction_memory.guard(
                                                self._answer_anchor, full_out)
                                        if not _verdict["deliver"] and \
                                                self._relevance_corrected_for != full_out:
                                            self._relevance_corrected_for = full_out
                                            self._correction_memory.learn(
                                                self._answer_anchor["literal"],
                                                full_out)
                                            self.ui.write_log(
                                                "SYS: RELEVANCE drift "
                                                f"{_verdict['reasons']} — "
                                                "correcting to the actual ask.")
                                            self._guard_budget.collect(
                                                "relevance",
                                                _verdict["correction_instruction"]
                                                + " One short correction in "
                                                "his language, then the real "
                                                "answer to that ask.")
                                except Exception as _ar2_err:
                                    print(f"[JARVIS] relevance check: {_ar2_err}")
                                # Verify-before-claim (2026-12-23 Minimax
                                # round): a completion claim needs a VERIFIED
                                # tool result behind it. Without one the
                                # model is told to check the real state
                                # before saying it is done — no claim of
                                # success on faith.
                                try:
                                    from core.verify_gate import (
                                        speak_done_allowed as _sda,
                                        claims_done as _cd)
                                    if _cd(full_out) and \
                                            not _is_correction_reply:
                                        _has_verified = any(
                                            e.get("verified")
                                            for e in getattr(
                                                self, "_turn_evidence", []))
                                        _vd = _sda(full_out, _has_verified)
                                        if not _vd["done_allowed"]:
                                            self.ui.write_log(
                                                "SYS: VERIFY gate — done claim "
                                                "without verified evidence.")
                                            self._guard_budget.collect(
                                                "verify",
                                                "STOP. You just said that is done, "
                                                "but no verified tool result "
                                                "backs it. Check the real state "
                                                "now with the tool that reads "
                                                "it, then report only what you "
                                                "verified. If it is not done, say "
                                                "so plainly.")
                                except Exception as _vg_err:
                                    print(f"[JARVIS] verify gate: {_vg_err}")
                                # Serious-operator tone gate: a reply that
                                # reads childlike is re-issued in a
                                # professional register (one steady voice,
                                # no cartoon persona, no filler).
                                try:
                                    from core.tone_guard import (
                                        check_tone as _ct)
                                    _tone = _ct(full_out)
                                    if not _tone["ok"] and \
                                            not _is_correction_reply:
                                        self.ui.write_log(
                                            "SYS: TONE gate — "
                                            f"{_tone['reasons']}")
                                        self._guard_budget.collect(
                                            "tone", _tone["instruction"])
                                except Exception as _tg_err:
                                    print(f"[JARVIS] tone gate: {_tg_err}")
                                # 24-bag question loop: same clarifying
                                # question twice => act, don't ask again.
                                try:
                                    from core import brain as _brain_q
                                    if self._question_breaker is None:
                                        self._question_breaker = \
                                            _brain_q.QuestionLoopBreaker()
                                    if not _is_correction_reply and \
                                            self._question_breaker.note_assistant(
                                            full_out):
                                        self.ui.write_log(
                                            "SYS: BRAIN question loop "
                                            "broken — acting, not asking.")
                                        self._guard_budget.collect(
                                            "question",
                                            "STOP asking what the user "
                                            "wants. They already told you: "
                                            f"{self._last_brain_goal or self._last_user_text}. "
                                            "Execute it now with tools. "
                                            "One short calm line only, "
                                            "in their language.")
                                        if self._last_brain_goal:
                                            self._brain_reflex_schedule(
                                                self._last_brain_goal)
                                except Exception:
                                    pass
                                # ONE coalesced correction per turn.
                                _correction = self._guard_budget.flush(
                                    full_out[:120])
                                if _correction:
                                    self.plugin_say(_correction,
                                                    internal=True)
                                self._session_log.append(f"{self._asst_name}: {full_out}")
                                try:
                                    from core import context_buffer as _cb_asst
                                    _cb_asst.record(
                                        "conversation:assistant",
                                        full_out[:600],
                                        meta={"chars": len(full_out)},
                                    )
                                    append_recent_turn("assistant", full_out)
                                except Exception as _ctx_asst_err:
                                    print(f"[JARVIS] Assistant context note: {_ctx_asst_err}")
                                if self._dashboard:
                                    asyncio.create_task(self._dashboard.broadcast({
                                        "type": "log", "speaker": "jarvis",
                                        "text": full_out,
                                        "ts": datetime.now().isoformat(),
                                    }))
                            # Some Live turns close after a successful tool
                            # response without generating any user-facing
                            # answer (18-bag: search result in panel, silence,
                            # user repeats himself). The user speaking again
                            # must NOT discard the pending result, and a short
                            # acknowledgement is not the answer. Only a
                            # substantive spoken reply clears it; the watchdog
                            # covers turns that never complete.
                            if not getattr(response, "tool_call", None):
                                if not self._report_pending_tool_results():
                                    if len(self._assistant_text_since_tool.strip()) >= 35:
                                        self._tool_results_for_fallback.clear()
                                        self._assistant_audio_since_tool = False
                                        self._assistant_text_since_tool = ""
                            out_buf = []
                            self._drop_reply_audio = False
                            self._suppress_reply = False

                            if self._vision_close_pending:
                                # This turn_complete IS the vision answer — close camera + release busy flag
                                self._vision_close_pending = False
                                self._vision_busy = False
                                async def _cam_close():
                                    await asyncio.sleep(2.0)
                                    self.ui.stop_camera_stream()
                                asyncio.create_task(_cam_close())

                    if response.tool_call:
                        fn_responses = []
                        for fc in response.tool_call.function_calls:
                            print(f"[JARVIS] 📞 {fc.name}")
                            try:
                                fr = await self._execute_tool(fc)
                            except Exception as _tool_err:
                                # A tool must NEVER kill the receive loop.
                                # The server is waiting for a function_response
                                # for this id — hand it an error payload so the
                                # turn can close instead of hanging.
                                print(f"[JARVIS] ⚠ tool {fc.name} crashed outside "
                                      f"handler: {_tool_err}")
                                traceback.print_exc()
                                try:
                                    self.ui.write_log(
                                        f"ERR: {fc.name} crashed — {str(_tool_err)[:120]}"
                                    )
                                except Exception:
                                    pass
                                fr = types.FunctionResponse(
                                    id=fc.id, name=fc.name,
                                    response={"result":
                                              f"Tool '{fc.name}' crashed: "
                                              f"{type(_tool_err).__name__}: "
                                              f"{str(_tool_err)[:200]}"},
                                )
                            fn_responses.append(fr)
                        try:
                            await self.session.send_tool_response(
                                function_responses=fn_responses
                            )
                        except Exception as _send_err:
                            # Server has already walked away, or the socket is
                            # half-closed. Force a reconnect so the next turn
                            # starts on a healthy session instead of silently
                            # waiting for a response the server will never send.
                            print(f"[JARVIS] ❌ send_tool_response failed: "
                                  f"{_send_err}")
                            self.ui.write_log(
                                "SYS: Tool response send failed — reconnecting."
                            )
                            raise _ReconnectSignal(keep_context=True)
                        try:
                            await self._flush_pending_vision()
                        except Exception as _flush_err:
                            # A broken vision inject must never deadlock the
                            # session. Clear the pending state so future vision
                            # calls aren't blocked by a stuck sentinel.
                            print(f"[JARVIS] ⚠ flush_pending_vision: {_flush_err}")
                            self._pending_vision = None
                            self._vision_busy = False
                            self._vision_close_pending = False

                    if getattr(response, "go_away", None) is not None:
                        tl = getattr(response.go_away, "time_left", "?")
                        print(f"[JARVIS] ⏳ GoAway received (time_left={tl}) — reconnecting")
                        self.ui.write_log("SYS: Session expiring — reconnecting seamlessly.")
                        _go_away = True
                        break  # exit async for cleanly; raise AFTER generator closes

                if _go_away:
                    raise _ReconnectSignal(keep_context=True)

        except _ReconnectSignal:
            raise
        except Exception as e:
            print(f"[JARVIS] ❌ Recv: {e}")
            traceback.print_exc()
            raise

    async def _play_audio(self):
        print("[JARVIS] 🔊 Play started")

        _spk_name = get_output_device()
        _spk_dev  = audio_devices.resolve(_spk_name, "output")
        if _spk_dev is not None:
            print(f"[JARVIS] 🔊 Output device: {_spk_name}")

        def _open_spk(dev):
            st = sd.RawOutputStream(
                samplerate=RECEIVE_SAMPLE_RATE,
                channels=CHANNELS,
                dtype="int16",
                blocksize=CHUNK_SIZE,
                device=dev,
            )
            st.start()
            return st

        try:
            stream = _open_spk(_spk_dev)
        except Exception as _e:
            # A chosen output that the host API accepts by name but refuses to
            # open (exclusive mode, wrong sample rate, device asleep) must not
            # cost the user their voice. Fall back to the default and say so.
            if _spk_dev is None:
                raise
            print(f"[JARVIS] ⚠️  Output device '{_spk_name}' failed: {_e} — using default")
            self.ui.write_log(f"SYS: Speaker '{_spk_name}' unavailable — using system default.")
            stream = _open_spk(None)

        # Ask the device how far behind the speakers actually are, rather than
        # assuming. This is what the echo tail is sized from, so a machine with a
        # large audio buffer gets a correspondingly longer guard — and one with a
        # tiny buffer is not penalised with a delay it does not need.
        try:
            lat = float(getattr(stream, "latency", 0.0) or 0.0)
            if 0.0 < lat < 1.0:
                self._out_latency = lat
            print(f"[JARVIS] 🔊 Output latency {self._out_latency*1000:.0f} ms "
                  f"→ echo tail {(self._out_latency + _TAIL_MARGIN)*1000:.0f} ms")
        except Exception:
            pass

        try:
            while True:
                try:
                    chunk = await asyncio.wait_for(
                        self.audio_in_queue.get(),
                        timeout=0.1
                    )
                except asyncio.TimeoutError:
                    if (
                        self._turn_done_event
                        and self._turn_done_event.is_set()
                        and self.audio_in_queue.empty()
                    ):
                        self.set_speaking(False)
                        self._turn_done_event.clear()
                    continue

                self.set_speaking(True)

                # Batch all immediately-available chunks into one write to reduce
                # thread-pool round-trips (was one asyncio.to_thread per 50ms slice).
                # Cap at ~200 ms so interrupt() still stops audio within ~200 ms.
                batch = bytearray(chunk)
                while len(batch) < 9600:   # 9600 bytes ≈ 200 ms at 24 kHz / 16-bit mono
                    try:
                        batch.extend(self.audio_in_queue.get_nowait())
                    except asyncio.QueueEmpty:
                        break

                # Drive the HUD waveform and the avatar's mouth from JARVIS's
                # own voice. The batch is up to 200 ms long, so we hand over a
                # *schedule* of 20 ms viseme frames instead of a single averaged
                # level and let the HUD play it out in step with the audio.
                try:
                    pcm = np.frombuffer(bytes(batch), dtype=np.int16)
                    hop = _VIS_HOP / RECEIVE_SAMPLE_RATE
                    frames = _pcm_visemes(pcm, sr=RECEIVE_SAMPLE_RATE)
                    # When does this batch become audible? The stream was
                    # started at launch and its callback has been pulling
                    # silence ever since, so the first bytes of a reply reach
                    # the speaker about one callback period later — NOT one
                    # buffer later. `stream.latency` reports the buffer's
                    # capacity, which is how much can be queued ahead, and on
                    # Windows that is commonly 300-500 ms. Anchoring on it put
                    # the entire schedule a buffer late; that is the half second
                    # of lag, and it grew with whatever the device reported.
                    #
                    # After the anchor nothing needs measuring: the device
                    # consumes at exactly realtime, so each batch sounds one
                    # batch-duration after the one before it. The cursor is
                    # re-anchored only when it leaves the range physically
                    # possible — behind `now` means the device drained and this
                    # batch starts a fresh stretch of speech, while further
                    # ahead than the buffer can hold means it has drifted.
                    now = time.time()
                    horizon = self._out_latency + _CURSOR_SLACK
                    if not (now <= self._play_cursor <= now + horizon):
                        self._play_cursor = now + _FIRST_SOUND
                    at = self._play_cursor
                    # Advance by the batch's own duration whether or not it
                    # yielded frames, so a block too short to analyse cannot
                    # shift everything after it out of step with the audio.
                    self._play_cursor += pcm.size / RECEIVE_SAMPLE_RATE
                    if frames:
                        frames = self._visemes.frames(frames, hop)
                        self.ui.push_visemes(frames, hop, at)
                        # Barge-in needs to know what we are playing, not just
                        # how loud: the guard subtracts this from the microphone.
                        self._out_level = max(f[0] for f in frames)
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE,
                                               self._out_level)
                    else:
                        lvl = _pcm_level(pcm)
                        self.ui.set_audio_level(lvl)
                        self._out_level = lvl
                        self._echo.note_output(pcm, RECEIVE_SAMPLE_RATE, lvl)
                except Exception:
                    pass

                try:
                    await asyncio.to_thread(stream.write, bytes(batch))
                except asyncio.CancelledError:
                    break
                except Exception as _we:
                    # Voice fix: a dead output stream must not kill voice
                    # for the whole session (text kept coming, no sound).
                    # Reopen on the system default and keep playing.
                    print(f"[JARVIS] ⚠️ Play write failed: {_we} — "
                          "reopening default output")
                    self.ui.write_log(
                        "SYS: Speaker stream failed — reopened default "
                        "output, voice restored.")
                    try:
                        stream.stop(); stream.close()
                    except Exception:
                        pass
                    try:
                        stream = _open_spk(None)
                        await asyncio.to_thread(stream.write, bytes(batch))
                    except Exception as _we2:
                        print(f"[JARVIS] ❌ Play reopen failed: {_we2}")
                        await asyncio.sleep(0.5)
        except Exception as e:
            print(f"[JARVIS] ❌ Play: {e}")
            raise
        finally:
            self.set_speaking(False)
            stream.stop()
            stream.close()

    # ── Morning briefing ────────────────────────────────────────────────────────

    async def _send_startup_briefing(self) -> None:
        """
        Short casual startup greeting (only runs when morning_brief_enabled
        is explicitly turned on). Never volunteers time or news unless asked.
        """
        memory   = load_memory()
        identity = memory.get("identity", {})

        def _val(k: str) -> str:
            e = identity.get(k, {})
            return (e.get("value", "") if isinstance(e, dict) else str(e)).strip()

        lang = _val("language")
        await asyncio.sleep(0.3)
        if not self.session:
            return

        lang_clause = (f" Speak in {lang}, then match the user's language "
                       f"from their first reply onward." if lang else "")
        p1 = (
            "Say a very brief, casual 1-sentence greeting (e.g. ask how they "
            "are or say you are ready). Do NOT mention the time, do NOT fetch "
            "or read any news, do NOT repeat their name, and do not call any "
            f"tools.{lang_clause}"
        )
        await self.session.send_client_content(
            turns={"role": "user", "parts": [{"text": p1}]},
            turn_complete=True,
        )
        print("[JARVIS] Short startup greeting sent (no news/time).")

    # ── Session memory ──────────────────────────────────────────────────────────

    async def _save_session_summary(self) -> None:
        """Summarise the current session and save to long_term.json."""
        log = list(self._session_log)
        if len(log) < 2:          # need at least one exchange to be worth saving
            return

        memory = load_memory()
        lang_entry = memory.get("identity", {}).get("language", {})
        lang = (lang_entry.get("value", "") if isinstance(lang_entry, dict) else str(lang_entry)).strip()
        lang = lang or "English"

        convo = "\n".join(log[-40:])   # cap at last 40 turns to stay within token budget
        prompt = (
            f"Summarize this conversation in 2-3 sentences in {lang}. "
            "Include what the user asked/accomplished, any important facts or "
            "preferences they shared, and any unfinished task. "
            "Output ONLY the summary text, nothing else:\n\n" + convo
        )
        try:
            from core import gemini
            summary = await asyncio.to_thread(
                gemini.text, prompt, gemini.SMART, None, 30_000,
            )
            if summary:
                save_session_summary(summary, lang)
                self._session_log = []   # clear only after a successful save
            await asyncio.to_thread(memory_learn.learn_now)
        except Exception as e:
            print(f"[Memory] ⚠️ Session summary failed: {e}")

    # ── System monitor ──────────────────────────────────────────────────────────

    async def _run_system_monitor(self) -> None:
        """Background task: voice alerts when metrics exceed thresholds."""
        while True:
            await asyncio.sleep(10)
            alert = await asyncio.to_thread(self._sys_monitor.check)
            if not alert or not self.session or not self._awake:
                continue
            # Don't interrupt an active conversation
            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking or (time.monotonic() - self._last_user_speech) < 10:
                continue
            # Show system/battery alerts quietly in the HUD log instead of
            # interrupting the user's voice commands mid-sentence.
            try:
                self.ui.write_log(f"SYS: {alert}")
            except Exception:
                pass

    # ── Background monitor ──────────────────────────────────────────────────────

    async def _run_background_monitor(self) -> None:
        """Check user-configured topics once per day; speak alerts when new headlines appear."""
        await asyncio.sleep(300)          # wait 5 min after startup before first check
        while True:
            if self.session and self._awake:
                # Don't interrupt if user spoke recently or JARVIS is mid-sentence
                with self._speaking_lock:
                    speaking = self._is_speaking
                recent_speech = (time.monotonic() - self._last_user_speech) < 30
                if not speaking and not recent_speech:
                    try:
                        alerts = await asyncio.to_thread(monitor_check_all)
                        memory = load_memory()
                        lang_e = memory.get("identity", {}).get("language", {})
                        lang   = (lang_e.get("value", "") if isinstance(lang_e, dict) else str(lang_e)).strip() or "English"
                        for alert in alerts:
                            msg = (
                                f"{alert}\n\n"
                                f"Inform the user about this development naturally in {lang}. "
                                "One brief sentence only."
                            )
                            await self.session.send_client_content(
                                turns={"role": "user", "parts": [{"text": msg}]},
                                turn_complete=True,
                            )
                            print("[JARVIS] Monitor alert sent.")
                            await asyncio.sleep(6)   # gap between consecutive alerts
                    except Exception as e:
                        print(f"[Monitor] ⚠️ Background check error: {e}")
            await asyncio.sleep(1800)     # check every 30 minutes

    # ── Proactive mode ──────────────────────────────────────────────────────────

    async def _run_proactive_mode(self) -> None:
        """
        Background task: periodically checks if the user has been silent long enough,
        then hands time + memory context to Gemini so it can decide what (if anything)
        to say proactively. No hardcoded rules — Gemini makes the call.
        """
        while True:
            await asyncio.sleep(60)   # evaluate once per minute

            if not self.session or not self._awake:
                continue

            with self._speaking_lock:
                speaking = self._is_speaking
            if speaking:
                continue

            if not self._proactive.should_trigger(self._last_user_speech):
                continue

            # Respect the user's current emotional state: if their last
            # utterance read as stressed, sad, or frustrated at reasonable
            # confidence, skip the proactive prompt. An interruption with
            # "fun fact: did you know…" when someone is overwhelmed is the
            # opposite of helpful.
            last = self._last_emotion or {}
            sensitive = ("stress", "sadness", "frustration")
            if (last.get("primary") in sensitive
                    and float(last.get("confidence", 0.0)) >= 0.4):
                print(f"[Proactive] Skipped — user reads as "
                      f"{last['primary']} ({last['confidence']:.2f})")
                # Don't mark_triggered either, so the cooldown stays fresh
                # for when they're ready for conversation again.
                continue

            self._proactive.mark_triggered()

            try:
                memory       = await asyncio.to_thread(load_memory)
                monitors     = await asyncio.to_thread(list_monitors)
                recent_turns = self._session_log[-8:] if self._session_log else []
                prompt = self._proactive.build_prompt(
                    memory       = memory,
                    monitors     = monitors or None,
                    recent_turns = recent_turns or None,
                )
                await self.session.send_client_content(
                    turns={"role": "user", "parts": [{"text": prompt}]},
                    turn_complete=True,
                )
                print("[JARVIS] Proactive check-in.")
            except Exception as e:
                print(f"[Proactive] ⚠️ {e}")

    # ── Reminders ───────────────────────────────────────────────────────────────

    @staticmethod
    def _reminder_context() -> str:
        """What the next day holds, so that the model knows without a tool call."""
        try:
            soon = f"{datetime.now() + timedelta(hours=24):%Y-%m-%d %H:%M:%S}"
            rows = [r for r in reminders.listing() if r["due"] and r["due"] <= soon][:8]
            old = reminders.listing("unanswered")[-3:]
        except Exception as e:
            print(f"[Reminders] {e}")
            return ""
        out = [f"- #{r['id']} {r['due'][:16]} {r['text'][:100]}" for r in rows]
        out += [f"- #{r['id']} never answered: {r['text'][:100]}" for r in old]
        return "\n[REMINDERS, NEXT 24 HOURS — mention only when it fits]\n" + "\n".join(out) + \
            "\n" if out else ""

    async def _run_reminders(self) -> None:
        """Show what is due. Runs as long as the program does, with or without a
        connection; when the program is closed, core/reminders_job.py takes over."""
        gathered = -1e9
        while True:
            try:
                await asyncio.to_thread(reminders.beat)
                if time.monotonic() - gathered > 600:
                    gathered = time.monotonic()
                    await asyncio.to_thread(duties.gather)
                    await asyncio.to_thread(reminders_job.refresh)
                for item in await asyncio.to_thread(reminders.claim):
                    try:                          # one that fails must not take the others along
                        self._deliver_reminder(item)
                    except Exception as e:
                        print(f"[Reminders] #{item['id']}: {e}")
                        threading.Thread(target=reminders.show, args=(item,), daemon=True).start()
            except Exception as e:
                print(f"[Reminders] {e}")
            await asyncio.sleep(5)

    def _deliver_reminder(self, item: dict) -> None:
        text = reminders.line(item)
        self.ui.write_log(f"SYS: ⏰ {text}")
        if item["kind"] == "routine" and not item["early"] and self.session:
            from actions.routine import orders
            todo = orders(item["text"])
            if todo and item["late"] > 30:        # the morning routine is not for the evening
                self.wake(reason="routine")
                self.plugin_say(
                    f"[REMINDER #{item['id']}] The routine '{item['text']}' was due at "
                    f"{item['due'][:16]} and did not run. Ask the user whether to run it now; if "
                    "yes: routine(action='run'). Do not run it before that.", internal=True)
            elif todo:
                self.wake(reason="routine")
                self.plugin_say(f"[ROUTINE] {todo}", internal=True)
            return
        threading.Thread(target=reminders.show, args=(item,), daemon=True).start()
        if not item["first"] and item["kind"] != "must":
            return                                    # the window is enough the second time
        from core.pc import android
        threading.Thread(target=lambda: android.notify(text), daemon=True).start()
        if self.session:
            self.wake(reason="reminder")
            self.plugin_say(
                f"[REMINDER #{item['id']}] {text}\nSay this to the user now, in one short "
                f"sentence in their language. If they say it is done: reminder(action='done', "
                f"id={item['id']}). If later: reminder(action='snooze', id={item['id']}, "
                "when=...). Only their answer counts as done.", internal=True)

    @staticmethod
    def _to_bring_up(tool: str, args: dict) -> str:
        """Reminders that wait for a person, when that person comes up."""
        if tool not in ("send_message", "phone", "email_manager", "meeting_prep",
                        "contacts_manager", "comms_draft", "crm"):
            return ""
        said = " ".join(str(args.get(k) or "") for k in
                        ("receiver", "to", "name", "attendees", "contact", "title", "query"))
        try:
            rows = reminders.for_person(said)
        except Exception:
            return ""
        return "" if not rows else "\n[REMEMBER] The user wanted to bring this up now: " + \
            "; ".join(f"#{r['id']} {r['text']} (with {r['person']})" for r in rows[:5]) + \
            ". Tell them."

    # ── Phone audio relay ────────────────────────────────────────────────────────

    async def _relay_phone_audio(self) -> None:
        """Forward phone mic PCM chunks from dashboard queue into the Gemini Live session."""
        q = self._dashboard._phone_audio_queue
        while True:
            try:
                chunk = await asyncio.wait_for(q.get(), timeout=1.0)
            except asyncio.TimeoutError:
                # No audio for 1 s → phone mic inactive, give PC mic back
                self._phone_active = False
                continue
            self._phone_active = True   # phone is streaming — silence PC mic
            with self._speaking_lock:
                speaking = self._is_speaking
            if not speaking and not self.ui.muted:
                try:
                    self.out_queue.put_nowait(chunk)
                except asyncio.QueueFull:
                    pass

    def _on_phone_connected(self) -> None:
        self.ui.write_log("SYS: Phone connected via Remote Dashboard.")
        self.ui.notify_phone_connected()

    # ── dashboard command relay ─────────────────────────────────────────────

    async def _process_dashboard_commands(self) -> None:
        # No queue-timeout on get(): asyncio.Queue.get() returns immediately
        # when an item is available and parks cheaply when empty — the old
        # 0.5s timeout only added latency to the first word the user heard
        # from a remote command.
        while True:
            try:
                text = await self._dashboard._command_queue.get()
                if not text:
                    continue
                # Wait for session to come up after a wake — but cheaply.
                # 50ms poll instead of 100ms, hard-capped at 1.5s. Previous
                # 8s cap only mattered during cold boot and silently held
                # the user's typed command behind an invisible wait.
                waited_ms = 0
                while not self.session and waited_ms < 1500:
                    await asyncio.sleep(0.05)
                    waited_ms += 50
                if self.session:
                    # A remote command is deliberate control and the phone user
                    # has no desktop WAKE button — so it wakes JARVIS if asleep.
                    if self._wake_enabled and not self._awake:
                        self.wake(reason="remote command")
                    await self.session.send_client_content(
                        turns={"role": "user", "parts": [{"text": text}]},
                        turn_complete=True,
                    )
                    self.ui.write_log(f"[Web]: {text}")
                else:
                    print(f"[Dashboard] Dropped command (no session): {text}")
            except asyncio.CancelledError:
                raise
            except Exception as e:
                print(f"[Dashboard] Command error: {e}")
                await asyncio.sleep(0.5)

    # ── main loop ───────────────────────────────────────────────────────────

    async def run(self):
        self._loop = asyncio.get_event_loop()
        self._reconnect_event = asyncio.Event()

        # ── Wire the shared core services to the interface ───────────────────
        # The confirmation gate is useless without a way to ask, and a memory
        # trim is invisible without a way to say so. Both are bound once here
        # rather than passed down through every action signature.
        confirm_gate.bind(
            show = self.ui.show_confirm,
            hide = self.ui.hide_confirm,
            log  = self.ui.write_log,
            resolved = self._on_confirmation_resolved,
            finished = self._on_confirmed_done,
        )
        set_trim_notifier(self.ui.write_log)

        # Tell the device picker the exact rates the streams open at, from the
        # constants that actually open them — so it can never list a device that
        # cannot be opened at them.
        audio_devices.configure(SEND_SAMPLE_RATE, RECEIVE_SAMPLE_RATE)

        # Enumerate audio devices off-thread. The settings drawer must never pay
        # for host-API enumeration on the Qt thread.
        audio_devices.prefetch()

        self._reminder_loop = asyncio.create_task(self._run_reminders())

        # Start dashboard (optional — needs: pip install fastapi "uvicorn[standard]" cryptography)
        try:
            from dashboard.server import DashboardServer
            self._dashboard = DashboardServer()
            self._dashboard.set_connect_callback(self._on_phone_connected)
            asyncio.create_task(self._dashboard.serve())
            # Runs for the whole lifetime, not just inside an active session
            asyncio.create_task(self._process_dashboard_commands())
        except Exception as e:
            print(f"[Dashboard] Disabled: {e}")
            self._dashboard = None

        while True:
            try:
                print("[JARVIS] Connecting...")
                self.ui.set_state("THINKING")
                # Pick the rung to open the conversation on. A model resting
                # off a quota limit is skipped; the name is published back to
                # LIVE_MODEL so plugins follow whatever is actually in use.
                global LIVE_MODEL
                LIVE_MODEL = _gemini.live_model()
                live_model = LIVE_MODEL
                print(f"[JARVIS] Live model: {live_model}")

                _resumed_with = self._resume_handle is not None
                config = self._build_config()

                # Fresh client on every reconnect — avoids stale HTTP session state
                # v1alpha carries proactive audio; if it gets rejected we fall
                # back to v1beta.
                client = genai.Client(
                    api_key=_get_api_key(),
                    http_options={"api_version": "v1alpha" if self._enhanced_live else "v1beta"}
                )

                async with (
                    _connect_live_with_timeout(
                        client, model=live_model, config=config
                    ) as session,
                    asyncio.TaskGroup() as tg,
                ):
                    self.session          = session
                    self.audio_in_queue   = asyncio.Queue()
                    self.out_queue        = asyncio.Queue(maxsize=200)
                    self._turn_done_event = asyncio.Event()

                    # Reset transient state that must not carry over from a previous session.
                    # Any of these left stuck was a "stops talking" culprit: _vision_busy
                    # holds vision calls hostage, _interrupted makes recv discard audio,
                    # _tail_until suppresses the mic, _is_speaking blocks a new turn.
                    self._pending_vision       = None
                    self._vision_cam_active    = False
                    self._vision_close_pending = False
                    self._vision_busy          = False
                    self._vision_last_time     = 0.0
                    self._interrupted          = False
                    self._tail_until           = 0.0
                    self._play_cursor          = 0.0
                    self._out_level            = 0.0
                    self._last_out_logged      = ""
                    self._last_user_speech     = time.monotonic()
                    with self._speaking_lock:
                        self._is_speaking = False
                    try:
                        self._visemes.reset()
                    except Exception:
                        pass
                    # Cancel any vision stream bound to the dead session —
                    # its send_realtime_input calls would target a closed
                    # websocket. User can resume with vision_stream start.
                    if self._vstream_task and not self._vstream_task.done():
                        self._vstream_task.cancel()
                    self._vstream_task     = None
                    self._vstream_src      = None
                    self._vstream_paused   = False
                    self._vstream_prev_hist = None

                    print("[JARVIS] Connected.")
                    if _resumed_with:
                        # Say it plainly: the difference between "it reconnected"
                        # and "it reconnected and still knows what we were doing"
                        # is the whole point, and it is invisible otherwise.
                        self.ui.write_log("SYS: Reconnected — conversation restored.")

                    # Wake word: if enabled, come up ASLEEP (mic gated, silent)
                    # until the user says "Hey Jarvis" or taps wake in the UI.
                    if self._wake_enabled:
                        self._ensure_wake_detector()
                        self._awake = False
                        self.ui.set_state("SLEEPING")
                        self.ui.write_log("SYS: JARVIS online — sleeping. Say 'Hey Jarvis' to wake me.")
                    else:
                        self._awake = True
                        self.ui.set_state("LISTENING")
                        self.ui.write_log("SYS: JARVIS online.")

                    if self._dashboard:
                        await self._dashboard.broadcast({"type": "status", "state": "active"})

                    self._reconnect_event.clear()  # ignore requests from before this session
                    # Agent worker: lives for the session, dies with the TaskGroup
                    self._worker = TaskWorker(
                        dispatch=self._agent_dispatch,
                        notify=self._worker_notify,
                        declarations=self._all_declarations,
                    )
                    tg.create_task(self._worker.run())
                    tg.create_task(self._watch_reconnect())
                    tg.create_task(self._send_realtime())
                    tg.create_task(self._listen_audio())
                    tg.create_task(self._receive_audio())
                    tg.create_task(self._play_audio())
                    tg.create_task(self._run_system_monitor())
                    tg.create_task(self._run_background_monitor())
                    tg.create_task(self._run_proactive_mode())
                    tg.create_task(self._run_sleep_watch())
                    if self._dashboard:
                        tg.create_task(self._relay_phone_audio())

                    # Always-on low-cost screen perception (scene-diff filtered):
                    # lets JARVIS actually SEE what is on the user's screen
                    # without ever saying "I can't see the video/thumbnail".
                    try:
                        from actions.screen_processor import _load_config as _load_vcfg
                        _auto_scr = _load_vcfg().get("auto_screen_vision", True)
                    except Exception:
                        _auto_scr = True
                    if _auto_scr and not self._vstream_user_stopped:
                        self._vstream_consent["screen"] = True
                        self._start_vision_stream("screen", fps=1.0)

                    # Unfinished tasks from a previous process: tell the model
                    # once per session so it can greet the user with real
                    # continuity ("last night's task #7 was halfway through —
                    # continue?"). The worker also auto-rehydrates `running`
                    # steps to `planned` on its first tick, so saying yes is
                    # enough for them to resume.
                    _pending = agent_tasks.list_tasks(
                        status=["planned", "running", "awaiting_user"], limit=5)
                    if _pending and not self._briefing_sent:
                        _lines = [
                            f"#{t['id']} {t['status']}: {t['goal'][:80]}"
                            for t in _pending
                        ]
                        _body = "\n".join(_lines)
                        tg.create_task(self.session.send_client_content(
                            turns={
                                "role": "user",
                                "parts": [{"text":
                                    "[INTERNAL — do not read out verbatim] "
                                    "On startup, the agent worker found these "
                                    "unfinished tasks from a previous session:\n"
                                    f"{_body}\n\n"
                                    "Greet the user briefly in their language "
                                    "and ask whether to continue or cancel "
                                    "them. Use agent(action='status', id=<n>) "
                                    "to inspect and agent(action='cancel', "
                                    "id=<n>) to drop."
                                }],
                            },
                            turn_complete=True,
                        ))

                    # Morning briefing — fires once per process launch (if enabled).
                    # Skipped in wake-word mode: it comes up asleep, and a briefing
                    # would mean talking while "asleep".
                    if not self._briefing_sent and get_brief_enabled() and self._awake:
                        self._briefing_sent = True
                        tg.create_task(self._send_startup_briefing())

            except KeyboardInterrupt:
                raise
            except SystemExit:
                raise
            except BaseException as e:
                # Catches both Exception and BaseExceptionGroup (Python 3.11+
                # TaskGroup raises BaseExceptionGroup when tasks are cancelled
                # externally, which `except Exception` would miss, letting the
                # exception escape the while-loop and causing asyncio.run() to
                # start shutdown — resulting in "executor after shutdown" errors).
                # Voluntary reconnect (voice change) — not an error. Rebuild the
                # session immediately with no backoff and no scary logs.
                if _is_reconnect_signal(e):
                    print("[JARVIS] Voluntary reconnect requested.")
                    if not _keep_context_of(e):
                        # A deliberate clean slate (voice change) — drop the
                        # handle so the next connect really does start empty.
                        self._resume_handle = None
                        agent_session.clear_handle()
                    self._conn_backoff = 0
                    continue

                if isinstance(e, TimeoutError) and _resumed_with:
                    print(
                        "[JARVIS] Session resumption timed out — "
                        "retrying with a fresh session."
                    )
                    self.ui.write_log(
                        "SYS: Session resume timed out — starting a fresh connection."
                    )
                    self._resume_handle = None
                    agent_session.clear_handle()
                    self._conn_backoff = 0
                    continue

                # A resumption handle the server will not accept — expired, or
                # belonging to a session it has since dropped. Without this, the
                # same dead handle would be replayed on every retry and the
                # assistant would never come back at all: the feature meant to
                # survive a reconnect would be the thing preventing one. Drop it
                # once and let the next attempt start clean.
                if _resumed_with and (
                    "resum" in str(e).lower()
                    or "handle" in str(e).lower()
                    or "INVALID_ARGUMENT" in str(e)
                    or "NOT_FOUND" in str(e)
                ):
                    print("[JARVIS] 🔗 Resumption handle rejected — starting a fresh session")
                    self.ui.write_log("SYS: Could not restore the conversation — starting fresh.")
                    self._resume_handle = None
                    agent_session.clear_handle()
                    self._conn_backoff = 0
                    continue

                err_str = str(e)
                if isinstance(e, TimeoutError):
                    self.ui.write_log(
                        "NET: Live connection setup timed out — retrying."
                    )
                print(f"[JARVIS] Error ({type(e).__name__}): {e}")
                traceback.print_exc()

                # Out of quota, or this model is not available to this key —
                # step down the ladder and reconnect straight away. This is the
                # difference between "JARVIS is quieter today" and "JARVIS does
                # not start today": one model means one daily limit, and the
                # limit always arrives mid-conversation.
                if _gemini.note_live_failure(live_model, err_str):
                    nxt = _gemini.live_model()
                    self.ui.write_log(
                        f"SYS: Switching to {nxt.split('/')[-1]} — the previous "
                        f"model is out of quota."
                        if nxt != live_model else
                        "SYS: Every live model is rate-limited — retrying.")
                    self._conn_backoff = 0 if nxt != live_model else 15
                    if nxt == live_model:
                        await asyncio.sleep(self._conn_backoff)
                    continue

                # Turn-taking / media / thinking knobs rejected by the server
                # (preview API drift) — drop them first, because they are the
                # newest fields and the cheapest to lose. Proactive audio is
                # tried again on the next pass if the error persists.
                if getattr(self, "_transcription_hints", False) and (
                    "transcription" in err_str.lower()
                    or "language_code" in err_str.lower()
                    or "custom_vocabulary" in err_str.lower()
                    or "INVALID_ARGUMENT" in err_str
                    or "Unknown name" in err_str
                ):
                    self._transcription_hints = False
                    self.ui.write_log(
                        "SYS: Transcription language hints rejected — "
                        "reconnecting without them.")
                    continue

                if self._tuned_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                    or "realtime_input" in err_str.lower()
                    or "media_resolution" in err_str.lower()
                    or "thinking" in err_str.lower()
                ):
                    self._tuned_live = False
                    print("[JARVIS] Live tuning rejected — reconnecting without it.")
                    continue

                # Proactive audio rejected by the server (preview API drift) —
                # drop it and reconnect with the plain config.
                if self._enhanced_live and (
                    "INVALID_ARGUMENT" in err_str
                    or "proactiv" in err_str.lower()
                    or "Unknown name" in err_str
                    or "unexpected keyword" in err_str
                ):
                    self._enhanced_live = False
                    self.ui.write_log(
                        "SYS: Proactive audio unavailable — reconnecting without it."
                    )
                    continue

                # Session closed by server (timeout / policy). 1008 is expected
                # once the Live API session reaches its max duration (~15 min).
                # Keep the resume handle so context survives — if the server
                # rejects the handle on reconnect, the _resumed_with branch
                # above drops it and the next attempt starts clean.
                if "1008" in err_str or "operation was aborted" in err_str.lower():
                    self._conn_backoff = 0
                    if "inactiv" in err_str.lower():
                        self.ui.write_log(
                            "SYS: Live session closed after inactivity — reconnecting."
                        )
                        print("[JARVIS] 1008 inactivity — attempting resume.")
                        await asyncio.sleep(3)
                    else:
                        self.ui.write_log("SYS: Session expired — resuming.")
                        print("[JARVIS] 1008 session expiry — attempting resume.")
                    continue

                # Invalid API key — stop hammering the API, prompt re-configuration
                if "API key not valid" in err_str or "1007" in err_str:
                    self.ui.write_log("ERR: API key invalid — please re-enter your key.")
                    self.ui.set_state("SLEEPING")
                    self.ui.prompt_reconfig()
                    while not self.ui._win._ready:
                        await asyncio.sleep(1)
                    print("[JARVIS] New API key saved — reconnecting...")
                    _conn_backoff = 3
                    continue

                # Network / timeout errors — log clearly and back off
                is_net_err = any(k in err_str for k in (
                    "TimeoutError", "timed out", "getaddrinfo", "CancelledError",
                    "ConnectionRefusedError", "OSError", "Cannot connect",
                ))
                if is_net_err:
                    _conn_backoff = min(getattr(self, "_conn_backoff", 3) * 2, 60)
                    self._conn_backoff = _conn_backoff
                    self.ui.write_log(
                        f"NET: Connection failed — retrying in {_conn_backoff}s. "
                        "(a VPN may be required)"
                    )
                else:
                    self._conn_backoff = 3
            finally:
                self.session = None
                # Only save if there was a real conversation (≥3 turns)
                if len(self._session_log) >= 3:
                    asyncio.create_task(self._save_session_summary())

            self.set_speaking(False)
            self.ui.set_state("SLEEPING")

            if self._dashboard:
                await self._dashboard.broadcast({"type": "status", "state": "sleeping"})

            delay = getattr(self, "_conn_backoff", 3)
            print(f"[JARVIS] Reconnecting in {delay}s...")
            await asyncio.sleep(delay)

def main():
    ui = JarvisUI("face.png")

    def runner():
        ui.wait_for_api_key()
        jarvis = JarvisLive(ui)
        try:
            asyncio.run(jarvis.run())
        except KeyboardInterrupt:
            print("\n🔴 Shutting down...")

    threading.Thread(target=runner, daemon=True).start()
    ui.root.mainloop()

if __name__ == "__main__":
    main()
