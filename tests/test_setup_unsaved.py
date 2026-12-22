"""Setup never silently drops a found or paired TV (beta readiness P1-1), and
its buttons show their labels as written (P1-5).

Save / Cancel stay conventional: Save writes and closes; Cancel, Esc and the
window's close button ask Save / Discard / Cancel only when something changed.
"""
import os
from copy import deepcopy
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QCloseEvent, QKeySequence
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox, QPushButton

from vizgui import config
from vizgui.tvremote import samsung
from vizgui.ui import dialogs, mainwindow

TV = {"name": "Living Room TV", "addr": "192.0.2.5", "cast_port": "8009", "uuid": "u-1"}
VLC = {"type": "vlc", "name": "VLC (this PC)"}


@pytest.fixture
def env(monkeypatch):
    app = QApplication.instance() or QApplication([])
    cfg = {"sources": [], "targets": [deepcopy(VLC)],
           "web": {"enabled": False, "port": 8950, "token": "t", "pin": "123456"}}
    monkeypatch.setattr(config, "CFG", deepcopy(cfg))
    monkeypatch.setattr(dialogs, "local_ip", lambda: "127.0.0.1")
    monkeypatch.setattr(dialogs, "lan_cidr", lambda: "127.0.0.0/8")
    monkeypatch.setattr(dialogs.platforms, "firewall_allow_cmd", lambda *a: "")
    monkeypatch.setattr(dialogs, "run_async", lambda fn, done=None: done(fn()) if done else fn())
    monkeypatch.setattr(dialogs, "save_appearance", Mock())
    saved = Mock()
    monkeypatch.setattr(dialogs, "save_config", saved)
    prompts = []

    def fake_show(dialog, finished=None):
        # Record popups instead of showing them; finishing one still runs
        # the dialog's callback, as qtpopups.show_dialog does.
        prompts.append(dialog)
        if finished is not None:
            dialog.finished.connect(finished)
        return dialog
    monkeypatch.setattr(dialogs, "show_dialog", fake_show)

    def found(*devices):
        monkeypatch.setattr(dialogs, "discover_cast_devices",
                            lambda *a, **k: {"devices": [dict(d) for d in devices],
                                             "error": None, "message": ""})

    windows = []

    def setup(**kwargs):
        dialog = dialogs.SetupDialog(None, **kwargs)
        windows.append(dialog)
        return dialog

    yield setup, found, saved, prompts, cfg
    for dialog in windows:
        dialog._discard_confirmed = True
        dialog.close()
    app.processEvents()


def _unsaved_prompts(prompts):
    return [p for p in prompts if isinstance(p, QMessageBox)
            and p.windowTitle() == "Unsaved changes"]


def _choose(prompt, button):
    prompt.button(button).click()


def test_found_tv_is_kept_when_saved_from_the_close_prompt(env):
    setup, found, saved, prompts, _ = env
    found(TV)
    dialog = setup()
    assert any(t.get("addr") == TV["addr"] for t in dialog.targets)   # auto-added
    dialog.reject()                                                     # Cancel / Esc
    (prompt,) = _unsaved_prompts(prompts)
    assert "Not saved yet: Living Room TV" in prompt.text()
    saved.assert_not_called()                        # nothing written yet
    _choose(prompt, QMessageBox.Save)
    saved.assert_called_once()
    assert any(t.get("addr") == TV["addr"] for t in saved.call_args[0][0]["targets"])
    assert dialog.result() == QDialog.Accepted


def test_discard_closes_without_saving_or_touching_targets(env):
    setup, found, saved, prompts, cfg = env
    found(TV)
    dialog = setup()
    dialog.reject()
    (prompt,) = _unsaved_prompts(prompts)
    _choose(prompt, QMessageBox.Discard)
    assert dialog.result() == QDialog.Rejected
    saved.assert_not_called()
    assert config.CFG["targets"] == cfg["targets"]        # live targets unchanged


