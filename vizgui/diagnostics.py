"""A troubleshooting report to paste into a bug report or a message.

Versions, which tools were found, a summary of the setup (kinds and counts,
not paths or names), the background service state and the end of the logs.
Secrets from the config (tokens, PINs, codes, passwords, share logins, API
keys) are removed, and so are the user name, home folder, host name, e-mail
addresses and public IPv4/IPv6 addresses. File names in the log stay, so the report is
always shown for review before it is copied.
"""
import glob
import concurrent.futures
import getpass
import importlib.metadata
import ipaddress
import os
import platform
import re
import socket
import subprocess
import sys

from . import __version__, config, health, platforms
from .paths import CASTER_LOG, LOG_DIR, LOG_PATH

SECRET_WORDS = ("token", "pin", "code", "password", "secret", "key", "hash",
                "credential", "auth", "user", "domain", "cert")
_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
_IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b")
# Candidates only (validated by ipaddress below): hex groups with colons.
_IPV6 = re.compile(r"(?<![\w:])(?:[0-9A-Fa-f]{0,4}:){2,7}[0-9A-Fa-f]{0,4}(?![\w:])")


def _secret_values(node, found):
    if isinstance(node, dict):
        for key, value in node.items():
            secret = any(w in str(key).lower() for w in SECRET_WORDS)
            values = value if secret and isinstance(value, list) else [value]
            if secret and all(isinstance(v, str) for v in values):
                found.update(v for v in values if len(v) >= 4)
            else:
                _secret_values(value, found)
    elif isinstance(node, list):
        for value in node:
            _secret_values(value, found)
    return found


def redact(text, cfg=None):
    """Remove secrets and identifying details from ``text``."""
    for value in sorted(_secret_values(cfg if cfg is not None else config.CFG, set()),
                        key=len, reverse=True):
        text = text.replace(value, "[redacted]")
    home = os.path.expanduser("~")
    if home and home not in ("/", "~"):
        text = text.replace(home, "~")
    try:
        user = getpass.getuser()
    except Exception:
        user = ""
    if len(user) >= 3:
        text = re.sub(rf"\b{re.escape(user)}\b", "<user>", text)
    host = socket.gethostname().split(".", 1)[0]
    if len(host) >= 3:
        text = re.sub(rf"\b{re.escape(host)}\b", "<host>", text, flags=re.IGNORECASE)
    text = _EMAIL.sub("[email]", text)

    def ip(match):
        try:
            address = ipaddress.ip_address(match.group(0))
        except ValueError:
            return match.group(0)
        # LAN addresses help troubleshooting and identify nobody.
        return match.group(0) if (address.is_private or address.is_loopback
                                  or address.is_unspecified) else "[ip]"
    return _IPV6.sub(ip, _IPV4.sub(ip, text))


def _run(cmd, timeout=3):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                             stdin=subprocess.DEVNULL, **platforms.no_window())
        return (out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else ""
    except (OSError, subprocess.SubprocessError, IndexError):
        return ""


def _package(name):
    try:
        return importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        return "not installed"


def _commit():
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if not os.path.exists(os.path.join(here, ".git")):
        return ""
    return _run(["git", "-C", here, "rev-parse", "--short", "HEAD"])


def _player_logs(most=3):
    """VLC's and each TV's own output, the ones used last first."""
    found = [p for p in {CASTER_LOG, *glob.glob(os.path.join(LOG_DIR, "caster-*.log"))}
             if os.path.exists(p)]
    return sorted(found, key=os.path.getmtime, reverse=True)[:most] or [CASTER_LOG]


def _tail(path, lines):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 256 * 1024))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return ["(no log)"]
    return [line if len(line) <= 300 else line[:300] + " …"
            for line in data.splitlines()[-lines:]] or ["(empty)"]


def _install_kind():
    try:
        from .updates import install_kind
        return install_kind()
    except Exception:
        return "unknown"


