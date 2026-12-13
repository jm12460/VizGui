"""macOS SMB mounting through the NetFS helper (no AppleScript). Runs on any
OS: NetFS itself is replaced by fakes, so these tests establish VizGui's side
of the contract only. Real NetFS behaviour is unverified until tested on a
Mac (docs/SMB_NATIVE_VALIDATION.md). Synthetic credentials only."""
import io
import json
import os
import subprocess
import sys
import threading
import time
from unittest import mock

import pytest

from vizgui import smb
from vizgui.platforms import _netfs_mount as helper
from vizgui.platforms import macos

SECRET = "SENTINEL-PW-macos-7"


class FakePopen:
    """Stands in for the helper process; records argv and stdin."""
    instances = []

    def __init__(self, argv, reply=None, hang=False, **kw):
        self.argv, self.kw = argv, kw
        self.reply = {"code": 0, "path": None} if reply is None else reply
        self.hang = hang
        self.input = None
        self.killed = False
        self.returncode = None
        self.stdin = self.stdout = None
        self.released = threading.Event()
        FakePopen.instances.append(self)

    def communicate(self, data=None, timeout=None):
        if data is not None:
            self.input = data
        if self.hang and not self.killed:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        self.returncode = 0
        return json.dumps(self.reply).encode(), b""

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        if self.hang:                       # the reaper: exits only when released
            self.released.wait(5)
        self.returncode = -9 if self.killed else 0
        return self.returncode


def popen_factory(**opts):
    FakePopen.instances = []
    return lambda argv, **kw: FakePopen(argv, **opts, **kw)


@pytest.fixture
def no_mount():
    with mock.patch.object(macos, "find_mount", return_value=None):
        yield


def test_password_goes_to_helper_stdin_never_argv_and_no_osascript(no_mount, tmp_path):
    with mock.patch.object(macos.subprocess, "Popen",
                           popen_factory(reply={"code": 0, "path": str(tmp_path)})), \
            mock.patch.object(macos.subprocess, "run") as run:
        assert macos.mount_share("nas", "media", user="u", password=SECRET) == str(tmp_path)
    run.assert_not_called()                 # no osascript (or any other tool)
    p = FakePopen.instances[0]
    assert p.argv == [sys.executable, "-I", "-S", macos._HELPER]
    assert not any(SECRET in a for a in p.argv)
    assert "env" not in p.kw
    request = json.loads(p.input)
    assert request == {"url": "smb://u@nas/media", "user": None,
                       "password": SECRET, "guest": False}


@pytest.mark.parametrize("kwargs, url, password, guest", [
    ({"user": "josé", "domain": "WG", "password": "p"}, "smb://WG;jos%C3%A9@nas/My%20Videos", "p", False),
    ({"guest": True, "user": "ignored", "password": "ignored"}, "smb://nas/My%20Videos", None, True),
    ({"user": "u"}, "smb://u@nas/My%20Videos", None, False),      # no password: absent
    ({}, "smb://nas/My%20Videos", None, False),
])
def test_url_and_credentials_are_encoded_not_interpolated(no_mount, tmp_path, kwargs, url,
                                                          password, guest):
    with mock.patch.object(macos.subprocess, "Popen",
                           popen_factory(reply={"code": 0, "path": str(tmp_path)})):
        macos.mount_share("nas", "My Videos", **kwargs)
    request = json.loads(FakePopen.instances[0].input)
    assert (request["url"], request["password"], request["guest"]) == (url, password, guest)


def test_ipv6_and_reserved_characters_are_encoded(no_mount, tmp_path):
    with mock.patch.object(macos.subprocess, "Popen",
                           popen_factory(reply={"code": 0, "path": str(tmp_path)})):
        macos.mount_share("fd00::1", "a#b%c&d", user="u@corp", password="x")
    assert json.loads(FakePopen.instances[0].input)["url"] == "smb://u%40corp@[fd00::1]/a%23b%25c%26d"


@pytest.mark.parametrize("code, words", [
    (80, "user name or password"), (2, "no share"), (-5998, "no share"), (-6003, "no share"),
    (65, "unreachable"), (-128, "password"), (12345, "error 12345"),
    ("no-netfs", "NetFS"), ("native-error", "error native-error"),
])
def test_errors_are_mapped_from_codes_and_never_echo_credentials(no_mount, code, words):
    with mock.patch.object(macos.subprocess, "Popen",
                           popen_factory(reply={"code": code, "path": None})):
        with pytest.raises(RuntimeError) as exc:
            macos.mount_share("nas", "media", user="SENTINEL-USER", password=SECRET)
    assert words in str(exc.value)
    assert SECRET not in str(exc.value) and "SENTINEL-USER" not in str(exc.value)


