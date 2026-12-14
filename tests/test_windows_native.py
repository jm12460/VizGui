"""VizGui's Windows SMB code against real Windows (GitHub-hosted runners).

Runs only on Windows with VIZGUI_WINDOWS_NATIVE=1 (the "Windows native
checks" workflow); skipped everywhere else. Needs no SMB server: the
disposable one is tests/test_windows_live_smb.py.

What this establishes, beyond the Linux tests' fakes:
- mpr.dll's WNetAddConnection2W loads with VizGui's ctypes signature, and
  NETRESOURCEW, the flags and every error code VizGui maps match the
  Windows SDK headers on the runner;
- the password buffer is sized for Windows' UTF-16 wchar_t (on Linux,
  wchar_t is 4 bytes, so the unit test can't show this);
- real calls that fail (a name that doesn't resolve, a server that never
  answers) return codes VizGui maps, within VizGui's deadline;
- VizGui's own timeout, "still running" retry, eight-attempt cap and exit
  while a call is stuck, against a real call Windows can't cancel.

Observations go to $VIZGUI_NATIVE_REPORT for the job summary.
"""
import ctypes
import glob
import os
import re
import socket
import subprocess
import sys
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("VIZGUI_WINDOWS_NATIVE") != "1",
    reason="real Windows only (VIZGUI_WINDOWS_NATIVE=1)")

from winsmb_ci import format_message, guard_hosts, observe  # noqa: E402

from vizgui import smb  # noqa: E402
from vizgui.platforms import windows  # noqa: E402

# Documentation-only addresses (RFC 5737): nothing answers there. One per
# test, so no test inherits another's connection state.
SILENT = {"timeout": "192.0.2.1", "cap": "192.0.2.2", "exit": "192.0.2.3"}

UNRESOLVABLE = "vizgui-ci-missing.invalid"     # .invalid never resolves (RFC 2606)


@pytest.fixture(autouse=True)
def only_test_hosts(monkeypatch):
    """No test here can reach anything but the addresses above: no NAS, no
    other host. (The exit check's child process uses SILENT["exit"].)"""
    refused = guard_hosts(monkeypatch, [*SILENT.values(), UNRESOLVABLE])
    yield
    assert not refused, f"a test tried to reach {refused}"


# The Win32 name each mapped code has in winerror.h (the comments in
# windows._WNET_ERRORS name the same ones).
NAMES = {
    5: "ERROR_ACCESS_DENIED", 53: "ERROR_BAD_NETPATH", 64: "ERROR_NETNAME_DELETED",
    67: "ERROR_BAD_NET_NAME", 86: "ERROR_INVALID_PASSWORD", 121: "ERROR_SEM_TIMEOUT",
    1203: "ERROR_NO_NET_OR_BAD_PATH", 1219: "ERROR_SESSION_CREDENTIAL_CONFLICT",
    1222: "ERROR_NO_NETWORK", 1231: "ERROR_NETWORK_UNREACHABLE",
    1232: "ERROR_HOST_UNREACHABLE", 1272: "ERROR_SMB_GUEST_LOGON_BLOCKED",
    1326: "ERROR_LOGON_FAILURE", 1330: "ERROR_PASSWORD_EXPIRED",
    1331: "ERROR_ACCOUNT_DISABLED", 1907: "ERROR_PASSWORD_MUST_CHANGE",
    1909: "ERROR_ACCOUNT_LOCKED_OUT", 2202: "ERROR_BAD_USERNAME",
}


# ---- SDK headers -------------------------------------------------------------

def _sdk_include():
    def version(path):
        return tuple(int(x) for x in re.findall(r"\d+", os.path.basename(path)))
    roots = sorted(glob.glob(r"C:\Program Files (x86)\Windows Kits\10\Include\10.*"), key=version)
    if not roots:
        pytest.skip("no Windows SDK headers on this runner")
    return roots[-1]


def _header(name):
    root = _sdk_include()
    for sub in ("um", "shared"):
        path = os.path.join(root, sub, name)
        if os.path.exists(path):
            with open(path, encoding="latin-1") as f:
                text = f.read()
            text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
            return re.sub(r"//[^\n]*", " ", text), path
    pytest.skip(f"{name} isn't in {root}")


