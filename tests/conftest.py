"""Tests keep their hands off the owner's reminders, undo list and background jobs."""
import os
import tempfile

os.environ["JARVIS_HOME"] = tempfile.mkdtemp(prefix="jarvis-test-")