def test_already_mounted_falls_back_to_finding_the_mount(tmp_path):
    with mock.patch.object(macos, "find_mount", side_effect=[None, None, str(tmp_path)]), \
            mock.patch.object(macos.subprocess, "Popen",
                              popen_factory(reply={"code": 17, "path": None})):
        assert macos.mount_share("nas", "media") == str(tmp_path)


def test_reported_path_must_be_a_real_absolute_folder(tmp_path):
    with mock.patch.object(macos, "find_mount", side_effect=[None, None, str(tmp_path)]), \
            mock.patch.object(macos.subprocess, "Popen",
                              popen_factory(reply={"code": 0, "path": "relative/x"})):
        assert macos.mount_share("nas", "media") == str(tmp_path)


def test_existing_mount_is_reused_without_starting_the_helper(tmp_path):
    with mock.patch.object(macos, "find_mount", return_value=str(tmp_path)), \
            mock.patch.object(macos.subprocess, "Popen") as popen:
        assert macos.mount_share("nas", "media", password=SECRET) == str(tmp_path)
    popen.assert_not_called()


# find_mount against ``mount`` output in the format macOS 15 and 26 printed
# on the GitHub runners: server and share URL-encoded, the mountpoint as is.
MOUNT_TABLE = "\n".join([
    "/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)",
    "devfs on /dev (devfs, local, nobrowse)",
    "//vizsmbci@192.168.64.7/vizgui-media on /Volumes/vizgui-media "
    "(smbfs, nodev, nosuid, mounted by runner)",
    "//vizsmbci@192.168.64.7/VizGui%20Media%20CI on /Volumes/VizGui Media CI "
    "(smbfs, nodev, nosuid, mounted by runner)",
    "//vizsmbci@192.168.64.7/%D0%92%D0%B8%D0%B4%D0%B5%D0%BE%20CI on /Volumes/Видео CI "
    "(smbfs, nodev, nosuid, mounted by runner)",
    "//u@nas/100%25%20Media on /Volumes/100% Media (smbfs, nodev, nosuid, mounted by u)",
    "//u@nas/a%2520b on /Volumes/a%20b (smbfs, nodev, nosuid, mounted by u)",
    "//u@nas/Kids%20%26%20Films on /Volumes/Kids & Films (smbfs, nodev, nosuid, mounted by u)",
    "//u@nas/C++%20Media on /Volumes/C++ Media (smbfs, nodev, nosuid, mounted by u)",
    "//u@nas/Media%20(2) on /Volumes/Media (2) (smbfs, nodev, nosuid, mounted by u)",
    "//u@nas/Media%202 on /Volumes/Media 2 (smbfs, nodev, nosuid, mounted by u)",
    "//u@nas/Media2 on /Volumes/Media2 (smbfs, nodev, nosuid, mounted by u)",
    "//u@nas-a/Shows on /Volumes/Shows (smbfs, nodev, nosuid, mounted by u)",
    "//u@nas-b/Shows on /Volumes/Shows-1 (smbfs, nodev, nosuid, mounted by u)",
    "//GUEST:@10.0.0.5/Public on /Volumes/Public (smbfs, nodev, nosuid, mounted by u)",
    "//10.0.0.6/Open on /Volumes/Open (smbfs, nodev, nosuid, mounted by u)",
])


@pytest.fixture
def mount_table():
    """``mount`` prints MOUNT_TABLE; every mountpoint in it exists."""
    with mock.patch.object(macos.subprocess, "run",
                           return_value=mock.Mock(stdout=MOUNT_TABLE)), \
            mock.patch.object(macos.os.path, "isdir", return_value=True):
        yield


