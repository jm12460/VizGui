"""Checks against the real macOS frameworks, for GitHub-hosted macOS runners.

They run only on macOS with VIZGUI_MACOS_NATIVE=1, which the "macOS native
checks" workflow sets (.github/workflows/macos-native.yml). Everywhere else
they are skipped.

They never contact a real server and use no real credentials: the only
network targets are a closed port and a silent listener on this machine, and
the password is a synthetic marker. Each check that learns something about
macOS (a result code, a timing, a process NetFS started) records it with
``observe()``; the workflow's summary lists those observations next to the
pass/fail results.
"""
import ctypes
import errno
import json
import os
import platform
import re
import socket
import subprocess
import sys
import threading
import time

import pytest

from vizgui import smb
from vizgui.platforms import _netfs_mount, macos

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get("VIZGUI_MACOS_NATIVE") != "1",
    reason="real macOS only (the macOS native workflow sets VIZGUI_MACOS_NATIVE=1)")

SECRET = "vizgui-ci-synthetic-Pw-7Q2x"     # not a credential anywhere


def generated_password():
    """The disposable SMB server's per-run password, if one was set up."""
    path = os.environ.get("VIZGUI_SMB_PASSWORD_FILE")
    if not path or not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


def scrub(text):
    password = generated_password()
    return text.replace(password, "***") if password else text


