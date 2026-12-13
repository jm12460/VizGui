"""macOS OS integration: ~/Library dirs, SMB via NetFS (Finder's mount API, in
a helper process → /Volumes), ``ifconfig`` subnet detection, and VideoToolbox hardware
encoding. POSIX process launching (PTY caster) is shared with Linux in ``_posix``.

macOS has no MPRIS, so a hand-opened VLC isn't controllable — only our own
HTTP-interface VLC is (``supports_mpris`` stays False from the base contract).
The macOS application firewall is per-app (it prompts on first bind) rather than
per-port, so there's no allow-command to show (``firewall_allow_cmd`` stays None).
Imports cleanly on any OS so the pure logic can be unit-tested anywhere.
"""
import ipaddress
import json
import os
import re
import subprocess
import sys
import threading
import time
from urllib.parse import quote, unquote

from .. import smb
from .base import find_tool, has_tool
from ._posix import launch_caster, launch_detached  # noqa: F401 - re-exported

_VLC = ("/Applications/VLC.app/Contents/MacOS/VLC",
        "~/Applications/VLC.app/Contents/MacOS/VLC")


def _home(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def config_dir():
    return _home("Library", "Application Support", "vizgui")


def cache_dir():
    return _home("Library", "Caches", "vizgui", "cast")


def log_dir():
    return _home("Library", "Logs", "vizgui")


def default_media_dirs():
    # macOS uses ~/Movies (not ~/Videos).
    out = []
    for name, folder in (("Movies", "Movies"), ("Music", "Music"), ("Downloads", "Downloads")):
        p = _home(folder)
        if os.path.isdir(p):
            out.append((name, p))
    return out


def vlc_exe():
    return find_tool("vlc", _VLC)


def has_vlc():
    return has_tool("vlc", _VLC)


# ---- SMB: let Finder mount it (no sudo); shares land under /Volumes/<share> ----
def find_mount(server, share):
    """Return the mountpoint of smb://server/share, matched by BOTH server and
    share from ``mount`` output (so a same-named share from another server isn't
    mistaken for this one)."""
    try:
        out = subprocess.run(["mount"], capture_output=True, text=True, timeout=5).stdout
    except Exception:
        return None
    sv, sh = server.lower(), share.lower()
    for line in out.splitlines():
        m = _MOUNT_LINE.match(line)
        if not m:
            continue
        # mount prints the server and share URL-encoded ("My%20Media",
        # "%D0%92..." for non-ASCII, "%25" for a literal "%"): decode once.
        if unquote(m.group(1)).lower() == sv and unquote(m.group(2)).lower() == sh:
            path = m.group(3)
            if os.path.isdir(path):
                return path
    return None


# //[user@]server/share on <mountpoint> (smbfs, ...). The mountpoint is
# printed as is and may itself contain " (", so the options are the last
# parenthesised group on the line.
_MOUNT_LINE = re.compile(r"//(?:[^@/]+@)?([^/\s]+)/(\S+) on (.+) \([^()]*\)$")


_HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "_netfs_mount.py")

# NetFS / errno results -> what to tell the user. Codes only: the helper
# never returns text from the request or from macOS.
_MOUNT_ERRORS = {
    80: "The server refused the user name or password",            # EAUTH
    13: "The server refused access to this share",                 # EACCES
    1: "The server refused access to this share",                  # EPERM
    2: "The server has no share by that name",                     # ENOENT
    # Signed in, but no shares available: NetFS's own code (defined in
    # NetFS.h) and NetAuth's (NetAuthErrors.h, listed in NetFS.h's comment).
    -5998: "The server has no share by that name",                 # ENETFSNOSHARESAVAIL
    -6003: "The server has no share by that name",                 # kNetAuthErrorNoSharesAvailable
    60: "The server didn't answer in time",                        # ETIMEDOUT
    61: "The server refused the connection",                       # ECONNREFUSED
    64: "The server is unreachable",                               # EHOSTDOWN
    65: "The server is unreachable",                               # EHOSTUNREACH
    -128: "macOS needs a password for this share and VizGui won't show a "
          "sign-in window; enter the password in VizGui",          # userCanceledErr
}


def _mount_url(server, share, user, domain, guest):
    """smb://[domain;user@]host/share, every part percent-encoded. The
    password is never part of it."""
    auth = ""
    if not guest and user:
        auth = (quote(domain, safe="") + ";" if domain else "") + quote(user, safe="") + "@"
    return f"smb://{auth}{smb.url_host(server)}/{quote(share, safe='')}"


