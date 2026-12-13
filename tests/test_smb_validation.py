"""SMB identifier and credential validation (vizgui/smb.py) and its use at
every entry point and platform boundary. Synthetic values only; no tool is
ever run (subprocess.run is a recorder)."""
import json
import types
from unittest import mock

import pytest

from vizgui import smb, source_admin
from vizgui.platforms import linux, macos, windows
from vizgui.source_management import validate_new_source

OK = types.SimpleNamespace(returncode=0, stdout="", stderr="")


@pytest.mark.parametrize("value, expected", [
    ("nas", "nas"),
    ("NAS-01.local", "NAS-01.local"),
    ("my_nas", "my_nas"),
    ("nas.", "nas"),
    ("192.168.1.50", "192.168.1.50"),
    ("  192.168.1.50 ", "192.168.1.50"),
    ("fd00::1", "fd00::1"),
    ("[fd00:0:0::1]", "fd00::1"),
    ("FD00::A", "fd00::a"),
    ("bücher-nas", "bücher-nas"),
    ("ナス", "ナス"),
    ("सर्वर", "सर्वर"),          # combining marks
])
def test_valid_servers_are_kept(value, expected):
    assert smb.validate_server(value) == expected


@pytest.mark.parametrize("value", [
    "", "   ", 'nas" & "x', "nas\\x", "nas/x", "nas x", "nas\nx", "nas\x00",
    "nas:445", "fe80::1%eth0", "[fe80::1%25eth0]", "nas..local", ".nas",
    "nas;x", "nas'x", "a" * 254, "nas\u202ex", None, 5,
])
def test_invalid_servers_are_refused(value):
    with pytest.raises(smb.SmbInputError):
        smb.validate_server(value)


@pytest.mark.parametrize("value", [
    "media", "My Videos", "media$", "Family & Friends", "Filme #1", "100%",
    "Fotos 📷", "Видео", "فیلم\u200cها",     # ZWNJ is part of Persian words
    "a" * 255, "x+y=z", "[old]",
])
def test_legitimate_share_names_are_kept(value):
    assert smb.validate_share(value) == value


@pytest.mark.parametrize("value", [
    "", " ", 'media" & "x', "media\\", "a/b", "a\\b", ".", "..", "med\nia",
    "med\x00ia", "med\x7fia", "\u202emedia", "a" * 256, None,
])
def test_unsafe_share_names_are_refused(value):
    with pytest.raises(smb.SmbInputError):
        smb.validate_share(value)


def test_credentials_allow_real_account_text_but_not_line_breaks():
    smb.validate_credentials("DOMAIN\\josé", "WORKGROUP", 'p@ss "w0rd"\t;&|$`')
    smb.validate_credentials("user@example.test", "", "")
    smb.validate_credentials("Ünïcødé user", "Domäne", "пароль")
    for bad in ({"user": "u\nx"}, {"domain": "d\rx"}, {"password": "p\nsecond"},
                {"password": "p\rx"}, {"password": "p\x00"}, {"user": "u\x00"},
                {"password": "x" * 4097}, {"user": 7}):
        with pytest.raises(smb.SmbInputError):
            smb.validate_credentials(**bad)


def test_errors_name_the_field_never_the_value():
    secret = "SENTINEL-PW-a1\n"
    with pytest.raises(smb.SmbInputError) as exc:
        smb.validate_credentials("u", "", secret)
    assert "SENTINEL" not in str(exc.value)
    with pytest.raises(smb.SmbInputError) as exc:
        smb.validate_share('SENTINEL-SHARE"')
    assert "SENTINEL" not in str(exc.value)


def test_host_forms_per_platform():
    assert smb.url_host("fd00::1") == "[fd00::1]"
    assert smb.url_host("nas") == "nas"
    assert smb.unc_host("fd00::1") == "fd00--1.ipv6-literal.net"
    assert smb.unc_host("192.168.1.5") == "192.168.1.5"
    assert smb.url_share_lenient("My Videos") == "My Videos"
    assert smb.url_share_lenient("a#b?c%d") == "a%23b%3Fc%25d"


# ---- entry points ----

