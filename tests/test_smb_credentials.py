"""SMB sign-in modes and the credential lifecycle (Stage 4): existing
configurations keep working unchanged, the new "saved login" mode is explicit,
saving never erases credentials by accident, failed mounts change nothing, and
secrets don't leak. Synthetic values and fakes only; no tool is run."""
import copy
import ctypes
import json
import os
import subprocess
import sys
import time
from unittest import mock

import pytest

from vizgui import config, diagnostics, smb, sources
from vizgui.platforms import linux, macos, windows
from vizgui.source_management import keep_smb_credentials, public_sources, validate_new_source

SECRET = "SENTINEL-PW-stage4-3"
LEGACY = {"name": "NAS", "kind": "smb",
          "smb": {"server": "nas", "share": "media", "user": "u", "domain": "WG",
                  "password": SECRET, "guest": False}}


def qt():
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


# ---- existing configurations ----

@pytest.mark.parametrize("entry, expected", [
    (LEGACY["smb"], {"user": "u", "domain": "WG", "password": SECRET, "guest": False}),
    ({"server": "nas", "share": "media", "user": "u", "password": ""},
     {"user": "u", "domain": "", "password": None, "guest": False}),   # blank: none given
    ({"server": "nas", "share": "media"},
     {"user": "", "domain": "", "password": None, "guest": False}),
    ({"server": "nas", "share": "media", "guest": True, "user": "stale", "password": "stale"},
     {"guest": True}),
])
def test_legacy_entries_mount_with_their_old_meaning(entry, expected):
    before = copy.deepcopy(entry)
    assert smb.mount_arguments(entry) == {"server": "nas", "share": "media", **expected}
    assert entry == before


def test_explicit_modes_and_unknown_modes():
    base = {"server": "nas", "share": "media", "user": "u", "password": "p"}
    assert smb.mount_arguments({**base, "auth": "system"}) == {
        "server": "nas", "share": "media", "system_login": True}
    assert smb.mount_arguments({**base, "auth": "guest"})["guest"] is True
    assert smb.mount_arguments({**base, "auth": "password", "guest": True})["password"] == "p"
    with pytest.raises(smb.SmbInputError, match="isn't recognized"):
        smb.mount_arguments({**base, "auth": "kerberos-from-the-future"})