def test_cancel_in_the_prompt_keeps_editing(env):
    setup, found, saved, prompts, _ = env
    found(TV)
    dialog = setup()
    dialog.show()
    dialog.reject()
    (prompt,) = _unsaved_prompts(prompts)
    _choose(prompt, QMessageBox.Cancel)
    assert dialog.isVisible()
    assert any(t.get("addr") == TV["addr"] for t in dialog.targets)
    saved.assert_not_called()
    dialog.reject()                                      # asks again, once
    assert len(_unsaved_prompts(prompts)) == 2


def test_window_close_button_asks_instead_of_closing(env):
    setup, found, saved, prompts, _ = env
    found(TV)
    dialog = setup()
    dialog.show()
    assert dialog.close() is False                       # close event ignored
    assert dialog.isVisible()
    assert len(_unsaved_prompts(prompts)) == 1
    dialog.reject()                                      # prompt already open: no second one
    assert len(_unsaved_prompts(prompts)) == 1
    saved.assert_not_called()


def test_no_changes_close_without_asking(env):
    setup, found, saved, prompts, _ = env
    found()                                              # nothing on the network
    dialog = setup()
    dialog.reject()
    assert dialog.result() == QDialog.Rejected
    assert _unsaved_prompts(prompts) == []
    saved.assert_not_called()


def test_save_button_saves_without_asking(env):
    setup, found, saved, prompts, _ = env
    found(TV)
    dialog = setup()
    dialog._save()
    saved.assert_called_once()
    assert dialog.result() == QDialog.Accepted
    assert _unsaved_prompts(prompts) == []


def test_completed_samsung_pairing_is_not_dropped(env, monkeypatch):
    setup, found, saved, prompts, _ = env
    found()
    config.CFG["targets"].append({"type": "cast", "name": "Den TV", "addr": "192.0.2.9"})
    monkeypatch.setattr(dialogs, "item_input", lambda p, t, l, items, ok: ok(
        next(i for i in items if "Samsung" in i)))
    monkeypatch.setattr(dialogs, "text_input", lambda p, t, l, ok, text="": ok("192.0.2.9"))
    monkeypatch.setattr(dialogs, "confirm", lambda p, t, x, yes: yes())
    monkeypatch.setattr(samsung, "pair", lambda host: {"tv_brand": "samsung",
                                                       "tv_host": host, "tv_token": "tok"})
    dialog = setup()
    assert not dialog.has_unsaved_changes()
    dialog.tgt_list.setCurrentRow(1)
    dialog._pair()
    assert dialog.targets[1]["tv_token"] == "tok"
    dialog.reject()
    (prompt,) = _unsaved_prompts(prompts)
    assert "Den TV" in prompt.text() and "pair" in prompt.text()
    _choose(prompt, QMessageBox.Save)
    assert saved.call_args[0][0]["targets"][1]["tv_token"] == "tok"


def test_completed_vizio_pairing_changed_in_place_is_noticed(env, monkeypatch):
    setup, found, _, prompts, _ = env
    found()
    config.CFG["targets"].append({"type": "cast", "name": "Vizio", "addr": "192.0.2.7"})
    monkeypatch.setattr(dialogs, "item_input", lambda p, t, l, items, ok: ok(
        dialogs.SetupDialog.PAIR_VIZIO))
    answers = iter(["7345", "1234"])
    monkeypatch.setattr(dialogs, "text_input", lambda p, t, l, ok, text="": ok(next(answers)))
    monkeypatch.setattr(dialogs, "sc_pair_start", lambda addr, port: ("req", 1))
    monkeypatch.setattr(dialogs, "sc_pair_finish", lambda *a: "auth-token")
    monkeypatch.setattr(dialogs, "message", lambda *a, **k: None)
    dialog = setup()
    dialog.tgt_list.setCurrentRow(1)
    dialog._pair()
    assert dialog.targets[1]["auth_token"] == "auth-token"
    dialog.reject()
    (prompt,) = _unsaved_prompts(prompts)
    assert "Vizio" in prompt.text()


