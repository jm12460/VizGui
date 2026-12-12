"""Startup warning for missing ffmpeg / go-chromecast / VLC (beta readiness P0-2).

The warning used to be a status message that the "Ready" message replaced
straight away. It must stay visible however many status messages follow, and
explain how to fix it.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from vizgui import config, health
from vizgui.engine import Engine
from vizgui.ui import mainwindow


@pytest.fixture
def make_window(monkeypatch):
    app = QApplication.instance() or QApplication([])
    # Hermetic: no phone-remote port, no TV/VLC polling, no update check.
    def no_web(*_args, **_kwargs):
        raise OSError("disabled in tests")
    monkeypatch.setattr(mainwindow, "start_web_server", no_web)
    monkeypatch.setattr(Engine, "poll_tv", lambda self: None)
    monkeypatch.setattr(Engine, "poll_cast", lambda self: None)
    monkeypatch.setattr(mainwindow.MainWindow, "_check_updates", lambda self: None)
    monkeypatch.setattr(config, "CFG", {"sources": [], "targets": [
        {"type": "cast", "name": "TV", "addr": "192.0.2.10"},
        {"type": "vlc", "name": "VLC (this PC)"}], "web": {"enabled": False}})
    shown = []
    monkeypatch.setattr(mainwindow, "message",
                        lambda parent, title, text, *a, **k: shown.append((title, text)))
    windows = []

    def make(missing):
        monkeypatch.setattr(health, "missing", lambda cfg, *a, **k: list(missing))
        window = mainwindow.MainWindow()
        window.show()
        windows.append(window)
        return window

    yield make, shown, app
    for window in windows:
        window.close()
        window.deleteLater()


def _wait(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


MISSING = [("go-chromecast", "casting to a TV / Chromecast won't work"),
           ("vlc", "the VLC target won't work")]


def test_missing_tools_stay_visible_after_startup_messages(make_window):
    make, _, _ = make_window
    window = make(MISSING)
    _wait(3300)                       # past the 3 s "Ready" message
    window.statusBar().showMessage("Connected to Videos", 0)
    assert window.b_missing.isVisible()
    assert "go-chromecast" in window.b_missing.text()
    assert "vlc" in window.b_missing.text()


def test_missing_tools_button_explains_how_to_fix(make_window):
    make, shown, _ = make_window
    window = make(MISSING)
    window.b_missing.click()
    ((title, text),) = shown
    assert title == "Missing tools"
    assert text == health.report(MISSING)


def test_nothing_missing_shows_no_warning(make_window):
    make, _, _ = make_window
    window = make([])
    assert not window.b_missing.isVisible()


def test_recheck_clears_the_warning_once_tools_are_installed(make_window):
    make, _, _ = make_window
    window = make(MISSING)
    health.missing = lambda cfg, *a, **k: []     # restored by the fixture's monkeypatch
    window._health_check()
    assert not window.b_missing.isVisible()
