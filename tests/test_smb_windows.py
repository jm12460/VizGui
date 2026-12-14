"""Windows SMB connections through WNetAddConnection2W (no net use). Runs on
any OS: mpr.dll is replaced by a fake that reads the real ctypes arguments
VizGui builds, so these tests establish VizGui's side of the contract only.
Real Windows behaviour is unverified until tested on Windows
(docs/SMB_NATIVE_VALIDATION.md). Synthetic credentials only."""
import ctypes
import threading
import time
from unittest import mock

import pytest

from vizgui import smb
from vizgui.platforms import windows

SECRET = "SENTINEL-PW-windows-9"


class FakeWNet:
    """Records what WNetAddConnection2W would receive, decoded from the
    ctypes objects VizGui passes (the password pointer is read here, before
    VizGui wipes its buffer)."""
    def __init__(self, code=0, on_call=None):
        self.code, self.on_call, self.calls = code, on_call, []

    def __call__(self, resource_ref, password_ptr, user, flags):
        res = resource_ref._obj
        password = None if password_ptr is None else ctypes.wstring_at(password_ptr)
        self.calls.append({"remote": res.lpRemoteName, "local": res.lpLocalName,
                           "type": res.dwType, "password": password, "user": user,
                           "flags": flags})
        if self.on_call:
            self.on_call()
        return self.code


@pytest.fixture
def wnet(monkeypatch):
    fake = FakeWNet()
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    return fake


def isdir_after_connect(fake):
    return lambda path: bool(fake.calls)


def test_password_is_an_api_argument_and_no_process_is_started(wnet):
    with mock.patch.object(windows.os.path, "isdir", isdir_after_connect(wnet)), \
            mock.patch.object(windows.subprocess, "run") as run, \
            mock.patch.object(windows.subprocess, "Popen") as popen:
        assert windows.mount_share("nas", "media", user="u", domain="WG",
                                   password=SECRET) == r"\\nas\media"
    run.assert_not_called()
    popen.assert_not_called()
    assert wnet.calls == [{"remote": r"\\nas\media", "local": None,
                           "type": windows.RESOURCETYPE_DISK, "password": SECRET,
                           "user": "WG\\u", "flags": windows.CONNECT_TEMPORARY}]


@pytest.mark.parametrize("kwargs, user, password", [
    ({"guest": True, "user": "x", "password": "y"}, "guest", ""),   # explicit empty
    ({}, None, None),                                               # Windows defaults
    ({"user": "u", "password": "p w"}, "u", "p w"),
    ({"user": "josé@corp.example", "password": "пароль"}, "josé@corp.example", "пароль"),
    ({"user": "u", "password": "/delete"}, "u", "/delete"),         # just text now, not a switch
    ({"user": "u", "password": "*"}, "u", "*"),                     # no prompt
])
def test_null_empty_and_supplied_passwords_are_distinguished(wnet, kwargs, user, password):
    with mock.patch.object(windows.os.path, "isdir", isdir_after_connect(wnet)):
        windows.mount_share("nas", "media", **kwargs)
    assert (wnet.calls[0]["user"], wnet.calls[0]["password"]) == (user, password)


def test_password_buffer_is_wiped_after_the_call(monkeypatch):
    seen = {}

    def fake(resource_ref, password_ptr, user, flags):
        seen["ptr"] = password_ptr
        seen["before"] = ctypes.wstring_at(password_ptr)
        return 0

    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    buffers = []
    real = ctypes.create_unicode_buffer
    monkeypatch.setattr(ctypes, "create_unicode_buffer",
                        lambda *a: buffers.append(real(*a)) or buffers[-1])
    assert windows._connect(r"\\nas\media", "u", SECRET) == 0
    assert seen["before"] == SECRET
    assert buffers[0].value == ""


def test_ipv6_server_uses_ipv6_literal_unc(wnet):
    with mock.patch.object(windows.os.path, "isdir", isdir_after_connect(wnet)):
        assert windows.mount_share("fd00::1", "media") == r"\\fd00--1.ipv6-literal.net\media"


def test_existing_usable_connection_is_reused_without_calling_windows(wnet):
    with mock.patch.object(windows.os.path, "isdir", return_value=True):
        assert windows.mount_share("nas", "media", password=SECRET) == r"\\nas\media"
    assert wnet.calls == []


