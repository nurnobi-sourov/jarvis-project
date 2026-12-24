"""One lasting connection to a browser.

Three ways in, best first:

* the owner's own running browser, once they have switched on "Allow remote
  debugging" at chrome://inspect/#remote-debugging. The browser writes its port
  and a secret path to DevToolsActivePort. It asks the owner on every new
  connection, so one connection is opened, kept, and never retried by itself.
* Jarvis's own browser: the same program with a separate profile in
  ~/.jarvis_profiles. Sign-ins made there stay. It is an ordinary process, so it
  outlives Jarvis and the next start picks it up again.
* Since version 136 Chrome ignores a debugging port on the owner's normal
  profile, so closing and reopening their browser is neither needed nor done.

Everything talks to Playwright from one thread with one event loop.
"""
from __future__ import annotations

import asyncio
import atexit
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

OS = platform.system()
HOME = Path.home()
TOGGLE = "chrome://inspect/#remote-debugging"
NEED = (1, 60)

_LOCAL = Path(os.environ.get("LOCALAPPDATA") or HOME / "AppData" / "Local")
_ROAMING = Path(os.environ.get("APPDATA") or HOME / "AppData" / "Roaming")
_MACDATA = HOME / "Library" / "Application Support"
_CONF = Path(os.environ.get("XDG_CONFIG_HOME") or HOME / ".config")
_PF = [Path(p) for p in (os.environ.get("PROGRAMFILES"), os.environ.get("PROGRAMFILES(X86)"),
                         str(_LOCAL)) if p]

# name: (mac app, mac data, windows exe, windows data, linux commands, linux data)
_KNOWN = {
    "chrome": ("Google Chrome", "Google/Chrome", "Google/Chrome/Application/chrome.exe",
               _LOCAL / "Google/Chrome/User Data",
               ("google-chrome", "google-chrome-stable"), "google-chrome"),
    "edge": ("Microsoft Edge", "Microsoft Edge", "Microsoft/Edge/Application/msedge.exe",
             _LOCAL / "Microsoft/Edge/User Data",
             ("microsoft-edge", "microsoft-edge-stable"), "microsoft-edge"),
    "brave": ("Brave Browser", "BraveSoftware/Brave-Browser",
              "BraveSoftware/Brave-Browser/Application/brave.exe",
              _LOCAL / "BraveSoftware/Brave-Browser/User Data",
              ("brave-browser", "brave"), "BraveSoftware/Brave-Browser"),
    "vivaldi": ("Vivaldi", "Vivaldi", "Vivaldi/Application/vivaldi.exe",
                _LOCAL / "Vivaldi/User Data", ("vivaldi", "vivaldi-stable"), "vivaldi"),
    "opera": ("Opera", "com.operasoftware.Opera", "Programs/Opera/opera.exe",
              _ROAMING / "Opera Software/Opera Stable", ("opera",), "opera"),
    "chromium": ("Chromium", "Chromium", "Chromium/Application/chrome.exe",
                 _LOCAL / "Chromium/User Data", ("chromium", "chromium-browser"), "chromium"),
}
_ORDER = ("chrome", "edge", "brave", "chromium", "vivaldi", "opera")


class NoBrowser(RuntimeError):
    """Why no browser can be driven, in words for the owner."""


def owner_dir(name: str) -> Path:
    row = _KNOWN[name]
    return _MACDATA / row[1] if OS == "Darwin" else Path(row[3]) if OS == "Windows" \
        else _CONF / row[5]


def own_dir(name: str) -> Path:
    root = os.environ.get("JARVIS_BROWSER_HOME") or HOME / ".jarvis_profiles"
    return Path(root) / name


def find_exe(name: str) -> str:
    row = _KNOWN[name]
    if OS == "Darwin":
        for root in (Path("/Applications"), HOME / "Applications"):
            path = root / f"{row[0]}.app" / "Contents" / "MacOS" / row[0]
            if path.exists():
                return str(path)
        return ""
    if OS == "Windows":
        return next((str(p / row[2]) for p in _PF if (p / row[2]).exists()), "")
    return next((p for p in map(shutil.which, row[4]) if p), "")


def pick(name: str = "") -> str:
    """The browser asked for, or the first Chromium-type one installed."""
    name = (name or "").lower().strip().replace("google ", "").replace("microsoft ", "")
    if name in _KNOWN and (find_exe(name) or owner_dir(name).exists()):
        return name
    return next((n for n in _ORDER if find_exe(n)), "")