def test_connected_setup_asks_before_dropping_server_changes(env):
    setup, found, saved, prompts, _ = env
    found(TV)
    calls = []

    def manage(server, action, **payload):
        calls.append(action)
        if action == "setup_get":
            return {"ok": True, "targets": [dict(VLC)], "tmdb_key": "", "server_vlc": False,
                    "revision": 1, "server": {"id": "s"}}
        if action == "pairing_get":
            return {"ok": True, "pin": "1", "token": "t", "host": "h", "port": 1}
        return {"ok": True, "devices": []}
    remote = Mock(snapshot={"server": {"id": "s"}})
    remote.client.manage_sources = manage
    remote.client.local = True
    import vizgui.ui.admin_pairing as admin_pairing
    original = admin_pairing.ensure_admin
    admin_pairing.ensure_admin = lambda parent, client, ok, *a, **k: ok()
    try:
        dialog = setup(server=remote)
    finally:
        admin_pairing.ensure_admin = original
    assert any(t.get("addr") == TV["addr"] for t in dialog.targets)
    dialog.reject()
    (prompt,) = _unsaved_prompts(prompts)
    _choose(prompt, QMessageBox.Discard)
    assert "setup_save" not in calls
    saved.assert_not_called()


def test_main_window_close_lets_setup_ask_first(env):
    setup, found, saved, prompts, _ = env
    found(TV)
    dialog = setup()
    dialog.show()
    window = Mock(_setup_dialog=dialog)
    event = QCloseEvent()
    mainwindow.MainWindow.closeEvent(window, event)
    assert not event.isAccepted()                    # VizGui stays open
    assert len(_unsaved_prompts(prompts)) == 1
    window.engine.shutdown.assert_not_called()


@pytest.mark.parametrize("kwargs", [{}, {"appearance_only": True}])
def test_button_labels_have_no_accidental_shortcut_markers(env, kwargs):
    """A lone '&' in a Qt label is a keyboard-shortcut marker: "New PIN & QR"
    showed as "New PIN _QR". Labels must display exactly as written."""
    setup, found, *_ = env
    found()
    dialog = setup(**kwargs)
    labels = [b.text() for b in dialog.findChildren(QPushButton)]
    for text in labels:
        assert QKeySequence.mnemonic(text).isEmpty(), text
    if not kwargs:
        assert "New PIN && QR" in labels


def test_real_popup_flow_close_then_discard(env, monkeypatch):
    """Same flow through the real qtpopups.show_dialog (non-modal, shown)."""
    from vizgui import qtpopups
    setup, found, saved, _, _ = env
    monkeypatch.setattr(dialogs, "show_dialog", qtpopups.show_dialog)
    found(TV)
    dialog = setup()
    dialog.show()
    assert dialog.close() is False
    prompt = dialog._unsaved_prompt
    assert isinstance(prompt, QMessageBox) and prompt.isVisible()
    _choose(prompt, QMessageBox.Discard)
    assert not dialog.isVisible() and dialog.result() == QDialog.Rejected
    saved.assert_not_called()


@pytest.mark.parametrize("platform,phrase", [("win32", "an Administrator terminal"),
                                             ("linux", "Run this once in a terminal")])
def test_firewall_hint_says_where_to_run_the_command(env, monkeypatch, platform, phrase):
    # Windows' netsh rule only works from an elevated prompt (P1-12).
    monkeypatch.setattr(dialogs.platforms, "firewall_allow_cmd", lambda *a: "netsh ... rule")
    from vizgui.setupflows import phone as phone_setup
    monkeypatch.setattr(phone_setup.sys, "platform", platform)
    setup = env[0]
    dialog = setup()
    dialog._upd_web()
    assert phrase in dialog.fwhint.text()
    dialog.done(0)
