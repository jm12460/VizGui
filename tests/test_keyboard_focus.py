"""Keyboard-only use of the desktop app (beta readiness P1-9).

Before: a focused drop-down looked identical to an unfocused one (pixel
diff), TV keys showed no focus, the D-pad couldn't be reached or used from the
keyboard, and unchecked check boxes had no visible box.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QEventLoop, Qt, QTimer
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (QApplication, QCheckBox, QPushButton, QStyleFactory, QTabBar,
                               QTabWidget, QWidget, QVBoxLayout)

from vizgui import config
from vizgui.engine import Engine
from vizgui.ui import dialogs, mainwindow
from vizgui.ui.dpad import DPad
from vizgui.ui.theme import apply_theme


def settle(ms=30):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


@pytest.fixture
def themed():
    """The app's real look (proxy style + stylesheet), undone afterwards so
    other tests keep the plain style."""
    app = QApplication.instance() or QApplication([])
    sheet, style = app.styleSheet(), app.style().name()
    apply_theme(app)
    yield app
    app.setStyleSheet(sheet)
    app.setStyle(QStyleFactory.create(style))


@pytest.fixture
def window(monkeypatch, tmp_path, themed):
    monkeypatch.setattr(mainwindow, "start_web_server",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disabled in tests")))
    monkeypatch.setattr(Engine, "poll_tv", lambda self: None)
    monkeypatch.setattr(Engine, "poll_cast", lambda self: None)
    monkeypatch.setattr(mainwindow.MainWindow, "_check_updates", lambda self: None)
    monkeypatch.setattr(mainwindow.MainWindow, "_health_check", lambda self: None)
    monkeypatch.setattr(dialogs, "run_async", lambda fn, done=None: done(fn()) if done else fn())
    monkeypatch.setattr(dialogs, "local_ip", lambda: "127.0.0.1")
    monkeypatch.setattr(dialogs, "lan_cidr", lambda: "127.0.0.0/8")
    monkeypatch.setattr(dialogs.platforms, "firewall_allow_cmd", lambda *a: "")
    monkeypatch.setattr(config, "CFG", {
        "sources": [{"name": "Videos", "path": str(tmp_path)}],
        "targets": [{"type": "vlc", "name": "VLC (this PC)"}], "web": {"enabled": False}})
    w = mainwindow.MainWindow()
    w.resize(1100, 700); w.show(); w.activateWindow(); settle(60)
    yield w
    w.close(); w.deleteLater(); settle()


def changed_pixels(widget, focus):
    """How many pixels change when ``widget`` gets keyboard focus."""
    widget.window().activateWindow()
    focus.setFocus(Qt.TabFocusReason); settle()
    before = widget.grab().toImage()
    widget.setFocus(Qt.TabFocusReason); settle()
    assert widget.hasFocus(), widget
    after = widget.grab().toImage()
    assert before.size() == after.size()
    return sum(before.pixel(x, y) != after.pixel(x, y)
               for y in range(0, after.height(), 1) for x in range(0, after.width(), 1))


def test_focus_is_visible_on_every_kind_of_control(window):
    w = window
    w.remote.set_tv_enabled(True); settle()
    away = w.library.search
    controls = {
        "button": w.b_setup, "accent button": w.b_cast, "drop-down": w.target_box,
        "sort drop-down": w.library.sort_box, "check box": w.autonext_cb,
        "TV key": w.remote._tv[1], "power": w.remote.b_power, "transport": w.remote.b_playpause,
        "D-pad": w.remote.dpad,
    }
    for name, widget in controls.items():
        assert changed_pixels(widget, away) >= 40, f"{name}: focus is not visible"
    assert changed_pixels(w.library.search, w.b_setup) >= 40, "search field"


def test_buttons_take_focus_from_tab_not_from_a_click(window):
    # the ring then means "the keyboard is here", not "you clicked this"
    assert window.b_setup.focusPolicy() == Qt.TabFocus
    assert window.autonext_cb.focusPolicy() == Qt.TabFocus
    QTest.mouseClick(window.b_view_files, Qt.LeftButton); settle()
    assert not window.b_view_files.hasFocus()


def test_tab_reaches_every_main_control_and_cycles(window):
    w = window
    w.remote.set_tv_enabled(True); settle()
    start = w.library.search
    start.setFocus(Qt.TabFocusReason); settle()
    seen = []
    for _ in range(120):
        w.focusNextChild(); settle(5)
        f = QApplication.focusWidget()
        if f is start:
            break
        seen.append(f)
    else:
        pytest.fail("Tab never came back to the search field (focus trap)")
    wanted = [w.b_view_library, w.b_view_files, w.b_continue, w.b_setup, w.library.sort_box,
              w.library.src_filter, w.library.b_rescan, w.b_cast, w.target_box, w.autonext_cb,
              w.remote.b_power, w.remote.dpad, w.remote.b_playpause, w.remote.b_stop,
              w.remote.b_rewind, w.remote.b_forward]
    missing = [x.text() if hasattr(x, "text") else type(x).__name__ for x in wanted if x not in seen]
    assert missing == []


def test_dpad_works_from_the_keyboard(themed):
    pad = DPad(146)
    assert pad.focusPolicy() & Qt.TabFocus, "Tab can reach the D-pad"
    sent = []
    pad.pressed.connect(sent.append)

    def press(key):
        QApplication.sendEvent(pad, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier))
    for key in (Qt.Key_Up, Qt.Key_Right, Qt.Key_Down, Qt.Key_Left, Qt.Key_Return, Qt.Key_Space):
        press(key)
    assert sent == ["up", "right", "down", "left", "ok", "ok"]
    pad.setEnabled(False)
    press(Qt.Key_Up)
    assert len(sent) == 6, "a disabled D-pad (no TV paired) ignores keys"
    settle(200)                       # let the press highlight timer finish
    pad.deleteLater(); settle()


def test_unchecked_box_is_drawn(themed):
    box = QCheckBox("Enable"); box.resize(120, 30); box.show(); settle()
    img = box.grab().toImage()
    # the box border (#7a8392) shows against the background
    border = sum(1 for y in range(img.height()) for x in range(24)
                 if abs(img.pixelColor(x, y).red() - 0x7a) < 18
                 and abs(img.pixelColor(x, y).blue() - 0x92) < 18)
    assert border >= 20
    box.close(); box.deleteLater(); settle()


def test_setup_is_usable_from_the_keyboard(window):
    d = dialogs.SetupDialog(window)
    d.show(); d.activateWindow(); settle(40)
    tabs = d.findChild(QTabWidget)
    bar = d.findChild(QTabBar)
    bar.setFocus(Qt.TabFocusReason); settle()
    first = tabs.currentIndex()
    QTest.keyClick(bar, Qt.Key_Right); settle()
    assert tabs.currentIndex() == first + 1, "arrow keys switch Setup tabs"
    QTest.keyClick(bar, Qt.Key_Left); settle()
    reached = set()
    for _ in range(60):
        d.focusNextChild(); settle(5)
        f = QApplication.focusWidget()
        if isinstance(f, QPushButton):
            reached.add(f.text().replace("&", ""))
        if f is bar:
            break
    assert {"Save", "Cancel", "Add folder…"} <= reached, reached
    QTest.keyClick(d, Qt.Key_Escape); settle()
    assert not d.isVisible(), "Esc closes Setup when nothing changed"
