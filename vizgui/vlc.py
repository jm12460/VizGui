"""VLC control, two backends:

* HTTP  - a VLC we launched with ``--extraintf http`` (rich: load playlist, seek).
* MPRIS - any running VLC incl. one opened by hand, via playerctl/D-Bus (Linux).

``vlc_any_status`` prefers HTTP and falls back to MPRIS.
"""
import base64
import os
import re
import subprocess
import urllib.parse
import urllib.request

from . import platforms

VLC_PORT = 9099
VLC_PW = "vizgui"
VLC_URL = f"http://127.0.0.1:{VLC_PORT}/requests/status.xml"
VLC_PLAYLIST_URL = f"http://127.0.0.1:{VLC_PORT}/requests/playlist.xml"
_VLC_AUTH = "Basic " + base64.b64encode(f":{VLC_PW}".encode()).decode()


# ---- HTTP interface (a VLC we launched) ----
def _vlc_get(url):
    r = urllib.request.Request(url, headers={"Authorization": _VLC_AUTH})
    with urllib.request.urlopen(r, timeout=4) as resp:
        return resp.read().decode("utf-8", "replace")


def vlc_req(params=""):
    return _vlc_get(VLC_URL + (("?" + params) if params else ""))


def _xml_unescape(s):
    return (s.replace("&amp;", "&").replace("&lt;", "<")
             .replace("&gt;", ">").replace("&quot;", '"').replace("&#39;", "'"))


def vlc_playlist_path():
    """Full filesystem path of the item VLC is currently playing, read from the
    HTTP playlist (the status feed only gives a bare filename). This lets the app
    track which file is playing after a native skip, so Continue-watching records
    against the right file. -> path, or '' if it can't be determined."""
    try:
        xml = _vlc_get(VLC_PLAYLIST_URL)
    except Exception:
        return ""
    leaf = re.search(r'<leaf\b[^>]*\bcurrent="current"[^>]*>', xml)
    if not leaf:
        return ""
    uri = re.search(r'\buri="([^"]*)"', leaf.group(0))
    return uri_to_path(_xml_unescape(uri.group(1))) if uri else ""


def vlc_cmd(command):
    try:
        vlc_req("command=" + command)
        return True, ""
    except Exception as e:
        return False, str(e)


def vlc_status():
    """-> {state, pos, dur, file} or {'error': ...}."""
    try:
        xml = vlc_req()
    except Exception as e:
        return {"error": str(e)}
    def tag(t):
        m = re.search(rf"<{t}>([^<]*)</{t}>", xml)
        return m.group(1) if m else ""
    d = {"state": tag("state").upper()}
    try:
        d["pos"] = int(float(tag("time") or 0))
        d["dur"] = int(float(tag("length") or 0))
    except ValueError:
        d["pos"] = d["dur"] = 0
    m = re.search(r"<info name=['\"]filename['\"]>([^<]*)", xml)
    if m:
        d["file"] = m.group(1)
    return d


VLC_VOLUME_STEP = 13          # VLC's HTTP scale: 256 = 100%, so ~5%
_premute = {}                 # level before Mute, to restore it


def vlc_volume(action):
    """Change a VLC we launched: "up", "down", "mute" (toggle).
    Returns {"volume": 0..2, "muted": bool} or None if VLC didn't answer."""
    def level(xml):
        m = re.search(r"<volume>([0-9.]+)</volume>", xml)
        return float(m.group(1)) if m else None
    try:
        if action == "mute":
            # VLC's web interface has no mute; remember the level instead.
            now = level(vlc_req())
            if now:
                _premute["http"] = now
                vlc_req("command=volume&val=0")
            else:
                vlc_req(f"command=volume&val={int(_premute.pop('http', 256))}")
        else:
            sign = "+" if action == "up" else "-"
            vlc_req(f"command=volume&val={sign}{VLC_VOLUME_STEP}")
        now = level(vlc_req())
    except Exception:
        return None
    if now is None:
        return {"volume": None, "muted": None}
    return {"volume": now / 256, "muted": now == 0}


