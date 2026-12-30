"""Test connection (Settings → About → Diagnostics; classic: Setup): can VizGui
reach each TV and open each source?

Runs off the UI thread. Every network step has a timeout, so a dead NAS or a
TV that's switched off gives an answer instead of hanging Setup.
"""
import concurrent.futures
import os
import socket

from . import health, platforms
from . import smb as smb_settings
from .paths import VIDEO_GLOBS

TCP_TIMEOUT = 3
FOLDER_TIMEOUT = 5
SMB_TIMEOUT = 20
AIRPLAY_PORT = 7000

OK, WARN, FAIL = "ok", "warn", "fail"
_VIDEO_EXTS = tuple(g[1:].lower() for g in VIDEO_GLOBS)


def _probe(host, port, timeout=TCP_TIMEOUT):
    """'open', 'refused' (the device is up but not listening) or 'down'."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return "open"
    except ConnectionRefusedError:
        return "refused"
    except (OSError, ValueError, TypeError):
        return "down"


def _bounded(fn, timeout):
    """Run fn() with a time limit; raises TimeoutError when it doesn't answer."""
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(fn).result(timeout=timeout)
    except concurrent.futures.TimeoutError as exc:
        raise TimeoutError from exc
    finally:
        pool.shutdown(wait=False)


def _has_videos(path, depth=3, budget=5000):
    """True once any video turns up within a few folders (a library's
    episodes usually sit in Show/Season/). Stops at the first one."""
    pending = [(path, 0)]
    while pending and budget > 0:
        folder, level = pending.pop(0)
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    budget -= 1
                    if entry.name.startswith("."):
                        continue
                    if entry.is_file() and entry.name.lower().endswith(_VIDEO_EXTS):
                        return True
                    if level < depth and entry.is_dir():
                        pending.append((entry.path, level + 1))
        except OSError:
            if folder == path:
                raise
    return False


def _folder_result(name, path, timeout):
    try:
        if not _bounded(lambda: os.path.isdir(path), timeout):
            return (FAIL, name, "Folder not found. If it's on a USB or network "
                    "drive, connect the drive, or Edit the source.")
        videos = _bounded(lambda: _has_videos(path), timeout)
    except TimeoutError:
        return (FAIL, name, "The folder isn't responding. A network drive may be "
                "offline or asleep.")
    except PermissionError:
        return (FAIL, name, "VizGui isn't allowed to read this folder.")
    except OSError as exc:
        return (FAIL, name, f"Can't open the folder: {exc.strerror or exc}")
    if not videos:
        return (WARN, name, "Opens fine, but no videos were found in it.")
    return (OK, name, "Opens fine, and has videos.")


def check_source(source):
    name = source.get("name") or "Source"
    if source.get("kind") != "smb":
        return _folder_result(name, source.get("path") or "", FOLDER_TIMEOUT)
    smb = source.get("smb") or {}
    where = f"smb://{smb.get('server', '')}/{smb.get('share', '')}"
    if smb.get("server") and _probe(smb["server"], 445) == "down":
        return (FAIL, name, f"Can't reach {smb['server']} on the network. Check "
                "that the NAS is on and the name or address is right.")
    try:
        path = _bounded(lambda: platforms.mount_share(
            **smb_settings.mount_arguments(smb), timeout=SMB_TIMEOUT), SMB_TIMEOUT + 5)
    except TimeoutError:
        return (FAIL, name, f"{where} didn't answer in time.")
    except Exception as exc:
        reason = str(exc).strip() or "unknown error"
        return (FAIL, name, f"Couldn't connect to {where}: {reason}. Check the "
                "share name, user name and password.")
    status, _, detail = _folder_result(name, path, FOLDER_TIMEOUT)
    return (status, name, "Connected. " + detail if status != FAIL else detail)


def check_target(target):
    kind = target.get("type")
    name = target.get("name") or kind or "Target"
    addr = target.get("addr")
    if kind == "vlc":
        return ((OK, name, "VLC is installed.") if platforms.has_vlc()
                else (FAIL, name, "VLC isn't installed. Install VLC, or remove "
                      "this target."))
    if kind == "cast":
        port = target.get("cast_port") or 8009
        state = _probe(addr, port)
        if state == "open":
            return (OK, name, f"Cast device answered at {addr}.")
        if state == "refused":
            return (FAIL, name, f"{addr} is on the network but isn't accepting Cast. "
                    "Check that the TV is fully on (not in standby) and has "
                    "Chromecast built-in enabled.")
        return (FAIL, name, f"No answer from {addr}. Turn the TV on, check it's on "
                "the same network, or Scan again (its address may have changed).")
    if kind == "pc":
        from .computers import LINKS
        return ((OK, name, "VizGui is open there, and connected.") if LINKS.there(addr)
                else (WARN, name, "VizGui isn't open there now, so nothing can play on it."))
    if kind == "airplay":
        state = _probe(addr, AIRPLAY_PORT)
        if state in ("open", "refused"):
            return (OK, name, f"TV answered at {addr}.")
        return (FAIL, name, f"No answer from {addr}. Turn the TV on and check it's "
                "on the same network.")
    return (WARN, name, "This kind of target can't be tested yet.")


def check_tv_remote(target):
    """Only the SmartCast remote keeps its own address; others ride the target's."""
    host = target.get("smartcast_host")
    if not host or not target.get("auth_token"):
        return None
    hostname, _, port = host.rpartition(":")
    if not hostname:
        hostname, port = host, "7345"
    name = f"{target.get('name') or 'TV'} remote keys"
    state = _probe(hostname, port)
    if state == "open":
        return (OK, name, "The TV's remote-control service answered.")
    return (WARN, name, "The TV's remote-control service didn't answer. Power, "
            "input and arrow keys may not work until the TV is on.")


def check_tools(targets):
    results = []
    if any(t.get("type") == "cast" for t in targets):
        if not platforms.has_tool("go-chromecast", health.GC_FALLBACKS):
            results.append((FAIL, "go-chromecast", "Not installed, so VizGui can't "
                            "cast. Reinstall VizGui or install go-chromecast."))
    if not platforms.has_tool("ffmpeg"):
        results.append((WARN, "ffmpeg", "Not installed. MP4s still cast, but MKV "
                        "and other formats need ffmpeg."))
    return results


def run(sources, targets):
    """All checks, in display order: [(status, name, detail), ...]."""
    results = [check_source(s) for s in sources]
    for t in targets:
        results.append(check_target(t))
        remote = check_tv_remote(t)
        if remote:
            results.append(remote)
    results.extend(check_tools(targets))
    return results


ICONS = {OK: "✓", WARN: "⚠", FAIL: "✗"}


def summary(results):
    """Plain-text report for the dialog."""
    if not results:
        return "Nothing to test yet: add a media source and a TV first."
    fails = sum(1 for r in results if r[0] == FAIL)
    head = ("Everything checks out." if not fails else
            f"{fails} problem{'s' if fails != 1 else ''} found.")
    lines = [head, ""]
    for status, name, detail in results:
        lines.append(f"{ICONS[status]}  {name}: {detail}")
    return "\n".join(lines)