def test_server_admin_validation_refuses_injection_and_keeps_good_values():
    with pytest.raises(smb.SmbInputError):
        validate_new_source({"kind": "smb", "smb": {"server": "nas", "share": 'm" & "x'}})
    with pytest.raises(smb.SmbInputError):
        validate_new_source({"kind": "smb", "smb": {"server": 'n" & "x', "share": "m"}})
    good = validate_new_source({"kind": "smb", "smb": {"server": "[fd00::1]",
                                                      "share": "My Videos"}})
    assert good["smb"]["server"] == "fd00::1" and good["smb"]["share"] == "My Videos"


def test_admin_dispatch_reports_which_field_is_wrong_without_the_value():
    request = {"action": "add", "source": {"kind": "smb", "smb": {
        "server": "nas", "share": "SENTINEL\"x"}}}
    reply = source_admin.dispatch(None, None, request, local=True)
    assert reply["ok"] is False and "Share" in reply["error"]
    assert "SENTINEL" not in json.dumps(reply)


def test_smb_dialog_refuses_unsafe_values_and_stays_open():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from vizgui.ui.dialogs import SmbDialog
    dlg = SmbDialog()
    dlg.server.setText("nas"); dlg.share.setText('media" & "x')
    dlg.accept()
    assert dlg.result() == 0 and not dlg.error.isHidden() and "Share" in dlg.error.text()
    dlg.share.setText("media"); dlg.password.setText("p\nq")
    dlg.accept()
    assert dlg.result() == 0 and "Password" in dlg.error.text()
    dlg.password.setText("fine")
    dlg.server.setText("[fd00::1]")
    dlg.accept()
    assert dlg.result() == 1
    assert dlg.result_source()["smb"]["server"] == "fd00::1"


# ---- platform boundaries: validated again even if a caller skipped it ----

@pytest.mark.parametrize("module", [linux, macos, windows])
@pytest.mark.parametrize("server, share", [
    ("nas", 'media" & "INERT-MARKER'),
    ('nas" & "INERT-MARKER', "media"),
    ("nas", "media\\"),
    ("nas", "a/b"),
])
def test_platform_mount_refuses_before_any_os_call(module, server, share):
    run, popen = mock.Mock(return_value=OK), mock.Mock()
    with mock.patch.object(module.subprocess, "run", run), \
            mock.patch.object(module.subprocess, "Popen", popen), \
            mock.patch.object(module.os.path, "isdir", return_value=False), \
            mock.patch.object(module, "find_mount", return_value=None):
        with pytest.raises(smb.SmbInputError):
            module.mount_share(server, share, user="u", password="p")
    run.assert_not_called()
    popen.assert_not_called()


@pytest.mark.parametrize("module", [linux, macos, windows])
def test_platform_mount_refuses_line_breaks_in_credentials(module):
    run, popen = mock.Mock(return_value=OK), mock.Mock()
    with mock.patch.object(module.subprocess, "run", run), \
            mock.patch.object(module.subprocess, "Popen", popen), \
            mock.patch.object(module.os.path, "isdir", return_value=False), \
            mock.patch.object(module, "find_mount", return_value=None):
        for creds in ({"password": "line1\nline2"}, {"user": "u\nPASS"},
                      {"domain": "d\n"}):
            with pytest.raises(smb.SmbInputError):
                module.mount_share("nas", "media", **creds)
    run.assert_not_called()
    popen.assert_not_called()


def test_linux_gio_input_is_unchanged_for_valid_values():
    calls = []
    def rec(cmd, **kw):
        calls.append((cmd, kw.get("input")))
        return OK
    with mock.patch.object(linux.subprocess, "run", rec), \
            mock.patch.object(linux, "find_mount", side_effect=[None, "/gvfs/x"]):
        linux.mount_share("nas", "My Videos", user="u", domain="WG", password='p "q"')
    assert calls == [(["gio", "mount", "smb://nas/My Videos"], 'u\nWG\np "q"\n')]


def test_linux_ipv6_server_gets_a_bracketed_url():
    calls = []
    with mock.patch.object(linux.subprocess, "run",
                           lambda cmd, **kw: calls.append(cmd) or OK), \
            mock.patch.object(linux, "find_mount", side_effect=[None, "/gvfs/x"]):
        linux.mount_share("fd00::1", "media", guest=True)
    assert calls == [["gio", "mount", "-a", "smb://[fd00::1]/media"]]


def test_windows_ipv6_uses_ipv6_literal_unc():
    assert windows._unc("fd00::1", "media") == r"\\fd00--1.ipv6-literal.net\media"