@pytest.mark.parametrize("server,share,path", [
    ("192.168.64.7", "vizgui-media", "/Volumes/vizgui-media"),
    ("192.168.64.7", "VizGui Media CI", "/Volumes/VizGui Media CI"),     # spaces
    ("192.168.64.7", "Видео CI", "/Volumes/Видео CI"),                   # non-ASCII
    ("192.168.64.7", "видео ci", "/Volumes/Видео CI"),                   # SMB names ignore case
    ("nas", "100% Media", "/Volumes/100% Media"),                        # literal %
    ("nas", "a%20b", "/Volumes/a%20b"),                                  # literal "%20"
    ("nas", "Kids & Films", "/Volumes/Kids & Films"),                    # encoded reserved char
    ("nas", "C++ Media", "/Volumes/C++ Media"),                          # "+" isn't a space
    ("nas", "Media (2)", "/Volumes/Media (2)"),                          # " (" in the mountpoint
    ("nas", "Media 2", "/Volumes/Media 2"),
    ("nas", "Media2", "/Volumes/Media2"),
    ("nas-a", "Shows", "/Volumes/Shows"),                                # same share, two servers
    ("nas-b", "Shows", "/Volumes/Shows-1"),
    ("10.0.0.5", "Public", "/Volumes/Public"),                           # guest
    ("10.0.0.6", "Open", "/Volumes/Open"),                               # no user
])
def test_find_mount_decodes_the_names_mount_prints(mount_table, server, share, path):
    assert macos.find_mount(server, share) == path


@pytest.mark.parametrize("server,share", [
    ("192.168.64.7", "VizGui%20Media%20CI"),   # decoded once: the encoded form isn't the name
    ("nas", "a b"),                            # "a%2520b" is the share "a%20b"
    ("nas", "100%25 Media"),
    ("nas", "C   Media"),
    ("nas", "Media"),                          # prefix of other shares
    ("nas", "Media (3)"),
    ("nas", "Kids"),
    ("nas", "Shows"),                          # only on nas-a and nas-b
    ("nas-c", "Shows"),
    ("nas-a.local", "Shows"),
    ("192.168.64", "vizgui-media"),
    ("192.168.64.70", "vizgui-media"),
    ("vizsmbci", "vizgui-media"),              # the user isn't the server
    ("dev", "disk3s1s1"),                      # not an SMB mount
])
def test_find_mount_matches_server_and_share_exactly(mount_table, server, share):
    assert macos.find_mount(server, share) is None


def test_find_mount_needs_the_mountpoint_to_exist(mount_table):
    with mock.patch.object(macos.os.path, "isdir", return_value=False):
        assert macos.find_mount("192.168.64.7", "VizGui Media CI") is None


def test_timeout_kills_the_helper_and_keeps_the_share_claimed_until_it_exits(no_mount):
    factory = popen_factory(hang=True)
    with mock.patch.object(macos.subprocess, "Popen", factory):
        started = time.monotonic()
        with pytest.raises(TimeoutError) as exc:
            macos.mount_share("nas", "media", password=SECRET, timeout=0.2)
        assert time.monotonic() - started < 3
        assert SECRET not in str(exc.value)
        stuck = FakePopen.instances[0]
        assert stuck.killed
        # The killed helper hasn't exited yet: a second attempt doesn't start
        # another helper behind it, it waits (bounded) and reports busy.
        with pytest.raises(smb.ShareBusy):
            macos.mount_share("nas", "media", password=SECRET, timeout=0.2)
        assert len(FakePopen.instances) == 1
        stuck.released.set()                # now it exits; the reaper frees the share
        for _ in range(100):
            if not smb._attempts:
                break
            time.sleep(0.01)
        assert not smb._attempts


def test_concurrent_mounts_of_one_share_run_one_helper(tmp_path):
    mounted = []
    gate = threading.Event()

    class Slow(FakePopen):
        def communicate(self, data=None, timeout=None):
            self.input = data
            gate.wait(5)
            mounted.append(str(tmp_path))
            return json.dumps({"code": 0, "path": str(tmp_path)}).encode(), b""

    FakePopen.instances = []
    with mock.patch.object(macos, "find_mount", side_effect=lambda s, sh: mounted[0] if mounted else None), \
            mock.patch.object(macos.subprocess, "Popen", lambda argv, **kw: Slow(argv, **kw)):
        results = []
        threads = [threading.Thread(target=lambda: results.append(
            macos.mount_share("nas", "media", timeout=5))) for _ in range(3)]
        for t in threads:
            t.start()
        time.sleep(0.1)
        gate.set()
        for t in threads:
            t.join(5)
    assert results == [str(tmp_path)] * 3
    assert len(FakePopen.instances) == 1


