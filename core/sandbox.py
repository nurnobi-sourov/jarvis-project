"""Runs code Jarvis wrote for a task where it cannot hurt the computer.

Enforced by the operating system, not by reading the code:
  1. It can only write inside its own work folder, and not replace that folder.
  2. It normally sees nothing of the owner's: the work folder and Python itself.
  3. Documents only on request (`documents`), and then never with the internet.
     Keys, dotfiles, ~/Library and Jarvis's own data stay closed even then.
What Jarvis itself writes for a task (script, results, state) lies in a control
folder the code can read but not change, so it cannot redirect those writes.

macOS uses sandbox-exec, Linux bubblewrap. Where neither exists (Windows) run()
says so and the caller has to ask the owner first.
"""
from __future__ import annotations

import functools
import os
import shutil
import signal
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

HOME = Path.home()
PROJECT = Path(__file__).resolve().parent.parent
OUT_CAP = 12_000


@dataclass
class Ran:
    code: int
    out: str
    err: str = ""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.code == 0 and not self.timed_out

    def __str__(self) -> str:
        head = "TIMED OUT" if self.timed_out else f"exit code {self.code}"
        body = (self.out + ("\n[stderr]\n" + self.err if self.err.strip() else "")).strip()
        return f"{head}\n{body or '(no output)'}"


def _q(p) -> str:
    return '"' + str(p).replace("\\", "\\\\").replace('"', '\\"') + '"'


def private(path) -> bool:
    """Never shown to code or model: dotfiles, ~/Library, Jarvis's own folder
    (its keys, memory and program)."""
    p = Path(path).resolve()
    home, project = HOME.resolve(), PROJECT.resolve()
    if project == p or project in p.parents:
        return True
    if home in p.parents:
        first = p.relative_to(home).parts[0].lower()
        return first.startswith(".") or first in ("library", "appdata")
    return False


def control(work: Path) -> Path:
    """Where Jarvis keeps its own files about a task."""
    d = Path(work).parent / ".jarvis" / Path(work).name
    d.mkdir(parents=True, exist_ok=True)
    return d


_known: dict[str, tuple[int, int]] = {}


def _same_folder(work: Path) -> str:
    """Why this folder may not be used, or ''. Code that swapped its folder for a
    link would otherwise choose what the next run may write."""
    if work.is_symlink() or work.resolve() != work or not work.is_dir():
        return "the work folder was replaced; this task is closed"
    now = work.stat()
    if _known.setdefault(str(work), (now.st_dev, now.st_ino)) != (now.st_dev, now.st_ino):
        return "the work folder was replaced; this task is closed"
    return ""


def _runtime() -> set[str]:
    return {str(Path(p).resolve()) for p in (sys.prefix, sys.base_prefix)}


def mac_profile(work: Path, internet: bool, documents: bool) -> str:
    """Everything that could reach outside goes through a Mach service (opening
    apps, scripting them, the keychain), a socket or a file write; all three are
    closed first and only what plain computing needs is opened again."""
    home, own = HOME.resolve(), control(work)
    rules = [
        "(version 1)", "(allow default)",
        "(deny file-write*)", "(deny mach-lookup)", "(deny appleevent-send)",
        "(deny network*)", "(deny process-info* (target others))",
        "(deny signal (target others))",
        "(allow mach-lookup (global-name \"com.apple.system.logger\")"
        " (global-name \"com.apple.system.notification_center\")"
        " (global-name \"com.apple.system.opendirectoryd.libinfo\")"
        " (global-name \"com.apple.fonts\"))",
    ]
    if documents:
        rules += [f"(deny file-read* (regex #\"^{_rx(home)}/\\.\"))",
                  f"(deny file-read* (subpath {_q(home / 'Library')}))"]
    else:
        rules += [f"(deny file-read-data (subpath {_q(home)}) (subpath \"/Volumes\"))"]
    rules += [f"(deny file-read* (subpath {_q(PROJECT.resolve())}))",
              "(deny file-read-data (subpath \"/private/tmp\")"
              " (subpath \"/private/var/folders\"))"]
    rules += [f"(allow file-read* file-read-data (subpath {_q(p)}))" for p in _runtime()]
    if internet:
        rules += [
            "(allow network-outbound (remote tcp \"*:80\") (remote tcp \"*:443\")"
            " (remote udp \"*:53\")"
            " (remote unix-socket (path-literal \"/private/var/run/mDNSResponder\")))",
            "(deny network-outbound (remote ip \"localhost:*\"))",
            "(allow mach-lookup (global-name \"com.apple.dnssd.service\")"
            " (global-name \"com.apple.trustd.agent\") (global-name \"com.apple.trustd\")"
            " (global-name \"com.apple.SystemConfiguration.configd\"))"]
    rules += [f"(allow file-read* file-read-data (subpath {_q(own)}))",
              f"(allow file-read* file-read-data file-write* (subpath {_q(work)}))",
              f"(deny file-write* (literal {_q(work)}))",
              "(allow file-write* (literal \"/dev/null\") (literal \"/dev/tty\")"
              " (literal \"/dev/dtracehelper\"))"]
    return "\n".join(rules)


def _rx(path) -> str:
    import re
    return re.escape(str(path)).replace('"', '\\"')


