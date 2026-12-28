"""Windows OS integration: %APPDATA% dirs, SMB via UNC paths /
``WNetAddConnection2W``,
``ipconfig`` subnet detection, Windows Firewall (netsh), and process launch with
creation flags (no console window, kill the whole tree via taskkill).

No MPRIS on Windows, so a hand-opened VLC isn't controllable — only our own
HTTP-interface VLC is (``supports_mpris`` stays False from the base contract).
Imports cleanly on any OS (constants are literals, not Windows-only attributes)
so the pure logic can be unit-tested anywhere.
"""
import ipaddress
import json
import logging
import os
import subprocess
import threading
import time

from .. import smb
from .base import CasterHandle, find_tool, has_tool

# Popen creation flags (literals, so this module imports on non-Windows too).
_CREATE_NO_WINDOW = 0x08000000
_DETACHED_PROCESS = 0x00000008
_CREATE_BREAKAWAY_FROM_JOB = 0x01000000   # outside contain_children()'s job
_CREATE_NEW_PROCESS_GROUP = 0x00000200

_VLC = (r"C:\Program Files\VideoLAN\VLC\vlc.exe",
        r"C:\Program Files (x86)\VideoLAN\VLC\vlc.exe")


def _appdata():
    return os.environ.get("APPDATA") or os.path.expanduser(r"~\AppData\Roaming")


def _localappdata():
    return os.environ.get("LOCALAPPDATA") or os.path.expanduser(r"~\AppData\Local")


def config_dir():
    return os.path.join(_appdata(), "vizgui")


def cache_dir():
    return os.path.join(_localappdata(), "vizgui", "cast")


def log_dir():
    return os.path.join(_localappdata(), "vizgui", "logs")


def vlc_exe():
    return find_tool("vlc", _VLC)


def has_vlc():
    return has_tool("vlc", _VLC)


# ---- SMB: UNC paths; WNetAddConnection2W supplies credentials in-process ----
# The password is a function argument, never a command line (``net use``
# put it in argv, where process listings and command-line audit logs keep it).
RESOURCETYPE_DISK = 0x00000001
CONNECT_TEMPORARY = 0x00000004       # no CONNECT_UPDATE_PROFILE: never persistent
ERROR_SESSION_CREDENTIAL_CONFLICT = 1219

CREDENTIAL_CONFLICT = (
    "Windows is already connected to this server with a different user name, and "
    "it allows only one sign-in per server. VizGui won't disconnect it. Close the "
    "other connection (in File Explorer, or with 'net use \\\\server /delete' in a "
    "terminal) or set this share to the same account, then try again.")

# Win32 error codes -> what to tell the user. Codes only: provider error text
# (WNetGetLastError) is never shown.
_WNET_ERRORS = {
    5: "The server refused access to this share",                   # ERROR_ACCESS_DENIED
    53: "The server wasn't found on the network",                   # ERROR_BAD_NETPATH
    64: "The connection to the server was lost",                    # ERROR_NETNAME_DELETED
    # Not only a missing share: Windows Server 2022 and 2025 also return it
    # for a server name that doesn't resolve and for a server that never
    # answers (after ~21 s), as seen on the GitHub runners.
    67: "The server or share wasn't found",                         # ERROR_BAD_NET_NAME
    86: "The server refused the password",                          # ERROR_INVALID_PASSWORD
    121: "The server didn't answer in time",                        # ERROR_SEM_TIMEOUT
    1203: "No network provider accepted the share's address",       # ERROR_NO_NET_OR_BAD_PATH
    1219: CREDENTIAL_CONFLICT,
    1222: "This computer isn't connected to a network",             # ERROR_NO_NETWORK
    1231: "The server's network is unreachable",                    # ERROR_NETWORK_UNREACHABLE
    1232: "The server is unreachable",                              # ERROR_HOST_UNREACHABLE
    1272: "Windows blocks guest access to shares by default; sign in "
          "with a user name and password instead",                 # ERROR_SMB_GUEST_LOGON_BLOCKED
    1326: "The server refused the user name or password",           # ERROR_LOGON_FAILURE
    1330: "The account's password has expired",                     # ERROR_PASSWORD_EXPIRED
    1331: "The account is disabled",                                # ERROR_ACCOUNT_DISABLED
    1907: "The account's password must be changed first",           # ERROR_PASSWORD_MUST_CHANGE
    1909: "The account is locked",                                  # ERROR_ACCOUNT_LOCKED_OUT
    2202: "The user name isn't valid",                              # ERROR_BAD_USERNAME
}