def test_frozen_builds_refuse_clearly_and_release_the_share(no_mount):
    with mock.patch.object(macos.sys, "frozen", True, create=True):
        with pytest.raises(RuntimeError, match="isn't supported"):
            macos.mount_share("nas", "media")
    assert not smb._attempts


# ---- the helper itself ----

class FakeNative:
    def __init__(self, result=(0, "/Volumes/media"), error=None):
        self.result, self.error, self.calls = result, error, []

    def mount(self, url, user, password, guest):
        self.calls.append((url, user, password, guest))
        if self.error:
            raise self.error
        return self.result


def run_main(request_bytes, native=None, factory_error=None):
    out = io.StringIO()

    def factory():
        if factory_error:
            raise factory_error
        return native

    helper.main(stdin=io.BytesIO(request_bytes), stdout=out, native_factory=factory)
    return json.loads(out.getvalue()), out.getvalue()


def test_helper_passes_the_request_to_netfs_and_returns_only_code_and_path():
    native = FakeNative()
    req = {"url": "smb://u@nas/media", "user": None, "password": SECRET, "guest": False}
    reply, raw = run_main(json.dumps(req).encode(), native)
    assert reply == {"code": 0, "path": "/Volumes/media"}
    assert native.calls == [("smb://u@nas/media", None, SECRET, False)]
    assert SECRET not in raw


@pytest.mark.parametrize("payload", [
    b"not json", b"[]", json.dumps({"url": "http://x", "guest": False}).encode(),
    json.dumps({"url": "smb://n/s", "guest": "yes"}).encode(),
    json.dumps({"url": "smb://n/s", "password": 5, "guest": False}).encode(),
])
def test_helper_rejects_malformed_requests_without_calling_netfs(payload):
    native = FakeNative()
    reply, _ = run_main(payload, native)
    assert reply["code"] == "bad-request" and native.calls == []


def test_helper_never_echoes_native_exceptions():
    native = FakeNative(error=OSError(f"boom {SECRET}"))
    req = {"url": "smb://nas/media", "user": None, "password": SECRET, "guest": False}
    reply, raw = run_main(json.dumps(req).encode(), native)
    assert reply == {"code": "native-error", "path": None} and SECRET not in raw


def test_helper_runs_standalone_with_isolated_python_and_reports_missing_netfs():
    """Really runs the helper as macOS would (python -I <file>, request on
    stdin). Off macOS the frameworks are absent, so it must say no-netfs."""
    if sys.platform == "darwin":
        pytest.skip("would call the real NetFS")
    req = {"url": "smb://nas/media", "user": None, "password": SECRET, "guest": False}
    p = subprocess.run([sys.executable, "-I", "-S", macos._HELPER], input=json.dumps(req).encode(),
                       capture_output=True, timeout=30, env={"PATH": os.environ.get("PATH", "")})
    assert p.returncode == 0
    assert json.loads(p.stdout) == {"code": "no-netfs", "path": None}
    assert SECRET.encode() not in p.stdout + p.stderr


def test_end_to_end_off_macos_reports_netfs_missing(no_mount):
    if sys.platform == "darwin":
        pytest.skip("would call the real NetFS")
    with pytest.raises(RuntimeError, match="NetFS"):
        macos.mount_share("nas", "media", user="u", password=SECRET, timeout=30)


def test_no_applescript_anywhere_in_the_package():
    root = os.path.dirname(os.path.dirname(os.path.abspath(macos.__file__)))
    hits = []
    for folder, _, files in os.walk(root):
        for name in files:
            if name.endswith(".py"):
                with open(os.path.join(folder, name), encoding="utf-8") as f:
                    if "osascript" in f.read():
                        hits.append(name)
    assert hits == []


# ---- integration-readiness review: helper lifecycle ----

def wait_until_released(seconds=3):
    end = time.monotonic() + seconds
    while smb._attempts and time.monotonic() < end:
        time.sleep(0.01)
    return not smb._attempts