def test_config_round_trip_keeps_every_field(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONFIG_PATH", str(path))
    original = {"sources": [
        copy.deepcopy(LEGACY),
        {"name": "Win", "kind": "smb", "future_field": {"x": 1},
         "smb": {"server": "fd00::1", "share": "Видео", "auth": "system", "guest": False,
                 "user": "", "domain": "", "password": "", "unknown": "kept"}},
        {"name": "Guest", "kind": "smb", "smb": {"server": "nas", "share": "pub", "guest": True}},
    ], "targets": [], "web": {"enabled": True, "port": 8950, "token": "t", "pin": "000000"}, "auto_next": True,
        "unknown_top": [1, 2]}
    config.save_config(original)
    if os.name != "nt":           # Windows has no POSIX modes (the profile's ACL protects it)
        assert oct(os.stat(path).st_mode & 0o777) == "0o600"
    loaded = config.load_config()
    assert loaded == original                    # nothing added, nothing dropped
    config.save_config(loaded)
    assert json.loads(path.read_text()) == original


# ---- saving through the dialogs ----

def test_editing_a_legacy_share_without_changes_keeps_it_legacy_and_keeps_secrets():
    qt()
    from vizgui.ui.dialogs import SmbDialog
    dlg = SmbDialog(source=LEGACY)
    assert dlg.mode() == smb.AUTH_PASSWORD and dlg.password.text() == ""
    result = keep_smb_credentials(dlg.result_source(), LEGACY, dlg.keeps_credentials())
    assert "auth" not in result["smb"]
    assert result["smb"]["password"] == SECRET and result["smb"]["user"] == "u"


def test_editing_through_the_server_listing_keeps_saved_secrets():
    qt()
    from vizgui.ui.dialogs import SmbDialog
    listed = public_sources([LEGACY])[0]
    assert SECRET not in json.dumps(listed)
    dlg = SmbDialog(source=listed, allow_system=False)
    submitted = validate_new_source(dlg.result_source())
    kept = keep_smb_credentials(submitted, LEGACY, dlg.keeps_credentials())
    assert kept["smb"]["password"] == SECRET and kept["smb"]["domain"] == "WG"


def test_system_login_is_offered_only_where_supported_and_never_hidden_once_saved():
    qt()
    from vizgui.ui.dialogs import SmbDialog
    with mock.patch("vizgui.platforms.system_login_supported", return_value=False):
        assert SmbDialog().auth.findData(smb.AUTH_SYSTEM) == -1
        saved = {"name": "S", "kind": "smb", "smb": {"server": "nas", "share": "m",
                                                     "auth": "system"}}
        dlg = SmbDialog(source=saved)
        assert dlg.mode() == smb.AUTH_SYSTEM          # shown as it is, not silently changed
        assert dlg.result_source()["smb"]["auth"] == "system"
    with mock.patch("vizgui.platforms.system_login_supported", return_value=True):
        dlg = SmbDialog()
        dlg.server.setText("nas"); dlg.share.setText("media")
        dlg.user.setText("typed-before-switching"); dlg.password.setText(SECRET)
        dlg.auth.setCurrentIndex(dlg.auth.findData(smb.AUTH_SYSTEM))
        assert not dlg.password.isEnabled()
        entry = dlg.result_source()["smb"]
        assert entry == {"server": "nas", "share": "media", "guest": False, "user": "",
                         "domain": "", "password": "", "auth": "system"}
    assert SmbDialog(allow_system=False).auth.findData(smb.AUTH_SYSTEM) == -1


def test_switching_modes_is_the_only_way_credentials_are_cleared():
    to_guest = {"kind": "smb", "smb": {"server": "nas", "share": "media", "guest": True,
                                       "user": "", "domain": "", "password": ""}}
    assert keep_smb_credentials(to_guest, LEGACY, True)["smb"]["password"] == ""
    to_system = {"kind": "smb", "smb": {**to_guest["smb"], "guest": False, "auth": "system"}}
    assert keep_smb_credentials(to_system, LEGACY, True)["smb"]["password"] == ""
    blank_edit = {"kind": "smb", "smb": {**to_guest["smb"], "guest": False}}
    assert keep_smb_credentials(blank_edit, LEGACY, True)["smb"]["password"] == SECRET


def test_server_accepts_system_login_only_where_its_os_supports_it():
    raw = {"kind": "smb", "smb": {"server": "nas", "share": "m", "auth": "system",
                                  "user": "u", "password": SECRET}}
    with mock.patch("vizgui.platforms.system_login_supported", return_value=False):
        with pytest.raises(smb.SmbInputError, match="isn't available"):
            validate_new_source(raw)
    with mock.patch("vizgui.platforms.system_login_supported", return_value=True):
        entry = validate_new_source(raw)["smb"]
    assert entry["auth"] == "system" and entry["password"] == entry["user"] == ""
    with pytest.raises(ValueError):
        validate_new_source({"kind": "smb", "smb": {"server": "nas", "share": "m",
                                                    "auth": "bogus"}})
    assert public_sources([{"kind": "smb", "smb": {"server": "n", "share": "m",
                                                   "auth": "system"}}])[0]["system_login"]


# ---- platforms: what each mode sends ----

def test_windows_system_login_sends_no_user_and_no_password(monkeypatch):
    calls = []

    def fake(resource_ref, password_ptr, user, flags):
        calls.append((user, password_ptr))
        return 0
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    with mock.patch.object(windows.os.path, "isdir", lambda p: bool(calls)):
        windows.mount_share(**smb.mount_arguments({"server": "nas", "share": "media",
                                                   "auth": "system", "user": "x",
                                                   "password": "y"}))
    assert calls == [(None, None)]


def test_macos_system_login_sends_no_user_no_password_and_not_guest(tmp_path):
    seen = {}

    class P:
        returncode = 0

        def __init__(self, argv, **kw):
            pass

        def communicate(self, data=None, timeout=None):
            seen["request"] = json.loads(data)
            return json.dumps({"code": 0, "path": str(tmp_path)}).encode(), b""

    with mock.patch.object(macos, "find_mount", return_value=None), \
            mock.patch.object(macos.subprocess, "Popen", P):
        macos.mount_share(**smb.mount_arguments({"server": "nas", "share": "media",
                                                 "auth": "system", "user": "x"}))
    assert seen["request"] == {"url": "smb://nas/media", "user": None, "password": None,
                               "guest": False}


def test_linux_refuses_system_login_instead_of_substituting_another_login():
    with mock.patch.object(linux.subprocess, "run") as run, \
            mock.patch.object(linux, "find_mount", return_value=None):
        with pytest.raises(smb.SmbInputError, match="isn't available on Linux"):
            linux.mount_share(**smb.mount_arguments({"server": "nas", "share": "media",
                                                     "auth": "system"}))
    run.assert_not_called()
    from vizgui.platforms import base
    assert base.system_login_supported() is False and not hasattr(linux, "system_login_supported")


@pytest.mark.parametrize("user, domain, share", [
    ("josé", "DOMÄNE", "Видео"), ("用户", "", "写真 2024"), ("u@corp.example", "", "media$"),
])
def test_unicode_credentials_and_shares_reach_the_os_unchanged(monkeypatch, user, domain, share):
    calls = []

    def fake(resource_ref, password_ptr, account, flags):
        calls.append((resource_ref._obj.lpRemoteName, account, ctypes.wstring_at(password_ptr)))
        return 0
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: fake)
    with mock.patch.object(windows.os.path, "isdir", lambda p: bool(calls)):
        windows.mount_share(**smb.mount_arguments({"server": "nas", "share": share,
                                                   "user": user, "domain": domain,
                                                   "password": "пароль"}))
    account = f"{domain}\\{user}" if domain else user
    assert calls == [(f"\\\\nas\\{share}", account, "пароль")]

    gio = []
    with mock.patch.object(linux.subprocess, "run",
                           lambda cmd, **kw: gio.append((cmd, kw.get("input")))
                           or mock.Mock(returncode=0, stdout="", stderr="")), \
            mock.patch.object(linux, "find_mount", side_effect=[None, "/gvfs/x"]):
        linux.mount_share(**smb.mount_arguments({"server": "nas", "share": share,
                                                 "user": user, "domain": domain,
                                                 "password": "пароль"}))
    assert gio == [(["gio", "mount", f"smb://nas/{share}"], f"{user}\n{domain}\nпароль\n")]