# ---- MPRIS (D-Bus) fallback: control ANY running VLC, incl. one opened by hand.
#      On by default in VLC (the `dbus` module), session-bus only (not networked).
def _pctl(*args, timeout=4):
    return subprocess.run(["playerctl", "-p", "vlc", *args],
                          capture_output=True, text=True, timeout=timeout, **platforms.no_window())


def uri_to_path(u):
    """A file:// URI from VLC back to a path on this OS; anything else as is.
    On Windows VLC writes file:///D:/dir/x.mkv and, for a share,
    file://server/share/x.mkv."""
    if not u.startswith("file://"):
        return u
    parsed = urllib.parse.urlparse(u)
    if os.name == "nt":
        return _windows_uri_to_path(parsed.netloc, urllib.parse.unquote(parsed.path))
    return urllib.parse.unquote(parsed.path)


def path_to_uri(p):
    p = os.path.abspath(p)
    if os.name == "nt":
        return _windows_path_to_uri(p)
    return "file://" + urllib.parse.quote(p)


def _windows_uri_to_path(host, path):
    """(URI host, decoded URI path) -> Windows path. Pure string work, so it's
    tested on any OS."""
    if host and host.lower() != "localhost":
        return "\\\\" + host + path.replace("/", "\\")         # \\server\share\...
    if re.match(r"^/[A-Za-z]:", path):
        path = path[1:]                                           # /D:/x -> D:/x
    return path.replace("/", "\\")


def _windows_path_to_uri(path):
    """Absolute Windows path -> file URI (D:\\x -> file:///D:/x,
    \\\\server\\share\\x -> file://server/share/x)."""
    path = path.replace("\\", "/")
    if path.startswith("//"):
        return "file:" + urllib.parse.quote(path)
    return "file:///" + urllib.parse.quote(path, safe="/:")


def mpris_running():
    try:
        return _pctl("status", timeout=3).returncode == 0
    except Exception:
        return False


def mpris_cmd(*args):
    try:
        _pctl(*args)
        return True, ""
    except Exception as e:
        return False, str(e)


def mpris_volume(action):
    """The same through MPRIS, for a VLC opened by hand."""
    try:
        if action == "mute":
            now = float(_pctl("volume", timeout=3).stdout.strip() or 0)
            if now > 0:
                _premute["vlc"] = now
                _pctl("volume", "0")
            else:
                _pctl("volume", str(_premute.pop("vlc", 0.5)))
        else:
            _pctl("volume", "0.05" + ("+" if action == "up" else "-"))
        level = float(_pctl("volume", timeout=3).stdout.strip() or 0)
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return {"volume": level, "muted": level == 0}


def mpris_status():
    """-> {state, pos, dur, file, path} or {'error': ...}."""
    try:
        st = _pctl("status", timeout=3)
        if st.returncode != 0:
            return {"error": "no player"}
        state = st.stdout.strip().upper()
        pos = _pctl("position", timeout=3)
        try:
            posn = int(float(pos.stdout.strip() or 0))
        except ValueError:
            posn = 0
        meta = _pctl("metadata", "--format",
                     "{{mpris:length}}\t{{title}}\t{{xesam:url}}", timeout=3)
        length, title, url = (meta.stdout.strip().split("\t") + ["", "", ""])[:3]
        try:
            dur = int(int(length) / 1_000_000)
        except ValueError:
            dur = 0
        path = uri_to_path(url) if url else ""
        return {"state": state, "pos": posn, "dur": dur,
                "file": title or (os.path.basename(path) if path else ""), "path": path}
    except Exception as e:
        return {"error": str(e)}


def vlc_any_status():
    """Prefer our HTTP VLC; fall back to MPRIS (a manually-opened VLC) where the
    platform supports it."""
    s = vlc_status()
    if "error" not in s:
        s["_mode"] = "http"
        return s
    if platforms.supports_mpris():
        m = mpris_status()
        if "error" not in m:
            m["_mode"] = "mpris"
            return m
    return {"error": "no vlc"}
