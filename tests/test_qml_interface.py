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

PAGES = ["home", "shows", "show", "movies", "movie", "files", "search", "settings", "nowplaying"]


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

    def up_next(self, path):
        at = [e["path"] for e in EP].index(path)
        return {"ok": True, "path": path, "episodes": EP[at + 1:at + 4]}

    def movie(self, key):
        return {"ok": True, "key": "m1", "kind": "movie", "title": "Alien", "year": 1979,
                "path": "/m/Alien.mkv", "pos": 600, "dur": 7000, "finished": False, "src": 0,
                "source": "media", "overview": "In space, no one can hear you scream.",
                "folder_rel": "Movies/Alien (1979)", "file": "Alien.mkv", "size": 8 << 30,
                "media": {"duration": 7020, "codec": "hevc", "width": 3840, "height": 2160, "hdr": True,
                          "audio": ["eng (5.1)", "eng · Commentary (stereo)"], "subtitles": 2}}

    def art(self, key):
        return None

    def still(self, path):
        return None

    def browse(self, source_index, sub=""):
        if sub == "TV":
            return {"ok": True, "src": source_index, "sub": "TV", "up": "", "entries": [
                {"name": "King.of.the.Hill.S05E05.1080p.mkv", "dir": False, "rel": "TV/x.mkv",
                 "path": "/media/TV/King.of.the.Hill.S05E05.1080p.mkv", "size": 340 << 20}]}
        return {"ok": True, "src": source_index, "sub": "", "up": None, "entries": [
            {"name": "TV", "dir": True, "rel": "TV", "path": "/media/TV"}]}

    def search(self, source_index, query):
        return {"ok": True, "entries": [
            {"name": "King of the Hill", "dir": True, "rel": "TV/King of the Hill", "path": "/media/TV/KotH"},
            {"name": "King.of.the.Hill.S05E05.mkv", "dir": False, "rel": "TV/KotH/x.mkv", "path": "/m/x.mkv"},
            {"name": "Hank promo.mp4", "dir": False, "rel": "Extras/Hank promo.mp4", "path": "/m/promo.mp4"}]}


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
            "sources": [{"i": 0, "name": "media"}],
            "now": {"title": "King.of.the.Hill.S05E02.mkv", "path": EP[1]["path"],
                    "pos": 60, "dur": 1300, "state": "PLAYING"}})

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


def test_the_admin_code_loads_everything_that_waited_for_it(interface):
    """Wherever it was entered: the TVs, the server's folders, the devices."""
    ui, _, _ = interface
    loaded = []
    ui.server_sources._call = lambda action, done, **payload: loaded.append(action)
    ui.phone._show_devices = lambda result: loaded.append("devices")
    ui.setup.load, before = lambda *args: loaded.append("TVs"), ui.setup.load
    try:
        ui.setup.codeEntered.emit()
        assert sorted(loaded) == ["devices", "list"]         # (it loads its own TVs)
        loaded.clear()
        ui.server.codeEntered.emit()
        assert sorted(loaded) == ["TVs", "devices", "list"]
    finally:
        ui.setup.load = before


def test_an_open_page_is_brought_up_to_date_once_something_stopped(interface, monkeypatch):
    """Reported: closing VLC at 122 s left the show's page at 25 s."""
    from PySide6.QtCore import QMetaObject, QObject
    ui, root, warnings = interface
    ui.library._watched.setInterval(20)
    provider, at = ui.library._provider, {"pos": 25, "next": EP[2]}

    def show(key):
        now = dict(at["next"], pos=at["pos"])
        first = dict(SHOW["seasons"][0], season=1, label="Season 1")
        return dict(SHOW, next=now, seasons=[first, dict(first, season=5, label="Season 5", episodes=[now])])
    monkeypatch.setattr(provider, "show", show)
    monkeypatch.setattr(provider, "overview", lambda refresh=False: {
        "ok": True, "shows": [], "movies": [], "sources": [], "continue": [dict(SHOW, next=dict(at["next"], pos=at["pos"]))]})
    ui.library.openShow("k1")
    ui.library.reload()
    root.setProperty("page", "show")
    settle(200)
    page = next(o for o in _items(root) if o.metaObject().className().startswith("ShowPage"))
    page.setProperty("seasonIndex", 0)                       # looking around in another season
    loading, playing = [], ui.backend.status
    ui.library.changed.connect(lambda: loading.append(ui.library.loading))
    at["pos"] = 122
    ui.backend._set_status(dict(playing, now=dict(playing["now"], pos=90)))
    settle(100)
    assert ui.library.currentShow["nextResume"] == 25        # (not at every report)
    ui.backend._set_status(dict(playing, now={"title": "", "path": "", "state": ""}))
    settle(200)
    assert ui.library.currentShow["nextResume"] == 122 and ui.library.continueItems[0]["resume"] == 122
    assert page.property("seasonIndex") == 0 and loading == [False]      # no flicker, no jump
    ui.library.catch_up()
    settle(100)
    assert loading == [False]                                # nothing new: nothing redrawn
    # Even before that, Resume asks for the place by now.
    ui.backend.sent.clear()
    button = next(o for o in _items(root) if str(o.property("text")).startswith("Resume ") and o.property("primary"))
    QMetaObject.invokeMethod(button, "click")
    assert ("cast", {"path": EP[2]["path"], "resume": 122, "saved": True}) in ui.backend.sent
    monkeypatch.setattr(provider, "overview", lambda refresh=False: {"ok": False, "error": "gone"})
    ui.library.catch_up()
    settle(100)
    assert ui.library.continueItems and not ui.library.error and warnings == []