@pytest.mark.parametrize("code, words", [
    (1219, "only one sign-in per server"), (1326, "user name or password"),
    (67, "server or share wasn't found"), (53, "wasn't found"), (1272, "guest"), (31337, "error 31337"),
])
def test_errors_are_mapped_and_never_echo_credentials(monkeypatch, code, words):
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: FakeWNet(code=code))
    with mock.patch.object(windows.os.path, "isdir", return_value=False):
        with pytest.raises(RuntimeError) as exc:
            windows.mount_share("nas", "media", user="SENTINEL-USER", password=SECRET)
    assert words in str(exc.value)
    assert SECRET not in str(exc.value) and "SENTINEL-USER" not in str(exc.value)


def test_credential_conflict_never_disconnects_anything(monkeypatch):
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: FakeWNet(code=1219))
    with mock.patch.object(windows.os.path, "isdir", return_value=False), \
            mock.patch.object(windows.subprocess, "run") as run:
        with pytest.raises(RuntimeError, match="won't disconnect"):
            windows.mount_share("nas", "media", user="u", password="p")
    run.assert_not_called()
    assert not hasattr(windows, "WNetCancelConnection2W")


def test_success_without_an_accessible_folder_is_an_error(wnet):
    with mock.patch.object(windows.os.path, "isdir", return_value=False):
        with pytest.raises(RuntimeError, match="isn't accessible"):
            windows.mount_share("nas", "media")


def test_native_exception_is_reported_without_details(monkeypatch):
    def boom():
        raise OSError(f"mpr failed {SECRET}")
    monkeypatch.setattr(windows, "_wnet_add_connection", boom)
    with mock.patch.object(windows.os.path, "isdir", return_value=False):
        with pytest.raises(RuntimeError) as exc:
            windows.mount_share("nas", "media", password=SECRET)
    assert SECRET not in str(exc.value) and exc.value.__cause__ is None
    assert not smb._attempts


def test_slow_call_times_out_and_keeps_the_share_claimed_until_it_returns(monkeypatch):
    release = threading.Event()
    fake = FakeWNet(on_call=lambda: release.wait(5))
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    with mock.patch.object(windows.os.path, "isdir", return_value=False):
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            windows.mount_share("nas", "media", password=SECRET, timeout=0.2)
        assert time.monotonic() - started < 3
        with pytest.raises(smb.ShareBusy):
            windows.mount_share("nas", "media", password=SECRET, timeout=0.2)
        assert len(fake.calls) == 1             # no second call queued behind the stuck one
        release.set()
        for _ in range(100):
            if not smb._attempts:
                break
            time.sleep(0.01)
    assert not smb._attempts


def test_concurrent_connects_to_one_share_make_one_call(monkeypatch):
    gate = threading.Event()
    fake = FakeWNet(on_call=lambda: gate.wait(5))
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    results = []
    with mock.patch.object(windows.os.path, "isdir", lambda p: bool(fake.calls) and gate.is_set()):
        threads = [threading.Thread(target=lambda: results.append(
            windows.mount_share("nas", "media", timeout=5))) for _ in range(3)]
        for t in threads:
            t.start()
        time.sleep(0.1)
        gate.set()
        for t in threads:
            t.join(5)
    assert results == [r"\\nas\media"] * 3 and len(fake.calls) == 1


# ---- integration-readiness review: lifecycle and conservative defaults ----

def test_user_name_without_password_is_refused_before_contacting_windows(wnet):
    probed = []
    with mock.patch.object(windows.os.path, "isdir", lambda p: probed.append(p)):
        with pytest.raises(smb.SmbInputError, match="Enter the password"):
            windows.mount_share("nas", "media", user="u", password=None)
    assert wnet.calls == [] and probed == [] and not smb._attempts


def test_saved_blank_password_with_user_is_refused_not_sent(wnet):
    from vizgui.sources import mount_smb_entry
    entry = {"server": "nas", "share": "media", "user": "u", "password": ""}
    with mock.patch("vizgui.platforms.mount_share", windows.mount_share), \
            mock.patch.object(windows.os.path, "isdir", return_value=False):
        with pytest.raises(smb.SmbInputError):
            mount_smb_entry(entry)
    assert wnet.calls == [] and entry == {"server": "nas", "share": "media",
                                          "user": "u", "password": ""}


def test_saved_login_is_not_offered_on_windows_until_validated_but_is_honoured(wnet):
    assert windows.system_login_supported() is False
    with mock.patch.object(windows.os.path, "isdir", isdir_after_connect(wnet)):
        windows.mount_share("nas", "media", user="ignored", password="ignored",
                            system_login=True)
    assert (wnet.calls[0]["user"], wnet.calls[0]["password"]) == (None, None)