def _define(text, name):
    m = re.search(rf"#define\s+{name}\s+\(?\s*(0x[0-9A-Fa-f]+|\d+)L?\s*\)?", text)
    return int(m.group(1), 0) if m else None


def test_mpr_binding_loads_with_vizguis_signature():
    fn = windows._wnet_add_connection()
    fn = getattr(fn, "__wrapped__", fn)          # past this file's host guard
    assert fn.restype is ctypes.c_uint32
    assert len(fn.argtypes) == 4 and fn.argtypes[2] is ctypes.c_wchar_p
    observe("binding", python=sys.version.split()[0],
            pointer_bits=ctypes.sizeof(ctypes.c_void_p) * 8,
            wchar_bytes=ctypes.sizeof(ctypes.c_wchar), windows=str(sys.getwindowsversion()))


def test_netresource_matches_the_sdk():
    text, path = _header("winnetwk.h")
    m = re.search(r"typedef\s+struct\s+_NETRESOURCEW\s*\{(.*?)\}", text, re.S)
    assert m, f"no NETRESOURCEW in {path}"
    sdk = re.findall(r"(\w+)\s+(\w+)\s*;", m.group(1))
    ours = windows._netresource_type()._fields_
    assert [n for _, n in sdk] == [n for n, _ in ours]
    kinds = {"DWORD": ctypes.c_uint32, "LPWSTR": ctypes.c_wchar_p}
    assert [kinds.get(t) for t, _ in sdk] == [t for _, t in ours]
    ptr = ctypes.sizeof(ctypes.c_void_p)
    nr = windows._netresource_type()
    assert ctypes.sizeof(nr) == 16 + 4 * ptr
    assert nr.lpRemoteName.offset == 16 + ptr
    observe("NETRESOURCEW", header=os.path.basename(os.path.dirname(os.path.dirname(path))),
            fields=[n for _, n in sdk], size=ctypes.sizeof(nr))


def test_flags_and_call_match_the_sdk():
    text, _ = _header("winnetwk.h")
    assert _define(text, "RESOURCETYPE_DISK") == windows.RESOURCETYPE_DISK
    assert _define(text, "CONNECT_TEMPORARY") == windows.CONNECT_TEMPORARY
    m = re.search(r"WNetAddConnection2W\s*\((.*?)\)\s*;", text, re.S)
    assert m and len([p for p in m.group(1).split(",") if p.strip()]) == 4


def test_every_mapped_code_is_the_sdk_error_it_claims():
    text, _ = _header("winerror.h")
    assert set(windows._WNET_ERRORS) == set(NAMES), "a mapped code without a name here"
    wrong = {code: _define(text, name) for code, name in NAMES.items()
             if _define(text, name) != code}
    texts = {code: format_message(code)[:90] for code in NAMES}
    observe("error codes", windows_text=texts)
    assert not wrong, f"winerror.h disagrees: {wrong}"
    assert windows.ERROR_SESSION_CREDENTIAL_CONFLICT == 1219
    assert all(texts.values()), "Windows has no text for some mapped codes"