def test_one_source_menu_narrows_home_shows_and_movies(interface):
    from PySide6.QtCore import QObject
    ui, root, warnings = interface
    item = lambda key, kind, title, src: {"key": key, "kind": kind, "title": title, "src": src, "next": None}
    ui.library._loaded({"ok": True, "continue": [item("a", "show", "Archer", 0), item("b", "show", "Bluey", 1)],
                        "shows": [item("a", "show", "Archer", 0), item("b", "show", "Bluey", 1)],
                        "movies": [item("m", "movie", "Moon", 1)],
                        "sources": [{"i": 0, "name": "This PC"}, {"i": 1, "name": "NAS"}]})
    settle()
    menu = root.findChild(QObject, "sourceMenu")
    assert menu.property("visible") and menu.property("enabled")
    assert ui.library.sourceLabel == "All sources"
    ui.library.sourceFilter = 1                     # what picking NAS in the menu sets
    settle()
    titles = lambda rows: [r["title"] for r in rows]
    assert ui.library.sourceLabel == "NAS"
    assert titles(ui.library.continueItems) == ["Bluey"]
    assert titles(ui.library.shows) == ["Bluey"] and titles(ui.library.movies) == ["Moon"]
    # The source goes away (removed in Settings): everything shows again,
    # and with one source the menu just names it.
    ui.library._loaded({"ok": True, "continue": [], "movies": [], "shows": [item("a", "show", "Archer", 0)],
                        "sources": [{"i": 0, "name": "This PC"}]})
    settle()
    assert titles(ui.library.shows) == ["Archer"] and ui.library.sourceFilter == -1
    assert ui.library.sourceLabel == "This PC" and not menu.property("enabled")
    assert warnings == []


def test_remote_has_every_classic_key_and_the_bar_has_stop(interface):
    from PySide6.QtCore import QObject
    ui, root, warnings = interface
    keyed = [o for o in root.findChildren(QObject) if o.property("key")]
    assert {"Back", "Home", "Menu", "Input", "Exit", "Info", "Mute"} <= {o.property("text") for o in keyed}
    assert {"volup", "voldown", "mute"} <= {o.property("key") for o in keyed}   # the rockers
    tips = {o.property("tip") for o in root.findChildren(QObject) if o.property("glyph")}
    assert "Stop" in tips and warnings == []


def test_find_a_setting_narrows_settings_to_what_matches(interface):
    from PySide6.QtCore import QObject
    ui, root, warnings = interface
    root.setProperty("page", "settings")
    settle(100)
    page = root.findChild(QObject, "settingsPage")
    find = root.findChild(QObject, "settingsFind")
    by_title = lambda: {o.property("title"): o for o in _items(root)
                        if o.property("isSection") is True}

    def visible_rows():
        return {o.property("title") for o in _items(root) if o.property("matches") is not None
                and o.property("visible") and o.property("title")}
    find.setProperty("text", "wayland")
    settle()
    sections = by_title()
    assert sections["Appearance"].property("visible") and not sections["TVs"].property("visible")
    rows = visible_rows()
    assert "Display backend" in rows and "Glass effects" not in rows
    find.setProperty("text", "pair samsung")             # a section's own words: all of it
    settle()
    assert by_title()["TVs"].property("visible") and by_title()["TVs"].property("full")
    find.setProperty("text", "zzzz")
    settle()
    assert not page.property("anyResult")
    find.setProperty("text", "")
    settle()
    assert all(s.property("visible") for title, s in by_title().items() if title != "People") and warnings == []


def _items(root):
    """Every QML item, including ones a Repeater made (not in the QObject tree)."""
    def walk(item):
        yield item
        for child in item.childItems():
            yield from walk(child)
    yield from walk(root.contentItem() if hasattr(root, "contentItem") else root)


def _toggle(root, label):
    for obj in _items(root):
        if obj.property("label") == label and obj.property("checkable"):
            return obj
    raise AssertionError(f"no switch labelled {label!r}")


def test_clicking_a_switch_sends_its_new_state(interface):
    from PySide6.QtCore import QMetaObject
    ui, root, warnings = interface
    root.setProperty("page", "settings")
    settle(100)
    glass = _toggle(root, "Glass effects")
    assert glass.property("checked") is True
    QMetaObject.invokeMethod(glass, "click")        # as a user click: toggles, then toggled()
    settle()
    assert ui.state.glass is False
    QMetaObject.invokeMethod(glass, "click")
    settle()
    assert ui.state.glass is True and warnings == []


def _click(root, item):
    """With the mouse, after scrolling it into view."""
    from PySide6.QtCore import QPointF, Qt
    from PySide6.QtTest import QTest
    flick = item
    while flick.property("contentY") is None:
        flick = flick.parentItem()
    flick.setProperty("contentY", item.mapToItem(flick.property("contentItem"), QPointF(0, 0)).y() - 200)
    settle(50)
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier,
                     item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint())
    settle(100)