_WNET = None


def _wnet_add_connection():
    """mpr.dll's WNetAddConnection2W with checked argument types (loaded on
    first use, so this module imports on any OS)."""
    global _WNET
    if _WNET is None:
        import ctypes
        mpr = ctypes.WinDLL("mpr", use_last_error=True)
        fn = mpr.WNetAddConnection2W
        fn.argtypes = [ctypes.POINTER(_netresource_type()), ctypes.c_void_p,
                       ctypes.c_wchar_p, ctypes.c_uint32]
        fn.restype = ctypes.c_uint32
        _WNET = fn
    return _WNET


_NETRESOURCE = None


def _netresource_type():
    """NETRESOURCEW: four DWORDs then four LPWSTRs (winnetwk.h)."""
    global _NETRESOURCE
    if _NETRESOURCE is None:
        import ctypes

        class NETRESOURCEW(ctypes.Structure):
            _fields_ = [("dwScope", ctypes.c_uint32), ("dwType", ctypes.c_uint32),
                        ("dwDisplayType", ctypes.c_uint32), ("dwUsage", ctypes.c_uint32),
                        ("lpLocalName", ctypes.c_wchar_p), ("lpRemoteName", ctypes.c_wchar_p),
                        ("lpComment", ctypes.c_wchar_p), ("lpProvider", ctypes.c_wchar_p)]
        _NETRESOURCE = NETRESOURCEW
    return _NETRESOURCE