def _listening(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def endpoint(folder: Path) -> str:
    """The websocket address a browser left in its profile folder. The file
    outlives the browser, so the port must answer too. Nothing is sent."""
    try:
        port, path = (folder / "DevToolsActivePort").read_text().split()[:2]
        port = int(port)
    except (OSError, ValueError):
        return ""
    return f"ws://127.0.0.1:{port}{path}" if path.startswith("/devtools/") and \
        _listening(port) else ""


def sealed() -> bool:
    """Tests run with their own profile folder. Then the owner's browser is out
    of bounds for every way in, whatever a model decides."""
    return bool(os.environ.get("JARVIS_BROWSER_HOME") or os.environ.get("JARVIS_BROWSER_HEADLESS"))


def owner_ready(name: str = "") -> bool:
    """Can the owner's running browser be joined (they still get asked)?"""
    if sealed():
        return False
    name = pick(name)
    return bool(name) and time.monotonic() > _declined.get(name, 0) and \
        bool(endpoint(owner_dir(name)))


def engine_problem() -> str:
    """'' when the installed Playwright can do the work."""
    try:
        from importlib.metadata import version
        have = tuple(int(x) for x in version("playwright").split(".")[:2])
    except Exception:
        return "the Playwright package is missing: pip install -r requirements.txt"
    if have < NEED:
        return (f"Playwright {have[0]}.{have[1]} is too old, {NEED[0]}.{NEED[1]} or newer is "
                "needed: pip install -r requirements.txt")
    return ""


def _answers(address: str) -> bool:
    """Is it really that browser? After a crash the file stays, and its port
    may by now belong to another program."""
    import json
    import urllib.request
    at = address.removeprefix("ws://").split("/", 1)
    try:
        ask = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with ask.open(f"http://{at[0]}/json/version", timeout=3) as got:
            return str(json.loads(got.read(20_000)).get("webSocketDebuggerUrl", "")).endswith("/" + at[1])
    except Exception:
        return False


def start_own(name: str = "", headless: bool | None = None) -> str:
    """Start (or find) Jarvis's own browser and return its address."""
    name = pick(name) or "chromium"
    folder = own_dir(name)
    found = endpoint(folder)
    if found and _answers(found):
        return found
    exe = find_exe(name) or _bundled()
    if not exe:
        raise NoBrowser("no Chromium-type browser is installed (Chrome, Edge, Brave, ...)")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "DevToolsActivePort").unlink(missing_ok=True)
    if headless is None:
        headless = os.environ.get("JARVIS_BROWSER_HEADLESS") == "1"
    args = [exe, f"--user-data-dir={folder}", "--remote-debugging-port=0", "--no-first-run",
            "--no-default-browser-check", "--hide-crash-restore-bubble"]
    if headless:
        args.append("--headless=new")
    detach = {"creationflags": 0x00000008 | 0x00000200} if OS == "Windows" else \
        {"start_new_session": True}
    proc = subprocess.Popen(args + ["about:blank"], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **detach)
    _started[name] = proc
    until = time.monotonic() + 25
    while time.monotonic() < until:
        found = endpoint(folder)
        if found:
            return found
        time.sleep(0.15)
    raise NoBrowser(f"my own {name} window did not open a control port. If a {name} window with "
                    f"the profile {folder} is open, close it once and try again")


def _bundled() -> str:
    try:
        async def path():
            return (await _playwright()).chromium.executable_path
        exe = call(path(), 30)
        return exe if Path(exe).exists() else ""
    except Exception:
        return ""


# ── The one thread that talks to browsers ───────────────────────────────────

_guard = threading.RLock()
_loop: asyncio.AbstractEventLoop | None = None
_pw = None
_links: dict[str, "Link"] = {}
_declined: dict[str, float] = {}
_started: dict[str, subprocess.Popen] = {}


def loop() -> asyncio.AbstractEventLoop:
    global _loop
    with _guard:
        if _loop is None or _loop.is_closed():
            _loop = asyncio.new_event_loop()
            threading.Thread(target=_loop.run_forever, daemon=True, name="jarvis-web").start()
        return _loop


def call(coro, timeout: float = 60.0):
    """Run a coroutine on the browser thread and wait for it."""
    future = asyncio.run_coroutine_threadsafe(coro, loop())
    try:
        return future.result(timeout)
    except TimeoutError:
        future.cancel()
        raise


async def _playwright():
    global _pw
    if _pw is None:
        from playwright.async_api import async_playwright
        _pw = await async_playwright().start()
    return _pw