def test_home_rows_wider_than_the_window_can_be_moved(interface, monkeypatch):
    """They ran off the right side, and a mouse had no way to see the rest."""
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtTest import QTest
    ui, root, warnings = interface
    many = [dict(SHOW, key=f"k{n}", title=f"Show {n}", seasons=1) for n in range(40)]
    answer = {"ok": True, "shows": many, "movies": [], "sources": [], "continue": []}
    monkeypatch.setattr(ui.library._provider, "overview", lambda refresh=False: answer)
    ui.library.reload()
    root.setProperty("page", "home")
    settle(300)
    row = next(o for o in _items(root) if o.property("most") is not None and o.isVisible() and o.property("count") == 40)

    def arrow(tip):
        return next((o for o in _items(root) if o.property("tip") == tip and o.isVisible()
                     and o.property("way") is not None), None)
    assert row.property("most") > 1000 and arrow("More shows") and not arrow("Back")
    _click(root, arrow("More shows"))
    settle(400)
    there = row.property("contentX")
    assert there > 200 and arrow("Back")
    # A list that changed (something was watched) keeps the place in the row.
    answer = dict(answer, shows=[dict(many[0], title="Renamed"), *many[1:]])
    ui.library.reload()
    settle(200)
    assert row.property("contentX") == there
    # The plain wheel is the page's; with Shift it moves the row.
    at = row.mapToScene(QPointF(row.width() / 2, 60))
    QTest.wheelEvent(root, at, QPoint(0, -120), QPoint(0, 0), Qt.NoModifier)
    settle(50)
    assert row.property("contentX") == there
    at = row.mapToScene(QPointF(row.width() / 2, 60))
    QTest.wheelEvent(root, at, QPoint(0, -120), QPoint(0, 0), Qt.ShiftModifier)
    settle(50)
    assert row.property("contentX") == there + 120
    while arrow("More shows"):
        _click(root, arrow("More shows"))
        settle(300)
    assert row.property("contentX") == row.property("most")          # the last one is reachable
    _click(root, arrow("Back"))
    settle(400)
    assert row.property("contentX") < row.property("most") and warnings == []


def test_every_season_of_a_long_show_can_be_picked(interface, monkeypatch):
    ui, root, warnings = interface
    first = SHOW["seasons"][0]
    long = dict(SHOW, seasons=[dict(first, season=n, label=f"Season {n}") for n in range(1, 31)])
    monkeypatch.setattr(ui.library._provider, "show", lambda key: long)
    ui.library.openShow("k1")
    root.setProperty("page", "show")
    settle(200)
    page = next(o for o in _items(root) if o.metaObject().className().startswith("ShowPage"))
    last = next(o for o in _items(root) if o.property("active") is not None and o.property("index") == 29
                and o.isVisible())
    _click(root, last)
    assert page.property("seasonIndex") == 29 and warnings == []


def test_the_last_column_of_posters_is_whole(interface, monkeypatch):
    """Rounding made it a few pixels too wide: cut off beside the remote."""
    from PySide6.QtCore import QObject, QPointF
    ui, root, warnings = interface
    shows = [dict(SHOW, key=f"k{n}", title=f"Show {n}", seasons=1) for n in range(24)]
    monkeypatch.setattr(ui.library._provider, "overview", lambda refresh=False: {
        "ok": True, "shows": shows, "movies": [], "sources": [], "continue": []})
    ui.library.reload()
    root.setProperty("page", "shows")
    settle(200)
    page, over = root.findChild(QObject, "showsGrid"), {}
    for width in range(1000, 1420, 23):
        root.setWidth(width)
        settle(30)
        ends = [o.mapToItem(page, QPointF(o.width(), 0)).x() - page.width() for o in _items(page)
                if o.metaObject().className().startswith("Poster")]
        assert len(ends) == 24
        if max(ends) > 0 or max(ends) < -12:                    # (nor a gap)
            over[width] = max(ends)
    assert over == {} and warnings == []


def _sticking_out(page):
    """What's cut off at the right edge of a page (rows that scroll sideways aside)."""
    from PySide6.QtCore import QPointF
    out, todo = [], list(page.property("contentItem").childItems())
    while todo:
        item = todo.pop()
        if not item.isVisible() or item.width() <= 0:
            continue
        right = item.mapToItem(page, QPointF(item.width(), 0)).x()
        if right > page.width() + 1:
            out.append((item.metaObject().className(), str(item.property("text") or "")[:40], round(right - page.width())))
        if not item.clip():
            todo.extend(item.childItems())
    return out


@pytest.mark.parametrize("width", [720, 820, 830, 960, 1000, 1010, 1280, 1700])
def test_no_page_is_cut_off_at_the_right_edge(interface, monkeypatch, width):
    """A long episode title made the row of buttons too wide, and with it the page."""
    from PySide6.QtCore import QObject, QPointF
    ui, root, warnings = interface
    words = "The One With the Remarkably and Quite Unreasonably Long Name That Goes On and On"
    episodes = [dict(e, title=words, pos=300 if e["episode"] == 3 else 0) for e in EP]
    show = dict(SHOW, title=words, next=episodes[2], source="A media source with a long name of its own",
                seasons=[dict(SHOW["seasons"][0], episodes=episodes)])
    provider = ui.library._provider
    movie = dict(provider.movie("m1"), title=words, source=show["source"])
    monkeypatch.setattr(provider, "show", lambda key: show)
    monkeypatch.setattr(provider, "movie", lambda key: movie)
    monkeypatch.setattr(provider, "overview", lambda refresh=False: {
        "ok": True, "continue": [dict(show, seasons=13)], "shows": [dict(show, seasons=13)] * 3, "movies": [movie] * 3,
        "sources": [{"name": show["source"]}, {"name": "Another"}]})
    ui.library.reload()
    ui.library.openShow("k1")
    ui.library.openMovie("m1")
    root.setWidth(width)
    # With everything the bars can show: several sources and people, a long TV name.
    playing = ui.backend.status
    ui.backend._set_status(dict(playing, targets=[{"name": "The Television in the Living Room", "selectable": True}],
                                now=dict(playing["now"], pos=61)))
    root.findChild(QObject, "whoButton").setProperty("visible", True)
    settle(200)
    found = {}
    for bar in _items(root):
        if bar.metaObject().className().startswith(("TopBar", "PlayerBar")) and bar.isVisible():
            for item in _items(bar):
                right = item.mapToScene(QPointF(item.width(), 0)).x()
                if item.isVisible() and item.width() > 0 and right > width - 30 and item.width() < width - 70:
                    found.setdefault("bars", []).append((item.metaObject().className(), round(right - width)))
    for name in ("home", "shows", "show", "movies", "movie", "files", "search", "settings"):
        root.setProperty("page", name)
        settle(120)
        for page in _items(root):
            if page.isVisible() and page.property("contentY") is not None and page.width() > 300 \
                    and "ListView" not in page.metaObject().className() and _sticking_out(page):
                found.setdefault(name, []).extend(_sticking_out(page)[:6])
    assert found == {} and warnings == []