def _connect(unc, user, password):
    """One WNetAddConnection2W call; returns its Win32 result code.

    Per the API contract: ``user`` None means the default user name (the
    process's user context); ``password`` None means "the current default
    password associated with" that user; "" means "no password" (guest)."""
    import ctypes
    resource = _netresource_type()(dwType=RESOURCETYPE_DISK, lpLocalName=None,
                                   lpRemoteName=unc, lpProvider=None)
    secret = None
    if password is not None:
        # Sized in UTF-16 code units, so characters outside the BMP (two
        # units each) always fit with the terminating NUL.
        secret = ctypes.create_unicode_buffer(password,
                                              len(password.encode("utf-16-le")) // 2 + 1)
    try:
        return _wnet_add_connection()(
            ctypes.byref(resource),
            None if secret is None else ctypes.cast(secret, ctypes.c_void_p),
            user, CONNECT_TEMPORARY)
    finally:
        if secret is not None:           # our native copy; the Python str can't be wiped
            ctypes.memset(secret, 0, ctypes.sizeof(secret))


def _mount_once(unc, user, password):
    """Everything that touches the network, run on the worker thread: even
    checking whether the UNC path exists opens an SMB session and can block
    for as long as the server takes to time out."""
    if os.path.isdir(unc):               # already connected (by VizGui or anything else)
        return unc
    code = _connect(unc, user, password)
    if code != 0:
        raise RuntimeError(_WNET_ERRORS.get(code, f"Windows couldn't connect to the share (error {code})"))
    if not os.path.isdir(unc):
        raise RuntimeError("Connected, but the share's folder isn't accessible")
    return unc


def _run_bounded(work, attempt, deadline):
    """Run ``work`` on a worker thread and wait until ``deadline``.

    Neither WNetAddConnection2W nor the SMB session behind a UNC path can be
    cancelled. If VizGui stops waiting, the call keeps running until Windows'
    own SMB timeouts end it, and the connection may still be made then (the
    next attempt finds and reuses it). The share stays claimed
    (smb.claim_attempt) until the call returns, so at most one call per share
    and smb.MAX_ATTEMPTS overall are ever outstanding. Daemon thread: exiting
    VizGui doesn't wait for it; Windows ends the thread with the process."""
    result = {}
    done = threading.Event()

    def run():
        try:
            result["value"] = work()
        except RuntimeError as exc:      # _mount_once's own messages, safe to show
            result["error"] = exc
        except Exception:                # ctypes/OS details stay out of messages
            result["error"] = RuntimeError("Windows couldn't start the connection")
        finally:
            attempt.finish()
            done.set()

    try:
        threading.Thread(target=run, daemon=True, name="vizgui-smb-connect").start()
    except RuntimeError:                 # no thread could be started
        attempt.finish()
        raise RuntimeError("Windows couldn't start the connection") from None
    if not done.wait(max(0.0, deadline - time.monotonic())):
        raise TimeoutError("The server didn't answer in time")
    if "error" in result:
        raise result["error"]
    return result["value"]


def _unc(server, share):
    return rf"\\{smb.unc_host(server)}\{share}"


def find_mount(server, share):
    unc = _unc(server, share)
    return unc if os.path.isdir(unc) else None


# The "use the login Windows already has" choice in the share dialog. The
# call it makes (no user name, no password) is the one `net use` without
# /user made before, but which saved login Windows picks is unverified, so
# the dialog doesn't offer it until docs/SMB_NATIVE_VALIDATION.md W6-W8 pass.
# A saved entry that already asks for it is still honoured.
SYSTEM_LOGIN_VALIDATED = False

NEEDS_PASSWORD = ("Enter the password for this user name. VizGui doesn't let Windows "
                  "choose a saved password for a named user")


def system_login_supported():
    return SYSTEM_LOGIN_VALIDATED


def mount_share(server, share, user="", domain="", password=None, guest=False, timeout=30,
                system_login=False):
    """Connect \\\\server\\share (no drive letter, not persistent) and return
    the UNC path. An existing usable connection is reused as it is; another
    application's connection is never disconnected.

    ``timeout`` bounds how long VizGui waits, including the check for an
    existing connection; see _run_bounded for what happens after it."""
    server, share = smb.validate_target(server, share)
    smb.validate_credentials(user, domain, password)
    if system_login:
        account, secret = None, None          # Windows' own login for this server
    elif guest:
        account, secret = "guest", ""        # what `net use unc "" /user:guest` sent
    elif user:
        if password is None:
            # A NULL password with a user name makes Windows use "the default
            # password associated with" that user, which isn't defined for
            # accounts other than the signed-in one. Refused, not guessed,
            # until tested on Windows. (`net use` failed here too: it prompted
            # on a console VizGui doesn't have.)
            raise smb.SmbInputError(NEEDS_PASSWORD)
        account, secret = (f"{domain}\\{user}" if domain else user), password
    else:
        account, secret = None, None          # as `net use unc` without /user
    unc = _unc(server, share)
    deadline = time.monotonic() + timeout
    attempt = smb.claim_attempt(server, share, deadline)
    return _run_bounded(lambda: _mount_once(unc, account, secret), attempt, deadline)


def lan_cidr(ip):
    """The LAN prefix for ``ip``. PowerShell is language-agnostic (ipconfig
    output is localized); the command is fixed text and the address is
    matched here, so nothing is interpolated into PowerShell source."""
    try:
        wanted = str(ipaddress.IPv4Address(ip))
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "Get-NetIPAddress -AddressFamily IPv4 | "
             "Select-Object IPAddress,PrefixLength | ConvertTo-Json -Compress"],
            capture_output=True, text=True, timeout=8, creationflags=_CREATE_NO_WINDOW)
        rows = json.loads(r.stdout)
        for row in rows if isinstance(rows, list) else [rows]:
            if isinstance(row, dict) and row.get("IPAddress") == wanted:
                prefix = int(row["PrefixLength"])
                return str(ipaddress.ip_network(f"{wanted}/{prefix}", strict=False))
    except Exception:
        pass
    return ".".join(ip.split(".")[:3]) + ".0/24"


def firewall_allow_cmd(cidr, port, last_port=None):
    # Run from an *elevated* (Administrator) command prompt.
    ports = f"{port}-{last_port}" if last_port else f"{port}"
    return ('netsh advfirewall firewall add rule name="vizgui phone remote" '
            f"dir=in action=allow protocol=TCP localport={ports} remoteip={cidr}")