def test_reaper_waits_for_the_helper_not_for_its_inherited_pipes(no_mount):
    """A process NetFS started could hold the helper's stdout open after the
    helper dies; communicate() would then wait for it, wait() doesn't."""
    class PipeHeld(FakePopen):
        def communicate(self, data=None, timeout=None):
            if data is not None:
                self.input = data
            if not self.killed:
                raise subprocess.TimeoutExpired(self.argv, timeout)
            threading.Event().wait(30)       # stdout never reaches EOF
            raise AssertionError("reaper must not read the helper's stdout")

    with mock.patch.object(macos.subprocess, "Popen", lambda argv, **kw: PipeHeld(argv, **kw)):
        with pytest.raises(TimeoutError):
            macos.mount_share("nas", "media", password=SECRET, timeout=0.1)
    assert wait_until_released()


def test_reaper_thread_failure_still_releases_the_share(no_mount, monkeypatch):
    with mock.patch.object(macos.subprocess, "Popen", popen_factory(hang=True)):
        def no_threads(self):
            raise RuntimeError("can't start new thread")
        monkeypatch.setattr(macos.threading.Thread, "start", no_threads)
        with pytest.raises(TimeoutError):
            macos.mount_share("nas", "media", password=SECRET, timeout=0.1)
    assert FakePopen.instances[0].killed and not smb._attempts


def test_interrupted_wait_kills_the_helper_and_releases_the_share(no_mount):
    class Interrupted(FakePopen):
        def communicate(self, data=None, timeout=None):
            raise KeyboardInterrupt

    with mock.patch.object(macos.subprocess, "Popen", lambda argv, **kw: Interrupted(argv, **kw)):
        with pytest.raises(KeyboardInterrupt):
            macos.mount_share("nas", "media", password=SECRET, timeout=5)
    assert FakePopen.instances[-1].killed
    assert wait_until_released()


def test_helpers_are_capped_across_shares(no_mount):
    factory = popen_factory(hang=True)
    with mock.patch.object(macos.subprocess, "Popen", factory):
        for i in range(smb.MAX_ATTEMPTS):
            with pytest.raises(TimeoutError):
                macos.mount_share("nas", f"share{i}", password=SECRET, timeout=0.05)
        with pytest.raises(smb.ShareBusy, match="Too many"):
            macos.mount_share("nas", "another", password=SECRET, timeout=0.1)
        assert len(FakePopen.instances) == smb.MAX_ATTEMPTS
        for p in FakePopen.instances:
            p.released.set()
        assert wait_until_released()


class FakeCF:
    """Just enough CoreFoundation for Native.mount, with handles as ints."""
    STRING, URL, OTHER = 7, 29, 99

    def __init__(self, item_type):
        self.item_type, self.next, self.released, self.types = item_type, 100, [], {}
        self.array = None

    def _new(self, kind):
        self.next += 1
        self.types[self.next] = kind
        return self.next

    def CFStringCreateWithCString(self, alloc, data, enc):
        return self._new(self.STRING)

    def CFURLCreateWithString(self, alloc, s, base):
        return self._new(self.URL)

    def CFDictionaryCreateMutable(self, *a):
        return self._new(self.OTHER)

    def CFDictionarySetValue(self, *a):
        pass

    def CFArrayGetCount(self, ref):
        return 1

    def CFArrayGetValueAtIndex(self, ref, i):
        return self._new(self.item_type)

    def CFGetTypeID(self, ref):
        return self.types[ref]

    def CFStringGetTypeID(self):
        return self.STRING

    def CFStringGetCString(self, ref, buf, size, enc):
        buf.value = b"/Volumes/media"
        return 1

    def CFRelease(self, ref):
        self.released.append(ref)


def native_with(cf):
    import ctypes
    native = object.__new__(helper.Native)
    native.ctypes, native.cf = ctypes, cf
    native.key_cb = native.val_cb = native.true = 1

    class NF:
        def NetFSMountURLSync(self, url, path, user, pw, opts, mopts, points):
            cf.array = cf._new(FakeCF.OTHER)
            points._obj.value = cf.array
            return 0
    native.nf = NF()
    return native


def test_helper_never_releases_the_mountpoints_array_and_releases_what_it_created():
    cf = FakeCF(FakeCF.STRING)
    assert native_with(cf).mount("smb://nas/media", None, SECRET, False) == (0, "/Volumes/media")
    assert cf.array not in cf.released
    created = {ref for ref, kind in cf.types.items() if ref != cf.array and ref < cf.array}
    assert created == set(cf.released)


def test_helper_ignores_a_mountpoint_that_isnt_a_string():
    cf = FakeCF(FakeCF.URL)
    assert native_with(cf).mount("smb://nas/media", None, None, True) == (0, None)
