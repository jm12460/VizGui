"""Callback-based popup behavior, tested without devices or real settings."""
from copy import deepcopy
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QInputDialog, QListWidget, QMessageBox,
)

from vizgui import qtpopups as popups
from vizgui.ui import dialogs as module


@pytest.fixture
def app():
    application = QApplication.instance() or QApplication([])
    yield application
    application.processEvents()


@pytest.fixture
def parent(app):
    dialog = QDialog()
    dialog.show()
    yield dialog
    popups.dismiss_dialogs(dialog)
    dialog.deleteLater()


def assert_nonmodal(dialog):
    assert dialog.isVisible()
    assert not dialog.isModal()
    assert dialog.windowModality() == Qt.NonModal


def test_message_lifetime_and_nonmodal(parent, app):
    dialog = popups.message(parent, "Error", "A test error", QMessageBox.Warning)
    assert_nonmodal(dialog)
    assert dialog in parent._popup_dialogs
    dialog.button(QMessageBox.Ok).click()
    assert dialog not in parent._popup_dialogs


@pytest.mark.parametrize("answer", ["yes", "no", "close"])
def test_confirmation_requires_explicit_yes(parent, answer):
    accepted = Mock()
    dialog = popups.confirm(parent, "Clear", "Clear test history?", accepted)
    assert_nonmodal(dialog)
    if answer == "close":
        dialog.reject()
    else:
        dialog.button(QMessageBox.Yes if answer == "yes" else QMessageBox.No).click()
    assert accepted.call_count == (1 if answer == "yes" else 0)


@pytest.mark.parametrize("accept", [True, False])
def test_text_and_item_inputs(parent, accept):
    for create in (
        lambda cb: popups.text_input(parent, "Name", "Name:", cb, text="original"),
        lambda cb: popups.item_input(parent, "Device", "Select:", ["one", "two"], cb),
    ):
        callback = Mock()
        dialog = create(callback)
        assert_nonmodal(dialog)
        dialog.setTextValue("two")
        if accept:
            dialog.accept()
            callback.assert_called_once_with("two")
        else:
            dialog.reject()
            callback.assert_not_called()


def test_directory_picker_is_nonmodal_and_cancel_is_safe(parent):
    callback = Mock()
    dialog = popups.directory_input(parent, callback)
    assert_nonmodal(dialog)
    assert dialog.testOption(QFileDialog.DontUseNativeDialog)
    assert dialog.fileMode() == QFileDialog.Directory
    dialog.reject()
    callback.assert_not_called()


def test_save_picker_is_nonmodal_and_returns_the_chosen_path(parent, tmp_path):
    callback = Mock()
    dialog = popups.save_file_input(parent, "Save", "report.txt", callback)
    assert_nonmodal(dialog)
    assert dialog.acceptMode() == QFileDialog.AcceptSave
    assert dialog.testOption(QFileDialog.DontUseNativeDialog)
    dialog.reject()
    callback.assert_not_called()
    dialog = popups.save_file_input(parent, "Save", "report.txt", callback)
    dialog.setDirectory(str(tmp_path))
    dialog.selectFile(str(tmp_path / "report.txt"))
    dialog.accept()
    callback.assert_called_once_with(str(tmp_path / "report.txt"))


