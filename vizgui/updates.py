"""Daily check for a newer VizGui release on GitHub.

One unauthenticated request for the latest release's public details, at most
once a day; nothing about the user is sent beyond a "VizGui/<version>"
User-Agent. Desktops can turn it off in Settings → About; a headless server
with "updates": {"check": false} in config.json. The last answer is kept in
the cache folder so restarts don't ask again.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request

from . import __version__
from . import platforms
from .paths import LOG_DIR, log

RELEASES_URL = "https://api.github.com/repos/jm12460/VizGui/releases/latest"
RELEASES_PAGE = "https://github.com/jm12460/VizGui/releases"
REPO_URL = "https://github.com/jm12460/VizGui.git"
RELEASE_BRANCH = "stable"        # always the newest release (release.yml moves it)
STATE_PATH = os.path.join(LOG_DIR, "update-check.json")
INTERVAL = 24 * 3600


def parse_version(text):
    """'v0.6.0' -> (0, 6, 0); None for anything else (pre-releases included)."""
    match = re.fullmatch(r"v?(\d+)\.(\d+)(?:\.(\d+))?", str(text or "").strip())
    if not match:
        return None
    try:
        return tuple(int(part or 0) for part in match.groups())
    except ValueError:                        # more digits than Python converts
        return None


def is_newer(release, current):
    """Whether final release ``release`` should be offered to an install at
    ``current``. A pre-release (0.10.0b1, 0.9.1.dev16) comes before the final
    release of its own version. False if either can't be understood, or if
    ``release`` is itself a pre-release."""
    theirs, mine = parse_version(release), parse_version(current)
    if theirs is None:
        return False
    if mine is not None:
        return theirs > mine
    pre = re.fullmatch(r"(\S+?)(?:(?:a|b|rc)\d+(?:\.dev\d+)?|\.dev\d+)",
                       str(current or "").strip())
    base = parse_version(pre.group(1)) if pre else None
    return base is not None and theirs >= base


def _load(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".update-", dir=os.path.dirname(path))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, path)
    except OSError:
        pass


def _fetch(timeout=6):
    request = urllib.request.Request(RELEASES_URL, headers={
        "User-Agent": f"VizGui/{__version__}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.load(response)
    if not isinstance(data, dict) or data.get("draft") or data.get("prerelease"):
        return None
    url = data.get("html_url")
    if not isinstance(url, str) or not url.startswith("https://github.com/"):
        url = RELEASES_PAGE
    return {"version": str(data.get("tag_name", "")).lstrip("v"), "url": url}


def latest(fetch=None, now=None, path=None, current=__version__):
    """The newer release as {"version", "url"}, or None. Asks GitHub at most
    once per INTERVAL; network errors just mean "no news"."""
    path = path or STATE_PATH
    now = time.time() if now is None else now
    state = _load(path)
    checked = state.get("checked")
    if not isinstance(checked, (int, float)) or not 0 <= now - checked < INTERVAL:
        try:
            found = (fetch or _fetch)()
        except Exception as exc:              # offline, rate-limited, …
            log.info("update check failed: %s", exc)
            found = None
            # Retry in an hour rather than a day.
            state["checked"] = now - INTERVAL + 3600
        else:
            state["checked"] = now
            if found is not None:
                state["latest"] = found
        _save(path, state)
    found = state.get("latest")
    if not isinstance(found, dict):
        return None
    if not is_newer(found.get("version"), current):
        return None
    return {"version": str(found["version"]), "url": str(found.get("url") or RELEASES_PAGE)}


def _package_root(module_file=None):
    """The folder that contains the vizgui package."""
    return os.path.dirname(os.path.dirname(os.path.abspath(module_file or __file__)))


def install_kind(module_file=None):
    """How this copy was installed: "git" (a clone), "pipx", "flatpak",
    "installer" (Windows), "package" (system package) or "other"."""
    from . import sandbox
    if sandbox.in_flatpak():
        return "flatpak"
    if getattr(sys, "frozen", False):
        return "installer"          # the Windows installer (PyInstaller build)
    here = _package_root(module_file)
    if os.path.exists(os.path.join(here, ".git")):
        return "git"
    if "pipx" in sys.prefix.split(os.sep):
        return "pipx"
    if here.startswith(("/usr/", "/opt/")):
        return "package"
    return "other"


def can_update_itself(module_file=None):
    return install_kind(module_file) in ("git", "pipx")


def how_to_update(module_file=None):
    """One line on how to update this installation by hand."""
    kind = install_kind(module_file)
    if kind == "git":
        return (f"Run `git pull --ff-only origin {RELEASE_BRANCH}` in {_package_root(module_file)}, "
                "then restart VizGui.")
    if kind == "pipx":
        return f"Run `{' '.join(_pipx_command())}`, then restart VizGui."
    if kind == "installer":
        return "Download and run the new installer from the release page."
    if kind == "flatpak":
        return "Update it with `flatpak update` or your software center."
    if kind == "package":
        return "Update it with your package manager (on Arch: the vizgui AUR package)."
    return "Download it from the release page."


def _git(here, *args, run=subprocess.run, timeout=30):
    return run(["git", "-C", here, *args], capture_output=True, text=True,
               timeout=timeout, stdin=subprocess.DEVNULL, **platforms.no_window())


def _release_source(here, upstream, run=subprocess.run):
    """What a clone pulls from: the release branch, or for a fork without one
    whatever the clone follows (no arguments)."""
    remote = upstream.partition("/")[0]
    found = _git(here, "ls-remote", "--exit-code", "--heads", remote, RELEASE_BRANCH, run=run)
    return [] if found.returncode == 2 else [remote, RELEASE_BRANCH]    # 2: no such branch


def _pipx_command():
    """The pipx command that updates this copy. One installed without naming a
    branch would get ``main``'s newest commit, so it's moved to the releases."""
    try:
        with open(os.path.join(sys.prefix, "pipx_metadata.json"), encoding="utf-8") as f:
            source = str(json.load(f)["main_package"]["package_or_url"])
    except (OSError, ValueError, KeyError, TypeError):
        source = ""
    if source.endswith(REPO_URL):
        return ["pipx", "install", "--force", f"{source}@{RELEASE_BRANCH}"]
    return ["pipx", "upgrade", "vizgui"]


def _starts(here, run=subprocess.run):
    """The updated code imports (catches e.g. a new dependency not installed)."""
    out = run([sys.executable, "-c", "import vizgui.app, vizgui.server"], cwd=here,
              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL,
              **platforms.no_window())
    if out.returncode == 0:
        return None
    lines = (out.stderr or out.stdout or "").strip().splitlines()
    return lines[-1] if lines else "it would not start"


def apply_update(module_file=None, run=subprocess.run):
    """Update this installation in place to the newest release. Returns
    {"ok", "changed", "message"}.
    A clone is only fast-forwarded when it has no local changes, and is put
    back exactly as it was if the new code would not start."""
    here = _package_root(module_file)
    kind = install_kind(module_file)
    try:
        if kind == "git":
            dirty = _git(here, "status", "--porcelain", "--untracked-files=no", run=run)
            if dirty.returncode != 0:
                return {"ok": False, "changed": False,
                        "message": "Could not check the VizGui folder with git."}
            if dirty.stdout.strip():
                return {"ok": False, "changed": False, "message": (
                    f"{here} has changes of its own, so it was left alone. "
                    "Commit or undo them, then update.")}
            upstream = _git(here, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}",
                            run=run)
            if upstream.returncode != 0:
                return {"ok": False, "changed": False, "message": (
                    f"{here} isn't on a branch that follows GitHub, so it was left alone.")}
            before = _git(here, "rev-parse", "HEAD", run=run).stdout.strip()
            pulled = _git(here, "pull", "--ff-only", "--quiet",
                          *_release_source(here, upstream.stdout.strip(), run=run),
                          run=run, timeout=180)
            if pulled.returncode != 0:
                detail = (pulled.stderr or pulled.stdout or "").strip().splitlines()
                return {"ok": False, "changed": False, "message": (
                    "Could not download the update"
                    + (f": {detail[-1]}" if detail else "."))}
            after = _git(here, "rev-parse", "HEAD", run=run).stdout.strip()
            if after == before:
                return {"ok": True, "changed": False, "message": "Already up to date."}
            problem = _starts(here, run=run)
            if problem:
                _git(here, "reset", "--hard", "--quiet", before, run=run)
                return {"ok": False, "changed": False, "message": (
                    f"The new version would not start ({problem}), so VizGui was put "
                    "back as it was. A new dependency may need installing; see the "
                    "release page.")}
            return {"ok": True, "changed": True, "message": "Updated."}
        if kind == "pipx":
            out = run(_pipx_command(), capture_output=True, text=True,
                      timeout=600, stdin=subprocess.DEVNULL, **platforms.no_window())
            if out.returncode != 0:
                detail = (out.stderr or out.stdout or "").strip().splitlines()
                return {"ok": False, "changed": False, "message": (
                    "pipx could not update VizGui" + (f": {detail[-1]}" if detail else "."))}
            text = (out.stdout or "") + (out.stderr or "")
            changed = "already at latest" not in text.lower()
            return {"ok": True, "changed": changed,
                    "message": "Updated." if changed else "Already up to date."}
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "changed": False, "message": f"Could not update: {exc}"}
    return {"ok": False, "changed": False, "message": how_to_update(module_file)}


def relaunch_command(module_file=None, connect=False):
    """(argv, cwd) to start this desktop app again after an update;
    ``connect``: straight into the running server, without asking."""
    args = [a for a in sys.argv[1:] if a != "--connect"] + (["--connect"] if connect else [])
    # An installer build is its own program, not Python with a module to run.
    run = [sys.executable] if getattr(sys, "frozen", False) else [sys.executable, "-m", "vizgui"]
    return [*run, *args], _package_root(module_file)


UNSURE = ("Couldn't check whether the background server is playing, so it keeps the old "
          "version until it restarts (Settings → Server and phone → Background server → "
          "Restart).")


def restart_server_if_idle(connect=None):
    """After an update: restart the background service so it runs the new
    code, unless it's playing something. Only a clear answer that nothing
    plays restarts it: no answer, a refusal or a reply it can't read keeps
    it running. Returns a note for the user, or ""."""
    from . import service
    try:
        if not service.supported() or service.status().get("active") != "active":
            return ""
        if connect is None:
            from .server_client import ServerClient
            connect = lambda: ServerClient(timeout=2)      # noqa: E731
        try:
            status = connect().connection_status()
        except Exception:
            status = None
        now = status.get("now") if isinstance(status, dict) else None
        if (not isinstance(status, dict) or status.get("ok") is not True
                or not isinstance(now if now is not None else {}, dict)):
            return UNSURE
        if status.get("remote_playing"):
            return ("A computer is playing from the background server, so it keeps the old "
                    "version until it restarts (Settings → Server and phone → Background "
                    "server → Restart).")
        # On the screen that's picked, or on any other (0.11 on).
        screens = status.get("screens") if isinstance(status.get("screens"), list) else []
        states = {str(s.get("state") or "").upper() for s in (now or {}, *screens)
                  if isinstance(s, dict)}
        if states & {"PLAYING", "PAUSED", "BUFFERING", "LOADING"}:
            return ("The background server is playing, so it keeps the old version "
                    "until it restarts (Settings → Server and phone → Background server → "
                    "Restart).")
        ok, detail = service.control("restart")
        return "" if ok else f"Could not restart the background server: {detail}"
    except Exception as exc:
        return f"Could not restart the background server: {exc}"
