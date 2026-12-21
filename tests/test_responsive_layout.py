"""Main window on small and high-scale screens, and the empty library
(beta readiness P1-4, P2-1, P2-2, P2-3).

Before: the window's minimum size was 767x711 logical px, so on 1366x768 and
on 1080p at 150-200 % the bottom (Now Playing, transport) was off-screen.
Logical sizes below are what a screen offers after scaling: 1080p at 200 %
is 960x540 before the panel and title bar.
"""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEventLoop, QPoint, QTimer
from PySide6.QtWidgets import QApplication, QTabWidget

from vizgui import config
from vizgui.engine import Engine
from vizgui.ui import dialogs, library as ui_library, mainwindow


@pytest.fixture
def themed():
    """The real stylesheet (sizes depend on it), removed again afterwards."""
    from vizgui.ui.theme import QSS
    app = QApplication.instance() or QApplication([])
    before = app.styleSheet()
    app.setStyleSheet(QSS)
    yield app
    app.setStyleSheet(before)


def settle(ms=30):
    loop = QEventLoop(); QTimer.singleShot(ms, loop.quit); loop.exec()


@pytest.fixture
def window(monkeypatch, tmp_path, themed):
    monkeypatch.setattr(mainwindow, "start_web_server",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("disabled in tests")))
    monkeypatch.setattr(Engine, "poll_tv", lambda self: None)
    monkeypatch.setattr(Engine, "poll_cast", lambda self: None)
    monkeypatch.setattr(mainwindow.MainWindow, "_check_updates", lambda self: None)
    monkeypatch.setattr(mainwindow.MainWindow, "_health_check", lambda self: None)
    # Setup's background work runs inline (as in test_setup_unsaved), so no
    # thread outlives the widgets; no local network lookups either.
    monkeypatch.setattr(dialogs, "run_async", lambda fn, done=None: done(fn()) if done else fn())
    monkeypatch.setattr(dialogs, "local_ip", lambda: "127.0.0.1")
    monkeypatch.setattr(dialogs, "lan_cidr", lambda: "127.0.0.0/8")
    monkeypatch.setattr(dialogs.platforms, "firewall_allow_cmd", lambda *a: "")
    monkeypatch.setattr(config, "CFG", {
        "sources": [{"name": "Videos", "path": str(tmp_path)}],
        "targets": [{"type": "vlc", "name": "VLC (this PC)"}], "web": {"enabled": False}})
    made = []

    def make(width, height):
        w = mainwindow.MainWindow()
        made.append(w)
        w.resize(width, height); w.show(); settle(60)
        return w
    yield make
    for w in made:
        w.close(); w.deleteLater()
    settle()


def bottom_in_window(widget, window):
    return widget.mapTo(window, QPoint(0, widget.height())).y()


def test_minimum_size_fits_1080p_at_200_percent(window):
    w = window(980, 640)
    hint = w.minimumSizeHint()
    assert hint.width() <= 960 and hint.height() <= 480, hint   # was 767x711


@pytest.mark.parametrize("size", [(1366, 704), (1280, 672), (1097, 571), (960, 496)],
                         ids=["1366x768", "1080p-150", "1080p-175", "1080p-200"])
def test_now_playing_and_transport_stay_on_screen(window, size):
    w = window(*size)
    assert w.size().toTuple() == size, "window had to grow past the screen"
    usable = w.height() - w.statusBar().height()
    for widget in (w.np_title, w.np_bar, w.remote.b_playpause, w.remote.b_stop,
                   w.remote.b_forward, w.b_cast, w.target_box):
        assert widget.isVisible()
        assert bottom_in_window(widget, w) <= usable, widget


def test_tall_enough_window_shows_every_tv_key_without_scrolling(window):
    w = window(1366, 704)                      # 1366x768 laptop
    assert not w.remote.keys_area.verticalScrollBar().isVisible()


def test_short_window_scrolls_tv_keys_but_not_transport(window):
    w = window(960, 496)
    assert w.remote.keys_area.verticalScrollBar().isVisible()
    keys = w.remote.keys_area
    assert not keys.isAncestorOf(w.remote.b_playpause), "transport must not scroll away"


def test_files_header_fits_a_960px_window(window):
    w = window(960, 496)
    w._set_media_view("files", save=False); settle()
    assert w.minimumSizeHint().width() <= 960


def test_window_opens_no_larger_than_the_screen(window):
    w = window(980, 640)
    w.resize(3000, 3000); w._fit_to_screen()
    avail = w.screen().availableGeometry()
    assert w.width() <= avail.width() and w.height() <= avail.height()