def test_diagnostics_dialog_saves_and_opens_the_logs(parent, tmp_path, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QPushButton
    dialog = module.show_diagnostics_dialog(parent, "## VizGui diagnostics\nreport")
    buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
    assert {"Copy", "Save…", "Open logs folder"} <= set(buttons)

    target = tmp_path / "out.txt"
    monkeypatch.setattr(module, "save_file_input",
                        lambda parent, title, name, accepted: accepted(str(target)))
    buttons["Save…"].click()
    assert target.read_text(encoding="utf-8") == "## VizGui diagnostics\nreport\n"
    assert buttons["Save…"].text() == "Saved ✓"

    opened = []
    monkeypatch.setattr(QDesktopServices, "openUrl",
                        staticmethod(lambda url: opened.append(url.toLocalFile()) or True))
    buttons["Open logs folder"].click()
    from vizgui.paths import LOG_DIR
    assert opened == [LOG_DIR]
    dialog.reject()


def test_open_logs_folder_says_where_they_are_if_nothing_opens(parent, monkeypatch):
    from PySide6.QtGui import QDesktopServices
    from vizgui.paths import LOG_DIR
    monkeypatch.setattr(QDesktopServices, "openUrl", staticmethod(lambda url: False))
    shown = []
    monkeypatch.setattr(module, "message", lambda p, title, text, *a, **k: shown.append(text))
    assert module.open_logs_folder(parent) is False
    assert shown and LOG_DIR in shown[0]


def test_closing_parent_cancels_pending_input(parent):
    callback = Mock()
    child = popups.text_input(parent, "Name", "Name:", callback)
    parent.reject()
    assert not child.isVisible()
    assert parent._popup_dialogs == []
    callback.assert_not_called()


@pytest.fixture
def setup(monkeypatch, app):
    cfg = {"sources": [], "targets": [{"type": "cast", "addr": "test-tv", "name": "TV"}],
           "web": {"enabled": False, "port": 8950, "token": "test-token"}}
    monkeypatch.setattr(module.config, "CFG", deepcopy(cfg))
    monkeypatch.setattr(module, "local_ip", lambda: "127.0.0.1")
    monkeypatch.setattr(module, "lan_cidr", lambda: "127.0.0.0/8")
    monkeypatch.setattr(module.platforms, "firewall_allow_cmd", lambda *args: "")
    monkeypatch.setattr(module.SetupDialog, "_autoscan", lambda self: None)
    monkeypatch.setattr(module, "save_config", Mock())
    monkeypatch.setattr(module, "save_appearance", Mock())
    dialog = module.SetupDialog()
    popups.show_dialog(dialog)
    yield dialog
    dialog.reject()


def test_setup_test_connection_checks_unsaved_edits(setup, monkeypatch):
    from vizgui import setupcheck
    seen, shown = {}, []

    def fake_run(sources, targets):
        seen["targets"] = targets
        return [(setupcheck.FAIL, "TV", "No answer")]

    monkeypatch.setattr(setupcheck, "run", fake_run)
    monkeypatch.setattr(module, "run_async", lambda fn, done: done(fn()))
    monkeypatch.setattr(module, "message", lambda parent, title, text, icon=None: shown.append(
        (title, text, icon)))
    setup.targets.append({"type": "vlc", "name": "VLC"})       # not saved yet
    setup.b_test.click()
    assert [t["type"] for t in seen["targets"]] == ["cast", "vlc"]
    assert shown == [("Test connection", "1 problem found.\n\n✗  TV: No answer",
                      module.QMessageBox.Warning)]
    assert setup.b_test.isEnabled() and setup.b_test.text() == "Test connection"
    module.save_config.assert_not_called()


def test_new_pin_that_cannot_be_saved_is_reported(setup, monkeypatch):
    shown = []
    setup.win = Mock(new_pairing=Mock(side_effect=OSError("disk full")))
    monkeypatch.setattr(module, "confirm", lambda parent, title, text, accepted: accepted())
    monkeypatch.setattr(module, "message", lambda parent, title, text, icon=None: shown.append(
        (title, text, icon)))
    setup._new_pairing()
    setup.win.new_pairing.assert_called_once()
    from vizgui.engine import Engine
    assert shown == [("New PIN & QR", Engine.NEW_PAIRING_NOT_SAVED, module.QMessageBox.Warning)]


def test_setup_cancel_does_not_mutate_nested_targets(setup):
    assert_nonmodal(setup)
    setup.targets[0]["auth_token"] = "new-test-token"
    setup.reject()
    assert "auth_token" not in module.config.CFG["targets"][0]
    module.save_config.assert_not_called()


def test_add_folder_requires_both_picker_and_name_acceptance(setup, tmp_path):
    setup._add_source()
    picker = setup._popup_dialogs[-1]
    picker.setDirectory(str(tmp_path))
    picker.accept()
    naming = setup._popup_dialogs[-1]
    assert isinstance(naming, QInputDialog)
    naming.reject()
    assert setup.sources == []
    setup._add_source()
    setup._popup_dialogs[-1].setDirectory(str(tmp_path))
    setup._popup_dialogs[-1].accept()
    setup._popup_dialogs[-1].setTextValue("Test media")
    setup._popup_dialogs[-1].accept()
    assert setup.sources == [{"name": "Test media", "path": str(tmp_path)}]


@pytest.mark.parametrize("save_anyway", [True, False])
def test_smb_failure_requires_confirmation(setup, monkeypatch, save_anyway):
    monkeypatch.setattr(module, "mount_smb_entry", Mock(side_effect=RuntimeError("offline")))
    setup._add_smb()
    smb = setup._popup_dialogs[-1]
    assert_nonmodal(smb)
    smb.server.setText("test-nas")
    smb.share.setText("media")
    smb.accept()
    confirm = setup._popup_dialogs[-1]
    assert_nonmodal(confirm)
    confirm.button(QMessageBox.Yes if save_anyway else QMessageBox.No).click()
    assert len(setup.sources) == (1 if save_anyway else 0)
    module.save_config.assert_not_called()


def test_device_selection_only_adds_on_accept(setup):
    devices = [{"addr": "other-tv", "name": "Other TV"}]
    setup._scan_done(devices)
    picker = setup._popup_dialogs[-1]
    assert_nonmodal(picker)
    picker.reject()
    assert len(setup.targets) == 1
    setup._scan_done(devices)
    setup._popup_dialogs[-1].accept()
    assert setup.targets[-1]["addr"] == "other-tv"


def test_pairing_stages_wait_for_acceptance_and_remain_local_until_save(setup, monkeypatch):
    start = Mock(return_value=("request-token", "challenge"))
    finish = Mock(return_value="paired-test-token")
    monkeypatch.setattr(module, "sc_pair_start", start)
    monkeypatch.setattr(module, "sc_pair_finish", finish)
    setup.tgt_list.setCurrentRow(0)
    setup._pair()
    brand = setup._popup_dialogs[-1]
    assert_nonmodal(brand)
    assert brand.textValue() == "Vizio SmartCast"          # first choice
    brand.accept()
    port = setup._popup_dialogs[-1]
    assert_nonmodal(port)
    start.assert_not_called()
    port.accept()
    start.assert_called_once_with("test-tv", "7345")
    code = setup._popup_dialogs[-1]
    assert_nonmodal(code)
    finish.assert_not_called()
    code.setTextValue("1234")
    code.accept()
    finish.assert_called_once_with("test-tv", "7345", "request-token", "1234", "challenge")
    assert setup.targets[0]["auth_token"] == "paired-test-token"
    assert "auth_token" not in module.config.CFG["targets"][0]
    module.save_config.assert_not_called()


def test_setup_close_cancels_pairing_without_network_calls(setup, monkeypatch):
    start = Mock()
    monkeypatch.setattr(module, "sc_pair_start", start)
    setup.tgt_list.setCurrentRow(0)
    setup._pair()
    setup.reject()
    assert setup._popup_dialogs == []
    start.assert_not_called()


def test_setup_saves_only_after_explicit_save(setup):
    setup.sources.append({"name": "Test", "path": "/test"})
    module.save_config.assert_not_called()
    setup._save()
    module.save_config.assert_called_once()
    assert module.config.CFG["sources"] == setup.sources
    assert module.config.CFG["web"]["token"] == "test-token"
    assert setup.result() == QDialog.Accepted


def test_popup_menu_does_not_start_nested_loop(parent):
    from PySide6.QtWidgets import QMenu
    menu = QMenu(parent)
    action = menu.addAction("Test action")
    selected = Mock()
    action.triggered.connect(selected)
    popups.popup_menu(menu, parent.pos())
    assert menu.isVisible()
    action.trigger()
    selected.assert_called_once()
    menu.hide()


def test_dialog_result_callback_runs_once(parent):
    callback = Mock()
    dialog = popups.show_dialog(QDialog(parent), callback)
    dialog.accept()
    dialog.reject()
    callback.assert_called_once_with(QDialog.Accepted)


def test_closed_setup_ignores_late_scan_results(setup):
    setup.reject()
    setup._scan_done([{"addr": "late-tv", "name": "Late TV"}])
    assert getattr(setup, "_popup_dialogs", []) == []
    assert len(setup.targets) == 1


@pytest.mark.parametrize("kind", ["dialog", "message", "text", "item", "directory", "smb"])
def test_all_popup_types_disable_corner_resize_grip(parent, app, kind):
    from PySide6.QtWidgets import QSizeGrip

    factories = {
        "dialog": lambda: popups.show_dialog(QDialog(parent)),
        "message": lambda: popups.message(parent, "Test", "Test message"),
        "text": lambda: popups.text_input(parent, "Name", "Name:", Mock()),
        "item": lambda: popups.item_input(parent, "Device", "Select:", ["Test"], Mock()),
        "directory": lambda: popups.directory_input(parent, Mock()),
        "smb": lambda: popups.show_dialog(module.SmbDialog(parent)),
    }
    dialog = factories[kind]()
    app.processEvents()
    assert not dialog.isSizeGripEnabled()
    assert not any(grip.isVisible() for grip in dialog.findChildren(QSizeGrip))
    dialog.reject()


def test_show_time_resize_grip_is_disabled_again(parent, app):
    from PySide6.QtWidgets import QSizeGrip

    class StyleEnabledGripDialog(QDialog):
        def showEvent(self, event):
            super().showEvent(event)
            self.setSizeGripEnabled(True)

    dialog = StyleEnabledGripDialog(parent)
    dialog.setSizeGripEnabled(True)
    popups.show_dialog(dialog)
    app.processEvents()
    assert not dialog.isSizeGripEnabled()
    assert not any(grip.isVisible() for grip in dialog.findChildren(QSizeGrip))
    dialog.reject()


def test_pairing_qr_refreshes_when_the_pin_changes(parent, monkeypatch):
    from PySide6.QtWidgets import QLabel
    from vizgui import config
    from vizgui.ui import mainwindow
    monkeypatch.setattr(config, "CFG", {"web": {"pin": "111111", "port": 8950}})
    monkeypatch.setattr(mainwindow, "local_ip", lambda: "10.0.0.2")
    host = parent
    host._pair_dialog = None
    mainwindow.MainWindow.show_pair_qr(host)
    dialog = host._pair_dialog
    text = lambda: " ".join(l.text() for l in dialog.findChildren(QLabel))
    assert "111111" in text()
    config.CFG["web"]["pin"] = "222222"
    dialog._pin_timer.timeout.emit()
    assert "222222" in text() and "111111" not in text()
    dialog.reject()
    assert host._pair_dialog is None and not dialog._pin_timer.isActive()


def test_responses_forbid_framing_and_sniffing():
    import io
    from vizgui import webremote
    handler = webremote._WebHandler.__new__(webremote._WebHandler)
    handler.request_version = "HTTP/1.1"
    handler.wfile = io.BytesIO()
    handler._headers_buffer = []
    handler.send_response_only(200)
    handler.end_headers()
    sent = handler.wfile.getvalue().decode()
    assert "X-Frame-Options: DENY" in sent
    assert "Content-Security-Policy: frame-ancestors 'none'" in sent
    assert "X-Content-Type-Options: nosniff" in sent and "Referrer-Policy: no-referrer" in sent