def test_whose_a_paired_device_is_opens_as_a_choice(interface):
    ui, root, warnings = interface
    asked = []

    def server(action, done, **payload):
        asked.append((action, payload))
        done({"ok": True, "devices": [{"id": "d1", "name": "Desktop · Studio", "kind": "desktop", "who": ""}]})
    ui.phone._server = server
    ui.backend.picked = lambda: "main"
    ui.backend._set_status({**ui.backend.status, "profiles": [{"id": "main", "name": "Ann"},
                                                              {"id": "b0b", "name": "Bob"}]})
    root.setProperty("page", "settings")
    settle(100)
    button = next(i for i in _items(root) if i.objectName() == "deviceFor")
    assert (button.property("text"), button.property("after")) == ("For anyone", "chevronDown")
    _click(root, button)
    assert button.property("after") == "chevronUp"
    row = button.parentItem().parentItem()                    # its choices are under it
    bob = next(i for i in _items(row) if isinstance(i.property("modelData"), dict)
               and i.property("modelData").get("id") == "b0b")
    _click(root, bob)
    assert ("device_owner", {"id": "d1", "who": "b0b"}) in asked and warnings == []


def test_this_computers_own_vlc_is_in_the_list_of_tvs(interface):
    ui, root, warnings = interface
    root.setProperty("page", "settings")
    settle(100)
    own = next(i for i in _items(root) if i.objectName() == "ownVlc")
    assert not own.isVisible()                                # by itself, or on the server's computer
    ui.backend._set_status({**ui.backend.status, "targets": [
        {"name": "Basement TV", "selectable": True},
        {"name": "VLC on this PC", "type": "local_vlc", "selectable": True}]})
    settle(100)
    assert own.isVisible() and not own.property("playing")
    ui.backend.sent.clear()
    _click(root, next(i for i in _items(own) if i.property("text") == "Play here"))
    assert ui.backend.sent == [("target", {"index": 1})]
    ui.backend._set_status({**ui.backend.status, "target_index": 1})
    settle(100)
    assert own.property("playing") and warnings == []


def test_switch_does_not_redeclare_the_buttons_own_signals():
    # AbstractButton already has toggled()/clicked(); redeclaring one is an
    # "invalid override" on Qt 6.11 (the Flatpak's runtime) and the handlers
    # then get no value, though newer Qt accepts it silently.
    import re
    from pathlib import Path
    qml = (Path(vizapp.__file__).parent / "qml" / "Toggle.qml").read_text()
    assert not re.search(r"^\s*signal\s+(toggled|clicked|pressed|released)\b", qml, re.M)


@pytest.mark.parametrize("argv,env,chosen,expected", [
    ([], {}, "new", True),                              # the default
    ([], {}, "classic", False),                         # chosen in Settings
    (["--ui=classic"], {}, "new", False),
    (["--ui=qml"], {}, "classic", True),
    ([], {"VIZGUI_UI": "CLASSIC"}, "new", False),
    ([], {"VIZGUI_UI": "qml"}, "classic", True),
    (["--ui=classic"], {"VIZGUI_UI": "qml"}, "new", False),
])
def test_new_interface_is_the_default(argv, env, chosen, expected):
    assert vizapp.wants_qml(argv, env, chosen) is expected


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


def test_files_page_browses_into_folders(interface):
    ui, root, warnings = interface
    call(root, "go", "files")
    settle(200)
    assert ui.files.sourceName == "media"
    assert [e["name"] for e in ui.files.entries] == ["TV"] and not ui.files.canGoUp
    ui.files.openFolder("TV")
    settle(200)
    row = ui.files.entries[0]
    assert row["match"] == "S5 E5" and row["show"] == "King of the Hill" and row["size"] == "340 MB"
    assert [c["label"] for c in ui.files.crumbs] == ["TV"] and ui.files.canGoUp
    ui.files.goUp()
    settle(200)
    assert ui.files.folder == "" and warnings == []


def test_search_groups_results(interface):
    ui, root, warnings = interface
    call(root, "go", "search")
    ui.search.search("king")
    settle(300)
    assert [s["title"] for s in ui.search.shows] == ["King of the Hill"]
    assert [f["name"] for f in ui.search.folders] == ["King of the Hill"]
    assert [e["match"] for e in ui.search.episodes] == ["S5 E5"]
    assert [f["name"] for f in ui.search.files] == ["Hank promo.mp4"]
    ui.search.search("   ")
    assert ui.search.query == "" and ui.search.episodes == [] and not ui.search.empty
    assert warnings == []


def test_show_open_folder_jumps_to_its_folder_in_files(interface):
    ui, root, _ = interface
    call(root, "openFolder", 0, "TV")
    settle(200)
    assert root.property("page") == "files" and ui.files.folder == "TV"


def test_settings_section_list_scrolls_to_a_section(interface):
    from PySide6.QtCore import QObject
    ui, root, warnings = interface
    call(root, "go", "settings")
    page = root.findChild(QObject, "settingsPage")
    assert page.property("showNav") is True and page.property("current") == 0
    call(page, "scrollTo", 3)                    # Playback
    settle(500)
    assert page.property("current") >= 3
    assert root.findChild(QObject, "settingsFlick").property("contentY") > 0
    call(page, "scrollTo", 0)
    settle(500)
    assert page.property("current") == 0 and warnings == []