# ---- lifecycle: failures change nothing, nothing leaks ----

def test_failed_mount_changes_neither_the_entry_nor_the_saved_config(monkeypatch):
    source = copy.deepcopy(LEGACY)
    saves = []
    monkeypatch.setattr(config, "save_config", saves.append)
    monkeypatch.setattr(sources.platforms, "mount_share",
                        mock.Mock(side_effect=RuntimeError("The server refused the user name or password")))
    with pytest.raises(RuntimeError):
        sources.source_path(source)
    assert source == LEGACY and saves == []


def test_wrong_password_error_and_every_projection_are_secret_free(monkeypatch):
    from vizgui import library, setupcheck
    cfg = {"sources": [copy.deepcopy(LEGACY)], "targets": [], "web": {}}
    monkeypatch.setattr(setupcheck, "_probe", lambda *a, **k: "open")
    monkeypatch.setattr(setupcheck.platforms, "mount_share",
                        mock.Mock(side_effect=RuntimeError("The server refused the user name or password")))
    status, _, detail = setupcheck.check_source(cfg["sources"][0])
    texts = [detail, json.dumps(public_sources(cfg["sources"])),
             library._cache_signature(cfg["sources"]),
             diagnostics.redact(json.dumps(cfg), cfg)]
    assert status == setupcheck.FAIL
    assert not any(SECRET in t for t in texts)


def test_headless_modules_import_without_qt_or_a_keyring(tmp_path):
    code = ("import sys; sys.modules['PySide6'] = None; sys.modules['keyring'] = None; "
            "import vizgui.smb, vizgui.sources, vizgui.source_management, vizgui.setupcheck; "
            "print('ok')")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "HOME": str(tmp_path),
           "XDG_CONFIG_HOME": str(tmp_path / "config"), "XDG_CACHE_HOME": str(tmp_path / "cache")}
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       timeout=60, env=env, cwd=os.path.dirname(os.path.dirname(__file__)))
    assert p.stdout.strip() == "ok", p.stderr[-2000:]


def test_native_waits_do_not_block_shutdown(monkeypatch):
    import threading
    release = threading.Event()
    names = []

    def slow(resource_ref, password_ptr, user, flags):
        names.extend((t.name, t.daemon) for t in threading.enumerate()
                     if t.name == "vizgui-smb-connect")
        release.wait(5)
        return 0
    monkeypatch.setattr(windows, "_wnet_add_connection", lambda: slow)
    with mock.patch.object(windows.os.path, "isdir", return_value=False):
        with pytest.raises(TimeoutError):
            windows.mount_share("nas", "slow", timeout=0.2)
        # Let the call end while isdir is still faked: afterwards the worker
        # checks the folder, and the real check on Windows looks up "nas" on
        # the network and keeps the share claimed for the next tests (seen on
        # the Windows runners).
        release.set()
        for _ in range(200):
            if not smb._attempts:
                break
            time.sleep(0.01)
    assert not smb._attempts
    assert names == [("vizgui-smb-connect", True)]       # daemon: exit never waits for it
