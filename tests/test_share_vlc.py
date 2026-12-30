"""Turning "Use this PC's VLC from your other devices" on and off in the app
(qmlbridge/backend.py): only one of "VLC on this PC" and the server may tell
this computer's VLC what to do. No real VLC, server or settings."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from vizgui import config, server_client
from vizgui.qmlbridge import backend as B, localplay
from vizgui.qmlbridge.settings import SettingsModel
from test_qml_setup import qapp  # noqa: F401

OWN = "abc123"
TV = {"type": "cast", "name": "TV", "addr": "192.0.2.1", "selectable": True}
MINE = {"type": "pc", "name": "VLC on laptop", "addr": OWN, "selectable": True}
THEIRS = {"type": "pc", "name": "VLC on desk", "addr": "other", "selectable": True}


class Controller(QObject):
    status_changed, connection_changed = Signal(dict), Signal(bool)
    error, refused, server_restarted = Signal(str), Signal(dict), Signal()

    def __init__(self, client):
        super().__init__()
        self.client, self.sent = client, []

    def command(self, kind, **payload):
        self.sent.append((kind, payload))

    def refresh(self):
        pass

    def close(self):
        pass


class Local(QObject):
    changed, message = Signal(), Signal(str, str)

    def __init__(self):
        super().__init__()
        self.now, self.request, self.path, self.audio, self.sub = {}, None, None, None, None
        self.player, self.auto_next, self.closed = "p", False, False

    def pickable(self):
        return {}

    def enter(self):
        pass

    def close(self):
        self.closed = True


class LinkStub:
    def __init__(self, told):
        self.told, self.stops, self.started = told, [], False

    def start(self):
        self.started = True

    def stop(self, withdraw=False):
        self.stops.append(withdraw)


@pytest.fixture
def app(qapp, monkeypatch):  # noqa: F811
    monkeypatch.setattr(localplay, "offered", lambda client: True)
    monkeypatch.setattr(localplay, "LocalPlayer", lambda client, parent: Local())
    monkeypatch.setattr(B, "run_async", lambda fn, done: done(fn()))
    monkeypatch.setattr(config, "CFG", {"remote_server": {"host": "192.0.2.9", "token": "t", "cert": "c"}})
    saved, links = [], []
    monkeypatch.setattr(config, "save_config", lambda cfg: saved.append(dict(cfg["remote_server"])))
    monkeypatch.setattr(B.RemoteBackend, "_make_link",
                        lambda self, told: links.append(LinkStub(told)) or links[-1])

    def make(shares=False):
        client = SimpleNamespace(host="192.0.2.9", local=False, shares_vlc=shares, profile=None, owned=False)
        b = B.RemoteBackend(Controller(client))
        b.links, b.saved, b.said = links, saved, []
        b.message.connect(lambda *m: b.said.append(m))
        b.controller.status_changed.emit({"targets": [TV, MINE, THEIRS], "target_index": 0})
        return b
    return make


def names(b):
    return [t["name"] for t in b.status["targets"]]


def test_off_its_as_it_was(app):
    b = app()
    assert names(b)[-1] == "VLC on this PC" and b.local is not None and not b.links


def test_turned_on_the_server_has_it(app):
    b = app()
    before = b.local
    b.share(True)
    assert b.saved[-1]["shares_vlc"] is True and before.closed and b.local is None
    link = b.links[0]
    assert link.started
    link.told("on", OWN)
    assert names(b) == ["TV", "VLC on this PC", "VLC on desk"]
    assert [t.get("own") for t in b.status["targets"]] == [None, True, None]
    b.command("cast", path="/m/a.mkv", index=1)
    assert b.controller.sent == [("cast", {"path": "/m/a.mkv", "index": 1})]


def test_picked_when_its_turned_on_it_stays_picked(app):
    b = app()
    b.command("target", index=3)
    b.share(True)
    b.links[0].told("on", OWN)
    assert not b.controller.sent
    b.controller.status_changed.emit({"targets": [TV, MINE, THEIRS], "target_index": 0})
    assert b.controller.sent == [("target", {"index": 1})]


def test_on_from_the_start(app):
    b = app(shares=True)
    assert b.local is None and b.links[0].started and b.sharing


def test_turned_off_again(app):
    b = app(shares=True)
    b.links[0].told("on", OWN)
    b.share(False)
    assert b.links[0].stops == [True] and b.local is not None and "shares_vlc" not in b.saved[-1]


@pytest.mark.parametrize("state", ["old", "refused"])
def test_not_possible_its_the_apps_own_again(app, state):
    b = app(shares=True)
    settings = SettingsModel(b)
    b.links[0].told(state, "Because")
    assert b.local is not None and not b.sharing and names(b)[-1] == "VLC on this PC"
    assert "Because" in settings.shareVlcHelp and b.said and b.said[-1][0] == "warn"
    b.links[0].told("on", OWN)                       # too late: that one was ended
    assert not b.sharing


def test_not_saved_nothing_changes(app, monkeypatch):
    b = app()

    def fail(cfg):
        raise OSError("disk full")
    monkeypatch.setattr(config, "save_config", fail)
    b.share(True)
    assert not b.sharing and b.local is not None and "shares_vlc" not in config.CFG["remote_server"]
    assert b.said[-1][0] == "error"


def test_closed_it_leaves_but_stays_a_screen(app):
    b = app(shares=True)
    b.close()
    assert b.links[0].stops == [False]


def test_remembered_with_the_server(monkeypatch):
    monkeypatch.setattr(config, "save_config", lambda cfg: None)
    monkeypatch.setattr(config, "CFG", {"web": {}, "remote_server": {
        "host": "192.0.2.9", "token": "t", "cert": "c", "shares_vlc": True}})
    client = server_client.saved_remote()
    assert client.shares_vlc is True
    server_client.remember_remote(client)            # (as when the admin code is entered)
    assert config.CFG["remote_server"]["shares_vlc"] is True
