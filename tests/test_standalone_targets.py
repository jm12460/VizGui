"""Standalone, with no server: every configured target can be picked, from the
top picker, Settings → TVs and a paired phone. Only a headless server keeps
VLC to itself, and says why. Real engine, backend and window; fake players."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from vizgui import engine as E, history
from vizgui.qmlbridge import backend as B
from vizgui.qmlbridge.app import QmlInterface
from test_local_vlc import FakeVlc, sync
from test_phone_connection import run as phone
from test_qml_interface import Provider, settle
from engine_parts import patch_engine

EP = "/media/e01.mkv"
VLC = {"type": "vlc", "name": "VLC (this PC)"}
TV = {"type": "cast", "name": "Den TV", "addr": "192.0.2.1"}
NEW = {"type": "hologram", "name": "Holodeck"}


class Player(FakeVlc):
    """Keeps the real adapter's capabilities: they decide what's offered."""
    def __init__(self, real):
        super().__init__()
        self.name, self.capabilities = real.name, real.capabilities

    def available(self):
        return True, ""

    def needs_advance_on_end(self):
        return True

    def shutdown(self):
        self.calls.append("shutdown")


@pytest.fixture
def standalone(monkeypatch, tmp_path):
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    patch_engine(monkeypatch, "web_path_ok", lambda p: True)
    monkeypatch.setattr(E, "unreadable_media", lambda p: "")
    monkeypatch.setattr(E.media, "folder_queue", lambda p: [p])
    monkeypatch.setattr(E.probe, "probe", lambda p: {})
    monkeypatch.setattr(E.config, "set_active_cast", lambda t: None)
    monkeypatch.setattr(E.config, "apply_active_cast", lambda cfg=None: None)
    monkeypatch.setattr(E.Engine, "poll_tv", lambda self: None)
    monkeypatch.setattr(B, "run_async", sync)
    monkeypatch.setattr(E.config, "CFG", {"targets": [dict(VLC), dict(TV)], "sources": [],
                                          "auto_next": True, "web": {"enabled": False}})
    b = B.EngineBackend()
    b.provider = Provider
    b.engine.targets = {k: Player(t) for k, t in b.engine.targets.items()}
    return b


def play(b, state="PLAYING", pos=300):
    kind = b.engine.target
    b.command("cast", path=EP, resume=0)
    b.engine.targets[kind].state = {"idle": False, "state": state, "pos": pos, "dur": 1300,
                                    "path": EP, "file": "e01.mkv"}
    b.engine.poll_cast()


@pytest.mark.parametrize("tv_state", ["PLAYING", "PAUSED", None])
def test_vlc_then_the_tv_then_vlc_again(standalone, tv_state):
    b = standalone
    b.start()
    assert b.engine.target == "vlc" and all(t["selectable"] for t in b.status["targets"])
    play(b)
    b.command("target", index=1)
    assert b.engine.targets["vlc"].calls == ["pause_only"]
    if tv_state:
        play(b, tv_state)
    assert b.status["targets"][0]["selectable"], tv_state
    b.command("target", index=0)
    assert b.engine.target == "vlc" and b.status["target_index"] == 0
    play(b, pos=310)
    assert len(b.engine.targets["vlc"].started) == 2 and b.status["now"]["state"] == "PLAYING"
    assert "stop" not in b.engine.targets["cast"].calls     # the TV is left as it was


# ── by clicking ───────────────────────────────────────────────────────────

def items(root):
    todo = [root.contentItem()]
    while todo:
        item = todo.pop()
        yield item
        todo.extend(item.childItems())


def click(root, wanted):
    item = next(i for i in items(root) if i.isVisible() and i.width() > 0 and wanted(i))
    at = item.mapToScene(QPoint(int(item.width() / 2), int(item.height() / 2)).toPointF())
    QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, at.toPoint())
    settle(400)


def named(text):
    return lambda i: i.property("text") == text and i.metaObject().className().startswith(
        ("PillButton", "QQuickAbstractButton"))


@pytest.fixture
def window(standalone, tmp_path):
    ui = QmlInterface(standalone, settings=QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat))
    warnings = []
    ui.engine.warnings.connect(lambda ws: warnings.extend(w.toString() for w in ws))
    root = ui.load()
    settle(300)
    yield standalone, root
    assert not warnings
    root.close()
    ui.deleteLater()
    settle()


def test_from_the_top_picker_with_the_tv_playing(window):
    b, root = window

    def pick(name):
        QTest.mouseClick(root, Qt.LeftButton, Qt.NoModifier, QPoint(root.width() - 180, 48))
        settle(500)
        click(root, lambda i: _name(i) == name and i.property("hovered") is not None)
    pick("Den TV (Cast)")
    assert b.engine.target == "cast"
    play(b)
    settle(100)
    pick("VLC (this PC)")
    assert b.engine.target == "vlc"


def _name(item):
    data = item.property("modelData")
    data = data.toVariant() if hasattr(data, "toVariant") else data
    return data.get("name") if isinstance(data, dict) else None


def test_play_here_in_settings_after_the_tv(window):
    b, root = window
    b.command("target", index=1)
    play(b)
    root.setProperty("page", "settings")
    settle(500)
    button = next(i for i in items(root) if named("Play here")(i) and i.isVisible())
    assert button.isEnabled()                                # VLC's: the TV shows "Playing here"
    button.clicked.emit()
    settle(200)
    assert b.engine.target == "vlc"


# ── who still can't ───────────────────────────────────────────────────────

def test_a_headless_server_keeps_vlc_to_its_own_setting_and_says_so(standalone):
    e = standalone.engine
    e.headless = True
    vlc, tv = e.web_status()["targets"]
    assert vlc["selectable"] is False and "Play VLC on the server computer" in vlc["note"]
    assert tv["selectable"] is True and tv["note"] == ""


def test_the_background_server_is_headless(monkeypatch):
    from vizgui import server
    monkeypatch.setattr(server.config, "CFG", {"targets": [dict(TV)], "sources": []})
    monkeypatch.setattr(server.Engine, "set_target_index", lambda self, i: None)
    c = server.HeadlessController()
    try:
        assert c.engine.headless is True and E.Engine().headless is False
    finally:
        c.workers.shutdown()


def test_an_unknown_kind_says_why(standalone):
    E.config.CFG["targets"].append(dict(NEW))
    found = standalone.engine.web_status()["targets"][2]
    assert found["selectable"] is False and "can't play on it" in found["note"]


def test_the_phone_shows_the_reason():
    phone("""
const h=load({token:'t',status:{ok:true,target_index:0,sources:[],now:{},targets:[{i:0,name:'Den TV'},
  {i:1,name:'VLC',selectable:false,note:'Off: turn it on in Settings'}]}});
await h.advance(0);
const o=h.$('target').options;
assert.equal(o[0].textContent,'Den TV'); assert.equal(o[1].disabled,true);
assert.equal(o[1].textContent,'VLC (Off: turn it on in Settings)');
""")
