"""Handoff between a standalone desktop app and a headless server.

A desktop app started while the server was down owns playback and holds the
remote port, so the server cannot bind it. Instead of failing, the server
announces that it is waiting (a small marker in the private runtime
directory); the app sees it, hands playback over when it is idle, and
releases the port.
"""
import json
import os
import stat
import tempfile


def marker_path(port):
    """Per-port marker in the user's private runtime directory, or None
    where there is none (the headless server is Linux-only)."""
    from . import sandbox
    runtime = sandbox.runtime_dir()
    if not runtime or not hasattr(os, "getuid"):
        return None
    try:
        info = os.lstat(runtime)
    except OSError:
        return None
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        return None
    return os.path.join(runtime, f"vizgui-server-waiting-{int(port)}.json")


def announce(port, pid=None):
    """Mark the server as waiting for ``port``. Returns True when written."""
    path = marker_path(port)
    if path is None:
        return False
    fd, tmp = tempfile.mkstemp(prefix=".vizgui-waiting-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"pid": pid or os.getpid()}, f)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
    return True


def clear(port, pid=None):
    """Remove our marker (never another process's)."""
    path = marker_path(port)
    if path and _marker_pid(path) == (pid or os.getpid()):
        try:
            os.unlink(path)
        except OSError:
            pass


def waiting(port):
    """True while a live server process is waiting for ``port``."""
    path = marker_path(port)
    pid = _marker_pid(path) if path else None
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _marker_pid(path):
    try:
        with open(path, encoding="utf-8") as f:
            pid = json.load(f).get("pid")
    except (OSError, ValueError, AttributeError):
        return None
    return pid if type(pid) is int and pid > 0 else None