@pytest.mark.parametrize("height", [860, 1500])
def test_settings_highlight_steps_through_every_section_in_order(interface, height):
    """In a tall window there's little to scroll, and the highlight used to
    jump from the first section to the last at once."""
    from PySide6.QtCore import QObject
    ui, root, warnings = interface
    root.setHeight(height)
    call(root, "go", "settings")
    settle(100)
    page = root.findChild(QObject, "settingsPage")
    flick = root.findChild(QObject, "settingsFlick")
    room = flick.property("contentHeight") - flick.property("height")
    assert room > 0
    seen = []
    for step in range(41):
        flick.setProperty("contentY", room * step / 40)
        seen.append(page.property("current"))
    shown = {i for i in range(9) if i != 5}         # no People section: this server has none
    assert seen == sorted(seen) and set(seen) == shown, seen
    # a clicked section stays chosen until the page is scrolled by hand
    call(page, "scrollTo", 1)
    settle(500)
    assert page.property("current") == 1
    flick.setProperty("contentY", 0)
    assert page.property("current") == 0 and warnings == []


def no_tvs_yet(action, callback, **payload):
    """A server's answer to SetupModel._server_call."""
    callback({"ok": True, "targets": [], "revision": 1, "server": {}})


def test_first_run_steps_and_finish(tmp_path):
    from PySide6.QtCore import QObject
    QApplication.instance() or QApplication([])
    ui = QmlInterface(FakeBackend(), settings=QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat),
                      first_run=True)
    ui.setup._discover = lambda: {"devices": [{"name": "Basement TV", "addr": "192.0.2.10"}]}
    ui.setup._server_call = no_tvs_yet
    warnings = []
    ui.engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    root = ui.load()
    settle(200)
    wizard = root.findChild(QObject, "firstRun")
    assert wizard is not None and wizard.property("step") == 0
    wizard.setProperty("step", 1)                    # Pick your TV: scans by itself
    settle(400)
    assert [d["name"] for d in ui.setup.found] == ["Basement TV"]
    wizard.setProperty("step", 2)
    settle()
    call(wizard, "finished")
    settle(100)
    assert ui.state.firstRun is False and root.findChild(QObject, "firstRun") is None
    assert warnings == []
    root.close()
    ui.deleteLater()
    settle()


def test_no_first_run_by_default(interface):
    from PySide6.QtCore import QObject
    ui, root, _ = interface
    assert ui.state.firstRun is False and root.findChild(QObject, "firstRun") is None


def test_movie_opens_its_page_and_back_returns(interface):
    """Clicking a movie used to start it; it now opens its page, like a show."""
    ui, root, warnings = interface
    call(root, "go", "movies")
    call(root, "openMovie", "m1")
    settle(200)
    assert root.property("page") == "movie"
    movie = ui.library.currentMovie
    assert movie["title"] == "Alien" and movie["overview"].startswith("In space")
    assert movie["chips"] == ["4K · HEVC · HDR", "2 audio tracks", "2 subtitles", "8.0 GB"]
    assert movie["length"] == "1 h 57 min" and movie["resume"] == 600 and movie["state"] == "1:47:00 left"
    assert ui.backend.sent == []                       # opening doesn't play
    call(root, "back")
    assert root.property("page") == "movies" and warnings == []


def test_manrope_is_bundled_with_its_license(interface):
    from PySide6.QtGui import QFontDatabase
    from vizgui.qmlbridge.app import QML_DIR
    assert (QML_DIR / "fonts" / "OFL.txt").read_text().find("SIL Open Font License") >= 0
    assert "Manrope" in QFontDatabase.families()
    from PySide6.QtGui import QFont, QFontInfo
    for weight in (QFont.Normal, QFont.Bold, QFont.ExtraBold):   # real weights, not one thin face
        font = QFont("Manrope")
        font.setWeight(weight)
        assert int(QFontInfo(font).weight()) == int(weight)


def test_every_extra_window_keeps_the_pointer_visible():
    # On Hyprland the pointer vanishes over parts of a window with no cursor
    # of their own: extra windows build on AppWindow (an arrow everywhere),
    # and only it and Main declare a bare window.
    import re
    from pathlib import Path
    qml = Path(vizapp.__file__).parent / "qml"
    bare = [p.name for p in qml.glob("*.qml")
            if re.search(r"^(Application)?Window \{", p.read_text(), re.M)]
    assert sorted(bare) == ["AppWindow.qml", "Main.qml"]
    assert "cursorShape: Qt.ArrowCursor" in (qml / "AppWindow.qml").read_text()
    assert "cursorShape: Qt.ArrowCursor" in (qml / "Main.qml").read_text()


def test_escape_cancels_a_flow_and_closes_diagnostics(interface):
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QGuiApplication, QKeyEvent
    from vizgui.setupflows import Ask
    ui, root, warnings = interface

    def flow():
        yield Ask("Anything?", field="Text")
    cancelled = []
    ui.flows.start("Test flow", flow(), cancelled.append)
    settle(100)
    window = next(w for w in QGuiApplication.topLevelWindows() if w.title() == "Test flow" and w.isVisible())
    window.requestActivate()
    for kind in (QEvent.KeyPress, QEvent.KeyRelease):
        QGuiApplication.sendEvent(window, QKeyEvent(kind, Qt.Key_Escape, Qt.NoModifier))
    settle()
    assert not ui.flows.active and cancelled == []          # cancelled, nothing saved
    ui.diagnostics.show()
    settle(100)
    diag = next(w for w in QGuiApplication.topLevelWindows() if w.title() == "Diagnostics" and w.isVisible())
    diag.requestActivate()
    for kind in (QEvent.KeyPress, QEvent.KeyRelease):
        QGuiApplication.sendEvent(diag, QKeyEvent(kind, Qt.Key_Escape, Qt.NoModifier))
    settle()
    assert not ui.diagnostics.open and warnings == []