def _run_helper(request, timeout, attempt):
    """Run one NetFS mount in the helper process. Returns its reply dict.

    The request (with the password) goes to the helper's stdin, which is
    closed after it; the reply carries only a result code and a path. At the
    deadline the helper is killed and reaped in the background; the share's
    attempt stays claimed until the helper has really exited. A helper stuck
    in the kernel's mount call dies only when that call returns, and if the
    mount succeeded by then it stays mounted (the next attempt finds it)."""
    if getattr(sys, "frozen", False) or not sys.executable:
        attempt.finish()
        raise RuntimeError("Mounting SMB shares isn't supported in this build of VizGui yet")
    try:
        # -I: no user site, PYTHONPATH or script directory; -S: no site
        # module or .pth files. The helper needs the standard library only.
        p = subprocess.Popen([sys.executable, "-I", "-S", _HELPER], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             close_fds=True)
    except OSError:
        attempt.finish()
        raise RuntimeError("Couldn't start the macOS mount helper") from None

    def reap():
        # wait(), not communicate(): a process NetFS started could inherit
        # the helper's stdout and keep it open long after the helper exits.
        try:
            p.wait()
        except OSError:
            pass
        for pipe in (p.stdin, p.stdout):
            try:
                if pipe:
                    pipe.close()
            except OSError:
                pass
        attempt.finish()

    def abandon():
        """Kill the helper and reap it in the background: a process stuck
        inside a mount may take a while to die, and nobody waits for that."""
        try:
            p.kill()
        except OSError:
            pass
        try:
            threading.Thread(target=reap, daemon=True, name="vizgui-netfs-reap").start()
        except RuntimeError:              # no thread to wait with; never leave it claimed
            attempt.finish()

    try:
        out, _ = p.communicate(json.dumps(request).encode("utf-8"), timeout=max(1, timeout))
    except subprocess.TimeoutExpired:
        abandon()
        raise TimeoutError("The server didn't answer in time") from None
    except BaseException:
        abandon()
        raise
    attempt.finish()
    try:
        reply = json.loads(out or b"null")
    except ValueError:
        reply = None
    if not isinstance(reply, dict):
        raise RuntimeError(f"The macOS mount helper failed (exit status {p.returncode})")
    return reply


def system_login_supported():
    # NetFS with no login may use a Keychain item Finder saved; unverified
    # until tested on a Mac, so not offered yet (docs/SMB_NATIVE_VALIDATION.md).
    return False


def mount_share(server, share, user="", domain="", password=None, guest=False, timeout=30,
                system_login=False):
    """Mount smb://server/share with NetFS (as Finder does, under /Volumes,
    no root). Never runs AppleScript and never puts the password in a command
    line: it reaches NetFS through the helper's stdin (_netfs_mount.py).

    ``timeout`` bounds how long VizGui waits, not the mount itself: NetFS
    can't be cancelled reliably, so a mount VizGui gave up on may still
    finish later (the next attempt then finds it already mounted)."""
    server, share = smb.validate_target(server, share)
    smb.validate_credentials(user, domain, password)
    existing = find_mount(server, share)
    if existing:
        return existing
    deadline = time.monotonic() + timeout
    attempt = smb.claim_attempt(server, share, deadline)
    handed_over = False
    try:
        existing = find_mount(server, share)       # an earlier attempt may have mounted it
        if existing:
            return existing
        anonymous = guest or system_login
        request = {"url": _mount_url(server, share, "" if system_login else user, domain,
                                     anonymous),
                   "user": None,                 # carried in the URL, with the domain
                   "password": None if anonymous else password,   # None: none given
                   "guest": bool(guest) and not system_login}
        handed_over = True        # from here _run_helper ends the attempt
        reply = _run_helper(request, deadline - time.monotonic(), attempt)
    finally:
        if not handed_over:
            attempt.finish()
    code, reported = reply.get("code"), reply.get("path")
    if code == 0 or code == 17:                    # 17 EEXIST: already mounted
        if isinstance(reported, str) and os.path.isabs(reported) and os.path.isdir(reported):
            return reported
        path = find_mount(server, share)
        if path:
            return path
        raise RuntimeError("Mounted, but the /Volumes folder wasn't found")
    if code == "no-netfs":
        raise RuntimeError("macOS network file system support (NetFS) isn't available")
    if isinstance(code, int) and code in _MOUNT_ERRORS:
        raise RuntimeError(_MOUNT_ERRORS[code])
    raise RuntimeError(f"macOS couldn't mount the share (error {code})")


def lan_cidr(ip):
    try:
        out = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=5).stdout
        for line in out.splitlines():
            m = re.search(r"inet (\d+\.\d+\.\d+\.\d+) netmask (0x[0-9a-fA-F]+)", line)
            if m and m.group(1) == ip:
                prefix = bin(int(m.group(2), 16)).count("1")
                return str(ipaddress.ip_network(f"{ip}/{prefix}", strict=False))
    except Exception:
        pass
    return ".".join(ip.split(".")[:3]) + ".0/24"


_HW_UNSET = object()
_HW_CACHE = _HW_UNSET


def hw_encode_args():
    """Apple VideoToolbox H.264 encoder if ffmpeg has it, else software libx264."""
    global _HW_CACHE
    if _HW_CACHE is _HW_UNSET:
        _HW_CACHE = None
        try:
            enc = subprocess.run([find_tool("ffmpeg"), "-hide_banner", "-encoders"],
                                 capture_output=True, text=True, timeout=10).stdout
            if "h264_videotoolbox" in enc:
                _HW_CACHE = ("", "-c:v h264_videotoolbox -b:v 8M -maxrate 12M "
                                 "-bufsize 24M -g 48")
        except Exception:
            _HW_CACHE = None
    return _HW_CACHE