def save_report(text, path):
    """Write the report to ``path`` (UTF-8, OS line endings) and return it."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(text if text.endswith("\n") else text + "\n")
    return path


def default_report_name():
    import time
    return time.strftime("vizgui-diagnostics-%Y%m%d-%H%M%S.txt")


def _tools():
    gc = platforms.has_tool("go-chromecast", health.GC_FALLBACKS)
    lines = [f"- go-chromecast: {'found' if gc else 'missing'}"]
    ffmpeg = (_run([platforms.find_tool("ffmpeg"), "-hide_banner", "-version"])
              if platforms.has_tool("ffmpeg") else "")
    lines.append(f"- ffmpeg: {ffmpeg or 'missing'}")
    if ffmpeg:
        from . import transcode
        lines.append(f"  text subtitles: {'yes' if transcode.can_burn_text_subtitles() else 'NO (no libass)'}"
                     f", HDR tone mapping: {'yes' if transcode.can_tonemap() else 'no'}")
    lines.append(f"- vlc: {'found' if platforms.has_vlc() else 'missing'}")
    for tool in ("playerctl", "systemctl"):
        lines.append(f"- {tool}: {'found' if platforms.has_tool(tool) else 'missing'}")
    return lines


def _source_reachable(source):
    """'ok' / 'missing' for a local folder (bounded: a dead network mount can
    hang), 'smb' for shares (not mounted just for a report)."""
    if source.get("kind") == "smb":
        return "smb share"
    path = source.get("path", "")
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        return "folder, found" if pool.submit(os.path.isdir, path).result(timeout=2) \
            else "folder, NOT FOUND"
    except concurrent.futures.TimeoutError:
        return "folder, not responding"
    finally:
        pool.shutdown(wait=False)


def _setup(cfg, phone_by=""):
    lines = []
    targets = cfg.get("targets", []) or []
    kinds = {}
    for t in targets:
        kinds[t.get("type", "?")] = kinds.get(t.get("type", "?"), 0) + 1
    lines.append("- playback targets: " + (", ".join(f"{k} ×{n}" for k, n in kinds.items())
                                           or "none"))
    sources = cfg.get("sources", []) or []
    lines.append(f"- media sources: {len(sources)}")
    for i, source in enumerate(sources, 1):
        lines.append(f"  {i}. {_source_reachable(source)}")
    web = cfg.get("web") or {}
    if phone_by:                 # this app doesn't listen: the settings here aren't in use
        lines.append(f"- phone remote: not served by this app, but by {phone_by}")
    else:
        lines.append(f"- phone remote: {'on' if web.get('enabled', True) else 'off'}, "
                     f"port {web.get('port', 8950)}, "
                     f"{len(web.get('devices', []) or [])} paired device(s)")
    lines.append(f"- server VLC: {'on' if (cfg.get('server') or {}).get('vlc') else 'off'}")
    lines.append(f"- library settings: TMDB key {'set' if (cfg.get('library') or {}).get('tmdb_key') else 'not set'}, "
                 f"{len((cfg.get('library') or {}).get('overrides', {}) or {})} renamed title(s)")
    if cfg.get("remote_server"):
        lines.append("- connects to a server on another computer")
    return lines


def _service():
    from . import service
    if not service.supported():
        return ["- background service: not available here"]
    try:
        st = service.status()
    except Exception as exc:
        return [f"- background service: could not check ({exc})"]
    if not st.get("installed"):
        return ["- background service: not installed"]
    return [f"- background service: installed ({'VizGui-managed' if st.get('managed') else 'custom file'}"
            f"{', up to date' if st.get('current') else ''}), "
            f"{st.get('active') or 'unknown'}, "
            f"{'starts at login' if st.get('enabled') else 'manual start'}"]


def _library():
    try:
        from .library import LIBRARY
        items = LIBRARY._items
        count = f"{len(items)} show(s)/movie(s)" if items is not None else "not scanned yet"
        return [f"- library: {count}, {'scanning' if LIBRARY.scanning else 'idle'}"]
    except Exception:
        return []


def _history():
    """Damaged watch-history files VizGui kept aside (names only)."""
    try:
        from . import history
        folder, name = os.path.split(history.HISTORY_PATH)
        stem = os.path.splitext(name)[0]             # (and the other people's: history-<id>)
        kept = sorted(f for f in os.listdir(folder)
                      if f.startswith(stem) and ".json.damaged-" in f)
    except Exception:
        return []
    return [f"- damaged watch history kept as: {', '.join(kept)}"] if kept else []


def collect(mode="standalone", cfg=None, log_lines=60, caster_lines=20, phone_by=""):
    """The full report (already redacted). ``phone_by``: who serves the phone
    remote when it isn't this app."""
    cfg = cfg if cfg is not None else config.CFG
    commit = _commit()
    lines = [
        "## VizGui diagnostics",
        f"- VizGui {__version__}{f' ({commit})' if commit else ''}, {mode}",
        f"- Python {platform.python_version()}, PySide6 {_package('PySide6')}, "
        f"qrcode {_package('qrcode')}, cryptography {_package('cryptography')}, "
        f"pyatv {_package('pyatv')}",
        f"- {platform.platform()}",
        f"- installed as: {_install_kind()}",
        f"- logs: {LOG_DIR}",
    ]
    if sys.platform.startswith("linux"):
        desktop = os.environ.get("XDG_CURRENT_DESKTOP", "?")
        session = os.environ.get("XDG_SESSION_TYPE", "?")
        lines.append(f"- desktop: {desktop} ({session})")
    lines += ["", "## Tools"] + _tools()
    lines += ["", "## Setup"] + _setup(cfg, phone_by) + _service() + _library() + _history()
    lines += ["", f"## Recent log (last {log_lines} lines)", "```"]
    lines += _tail(LOG_PATH, log_lines) + ["```"]
    for path in _player_logs():
        lines += ["", f"## Player output, {os.path.basename(path)} (last {caster_lines} lines)", "```"]
        lines += _tail(path, caster_lines) + ["```"]
    return redact("\n".join(lines), cfg)