def observe(check, **facts):
    """Print one observation and append it to $VIZGUI_NATIVE_REPORT. The
    disposable server's password is replaced by *** (never logged)."""
    line = scrub(json.dumps({"check": check, "os": platform.mac_ver()[0],
                             "arch": platform.machine(), **facts}, default=str))
    print("OBSERVED", line)
    path = os.environ.get("VIZGUI_NATIVE_REPORT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


# ---- SDK headers -------------------------------------------------------------

def _sdk_root():
    out = subprocess.run(["xcrun", "--sdk", "macosx", "--show-sdk-path"],
                         capture_output=True, text=True, timeout=120)
    root = out.stdout.strip()
    assert out.returncode == 0 and os.path.isdir(root), f"no macOS SDK: {out.stderr.strip()}"
    return root


def _headers(framework_dir):
    """Concatenated text of every .h file under ``framework_dir``."""
    texts = []
    for folder, _, files in os.walk(framework_dir):
        for name in sorted(files):
            if name.endswith(".h"):
                with open(os.path.join(folder, name), encoding="utf-8", errors="replace") as f:
                    texts.append(f.read())
    return "\n".join(texts)


def _netfs_headers():
    folder = os.path.join(_sdk_root(), "System", "Library", "Frameworks", "NetFS.framework")
    text = _headers(folder)
    assert text, f"no NetFS headers under {folder}"
    return text


def _top_level_params(text, func):
    """Parameter count of ``func``'s first declaration in ``text``."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    text = re.sub(r"//[^\n]*", " ", text)
    m = re.search(r"\b" + re.escape(func) + r"\s*\(", text)
    assert m, f"{func} not declared in the SDK headers"
    depth, params, i = 1, 1, m.end()
    while depth:
        c = text[i]
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        elif c == "," and depth == 1:
            params += 1
        i += 1
    return params


def test_netfs_and_corefoundation_load_with_the_helpers_signatures():
    """The helper's own bindings: both frameworks load, every function it
    calls resolves, and the CF data symbols it reads exist."""
    native = _netfs_mount.Native()
    assert native.key_cb and native.val_cb and native.true
    observe("frameworks", python=sys.version.split()[0], executable=sys.executable)


def test_option_keys_match_the_sdk_header():
    """M14: the literal keys the helper builds are the SDK's constants."""
    text = _netfs_headers()
    defined = dict(re.findall(r'#define\s+(\w+)\s+CFSTR\(\s*"([^"]*)"\s*\)', text))
    wanted = {"kNAUIOptionKey": "UIOption", "kNAUIOptionNoUI": "NoUI",
              "kNetFSUseGuestKey": "Guest"}
    observe("M14 option keys", sdk={k: defined.get(k) for k in wanted})
    assert {k: defined.get(k) for k in wanted} == wanted
    with open(_netfs_mount.__file__, encoding="utf-8") as f:
        source = f.read()
    for literal in wanted.values():
        assert f'cfstr("{literal}")' in source, f"helper doesn't use {literal!r}"


def test_mount_call_takes_seven_arguments():
    assert _top_level_params(_netfs_headers(), "NetFSMountURLSync") == 7


@pytest.mark.xfail(strict=True, reason="known: macos.py doesn't map -5998 (ENETFSNOSHARESAVAIL "
                   "in NetFS.h). Fixed separately; remove this marker with the fix")
def test_no_shares_error_constant_matches_the_sdk():
    m = re.search(r"#define\s+ENETFSNOSHARESAVAIL\s+\(?\s*(-\s*\d+)", _netfs_headers())
    assert m, "ENETFSNOSHARESAVAIL not defined in the NetFS headers"
    value = int(m.group(1).replace(" ", ""))
    observe("ENETFSNOSHARESAVAIL", value=value)
    assert value in macos._MOUNT_ERRORS


def test_netauth_no_shares_code_is_the_one_vizgui_maps():
    """-6003 is a different code for the same condition: NetAuth's
    kNetAuthErrorNoSharesAvailable, which NetFS.h lists in its error comment
    (NetAuthErrors.h itself isn't in the public SDK)."""
    m = re.search(r"\bkNetAuthErrorNoSharesAvailable\s+(-\d+)", _netfs_headers())
    assert m, "kNetAuthErrorNoSharesAvailable isn't listed in NetFS.h"
    observe("kNetAuthErrorNoSharesAvailable", value=int(m.group(1)))
    assert int(m.group(1)) == -6003 and -6003 in macos._MOUNT_ERRORS


def test_user_canceled_code_matches_the_sdk():
    """-128 (userCanceledErr) is what VizGui reads as "NetFS wanted a
    sign-in window"."""
    folder = os.path.join(_sdk_root(), "System", "Library", "Frameworks",
                          "CoreServices.framework")
    m = re.search(r"\buserCanceledErr\s*=\s*(-\d+)", _headers(folder))
    assert m, "userCanceledErr not found in CoreServices headers"
    assert int(m.group(1)) == -128 and -128 in macos._MOUNT_ERRORS


def test_errno_values_vizgui_maps_are_this_systems():
    names = {80: "EAUTH", 13: "EACCES", 1: "EPERM", 2: "ENOENT", 60: "ETIMEDOUT",
             61: "ECONNREFUSED", 64: "EHOSTDOWN", 65: "EHOSTUNREACH", 17: "EEXIST"}
    seen = {}
    for code, name in names.items():
        value = getattr(errno, name, None)
        seen[name] = value if value is not None else f"(not in Python) {os.strerror(code)}"
        if value is None:
            assert name == "EAUTH" and os.strerror(code) == "Authentication error"
        else:
            assert value == code, f"{name} is {value} here, VizGui maps {code}"
    observe("errno", values=seen)
    assert set(names) - {17} <= set(macos._MOUNT_ERRORS)


# ---- CoreFoundation through the helper's bindings -----------------------------

def test_corefoundation_round_trip_through_the_helpers_bindings():
    native = _netfs_mount.Native()
    cf = native.cf
    text = "Видео ✓ josé"
    ref = cf.CFStringCreateWithCString(None, text.encode("utf-8"), _netfs_mount.UTF8)
    assert ref
    try:
        assert cf.CFGetTypeID(ref) == cf.CFStringGetTypeID()
        buf = ctypes.create_string_buffer(256)
        assert cf.CFStringGetCString(ref, buf, len(buf), _netfs_mount.UTF8)
        assert buf.value.decode("utf-8") == text
        options = cf.CFDictionaryCreateMutable(None, 0, native.key_cb, native.val_cb)
        assert options
        cf.CFDictionarySetValue(options, ref, native.true)
        cf.CFRelease(options)
    finally:
        cf.CFRelease(ref)


@pytest.mark.parametrize("server,share,user,domain", [
    ("nas.local", "media", "", "", ),
    ("192.0.2.10", "Видео 1", "josé", "WORK"),
    ("fd00::1", "a#b%c?d", "user@corp", ""),
])
def test_cf_accepts_every_url_vizgui_builds(server, share, user, domain):
    """CFURLCreateWithString returns NULL for a malformed URL (the helper then
    says bad-url); VizGui's percent-encoded URLs must all parse."""
    native = _netfs_mount.Native()
    cf = native.cf
    url = macos._mount_url(server, share, user, domain, guest=False)
    s = cf.CFStringCreateWithCString(None, url.encode("utf-8"), _netfs_mount.UTF8)
    try:
        u = cf.CFURLCreateWithString(None, s, None)
        assert u, f"CoreFoundation rejected {url}"
        cf.CFRelease(u)
    finally:
        cf.CFRelease(s)


# ---- the real helper process, real NetFS ------------------------------------

def _port_open(host, port):
    try:
        socket.create_connection((host, port), 1).close()
        return True
    except OSError:
        return False


def _run_helper_process(request, timeout=90):
    start = time.monotonic()
    p = subprocess.run([sys.executable, "-I", "-S", macos._HELPER],
                       input=json.dumps(request).encode(), capture_output=True, timeout=timeout)
    return p, time.monotonic() - start


def test_helper_reaches_netfs_and_reports_a_refused_connection():
    """The helper launches as ``python -I -S`` on real macOS, loads NetFS,
    makes the call and answers with a code: nothing listens on 445 here."""
    if _port_open("127.0.0.1", 445):
        pytest.skip("something listens on 127.0.0.1:445")
    request = {"url": "smb://vizgui-ci@127.0.0.1/vizgui-ci-none", "user": None,
               "password": SECRET, "guest": False}
    p, took = _run_helper_process(request)
    reply = json.loads(p.stdout or b"null")
    observe("helper vs closed port", reply=reply, seconds=round(took, 2),
            exit=p.returncode, stderr_bytes=len(p.stderr))
    assert p.returncode == 0 and isinstance(reply, dict)
    assert reply["code"] not in ("no-netfs", "native-error", "bad-url", "bad-request", 0)
    assert reply["path"] is None
    assert SECRET.encode() not in p.stdout + p.stderr


def test_mount_share_end_to_end_against_a_closed_port():
    if _port_open("127.0.0.1", 445):
        pytest.skip("something listens on 127.0.0.1:445")
    start = time.monotonic()
    with pytest.raises((RuntimeError, TimeoutError)) as err:
        macos.mount_share("127.0.0.1", "vizgui-ci-none", user="vizgui-ci", password=SECRET,
                          timeout=45)
    observe("mount_share vs closed port", message=str(err.value),
            seconds=round(time.monotonic() - start, 2))
    assert SECRET not in str(err.value)


def test_find_mount_parses_this_systems_mount_output():
    out = subprocess.run(["mount"], capture_output=True, text=True, timeout=10).stdout
    observe("mount output", lines=len(out.splitlines()),
            smbfs=sum("(smbfs" in line for line in out.splitlines()))
    assert macos.find_mount("vizgui-ci-nowhere", "none") is None


class SilentServer:
    """Accepts TCP connections on 127.0.0.1 and never says anything."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(32)
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.connections = []
        self._stop = threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except (socket.timeout, OSError):
                continue
            self.connections.append(conn)

    def close(self):
        self._stop.set()
        for conn in self.connections:
            conn.close()
        self.sock.close()


class Sampler:
    """Polls ``ps`` while helpers run: how many are alive, what they start,
    and whether the password ever shows in a command line or environment."""

    def __init__(self, helpers, secret=SECRET):
        self.helpers = helpers
        self.secret = secret
        self.peak = 0
        self.children = set()
        self.secret_seen = []
        self.samples = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        self._thread.join(10)

    def _run(self):
        while not self._stop.is_set():
            ps = subprocess.run(["ps", "-axww", "-o", "pid=,ppid=,command="],
                                capture_output=True, text=True, timeout=10).stdout
            pids = {h.pid for h in list(self.helpers) if h.poll() is None}
            alive = 0
            for line in ps.splitlines():
                parts = line.split(None, 2)
                if len(parts) < 3:
                    continue
                pid, ppid, command = int(parts[0]), int(parts[1]), parts[2]
                if self.secret in command:
                    self.secret_seen.append("argv")
                if macos._HELPER in command:
                    alive += 1
                if ppid in pids:
                    self.children.add(command.split()[0])
            for pid in pids:                         # environment too (own processes)
                env = subprocess.run(["ps", "-wwE", "-p", str(pid), "-o", "command="],
                                     capture_output=True, text=True, timeout=10).stdout
                if self.secret in env:
                    self.secret_seen.append("environment")
            self.peak = max(self.peak, alive)
            self.samples += 1
            self._stop.wait(0.3)


@pytest.fixture
def helpers(monkeypatch):
    """Every helper process _run_helper starts, as Popen objects."""
    started = []
    real = subprocess.Popen

    class Tracking(real):
        def __init__(self, args, *a, **k):
            super().__init__(args, *a, **k)
            if isinstance(args, (list, tuple)) and macos._HELPER in args:
                started.append(self)

    monkeypatch.setattr(subprocess, "Popen", Tracking)
    return started


def _silent_request(server, share):
    return {"url": f"smb://vizgui-ci@127.0.0.1:{server.port}/{share}", "user": None,
            "password": SECRET, "guest": False}


def _wait_finished(attempts, limit):
    end = time.monotonic() + limit
    while time.monotonic() < end and not all(a.finished() for a in attempts):
        time.sleep(0.25)
    return all(a.finished() for a in attempts)


def test_silent_server_hits_the_deadline_and_the_helper_is_reaped(helpers):
    """M8/M8b/M10 on a silent listener: VizGui stops waiting at its deadline,
    kills the helper and keeps the share claimed until the helper is gone.
    Records how long the kill takes and what NetFS started meanwhile."""
    server = SilentServer()
    sampler = Sampler(helpers).start()
    share = "vizgui-ci-silent"
    try:
        attempt = smb.claim_attempt("127.0.0.1", share, time.monotonic() + 5)
        start = time.monotonic()
        try:
            reply = macos._run_helper(_silent_request(server, share), 6, attempt)
        except TimeoutError:
            reply = None
        waited = time.monotonic() - start
        if reply is not None:
            _wait_finished([attempt], 30)
            observe("silent server", reply=reply, seconds=round(waited, 2),
                    port_in_url_reached_listener=bool(server.connections))
            pytest.skip(f"NetFS answered before the deadline ({reply.get('code')}); "
                        "the kill path wasn't exercised")
        killed_at = time.monotonic()
        reaped = _wait_finished([attempt], 120)
        reap_seconds = round(time.monotonic() - killed_at, 2)
        time.sleep(1)
    finally:
        sampler.stop()
        server.close()
    observe("silent server", deadline_seconds=round(waited, 2), reaped=reaped,
            reap_seconds=reap_seconds, port_in_url_reached_listener=bool(server.connections),
            helper_children=sorted(sampler.children), ps_samples=sampler.samples)
    assert waited < 9, "VizGui waited past its deadline"
    assert reaped, "the killed helper still hadn't exited after 120 s"
    assert helpers and all(h.poll() is not None for h in helpers)
    assert not sampler.secret_seen, f"password seen in {sorted(set(sampler.secret_seen))}"
    assert macos.find_mount("127.0.0.1", share) is None


def test_never_more_than_eight_helpers_alive(helpers):
    """M8c with real processes: eight silent shares hold every slot, a ninth
    is refused, and all eight helpers are gone afterwards."""
    server = SilentServer()
    sampler = Sampler(helpers).start()
    attempts, errors, threads, early = [], [], [], []
    lock = threading.Lock()

    def one(i, deadline):
        share = f"vizgui-ci-cap-{i}"
        try:
            attempt = smb.claim_attempt("127.0.0.1", share, deadline)
        except smb.ShareBusy as e:
            with lock:
                errors.append(str(e))
            return
        with lock:
            attempts.append(attempt)
        try:
            reply = macos._run_helper(_silent_request(server, share),
                                      deadline - time.monotonic(), attempt)
        except TimeoutError:
            return
        with lock:
            early.append(reply.get("code"))

    try:
        for i in range(smb.MAX_ATTEMPTS):
            t = threading.Thread(target=one, args=(i, time.monotonic() + 8), daemon=True)
            t.start()
            threads.append(t)
        time.sleep(1.5)
        ninth = threading.Thread(target=one, args=(99, time.monotonic() + 2), daemon=True)
        ninth.start()
        ninth.join(10)
        for t in threads:
            t.join(30)
        reaped = _wait_finished(attempts, 120)
        time.sleep(1)
    finally:
        sampler.stop()
        server.close()
    observe("M8c helper cap", peak_helpers=sampler.peak, refused=errors, reaped=reaped,
            started=len(helpers), answered_early=early)
    if early:
        pytest.skip(f"NetFS answered before the deadline ({early}); slots weren't all held")
    assert sampler.peak <= smb.MAX_ATTEMPTS
    assert errors and "Too many network shares" in errors[0]
    assert reaped and all(h.poll() is not None for h in helpers)