def test_every_text_is_plain_so_names_from_the_network_cant_inject_markup():
    # QML Text shows anything that looks like HTML as rich text, and rich
    # text loads <img> URLs: a TV advertising the name
    # '<img src="http://elsewhere/x.png">' made VizGui fetch it. Names come
    # from mDNS, paired phones, shares and file names, so every Text is plain.
    import re
    from pathlib import Path
    qml = Path(vizapp.__file__).parent / "qml"
    for path in qml.glob("*.qml"):
        source = path.read_text()
        texts = re.findall(r"(?<![A-Za-z.])Text \{", source)
        plain = re.findall(r"(?<![A-Za-z.])Text \{ textFormat: Text\.PlainText;", source)
        assert len(texts) == len(plain), f"{path.name}: a Text without textFormat: Text.PlainText"


def test_a_tv_named_like_html_is_shown_as_text_and_fetches_nothing(interface):
    import http.server
    import threading
    ui, root, warnings = interface
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(404)
            self.end_headers()

        def log_message(self, *args):
            pass
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        name = f'<img src="http://127.0.0.1:{server.server_port}/x.png">Living Room'
        ui.setup._targets = [{"type": "cast", "name": name, "addr": "192.0.2.5"}]
        ui.setup._found = [{"name": name, "addr": "192.0.2.6", "added": False}]
        ui.setup._loaded = True
        ui.setup.changed.emit()
        root.setProperty("page", "settings")
        settle(600)
        assert hits == [] and warnings == []
    finally:
        server.shutdown()
        server.server_close()


def test_extra_windows_open_in_the_middle_of_the_main_window(interface):
    from PySide6.QtGui import QGuiApplication
    from vizgui.setupflows import Ask
    ui, root, warnings = interface
    root.setGeometry(50, 50, 700, 700)          # inside the 800x800 offscreen screen
    settle()

    def flow():
        yield Ask("Anything?")
    ui.flows.start("Centred", flow())
    settle(100)
    window = next(w for w in QGuiApplication.topLevelWindows() if w.title() == "Centred" and w.isVisible())
    middle = lambda w: (w.x() + w.width() / 2, w.y() + w.height() / 2)
    mx, my = middle(root)
    wx, wy = middle(window)
    assert abs(wx - mx) <= 2 and abs(wy - my) <= 2, (window.geometry(), root.geometry())
    ui.flows.cancel()
    ui.diagnostics.show()
    settle(100)
    diag = next(w for w in QGuiApplication.topLevelWindows() if w.title() == "Diagnostics" and w.isVisible())
    assert abs(middle(diag)[0] - mx) <= 2
    ui.diagnostics.close()
    assert warnings == []


def test_the_startup_question_opens_in_the_middle_of_the_screen():
    from PySide6.QtWidgets import QApplication
    from vizgui.qmlbridge.startup import ask
    application = QApplication.instance() or QApplication([])
    engine = ask(application, "A server is running.", lambda choice: None)
    settle(100)
    window = engine.rootObjects()[0]
    screen = window.screen().geometry()
    assert abs((window.x() + window.width() / 2) - (screen.x() + screen.width() / 2)) <= 2
    assert window.x() > 0 and window.y() > 0
    # A fixed size, so tiling window managers float it instead of tiling it.
    assert window.minimumWidth() == window.maximumWidth() == window.width() == 560
    assert window.minimumHeight() == window.maximumHeight() == window.height() > 200
    window.close()


def test_a_partly_watched_episode_can_be_played_from_the_start(interface, monkeypatch):
    from PySide6.QtCore import QMetaObject
    ui, root, warnings = interface
    half = dict(EP[2], pos=500)                             # 8:20 into a 21:40 episode
    show = dict(SHOW, next=half, seasons=[dict(SHOW["seasons"][0], episodes=[EP[0], EP[1], half, EP[3]])])
    monkeypatch.setattr(ui.library._provider, "show", lambda key: show)
    ui.library.openShow("k1")
    root.setProperty("page", "show")
    settle(200)
    buttons = {o.property("tip"): o for o in _items(root)
               if o.property("glyph") in ("play", "restart") and o.property("tip") and o.property("visible")}
    start_over = buttons["Play When Cotton Comes Marching Home from the start"]
    assert "Resume When Cotton Comes Marching Home" in buttons
    assert not any("Spin the Choice from the start" in t for t in buttons)   # watched: no restart
    ui.backend.sent.clear()
    QMetaObject.invokeMethod(start_over, "click")
    settle()
    assert ("cast", {"path": half["path"], "resume": 0}) in ui.backend.sent and warnings == []


def test_episode_descriptions_show_two_lines_and_open_on_click(interface, monkeypatch):
    from vizgui.qmlbridge.library import episode_row
    ui, root, warnings = interface
    long_text = "A long night at the garage. " * 20
    told = dict(EP[0], overview=long_text)
    show = dict(SHOW, seasons=[dict(SHOW["seasons"][0], episodes=[told, EP[1]])])
    assert episode_row(told)["overview"] == long_text and episode_row(EP[1])["overview"] == ""
    monkeypatch.setattr(ui.library._provider, "show", lambda key: show)
    ui.library.openShow("k1")
    root.setProperty("page", "show")
    settle(200)
    shown = [o for o in _items(root) if o.objectName() == "episodeOverview" and o.property("visible")]
    assert len(shown) == 1 and shown[0].property("text") == long_text
    text = shown[0]
    assert text.property("maximumLineCount") == 2 and text.property("truncated")
    card = text
    while card is not None and card.property("hasText") is None:
        card = card.parentItem()
    card.setProperty("open", True)
    settle()
    assert text.property("maximumLineCount") > 2 and not text.property("truncated")
    assert warnings == []


