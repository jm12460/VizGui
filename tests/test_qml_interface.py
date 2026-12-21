"""The QML interface loads, every page builds without QML errors, and its
buttons reach the backend. Uses Qt's software renderer, so no GPU is needed."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

import pytest
from PySide6.QtCore import QEventLoop, QSettings, QTimer
from PySide6.QtWidgets import QApplication

from vizgui import app as vizapp
from vizgui.qmlbridge.app import QmlInterface
from vizgui.qmlbridge.backend import Backend

PAGES = ["home", "shows", "show", "movies", "files", "search", "settings", "nowplaying"]


def settle(ms=50):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


EP = [{"path": f"/tv/KotH/King.of.the.Hill.S05E{n:02d}.mkv", "label": f"S05E{n:02d}",
       "title": t, "season": 5, "episode": n, "pos": 0, "dur": 1300, "finished": n < 3}
      for n, t in enumerate(["Spin the Choice", "Peggy Makes the Big Leagues",
                             "When Cotton Comes Marching Home", "Hanky Panky"], 1)]
SHOW = {"ok": True, "key": "k1", "kind": "show", "title": "King of the Hill", "year": 1997,
        "overview": "Propane.", "source": "NAS · tv", "watched": 2, "total": 4, "next": EP[2],
        "seasons": [{"season": 5, "label": "Season 5", "watched": 2, "total": 4, "episodes": EP}]}


class Provider:
    def overview(self, refresh=False):
        return {"ok": True, "continue": [dict(SHOW, seasons=13)], "shows": [dict(SHOW, seasons=13)],
                "movies": [{"key": "m1", "kind": "movie", "title": "Alien", "year": 1979,
                            "path": "/m/Alien.mkv", "pos": 0, "dur": 7000}],
                "sources": [{"name": "NAS · tv"}]}

    def show(self, key):
        return SHOW

    def art(self, key):
        return None


class FakeBackend(Backend):
    mode = "connected"

    def __init__(self):
        super().__init__()
        self.sent = []

    def start(self):
        self.connected = True
        self.connectionChanged.emit(True)
        self._set_status({
            "targets": [{"name": "Basement TV", "selectable": True}], "target_index": 0,
            "tv": "TV On · HDMI 2", "tv_keys": True, "volume": True, "auto_next": True,
            "now": {"title": "King.of.the.Hill.S05E02.mkv", "pos": 60, "dur": 1300,
                    "state": "PLAYING"}})

    def command(self, kind, **payload):
        self.sent.append((kind, payload))

    def provider(self):
        return Provider()


@pytest.fixture
def interface(tmp_path):
    QApplication.instance() or QApplication([])
    ui = QmlInterface(FakeBackend(), settings=QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat))
    warnings = []
    ui.engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    root = ui.load()
    ui.library.reload()
    settle(200)
    yield ui, root, warnings
    root.close()
    ui.deleteLater()
    settle()


def test_every_page_builds_without_qml_errors(interface):
    ui, root, warnings = interface
    ui.library.openShow("k1")
    settle(200)
    for page in PAGES:
        root.setProperty("page", page)
        settle()
    root.setWidth(860)                        # narrow layout: the rail becomes a pop-up
    settle()
    assert warnings == []
    assert root.property("title") == "VizGui — Connected"


def test_up_next_comes_from_the_open_show(interface):
    ui, root, _ = interface
    ui.library.openShow("k1")
    settle(200)
    assert [e["number"] for e in root.property("upNext")] == ["3", "4"]


def test_glass_switch_reaches_the_theme(interface):
    ui, root, warnings = interface
    ui.state.setGlass(False)
    settle()
    assert ui.state.glass is False and warnings == []


@pytest.mark.parametrize("argv,env,expected", [
    ([], {}, False),
    (["--ui=qml"], {}, True),
    ([], {"VIZGUI_UI": "QML"}, True),
    (["--ui=classic"], {"VIZGUI_UI": "qml"}, False),
])
def test_qml_is_opt_in(argv, env, expected):
    assert vizapp.wants_qml(argv, env) is expected


def call(root, name, *args):
    from PySide6.QtCore import Q_ARG, QMetaObject
    QMetaObject.invokeMethod(root, name, *[Q_ARG("QVariant", a) for a in args])
    settle()


def test_shows_tab_lists_shows_and_back_returns_to_the_list(interface):
    """The Shows tab is a grid (it used to jump into the first show), and
    Back from a show goes to the grid it was opened from, not Home."""
    ui, root, warnings = interface
    call(root, "go", "shows")
    assert root.property("page") == "shows"
    call(root, "openShow", "k1")
    assert root.property("page") == "show"
    call(root, "back")
    assert root.property("page") == "shows"
    call(root, "go", "home")
    call(root, "openShow", "k1")
    call(root, "back")
    assert root.property("page") == "home"
    assert warnings == []


def test_grid_sort_orders_differ(interface):
    from PySide6.QtCore import QObject
    ui, root, warnings = interface
    grid = root.findChild(QObject, "showsGrid")
    grid.setProperty("items", [
        {"title": "Rick and Morty", "kind": "show", "added": 30, "lastWatched": 0, "state": "new", "year": 2013},
        {"title": "Archer", "kind": "show", "added": 10, "lastWatched": 90, "state": "watching", "year": 0},
        {"title": "24", "kind": "show", "added": 20, "lastWatched": 50, "state": "done", "year": 2001},
    ])
    order = {}
    for mode in ("added", "title", "watched", "unwatched", "year"):
        grid.setProperty("sort", mode)
        settle()
        order[mode] = [i["title"] for i in grid.property("sorted").toVariant()]
    assert order["added"] == ["Rick and Morty", "24", "Archer"]
    assert order["title"] == ["24", "Archer", "Rick and Morty"]          # numbers before letters
    assert order["watched"] == ["Archer", "24", "Rick and Morty"]
    assert order["unwatched"] == ["Archer", "Rick and Morty"]            # finished shows drop out
    assert order["year"] == ["Rick and Morty", "24", "Archer"]           # no year goes last
    assert warnings == []