class _WinCasterHandle(CasterHandle):
    """Kill the tree via taskkill /T, then wait for the caster to exit.

    If taskkill fails, at least stop the caster itself. That fallback cannot
    guarantee child-process cleanup.
    """
    def terminate(self):
        p = self._p
        if p.poll() is not None:
            return
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)],
                           capture_output=True, timeout=5, check=True,
                           creationflags=_CREATE_NO_WINDOW)
            p.wait(timeout=3)
            return
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=3)
        except (OSError, subprocess.SubprocessError):
            logging.getLogger(__name__).warning(
                "Could not terminate caster process %s", p.pid, exc_info=True)


def launch_caster(args, env=None, log_path=None, cwd=None):
    out = open(log_path, "wb") if log_path else subprocess.DEVNULL
    try:
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env,
                             cwd=cwd,
                             creationflags=_CREATE_NO_WINDOW | _CREATE_NEW_PROCESS_GROUP)
    finally:
        if log_path:
            out.close()
    return _WinCasterHandle(p)


def launch_detached(args, log_path=None, env=None, popen=None):
    """Start a program that outlives VizGui (VLC). It leaves our job
    (contain_children) when that job exists; a job VizGui was started in by
    something else may forbid that, so then it's started without leaving."""
    popen = popen or subprocess.Popen
    out = open(log_path, "wb") if log_path else subprocess.DEVNULL
    flags = _DETACHED_PROCESS | _CREATE_NEW_PROCESS_GROUP
    try:
        try:
            p = popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env,
                      creationflags=flags | (_CREATE_BREAKAWAY_FROM_JOB if _JOB else 0))
        except PermissionError:
            p = popen(args, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env,
                      creationflags=flags)
    finally:
        if log_path:
            out.close()
    return p


def still_listening(pid, port, kernel32=None):
    """Whether process ``pid``, which we started, still runs; None when that
    can't be told. (os.kill with signal 0 would send it Ctrl+C here.)"""
    try:
        import ctypes
        k32 = kernel32 or ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
        k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        k32.WaitForSingleObject.restype = ctypes.c_uint32
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        handle = k32.OpenProcess(0x00100000, 0, pid)      # SYNCHRONIZE: only to see it end
        if not handle:
            # 87: no such process. 5: another account's, so not one we started.
            return False if ctypes.get_last_error() in (5, 87) else None
        try:
            return {0: False, 0x102: True}.get(k32.WaitForSingleObject(handle, 0))
        finally:
            k32.CloseHandle(handle)
    except Exception:
        return None


_HW_UNSET = object()
_HW_CACHE = _HW_UNSET
_HW_LOCK = threading.Lock()
_HW_ENV = "VIZGUI_HW_ENCODER"            # auto (default) | nvenc | qsv | amf | none
_PROBE_TIMEOUT = 10
_log = logging.getLogger("viz-gui")

# Decode on the CPU (no -hwaccel) and convert to 8-bit 4:2:0 before H.264
# encoding: hardware decoding can hand 10-bit HEVC frames to an H.264 encoder
# that can't take them (see linux.py). h264_qsv takes NV12 rather than yuv420p;
# both are 8-bit 4:2:0. (input_prefix, codec_args, upload_filter), as on Linux.
_NVENC = ("", "-c:v h264_nvenc -pix_fmt yuv420p -preset p4 -rc vbr -cq 23 -b:v 0 "
              "-maxrate 12M -bufsize 24M -g 48 -bf 0", "")
_QSV = ("", "-c:v h264_qsv -pix_fmt nv12 -global_quality 23 -maxrate 12M "
            "-bufsize 24M -g 48", "")
_AMF = ("", "-c:v h264_amf -pix_fmt yuv420p -quality balanced -rc vbr_latency "
            "-b:v 8M -maxrate 12M -g 48", "")
_CANDIDATES = (("nvenc", _NVENC), ("qsv", _QSV), ("amf", _AMF))