class Link:
    def __init__(self, name: str, kind: str):
        self.name, self.kind = name, kind        # kind: "owner" or "own"
        self.browser = self.context = None
        self.holding: list = []                  # finished tasks whose pages may still try to send
        self.files: list[dict] = []              # downloads: name, state, path

    @property
    def alive(self) -> bool:
        return self.browser is not None and self.browser.is_connected()

    async def join(self, url: str, timeout: float) -> None:
        pw = await _playwright()
        self.browser = await pw.chromium.connect_over_cdp(
            url, timeout=timeout * 1000, no_defaults=True, is_local=True)
        self.context = self.browser.contexts[0] if self.browser.contexts else \
            await self.browser.new_context()
        try:
            await self._watch_downloads()
        except Exception as e:
            print(f"[Web] downloads cannot be watched: {e}")

    async def _watch_downloads(self) -> None:
        cdp = await self.browser.new_browser_cdp_session()
        seen: dict[str, dict] = {}

        def begin(e):
            seen[e["guid"]] = {"name": e.get("suggestedFilename", ""), "state": "inProgress",
                               "path": "", "url": e.get("url", "")}
            self.files.append(seen[e["guid"]])

        def progress(e):
            item = seen.get(e["guid"])
            if item:
                item["state"] = e.get("state", "")
                item["path"] = e.get("filePath") or item["path"]
        cdp.on("Browser.downloadWillBegin", begin)
        cdp.on("Browser.downloadProgress", progress)
        # The owner's download settings are theirs; only the events are wanted.
        how = {"behavior": "default"}
        if self.kind == "own":
            target = Path(os.environ.get("JARVIS_DOWNLOADS") or HOME / "Downloads")
            target.mkdir(parents=True, exist_ok=True)
            how = {"behavior": "allow", "downloadPath": str(target)}
        await cdp.send("Browser.setDownloadBehavior", {**how, "eventsEnabled": True})


def current(name: str = "") -> Link | None:
    """A connection that is already open."""
    with _guard:
        for key in ([pick(name)] if name else list(_links)):
            link = _links.get(key)
            if link and link.alive:
                return link
    return None


def join(name: str = "", kind: str = "auto", say=lambda _t: None) -> Link:
    """`kind`: "owner" their running browser, "own" Jarvis's, "auto" the best there is."""
    problem = engine_problem()
    if problem:
        raise NoBrowser(problem)
    name = pick(name) or "chromium"
    with _guard:
        have = _links.get(name)
        if have and have.alive and kind in ("auto", have.kind):
            return have
        if kind == "owner" and sealed():
            raise NoBrowser("the owner's browser is out of bounds in a test")
        if kind == "owner" or kind == "auto" and owner_ready(name):
            url = endpoint(owner_dir(name)) if name in _KNOWN else ""
            if url:
                say(f"{name.title()} is asking you to allow the connection: press Allow")
                link = Link(name, "owner")
                try:
                    call(link.join(url, 90), 100)
                    _links[name] = link
                    return link
                except Exception as e:
                    # Never retried by itself: each try puts a question on screen.
                    _declined[name] = time.monotonic() + 600
                    if kind == "owner":
                        raise NoBrowser(f"{name} did not let me in ({str(e)[:120]})") from e
            elif kind == "owner":
                raise NoBrowser(how_to_share(name))
        link = Link(name, "own")
        try:
            call(link.join(start_own(name), 30), 40)
        except NoBrowser:
            raise
        except Exception as e:
            raise NoBrowser(f"could not connect to my own {name}: {str(e)[:160]}") from e
        _links[name] = link
        return link


def allow_again(name: str = "") -> None:
    """The owner asked for their own browser, so the question may come again."""
    _declined.pop(pick(name), None)


def how_to_share(name: str = "chrome") -> str:
    return (f"to work inside your own {name} window, open {TOGGLE} in it once, switch on "
            "\"Allow remote debugging for this browser instance\", and press Allow when it asks")


@atexit.register
def _last() -> None:
    """Without Jarvis nothing is held back any more, so such pages go first."""
    for link in list(_links.values()):
        if link.kind == "own" and link.holding and link.alive:
            stop_own(link.name)


def stop_own(name: str = "") -> bool:
    """Close Jarvis's own browser. The owner's is never closed from here."""
    with _guard:
        link = _links.get(pick(name) or "chromium")
        if not link or link.kind != "own":
            return False
        _links.pop(link.name, None)

    async def end():
        cdp = await link.browser.new_browser_cdp_session()
        await cdp.send("Browser.close")
    try:
        call(end(), 10)
    except Exception:
        pass
    proc = _started.pop(link.name, None)
    if proc:
        try:
            proc.wait(8)
        except subprocess.TimeoutExpired:
            proc.terminate()
    return True
