"""A damaged settings or history file is explained in the app, not only in the
log (beta readiness P2-10)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from vizgui import app as vizapp
from vizgui import config, history
from vizgui.engine import Engine
from vizgui.ui import mainwindow


def settle(ms=30):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


@pytest.fixture
def broken_config(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    path = tmp_path / "config.json"
    path.write_text("{not json")
    shown, calls = [], []
    monkeypatch.setattr(vizapp, "message",
                        lambda parent, title, text, *a, finished=None, **k:
                        (shown.append(text), finished and finished(0)))
    box = vizapp.config_error_dialog(RuntimeError("invalid JSON"), str(path),
                                     open_folder=lambda: calls.append("open"),
                                     quit_app=lambda: calls.append("quit"))
    return path, box, shown, calls


def press(box, label):
    button = next(b for b in box.buttons() if b.text() == label)
    box.show(); settle()
    button.click(); settle()


def test_config_error_explains_and_offers_a_way_forward(broken_config):
    path, box, _, _ = broken_config
    labels = {b.text() for b in box.buttons()}       # order depends on the platform
    assert labels == {"Open settings folder", "Set it aside and start fresh", "Quit"}
    assert "invalid JSON" in box.informativeText()
    assert "hasn't been changed" in box.informativeText()


def test_start_fresh_keeps_the_old_file(broken_config, tmp_path):
    path, box, shown, calls = broken_config
    press(box, "Set it aside and start fresh")
    kept = [p for p in tmp_path.iterdir() if p.name.startswith("config.json.damaged-")]
    assert not path.exists() and len(kept) == 1
    assert kept[0].read_text() == "{not json"
    assert "Start VizGui again" in shown[0] and str(kept[0]) in shown[0]
    assert calls == ["quit"]


def test_open_folder_and_quit_leave_the_file_alone(broken_config):
    path, box, _, calls = broken_config
    press(box, "Open settings folder")
    assert calls == ["open", "quit"] and path.read_text() == "{not json"


def test_quit_and_escape_leave_the_file_alone(broken_config):
    path, box, _, calls = broken_config
    assert box.escapeButton().text() == "Quit"
    press(box, "Quit")
    assert calls == ["quit"] and path.read_text() == "{not json"


def test_damaged_history_is_reported_once_to_the_window(tmp_path, monkeypatch):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(mainwindow, "start_web_server",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disabled in tests")))
    monkeypatch.setattr(Engine, "poll_tv", lambda self: None)
    monkeypatch.setattr(Engine, "poll_cast", lambda self: None)
    monkeypatch.setattr(mainwindow.MainWindow, "_check_updates", lambda self: None)
    monkeypatch.setattr(mainwindow.MainWindow, "_health_check", lambda self: None)
    monkeypatch.setattr(config, "CFG", {"sources": [], "targets": [], "web": {"enabled": False}})
    shown = []
    monkeypatch.setattr(mainwindow, "message",
                        lambda parent, title, text, *a, **k: shown.append((title, text)))
    damaged = tmp_path / "history.json"
    damaged.write_text("{oops")
    monkeypatch.setattr(history, "HISTORY_PATH", str(damaged))

    history.load()                 # found before any window exists
    w = mainwindow.MainWindow(); w.show(); settle(60)
    assert len(shown) == 1 and shown[0][0] == "Watch history was reset"
    assert ".damaged-" in shown[0][1]

    damaged.write_text("[]")       # damaged again while the window is open
    history.load(); settle(60)
    assert len(shown) == 2
    w.close(); w.deleteLater(); settle()
    assert history.take_damaged() == []
