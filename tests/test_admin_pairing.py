"""The admin-code prompt before managing a server on another computer."""
from types import SimpleNamespace
from unittest import mock

from vizgui.ui import admin_pairing


def _run(monkeypatch, client, code="1234-5678"):
    calls = []
    monkeypatch.setattr(admin_pairing, "text_input",
                        lambda parent, title, label, accepted: accepted(code))
    monkeypatch.setattr(admin_pairing, "run_async", lambda fn, done: done(fn()))
    monkeypatch.setattr(admin_pairing, "message", lambda *a, **k: calls.append(("message", a[2])))
    admin_pairing.ensure_admin(None, client, lambda: calls.append("then"),
                               lambda: calls.append("cancelled"))
    return calls


def test_server_machine_or_paired_computer_goes_straight_through(monkeypatch):
    prompt = mock.Mock()
    monkeypatch.setattr(admin_pairing, "text_input", prompt)
    done = []
    admin_pairing.ensure_admin(None, SimpleNamespace(needs_admin=False), lambda: done.append(1))
    assert done == [1] and not prompt.called


def test_right_code_is_saved_then_continues(monkeypatch):
    client = SimpleNamespace(needs_admin=True,
                             admin_pair=mock.Mock(return_value={"ok": True, "admin_token": "t"}))
    remember = mock.Mock()
    monkeypatch.setattr("vizgui.server_client.remember_remote", remember)
    assert _run(monkeypatch, client) == ["then"]
    client.admin_pair.assert_called_once_with("1234-5678")
    remember.assert_called_once_with(client)


def test_wrong_or_locked_code_explains_and_cancels(monkeypatch):
    client = SimpleNamespace(needs_admin=True, admin_pair=lambda code: {"ok": False})
    calls = _run(monkeypatch, client)
    assert calls[-1] == "cancelled" and "not right" in calls[0][1]
    client.admin_pair = lambda code: {"ok": False, "locked": True}
    assert "Too many wrong codes" in _run(monkeypatch, client)[0][1]


def test_share_password_is_not_typed_on_another_computer():
    from PySide6.QtWidgets import QApplication
    from vizgui.ui.dialogs import SmbDialog
    QApplication.instance() or QApplication([])
    here = SmbDialog(None)
    here.server.setText("nas"); here.share.setText("tv"); here.password.setText("pw")
    assert here.result_source()["smb"]["password"] == "pw"
    remote = SmbDialog(None, password_here=False)
    remote.server.setText("nas"); remote.share.setText("tv"); remote.password.setText("pw")
    remote.guest.setChecked(True); remote.guest.setChecked(False)
    assert not remote.password.isEnabled()
    assert remote.result_source()["smb"]["password"] == ""