def test_first_run_offers_add_by_address_when_no_tv_is_found(tmp_path):
    from PySide6.QtCore import QMetaObject, QObject
    QApplication.instance() or QApplication([])
    ui = QmlInterface(FakeBackend(), settings=QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat),
                      first_run=True)
    ui.setup._discover = lambda: {"devices": [], "error": None, "message": ""}
    ui.setup._server_call = no_tvs_yet
    typed = []
    ui.setup._probe = lambda text: typed.append(text) or {"ok": False, "error": "Nothing answered"}
    warnings = []
    ui.engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    root = ui.load()
    settle(200)
    root.findChild(QObject, "firstRun").setProperty("step", 1)    # scans by itself, finds nothing
    settle(400)
    assert "Add by address" in ui.setup.status
    field = next(o for o in _items(root) if o.objectName() == "tvAddressField" and o.property("visible"))
    add = next(o for o in _items(root) if o.objectName() == "tvAddressAdd" and o.property("visible"))
    assert not add.property("enabled")                           # nothing typed yet
    field.setProperty("text", "192.0.2.40")
    settle()
    assert add.property("enabled")
    QMetaObject.invokeMethod(add, "click")
    settle()
    assert typed == ["192.0.2.40"] and ui.setup.status == "Nothing answered"
    assert warnings == []


def test_setup_window_draw_timing_is_watched(interface, caplog):
    import logging
    from PySide6.QtQuick import QQuickWindow
    ui, root, warnings = interface
    flow_window = root.findChild(QQuickWindow, "flowWindow")
    assert flow_window is not None                       # qtdiag can find it to time it
    with caplog.at_level(logging.INFO):
        flow_window.show()
        settle(200)
        flow_window.hide()
        settle()
    assert "setup window shown" in caplog.text and warnings == []


def test_settings_page_reads_each_getter_once_per_refresh(interface):
    """The real page, all rows drawn: ten playback updates call each
    setting's getter at most once each (it was about once per row each)."""
    from PySide6.QtCore import QObject
    ui, root, warnings = interface
    page = root.findChild(QObject, "settingsPage")
    root.setProperty("page", "settings")
    settle(200)
    model = ui.schema
    counts = {}
    for setting in model._settings:
        if setting.get is None:
            continue
        original = setting.get

        def wrapped(original=original, key=setting.key):
            counts[key] = counts.get(key, 0) + 1
            return original()
        object.__setattr__(setting, "get", wrapped)
    shown = [k for keys in model.layout.values() for k in keys]
    assert page is not None and len(shown) >= 5
    for _ in range(10):
        ui.playback.changed.emit()
        settle(20)
    # Once per update, never once per row (the old code: about 14 per update,
    # ~140 here). +2: another watched model may refresh once on its own meanwhile.
    assert counts and max(counts.values()) <= 10 + 2
    root.setProperty("page", "home")                  # off the page: the same, never more
    settle(100)
    counts.clear()
    for _ in range(10):
        ui.playback.changed.emit()
        settle(20)
    assert max(counts.values()) <= 10 + 2 and warnings == []


def test_up_next_shows_without_opening_the_show(interface):
    ui, root, warnings = interface
    assert ui.library.currentShow == {}                      # nothing opened, playing S05E02
    assert [e["number"] for e in root.property("upNext")] == ["3", "4"]
    ui.library.openShow("k1")
    settle()
    assert [e["number"] for e in root.property("upNext")] == ["3", "4"]
    ui.playback._backend._set_status({"now": {}})            # stopped
    settle()
    assert root.property("upNext") == [] and not warnings


# ── the position bar ──────────────────────────────────────────────────────

def _position_bar(interface, page, pos, length):
    """The page's visible position bar with a video at ``pos``: (bar, bubble, say, at)."""
    from PySide6.QtCore import QObject, QPoint, QPointF
    (ui, root, _), backend = interface, interface[0].backend
    status = dict(backend.status)
    root.setProperty("page", page)

    def say(pos):
        backend._set_status(dict(status, now={"title": "a.mkv", "path": "/a.mkv", "pos": pos, "dur": 90,
                                              "source_dur": length, "live": True, "state": "PAUSED"}))
        settle(20)
    say(pos)
    settle(100)
    bubble = next(b for b in root.findChildren(QObject, "seekBubble")
                  if b.parentItem().isVisible() and b.parentItem().width() > 0)
    bar = bubble.parentItem()

    def at(x):
        spot = bar.mapToScene(QPointF(x, bar.height() / 2))
        return QPoint(round(spot.x()), round(spot.y()))
    return bar, bubble, say, at


@pytest.mark.parametrize("page", ["home", "nowplaying"])
@pytest.mark.parametrize("length, places", [(1312, (71, 80, 288, 599, 600, 1111, 1200, 1311)),
                                            (6000, (71, 599, 3599, 3600, 4271, 4280, 5400))])
def test_the_position_bar_stays_put_as_the_time_counts(interface, page, length, places):
    """Digits differ in width, and the bar grew and shrank with them every second."""
    bar, _, say, at = _position_bar(interface, page, 0, length)
    seen = set()
    for pos in places:
        say(pos)
        seen.add((at(0).x(), at(bar.width()).x(), bar.width()))
    assert len(seen) == 1, seen
    assert interface[2] == []