def test_empty_status_line_takes_no_space(window):
    w = window(980, 640)
    assert w.web_label.text() == "" and not w.web_label.isVisible()
    w.web_label.setText("📱 Phone remote: http://192.0.2.1:8950")
    assert w.web_label.isVisible()


def test_user_facing_names(window):
    w = window(980, 640)
    assert w.windowTitle() == "VizGui"
    d = dialogs.SetupDialog(w)
    assert d.windowTitle() == "VizGui Setup"
    d.done(0)


def test_labels_and_plain_containers_draw_no_dark_boxes():
    from vizgui.ui.theme import QSS
    assert "QLabel, QCheckBox, QRadioButton { background: transparent; }" in QSS
    assert "QListView#posters { background: transparent;" in QSS


class _Provider:
    def __init__(self, sources):
        self.sources = sources

    def overview(self, refresh=False):
        return {"ok": True, "shows": [], "movies": [], "continue": [], "sources": self.sources}


def _library(sources):
    view = ui_library.LibraryView(_Provider(sources))
    view.data = view.provider.overview()
    view._render()
    return view


def test_empty_library_without_folders_offers_to_add_one(themed):
    view = _library([])
    assert not view.empty.isHidden()
    assert view.empty_head.text() == "No media folders yet"
    clicked = []
    view.add_media.connect(lambda: clicked.append(True))
    view.b_add_media.click()
    assert clicked == [True]


def test_empty_library_with_folders_names_them(themed):
    view = _library([{"i": 0, "name": "Videos"}, {"i": 1, "name": "NAS"}])
    assert view.empty_head.text() == "No videos found yet"
    assert "Videos, NAS" in view.empty_body.text() and "Rescan" in view.empty_body.text()


def test_search_with_no_hits_is_not_the_empty_state(themed):
    view = _library([{"i": 0, "name": "Videos"}])
    view.search.setText("zzz"); view._render()
    assert view.empty.isHidden() and view.msg.text() == "No matches."


def test_show_page_does_not_force_a_tall_window(themed):
    view = _library([])
    assert view.minimumSizeHint().height() <= 200     # was 376 (the hidden show page)


def test_add_media_opens_setup_on_sources(window, monkeypatch):
    w = window(980, 640)
    shown = []
    monkeypatch.setattr(mainwindow, "show_dialog", lambda dlg, done=None: shown.append(dlg))
    w.library.b_add_media.click()
    tabs = shown[0].findChild(QTabWidget)
    assert tabs.tabText(tabs.currentIndex()) == "Sources"
    shown[0].done(0)


def _text_room(combo):
    from PySide6.QtWidgets import QStyle, QStyleOptionComboBox
    opt = QStyleOptionComboBox(); combo.initStyleOption(opt)
    return combo.style().subControlRect(
        QStyle.CC_ComboBox, opt, QStyle.SC_ComboBoxEditField, combo).width()


def test_target_names_that_arrive_late_are_not_cut_off(window):
    # Connected mode fills the box from server status after the window is up;
    # it stayed sized for the empty list, showing "VLC (this".
    w = window(1366, 704)
    box = w.target_box
    box.clear(); settle()
    for name in ("Basement TV (Cast)", "VLC (this PC)"):
        box.addItem(name)
    settle()
    longest = max(box.fontMetrics().horizontalAdvance(box.itemText(i))
                  for i in range(box.count()))
    assert _text_room(box) >= longest


def test_long_target_name_does_not_widen_the_window(window):
    w = window(960, 496)
    w.target_box.addItem("Living Room Samsung QN90 Neo QLED Television (DLNA/UPnP) (unavailable)")
    settle()
    assert w.minimumSizeHint().width() <= 960


def test_drop_down_list_opens_below_its_box(themed):
    from PySide6.QtWidgets import QComboBox, QVBoxLayout, QWidget
    from vizgui.ui.theme import VizStyle
    style = VizStyle()
    host = QWidget(); QVBoxLayout(host).addStretch(1)
    box = QComboBox(); box.setStyle(style)
    host.layout().addWidget(box)
    for name in ("Basement TV (Cast)", "VLC (this PC)"):
        box.addItem(name)
    box.setCurrentIndex(1)              # the current item used to sit over the box
    host.resize(400, 300); host.show(); settle()
    box.showPopup(); settle()
    popup = box.view().window()
    try:
        assert popup.geometry().top() >= box.mapToGlobal(QPoint(0, box.height())).y() - 1
        assert box.view().verticalScrollBar().maximum() == 0, "list should show both rows"
    finally:
        box.hidePopup(); host.close(); host.deleteLater(); settle()
