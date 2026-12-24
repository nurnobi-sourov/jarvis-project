"""Single source of truth for Jarvis build version.

RULE (user standing order 2026-12-23): EVERY update round bumps
JARVIS_VERSION to a new number. It is shown in the window title,
header badge, footer, and the startup panel line, so the user can
verify a pull actually took effect before testing. Never reuse a
version number for a different build.
"""
JARVIS_VERSION = "2026.12.24.5"
BUILD_NAME = ("freefall execution layer: instant commands, grammar, "
              "streaming dispatch, decider, latency clocks, compact prompt")
CAPABILITIES = ("intent, notify, autonomous, relevance-guard, "
                "context-layers, model-router, api-keys-settings, "
                "tab-transfer, any-percent resize, self-diagnose, "
                "bn-transcription-pin, named-split, verified-new-tab, "
                "profile-identity-verify, did-b-guard, "
                "verify-before-claim, honest-repair, tone-guard, "
                "pc-info, pc-control, pc-operator, second-cursor, "
                "phone-control, phone-hidden-screen, solver, code-sandbox, "
                "conversation-archive, fact-learning, "
                "web-operator, approval-gate-wired, guard-budget, "
                "negation-safe-fast-path, voice-tool-filter, "
                "freefall-instant, command-grammar, streaming-dispatch, "
                "decider-split, latency-clocks, compact-voice-prompt")