def test_stop_is_in_the_same_place_on_every_page(interface):
    """Last in the row, after Forward; Now playing had it in a corner (2026-12-27)."""
    from PySide6.QtCore import QObject, QPointF
    root, backend = interface[1], interface[0].backend
    for page in ("home", "nowplaying"):
        _position_bar(interface, page, 600, 6000)
        shown = {b.property("tip"): b for b in root.findChildren(QObject)
                 if b.property("tip") in ("Forward", "Stop") and b.isVisible() and b.width() > 0}
        forward, stop = (shown[n].mapToScene(QPointF(0, shown[n].height() / 2)) for n in ("Forward", "Stop"))
        assert abs(forward.y() - stop.y()) < 1
        assert 0 < stop.x() - forward.x() - shown["Forward"].width() < 20
        shown["Stop"].clicked.emit()
    assert [c for c in backend.sent if c == ("transport", {"action": "stop"})] == [("transport", {"action": "stop"})] * 2
    if os.environ.get("VIZGUI_SHOTS"):
        root.grabWindow().save(os.path.join(os.environ["VIZGUI_SHOTS"], "stop.png"))


@pytest.mark.parametrize("page", ["home", "nowplaying"])
def test_on_its_knob_the_bubble_says_the_time_its_at(interface, page):
    from PySide6.QtCore import QObject, Qt
    from PySide6.QtTest import QTest
    root, backend = interface[1], interface[0].backend
    bar, bubble, say, at = _position_bar(interface, page, 2222, 6000)
    time, knob = bubble.findChild(QObject, "seekTime"), bar.width() * 2222 / 6000
    jumps = lambda: [c[1]["secs"] for c in backend.sent if c[0] == "jump"]        # noqa: E731
    for off in (-6, 0, 6):
        QTest.mouseMove(root, at(knob + off))
        settle(20)
        assert time.property("text") == "37:02" and abs(bubble.x() - knob) < 1
    if os.environ.get("VIZGUI_SHOTS"):
        root.grabWindow().save(os.path.join(os.environ["VIZGUI_SHOTS"], page + "-knob.png"))
    say(2223)                                                 # it counts along
    assert time.property("text") == "37:03"
    QTest.mouseMove(root, at(knob + 30))
    settle(20)
    assert time.property("text") > "37:03" and abs(bubble.x() - knob - 30) < 1.5
    # A click on the knob asks for nothing; dragging it doesn't make it jump.
    QTest.mouseMove(root, at(knob + 5))
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, at(knob + 5))
    assert jumps() == []
    QTest.mousePress(root, Qt.LeftButton, Qt.NoModifier, at(knob + 5))
    QTest.mouseMove(root, at(knob + 105))
    settle(20)
    QTest.mouseRelease(root, Qt.LeftButton, Qt.NoModifier, at(knob + 105))
    assert len(jumps()) == 1 and abs(jumps()[0] - 2223 - 100 * 6000 / bar.width()) < 1.6 * 6000 / bar.width()
    assert interface[2] == []


@pytest.mark.parametrize("page", ["home", "nowplaying"])
def test_the_position_bar_says_which_time_the_pointer_is_at(interface, page):
    """In the bar at the bottom and on Now playing: pointed at, or dragged."""
    from PySide6.QtCore import QObject, QPoint, QPointF, Qt
    from PySide6.QtTest import QTest
    (ui, root, warnings), backend = interface, interface[0].backend
    status = dict(backend.status)
    root.setProperty("page", page)
    backend._set_status(dict(status, now={"title": "a.mkv", "path": "/a.mkv", "pos": 600, "dur": 90,
                                          "source_dur": 6000, "live": True, "state": "PAUSED"}))
    settle(120)
    bubble = next(b for b in root.findChildren(QObject, "seekBubble")
                  if b.parentItem().isVisible() and b.parentItem().width() > 0)
    bar, time = bubble.parentItem(), bubble.findChild(QObject, "seekTime")
    box = time.parentItem()

    def at(share):
        spot = bar.mapToScene(QPointF(bar.width() * share, bar.height() / 2))
        return QPoint(round(spot.x()), round(spot.y()))
    assert not bubble.isVisible()
    QTest.mouseMove(root, at(0.5))
    settle(30)
    assert bubble.isVisible() and time.property("text")[:3] in ("49:", "50:")
    middle = box.mapToItem(bar, QPointF(box.width() / 2, 0)).x()
    assert abs(middle - bar.width() / 2) < 2 and box.mapToItem(bar, QPointF(0, box.height())).y() < bar.height() / 2
    QTest.mousePress(root, Qt.LeftButton, Qt.NoModifier, at(0.25))
    QTest.mouseMove(root, at(1.0) - QPoint(1, 0))
    settle(30)
    assert time.property("text").startswith("1:39:")
    left = box.mapToItem(bar, QPointF(0, 0)).x()
    assert left > 0 and left + box.width() <= bar.width() + 1    # it stays within the bar
    assert not [c for c in backend.sent if c[0] == "jump"]
    if os.environ.get("VIZGUI_SHOTS"):
        QTest.mouseMove(root, at(0.62))
        settle(60)
        root.grabWindow().save(os.path.join(os.environ["VIZGUI_SHOTS"], page + ".png"))
        QTest.mouseMove(root, at(1.0) - QPoint(1, 0))
    QTest.mouseRelease(root, Qt.LeftButton, Qt.NoModifier, at(1.0) - QPoint(1, 0))
    assert [c[1]["secs"] // 100 for c in backend.sent if c[0] == "jump"] == [59]
    QTest.mouseMove(root, QPoint(5, 5))
    settle(30)
    assert not bubble.isVisible()
    backend._set_status(dict(status, now={}))
    QTest.mouseMove(root, at(0.5))
    settle(30)
    assert not bubble.isVisible()                            # nothing plays: no time to go to
    assert warnings == []