def linux_args(work: Path, internet: bool, documents: bool) -> list[str]:
    own = control(work)
    args = ["bwrap", "--die-with-parent", "--unshare-all", "--new-session",
            "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", "/tmp", "--tmpfs", "/run"]
    if documents:
        closed = [p for p in HOME.iterdir() if p.name.startswith(".")]
        for p in closed:
            args += ["--tmpfs", str(p)] if p.is_dir() and not p.is_symlink() else \
                ["--ro-bind", "/dev/null", str(p)] if p.is_file() else []
    else:
        args += ["--tmpfs", str(HOME)]
        for p in ("/mnt", "/media"):
            if Path(p).is_dir():
                args += ["--tmpfs", p]
    if PROJECT.is_dir() and (documents or HOME not in PROJECT.parents):
        args += ["--tmpfs", str(PROJECT)]
    for p in _runtime():
        if HOME in Path(p).parents or PROJECT in Path(p).parents:
            args += ["--ro-bind", p, p]
    if internet:
        args += ["--share-net"]
        resolv = Path("/etc/resolv.conf").resolve()
        if str(resolv).startswith("/run") and resolv.exists():
            args += ["--ro-bind", str(resolv), str(resolv)]
    return args + ["--ro-bind", str(own), str(own), "--bind", str(work), str(work),
                   "--chdir", str(work)]


def available() -> bool:
    if sys.platform == "darwin":
        return os.path.exists("/usr/bin/sandbox-exec")
    return sys.platform.startswith("linux") and _bwrap_works()


@functools.lru_cache(maxsize=1)
def _bwrap_works() -> bool:
    """Installed is not enough: some systems forbid it to ordinary users."""
    try:
        return subprocess.run(["bwrap", "--ro-bind", "/", "/", "--unshare-all", "true"],
                              capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def environment(work: Path) -> dict:
    """A clean one: API keys and tokens live in environment variables."""
    keep = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL", "SystemRoot", "PATHEXT",
                                       "COMSPEC") if k in os.environ}
    certs = control(work) / "certs.pem"      # the system's own are out of reach inside
    if not certs.exists():
        try:
            import certifi
            shutil.copyfile(certifi.where(), certs)
        except (ImportError, OSError):
            pass
    if certs.exists():
        keep |= {k: str(certs) for k in ("SSL_CERT_FILE", "CURL_CA_BUNDLE",
                                         "REQUESTS_CA_BUNDLE", "GIT_SSL_CAINFO")}
    return {**keep, "HOME": str(work), "TMPDIR": str(work), "TEMP": str(work),
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1",
            "PYTHONIOENCODING": "utf-8", "MPLBACKEND": "Agg",
            # The work folder is where installed packages go and are found.
            "PIP_TARGET": str(work / ".pkgs"), "PIP_NO_CACHE_DIR": "1",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "PYTHONPATH": os.pathsep.join((str(work), str(work / ".pkgs")))}


def make(work: Path) -> Path:
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    work = work.resolve()
    _same_folder(work)
    return work


def run(argv: list[str], work: Path, internet: bool = False, timeout: float = 120,
        confined: bool = True, documents: bool = False, stdin: bytes = b"") -> Ran:
    """`confined=False` is only for a command the owner has just approved."""
    work = Path(work)
    if str(work) not in _known:
        work = make(work)
    problem = _same_folder(work)
    if problem:
        return Ran(126, "", problem)
    if internet and documents:
        return Ran(126, "", "documents and internet cannot be used in one step")
    if confined:
        if not available():
            return Ran(126, "", "no sandbox on this system")
        argv = (["/usr/bin/sandbox-exec", "-p", mac_profile(work, internet, documents)]
                if sys.platform == "darwin" else linux_args(work, internet, documents)) + argv
    group = {"start_new_session": True} if os.name == "posix" else {}
    try:
        p = subprocess.Popen(argv, cwd=work, env=environment(work) if confined else None,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, **group)
    except OSError as e:
        return Ran(127, "", str(e))
    late = False
    try:
        out, err = p.communicate(stdin, timeout=max(1.0, min(timeout, 900.0)))
    except subprocess.TimeoutExpired:
        late = True
        if os.name == "posix":
            os.killpg(p.pid, signal.SIGKILL)     # children too
        else:
            # The children keep the pipes open, so they have to go as well.
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        try:
            out, err = p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            p.kill()
            out, err = b"", b"it did not end and was left behind"

    def cut(b: bytes) -> str:
        t = b.decode("utf-8", "replace")
        return t if len(t) <= OUT_CAP else t[:OUT_CAP // 2] + "\n[...]\n" + t[-OUT_CAP // 2:]
    return Ran(p.returncode, cut(out), cut(err), late)


def python(code: str, work: Path, internet: bool = False, timeout: float = 120,
           documents: bool = False) -> Ran:
    work = Path(work) if str(work) in _known else make(work)
    script = control(work) / "script.py"
    script.write_text(code, encoding="utf-8")
    own = work / ".venv" / "bin" / "python"
    return run([str(own) if own.exists() else sys.executable, str(script)], work, internet,
               timeout, documents=documents)


def write(work: Path, name: str, data: bytes) -> Ran:
    """Write inside the work folder from inside the sandbox, so that a link left
    there by earlier code leads nowhere."""
    code = ("import os,sys\np=sys.argv[1]\nos.makedirs(os.path.dirname(p) or '.',exist_ok=True)"
            "\nopen(p,'wb').write(sys.stdin.buffer.read())")
    return run([sys.executable, "-c", code, name], work, timeout=30, stdin=data)