def test_password_buffer_is_sized_in_utf16_units(monkeypatch):
    """wchar_t is 2 bytes on Windows: a character outside the BMP takes two."""
    assert ctypes.sizeof(ctypes.c_wchar) == 2
    password = "p\u00e4\U0001f3ac*/"          # ä, 🎬 (two UTF-16 units), *, /
    seen, buffers = {}, []
    real = ctypes.create_unicode_buffer
    monkeypatch.setattr(ctypes, "create_unicode_buffer",
                        lambda *a: buffers.append(real(*a)) or buffers[-1])

    def fake(resource_ref, password_ptr, user, flags):
        seen["password"] = ctypes.wstring_at(password_ptr)
        return 0

    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    assert windows._connect(r"\\nas\media", "u", password) == 0
    assert seen["password"] == password
    assert ctypes.sizeof(buffers[0]) == (len(password.encode("utf-16-le")) // 2 + 1) * 2
    assert buffers[0].value == ""                 # wiped afterwards


# ---- real calls that fail ---------------------------------------------------

@pytest.fixture
def codes(monkeypatch):
    """Every code the real WNetAddConnection2W returned, with when."""
    seen = []
    real = windows._connect

    def spy(unc, user, password):
        code = real(unc, user, password)
        seen.append((code, time.monotonic()))
        return code

    monkeypatch.setattr(windows, "_connect", spy)
    return seen


def test_a_name_that_doesnt_resolve_returns_a_mapped_code(codes):
    start = time.monotonic()
    with pytest.raises(RuntimeError) as err:
        windows.mount_share(UNRESOLVABLE, "media", user="vizgui-ci",
                            password="synthetic-Pw-1", timeout=90)
    code = codes[0][0] if codes else None
    observe("unresolvable name", code=code, message=str(err.value),
            seconds=round(time.monotonic() - start, 1), windows_text=format_message(code or 0))
    assert code in windows._WNET_ERRORS, f"unmapped code {code}: {err.value}"


@pytest.mark.parametrize("address", ["fd00::1", "2001:db8::5", "::1"])
def test_ipv6_literal_unc_names_resolve_to_the_address(address):
    """W13: Windows resolves VizGui's ipv6-literal.net transcription."""
    name = smb.unc_host(address)
    try:
        got = {i[4][0] for i in socket.getaddrinfo(name, 445, socket.AF_INET6)}
    except OSError as e:
        got = {f"{type(e).__name__}: {e}"}
    observe("ipv6-literal", address=address, unc_host=name, resolves_to=sorted(got))
    assert address in got, f"{name} resolved to {sorted(got)}"


def _silent(address):
    """True if a TCP connection to address:445 just hangs (nothing answers)."""
    with socket.socket() as s:
        s.settimeout(3)
        try:
            s.connect((address, 445))
        except socket.timeout:
            return True
        except OSError:
            return False
    return False


def _wait_idle(limit):
    """Wait until no attempt is outstanding; seconds waited, or None."""
    start = time.monotonic()
    while time.monotonic() - start < limit:
        with smb._attempts_lock:
            if not smb._attempts:
                return round(time.monotonic() - start, 1)
        time.sleep(0.5)
    return None


def test_unreachable_server_vizgui_stops_waiting_and_the_call_ends_later(codes):
    """W11 + W12: VizGui stops at its deadline, a retry is refused while the
    first call runs, and the call (which can't be cancelled) ends on its own."""
    host = SILENT["timeout"]
    if not _silent(host):
        observe("unreachable server", silent=False, host=host)
        pytest.skip(f"{host}:445 doesn't hang on this runner (refused or routed)")
    start = time.monotonic()
    with pytest.raises(TimeoutError) as err:
        windows.mount_share(host, "w11", user="vizgui-ci", password="synthetic-Pw-1", timeout=3)
    gave_up = time.monotonic() - start
    with pytest.raises(smb.ShareBusy, match="still running"):
        windows.mount_share(host, "w11", user="vizgui-ci", password="synthetic-Pw-1", timeout=1)
    ended = _wait_idle(300)
    code, at = codes[0] if codes else (None, None)
    observe("unreachable server", silent=True, vizgui_gave_up_s=round(gave_up, 1),
            message=str(err.value), windows_returned_after_s=None if at is None
            else round(at - start, 1), code=code, mapped=code in windows._WNET_ERRORS,
            windows_text=format_message(code) if code else None, slot_freed_after_s=ended)
    assert 2.5 <= gave_up < 6
    assert ended is not None, "the call hadn't ended after 5 minutes"


def test_eight_attempts_at_most_then_too_many(codes):
    """W11b: eight calls to unreachable shares run; a ninth is refused; the
    threads go away when Windows ends the calls."""
    host = SILENT["cap"]
    if _wait_idle(300) is None:
        pytest.skip("an earlier attempt is still outstanding")
    if not _silent(host):
        pytest.skip(f"{host}:445 doesn't hang on this runner")
    threads_before = threading.active_count()
    for i in range(smb.MAX_ATTEMPTS):
        with pytest.raises(TimeoutError):
            windows.mount_share(host, f"cap{i}", password="synthetic-Pw-1", timeout=0.5)
    with smb._attempts_lock:
        outstanding = len(smb._attempts)
    peak_threads = threading.active_count()
    with pytest.raises(smb.ShareBusy, match="Too many"):
        windows.mount_share(host, "cap-extra", password="synthetic-Pw-1", timeout=1)
    ended = _wait_idle(300)
    for _ in range(20):                       # finish() runs just before each thread ends
        if threading.active_count() <= threads_before:
            break
        time.sleep(0.5)
    observe("eight-attempt cap", outstanding=outstanding, threads_before=threads_before,
            threads_peak=peak_threads, threads_after=threading.active_count(),
            all_ended_after_s=ended, codes=sorted({c for c, _ in codes}))
    assert outstanding == smb.MAX_ATTEMPTS
    assert peak_threads - threads_before == smb.MAX_ATTEMPTS
    assert ended is not None and threading.active_count() <= threads_before


def test_vizgui_exits_while_a_call_is_stuck():
    """W14: a process that gave up on an unreachable share exits at once,
    without waiting for Windows' call (a daemon thread)."""
    host = SILENT["exit"]
    if not _silent(host):
        pytest.skip(f"{host}:445 doesn't hang on this runner")
    script = ("import time; from vizgui.platforms import windows\n"
              "t = time.monotonic()\n"
              "try:\n"
              f"    windows.mount_share({host!r}, 'exit', password='synthetic-Pw-1', timeout=2)\n"
              "except TimeoutError:\n"
              "    print('timeout', round(time.monotonic() - t, 1))\n")
    start = time.monotonic()
    p = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
    took = time.monotonic() - start
    observe("exit while stuck", exit_code=p.returncode, total_s=round(took, 1),
            output=p.stdout.strip(), stderr_bytes=len(p.stderr))
    assert p.returncode == 0 and p.stdout.startswith("timeout")
    assert took < 30, f"the process took {took:.0f} s to exit"


def test_hardware_encoder_is_never_one_that_cant_encode(monkeypatch):
    """The runners have no GPU, like an AMD or Intel PC as far as NVENC is
    concerned, and the ffmpeg the installer bundles (fetched by the workflow,
    checksum pinned in windows.yml; $VIZGUI_TEST_FFMPEG) lists hardware
    encoders it can't use. VizGui must test-encode, not trust the list, and
    fall back to libx264 (None) when nothing works; whatever it picks must
    really encode here."""
    import shutil
    ffmpeg = os.environ.get("VIZGUI_TEST_FFMPEG")
    if ffmpeg:
        assert os.path.isfile(ffmpeg), f"the workflow fetched ffmpeg, but {ffmpeg} is missing"
    else:
        ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("the workflow didn't fetch ffmpeg (see its fetch step) and none is on PATH")
    hidden = {"creationflags": windows._CREATE_NO_WINDOW}
    listed = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True,
                            text=True, timeout=60, **hidden).stdout
    monkeypatch.delenv("VIZGUI_HW_ENCODER", raising=False)
    monkeypatch.setattr(windows, "_HW_CACHE", windows._HW_UNSET)
    monkeypatch.setattr(windows, "find_tool", lambda name, *a: ffmpeg if name == "ffmpeg" else name)
    chosen = windows.hw_encode_args()
    names = ("h264_nvenc", "h264_qsv", "h264_amf")
    observe("hardware encoder", listed=[n for n in names if n in listed],
            chosen=chosen[1].split()[1] if chosen else "libx264 (none worked)")
    if chosen:
        r = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error",
                            "-f", "lavfi", "-i", "color=c=black:s=320x240:r=24",
                            "-frames:v", "3", *chosen[1].split(), "-an", "-f", "null", "-"],
                           capture_output=True, text=True, timeout=60, **hidden)
        assert r.returncode == 0, r.stderr[-400:]
