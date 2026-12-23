"""Single source of truth for Jarvis build version.

RULE (user standing order 2026-12-23): EVERY update round bumps
JARVIS_VERSION to a new number. It is shown in the window title,
header badge, footer, and the startup panel line, so the user can
verify a pull actually took effect before testing. Never reuse a
version number for a different build.
"""
JARVIS_VERSION = "2026.12.23.6"
BUILD_NAME = "27-bag hearing pin + named 70/30 split + apology-loop guard"
CAPABILITIES = ("intent, notify, autonomous, relevance-guard, "
                "context-layers, model-router, api-keys-settings, "
                "tab-transfer, any-percent resize, self-diagnose, "
                "bn-transcription-pin, named-split, verified-new-tab")