def _encoder_works(codec_args):
    """Encode a few frames of a synthetic clip with exactly these arguments.

    ``ffmpeg -encoders`` only lists what ffmpeg was built with: the bundled
    Gyan build lists h264_nvenc, h264_qsv and h264_amf on every PC, and the
    ones without that GPU fail at runtime. A real encode is the only reliable
    check. Hidden: no console window."""
    cmd = [find_tool("ffmpeg"), "-hide_banner", "-nostdin", "-loglevel", "error",
           "-f", "lavfi", "-i", "color=c=black:s=320x240:r=24", "-frames:v", "3",
           *codec_args.split(), "-an", "-f", "null", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=_PROBE_TIMEOUT,
                           creationflags=_CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as e:
        _log.info("hw encoder probe failed to run (%s): %s", codec_args.split()[1], e)
        return False
    if r.returncode != 0:
        first = (r.stderr or "").strip().splitlines()[:1] or [""]
        _log.info("hw encoder probe rejected %s: %s", codec_args.split()[1], first[0])
        return False
    return True


def hw_encode_args():
    """First hardware H.264 encoder that actually works here: NVIDIA NVENC,
    Intel Quick Sync, then AMD AMF; None means software libx264.

    Returns ``(input_prefix, codec_args, upload_filter)``. Each candidate is
    verified with a tiny test encode once per process. Set VIZGUI_HW_ENCODER to
    nvenc, qsv, amf or none to force a choice."""
    global _HW_CACHE
    if _HW_CACHE is not _HW_UNSET:
        return _HW_CACHE
    with _HW_LOCK:                       # one probe; other threads wait for it
        if _HW_CACHE is _HW_UNSET:
            _HW_CACHE = _probe_hw_encoder()
        return _HW_CACHE


def _probe_hw_encoder():
    choice = os.environ.get(_HW_ENV, "auto").strip().lower() or "auto"
    if choice in ("none", "off", "cpu", "software"):
        _log.info("hw encoder disabled by %s; using libx264", _HW_ENV)
        return None
    if choice not in ("auto", "nvenc", "qsv", "amf"):
        _log.warning("ignoring unknown %s=%r; probing automatically", _HW_ENV, choice)
        choice = "auto"
    for label, args in _CANDIDATES:
        if choice in ("auto", label) and _encoder_works(args[1]):
            _log.info("hw encoder: %s", label)
            return args
    _log.info("no working hw encoder; using libx264")
    return None


_JOB = None    # kept open for the whole run: closing it (on exit) ends the children


def contain_children(kernel32=None):
    """Put this process in a job object that ends every process in it when
    the last handle closes, which happens when this process ends, even when
    it's forced closed (an update's Restart Manager, Task Manager). Children
    join it automatically, so go-chromecast and ffmpeg can't outlive VizGui.
    launch_detached() starts VLC outside it (breakaway is allowed), since VLC
    is meant to keep playing. -> whether it took effect."""
    global _JOB
    if _JOB is not None:
        return True
    import ctypes
    from ctypes import wintypes
    k32 = kernel32 or ctypes.WinDLL("kernel32", use_last_error=True)

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(n, ctypes.c_ulonglong) for n in (
            "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
            "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC_LIMIT),
                    ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]

    KILL_ON_JOB_CLOSE, BREAKAWAY_OK, EXTENDED_LIMIT_INFORMATION = 0x2000, 0x800, 9
    log = logging.getLogger(__name__)
    try:
        # Declared types throughout: GetCurrentProcess()'s pseudo-handle is a
        # 64-bit value that ctypes refuses to pass as a default C int.
        k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                wintypes.DWORD]
        k32.SetInformationJobObject.restype = wintypes.BOOL
        k32.GetCurrentProcess.argtypes = []
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k32.AssignProcessToJobObject.restype = wintypes.BOOL
        job = k32.CreateJobObjectW(None, None)
        if not job:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        info = EXTENDED_LIMIT()
        info.BasicLimitInformation.LimitFlags = KILL_ON_JOB_CLOSE | BREAKAWAY_OK
        if not k32.SetInformationJobObject(job, EXTENDED_LIMIT_INFORMATION,
                                           ctypes.byref(info), ctypes.sizeof(info)):
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")
        if not k32.AssignProcessToJobObject(job, k32.GetCurrentProcess()):
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")
    except Exception as exc:                    # noqa: BLE001 - must never stop VizGui starting
        log.warning("Child processes won't be ended if VizGui is forced closed: %s", exc)
        return False
    _JOB = job
    return True