def test_non_bmp_password_fits_its_buffer(wnet):
    secret = "pw-\U0001F511-\U00010348-end"
    with mock.patch.object(windows.os.path, "isdir", isdir_after_connect(wnet)):
        windows.mount_share("nas", "media", user="u", password=secret)
    assert wnet.calls[0]["password"] == secret


def test_existence_check_is_inside_the_deadline(wnet):
    """os.path.isdir on a UNC path opens an SMB session and can hang; it runs
    on the worker, so the caller still returns at its deadline."""
    release = threading.Event()

    def hanging_isdir(path):
        release.wait(5)
        return False

    with mock.patch.object(windows.os.path, "isdir", hanging_isdir):
        started = time.monotonic()
        with pytest.raises(TimeoutError):
            windows.mount_share("nas", "media", user="u", password=SECRET, timeout=0.2)
        assert time.monotonic() - started < 2
        assert smb._attempts                    # still claimed while the probe hangs
        release.set()
        for _ in range(200):
            if not smb._attempts:
                break
            time.sleep(0.01)
    assert not smb._attempts


def test_connection_completing_after_timeout_is_reused_next_time(monkeypatch):
    release = threading.Event()
    fake = FakeWNet(on_call=lambda: release.wait(5))
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    connected = threading.Event()
    with mock.patch.object(windows.os.path, "isdir", lambda path: connected.is_set()):
        with pytest.raises(TimeoutError):
            windows.mount_share("nas", "media", user="u", password=SECRET, timeout=0.2)
        connected.set()                          # Windows finishes the connection late
        release.set()
        assert windows.mount_share("nas", "media", user="u", password=SECRET,
                                   timeout=5) == r"\\nas\media"
    assert len(fake.calls) == 1
    assert not smb._attempts


def test_outstanding_attempts_are_capped_across_shares(monkeypatch):
    release = threading.Event()
    fake = FakeWNet(code=53, on_call=lambda: release.wait(10))
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    with mock.patch.object(windows.os.path, "isdir", return_value=False):
        for i in range(smb.MAX_ATTEMPTS):
            with pytest.raises(TimeoutError):
                windows.mount_share("nas", f"share{i}", user="u", password=SECRET,
                                    timeout=0.05)
        for _ in range(200):                     # every worker reached the native call
            if len(fake.calls) == smb.MAX_ATTEMPTS:
                break
            time.sleep(0.01)
        with pytest.raises(smb.ShareBusy, match="Too many"):
            windows.mount_share("nas", "another", user="u", password=SECRET, timeout=0.1)
        assert len(fake.calls) == smb.MAX_ATTEMPTS
        assert threading.active_count() < 64
        release.set()
        for _ in range(300):
            if not smb._attempts:
                break
            time.sleep(0.01)
        assert not smb._attempts
        with pytest.raises(RuntimeError, match="wasn't found"):
            windows.mount_share("nas", "another", user="u", password=SECRET, timeout=5)


def test_waiting_for_a_free_slot_succeeds_when_one_frees_up(monkeypatch):
    release = threading.Event()
    fake = FakeWNet(code=53, on_call=lambda: release.wait(10))
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    with mock.patch.object(windows.os.path, "isdir", return_value=False):
        for i in range(smb.MAX_ATTEMPTS):
            with pytest.raises(TimeoutError):
                windows.mount_share("nas", f"share{i}", password=None, timeout=0.05)
        for _ in range(200):
            if len(fake.calls) == smb.MAX_ATTEMPTS:
                break
            time.sleep(0.01)
        threading.Timer(0.2, release.set).start()
        fake.on_call = None
        with pytest.raises(RuntimeError, match="wasn't found"):
            windows.mount_share("nas", "another", timeout=5)
    for _ in range(300):
        if not smb._attempts:
            break
        time.sleep(0.01)
    assert not smb._attempts


def test_thread_start_failure_releases_the_share(wnet, monkeypatch):
    def no_threads(self):
        raise RuntimeError("can't start new thread")
    monkeypatch.setattr(windows.threading.Thread, "start", no_threads)
    with pytest.raises(RuntimeError, match="couldn't start"):
        windows.mount_share("nas", "media", user="u", password=SECRET)
    assert not smb._attempts
