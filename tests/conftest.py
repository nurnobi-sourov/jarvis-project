"""Tests keep their hands off the owner's reminders, undo list and background jobs."""
import os
import tempfile

os.environ["JARVIS_HOME"] = tempfile.mkdtemp(prefix="jarvis-test-")

# No test may ever reach the browser the owner is using: see core.web.link.sealed.
os.environ["JARVIS_BROWSER_HOME"] = tempfile.mkdtemp(prefix="jarvis-test-web-")
os.environ["JARVIS_BROWSER_HEADLESS"] = "1"
