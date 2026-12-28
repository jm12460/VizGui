"""OS-integration contract + cross-platform default implementations.

Each supported OS overrides the specifics in its own module (``linux.py``, and
later ``windows.py`` / ``macos.py``); ``__init__.py`` loads these defaults first,
then the matching platform module on top. Anything not overridden falls back here.
"""
import os
import shutil
import subprocess
import sys

APP = "vizgui"

# Popen creation flag (a literal, so this imports on every OS).
CREATE_NO_WINDOW = 0x08000000


def no_window():
    """Keyword arguments for every ``subprocess.run`` / ``Popen`` call:
    ``subprocess.run(cmd, ..., **platforms.no_window())``.

    On Windows a console program (go-chromecast, ffmpeg, ffprobe, git…)
    started from the windowed app opens a console window of its own, which
    flashes on screen; the playback poll runs go-chromecast every 3 seconds.
    CREATE_NO_WINDOW keeps it hidden. Elsewhere there's nothing to add.
    tests/test_static_guards.py checks every call outside vizgui/platforms/."""
    return {"creationflags": CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def _home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def config_dir():
    """Where ``config.json`` lives (persistent settings + secrets)."""
    return _home(".config", APP)


def cache_dir():
    """Where served media (safe-named symlinks / remuxes) is staged."""
    return _home(".cache", "cast")


def log_dir():
    """Logs, burned-in subtitles, and caster output."""
    return _home(".cache", "viz-gui")


def bundled_tool(name):
    """A tool shipped inside a packaged app (the Windows installer puts ffmpeg
    and go-chromecast in ``tools`` beside VizGui.exe), or None."""
    if not getattr(sys, "frozen", False):
        return None
    folder = os.path.join(os.path.dirname(sys.executable), "tools")
    for candidate in (name, name + ".exe"):
        path = os.path.join(folder, candidate)
        if os.path.isfile(path):
            return path
    return None


def find_tool(name, fallbacks=()):
    """Locate an external executable: a bundled copy first, then PATH, then any
    fallback paths, else the bare name (so the call fails with a clear
    'not found')."""
    p = bundled_tool(name) or shutil.which(name)
    if p:
        return p
    for f in fallbacks:
        f = os.path.expanduser(f)
        if os.path.isfile(f):
            return f
    return name


def has_tool(name, fallbacks=()):
    """True if an external executable is available (bundled, on PATH or a
    fallback path)."""
    if bundled_tool(name) or shutil.which(name):
        return True
    return any(os.path.isfile(os.path.expanduser(f)) for f in fallbacks)


def vlc_exe():
    """Path/name used to launch VLC. Linux finds ``vlc`` on PATH; Windows/macOS
    override with their install locations."""
    return find_tool("vlc")


def has_vlc():
    """True if VLC is installed (so the VLC playback target can be used)."""
    return has_tool("vlc")


def mount_share(server, share, user="", domain="", password=None, guest=False, timeout=30,
                system_login=False):
    """Mount an SMB share and return a local path. Overridden per-OS.

    ``password`` None means "none given"; "" is a deliberately empty one.
    ``system_login``: send no login and let the OS use one it already has
    (only where ``system_login_supported()``)."""
    raise NotImplementedError("Mounting SMB shares is not supported on this platform")


def system_login_supported():
    """True where ``mount_share(system_login=True)`` has a documented,
    predictable meaning on this OS."""
    return False


def find_mount(server, share):
    """Return the local path of an already-mounted smb://server/share, or None."""
    return None


def lan_cidr(ip):
    """Network CIDR for a local IP. Generic fallback assumes a /24."""
    return ".".join(ip.split(".")[:3]) + ".0/24"


def firewall_allow_cmd(cidr, port, last_port=None):
    """A command the user can run to allow the phone-remote port on the LAN, or
    None when we don't know this platform's firewall."""
    return None


def default_media_dirs():
    """Standard media folders to seed a fresh config with — only those that exist.
    -> [(name, path)]. Platforms may override to honor OS 'known folders'."""
    home = os.path.expanduser("~")
    cands = [("Videos", os.path.join(home, "Videos")),
             ("Music", os.path.join(home, "Music")),
             ("Downloads", os.path.join(home, "Downloads"))]
    return [(n, p) for n, p in cands if os.path.isdir(p)]


def supports_mpris():
    """True if a manually-opened media player can be controlled over MPRIS/D-Bus."""
    return False


# ---- process launching (OS-specific: PTY, sessions, process-group kill) ----
class CasterHandle:
    """Popen-like handle for the media-server child: ``.pid`` / ``.returncode`` /
    ``.poll()`` / ``.wait()`` / ``.terminate()`` (terminate kills the whole tree)."""
    def __init__(self, proc):
        self._p = proc

    @property
    def pid(self):
        return self._p.pid

    @property
    def returncode(self):
        return self._p.returncode

    def poll(self):
        return self._p.poll()

    def wait(self, timeout=None):
        return self._p.wait(timeout)

    def terminate(self):
        p = self._p
        if p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=3)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass


def launch_caster(args, env=None, log_path=None):
    """Launch the media-server child (go-chromecast) and return a CasterHandle.
    Default: a plain detached process; platforms that need a controlling terminal
    (Linux) override this."""
    out = open(log_path, "wb") if log_path else subprocess.DEVNULL
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env)
    if log_path:
        out.close()
    return CasterHandle(p)


def launch_detached(args, log_path=None, env=None):
    """Launch a process that keeps running after we exit (e.g. VLC). Returns the
    Popen; control it with ``.terminate()`` / ``.kill()``. ``env`` None inherits
    ours."""
    out = open(log_path, "wb") if log_path else subprocess.DEVNULL
    p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env)
    if log_path:
        out.close()
    return p


def desktop_env():
    """``(env, found)`` for launching a program that opens a window (VLC).
    ``env`` None means inherit ours; ``found`` False means there is no desktop
    session to show the window on. Default: assume ours can show windows."""
    return None, True


def process_listens_on_port(pid, port):
    """Return None where sender socket ownership cannot be verified safely."""
    return None


def still_listening(pid, port):
    """Whether the program we started (process ``pid``, perhaps before a
    restart) can still be the one listening on ``port`` of this computer:
    False when it surely isn't, None when that can't be told. Default: it
    still runs."""
    if os.name != "posix":
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (OSError, OverflowError):
        return None
    return True


def hw_encode_args():
    """``(input_prefix, video_codec_args[, upload_filter])`` for a hardware H.264
    encoder on this platform (as ffmpeg arg strings), or None to fall back to
    software libx264. ``upload_filter``, when present, is appended as the last
    step of the video filter chain (e.g. VAAPI's ``format=nv12,hwupload``)."""
    return None


def contain_children():
    """Make the processes this app starts end when it ends, however it ends.
    Only Windows needs it (a forced close leaves children running there);
    elsewhere a no-op. -> whether it took effect."""
    return False
