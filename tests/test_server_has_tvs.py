"""Standalone beside a running server: the TVs are the server's. A refused
play says so, by name, with what to do instead, before and after pressing
play; VLC on this PC works. Real engine, backend, banners and report; fake
players, no server and no TV."""
import sys
from unittest import mock

import pytest
from PySide6.QtWidgets import QApplication

from vizgui import diagnostics, engine as E, history, updates
from vizgui.qmlbridge import backend as B
from vizgui.qmlbridge.diagnostics import DiagnosticsModel
from vizgui.qmlbridge.notices import NoticesModel
from vizgui.qmlbridge.playback import PlaybackModel
from vizgui.setupflows import diagnostics as shared
from test_local_vlc import FakeVlc, sync
from test_qml_notices import Appearance, Updates, ids
from engine_parts import patch_engine

EP = "/media/e01.mkv"
TV = {"type": "cast", "name": "Den TV", "addr": "192.0.2.1"}
VLC = {"type": "vlc", "name": "VLC (this PC)"}


class Player(FakeVlc):
    name = "player"
    usable = (True, "")

    def available(self):
        return self.usable

    def needs_advance_on_end(self):
        return True

    def shutdown(self):
        pass


@pytest.fixture
def app(monkeypatch, tmp_path):
    """make(targets, role, server) -> a standalone window's parts."""
    QApplication.instance() or QApplication([])
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    patch_engine(monkeypatch, "web_path_ok", lambda p: True)
    monkeypatch.setattr(E, "unreadable_media", lambda p: "")
    monkeypatch.setattr(E.media, "folder_queue", lambda p: [p])
    monkeypatch.setattr(E.probe, "probe", lambda p: {})
    monkeypatch.setattr(E.config, "set_active_cast", lambda t: None)
    monkeypatch.setattr(E.config, "apply_active_cast", lambda cfg=None: None)
    monkeypatch.setattr(B, "run_async", sync)

    def make(targets=(TV, VLC), role="observer", server="192.0.2.10"):
        cfg = {"targets": [dict(t) for t in targets], "sources": [], "auto_next": True,
               "web": {"enabled": True, "port": 8950}}
        monkeypatch.setattr(E.config, "CFG", cfg)
        b = B.EngineBackend(playback_role=role, server_name=server)
        said = []
        b.message.connect(lambda tone, text: said.append(text))
        b.engine.targets = {"cast": Player(), "vlc": Player()}
        b.engine.init_target()
        play = PlaybackModel(b)
        m = NoticesModel(b, play, run=sync, updates=Updates(), appearance=Appearance())
        b._changed()
        said.clear()
        return b, m, play, said
    return make


# ── pressing play ─────────────────────────────────────────────────────────

def test_a_play_on_the_servers_tv_says_whose_it_is_and_starts_nothing(app, caplog):
    b, m, play, said = app()
    b.command("target", index=0)
    answer = b.engine.web_do("cast", {"path": EP, "resume": 60})
    assert answer["ok"] is False and answer["reason"] == "server_tv"
    assert answer["error"] == ("Your VizGui server at 192.0.2.10 controls this TV. Connect to the "
                               "server to cast, or pick VLC on this PC.")
    assert b.engine.targets["cast"].started == []
    assert "cast refused (Your VizGui server at 192.0.2.10" in caplog.text and EP in caplog.text


def test_the_reason_is_said_once(app):
    b, m, play, said = app()
    b.command("target", index=0)
    play.play(EP, 60)
    assert len(said) == 1 and said[0].startswith("Your VizGui server")


def test_vlc_on_this_pc_plays(app):
    b, m, play, said = app()
    b.command("target", index=1)
    play.play(EP, 60)
    assert b.engine.targets["vlc"].started == [(EP, 60)] and m.banners == [] and said == []


def test_without_vlc_only_connecting_is_offered(app):
    b, m, play, said = app(targets=(TV,))
    play.play(EP, 0)
    assert said[0].endswith("Connect to the server to cast.")
    assert ids(m, "server_tv")[1] == ["connect", "dismiss"]


def test_a_server_on_this_computer_is_called_that(app):
    b, m, play, said = app(server="")
    b.command("target", index=0)
    play.play(EP, 0)
    assert said[0].startswith("The VizGui server on this computer controls this TV.")


@pytest.mark.parametrize("action", ["stop", "playpause", "forward", "next"])
def test_the_other_buttons_say_it_too(app, action):
    b, m, play, said = app()
    b.command("target", index=0)
    b.command("transport", action=action)
    assert said and "Connect to the server to control it." in said[0]


def test_every_other_refusal_has_a_reason_and_a_log_line(app, caplog, monkeypatch):
    b, m, play, said = app(role="owner")
    b.engine.targets["cast"].usable = (False, "")            # a player that doesn't say why
    answer = b.engine.web_do("cast", {"path": EP})
    assert answer["error"] == "Den TV can't be used right now" and "reason" not in answer
    monkeypatch.setattr(E, "unreadable_media", lambda p: "This file is empty")
    assert b.engine.web_do("cast", {"path": EP})["error"] == "This file is empty"
    assert caplog.text.count("cast refused (") == 2
    monkeypatch.setattr(b.engine, "cast", lambda *a, **k: False)
    b.engine._message = None
    assert "doesn't know why" in b.engine.web_do("cast", {"path": EP})["error"]
    assert "without a reason" in caplog.text


# ── the way on ────────────────────────────────────────────────────────────

def test_the_banner_plays_it_on_vlc_from_the_same_place(app):
    b, m, play, said = app()
    b.command("target", index=0)
    play.play(EP, 60)
    banner, actions = ids(m, "server_tv")
    assert banner["title"] == "Den TV (Cast) is controlled by the server"
    assert actions == ["connect", "vlc", "dismiss"]
    m.act("server_tv", "vlc")
    assert b.engine.targets["vlc"].started == [(EP, 60)] and m.banners == []


def test_the_banner_connects_and_dismisses(app):
    b, m, play, said = app()
    asked = []
    m.connectRequested.connect(lambda: asked.append(1))
    b.command("target", index=0)
    play.play(EP, 0)
    m.act("server_tv", "dismiss")
    assert m.banners == [] and asked == []
    play.play(EP, 0)
    m.act("server_tv", "connect")
    assert asked == [1] and b.engine.targets["vlc"].started == []


def test_connecting_restarts_straight_into_the_server(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["vizgui", "--ui=qml"])
    argv, _ = updates.relaunch_command(connect=True)
    assert argv == [sys.executable, "-m", "vizgui", "--ui=qml", "--connect"]
    monkeypatch.setattr(sys, "argv", ["VizGui.exe", "--connect"])
    monkeypatch.setattr(sys, "frozen", True, raising=False)      # the Windows installer's program
    assert updates.relaunch_command(connect=True)[0] == [sys.executable, "--connect"]
    assert updates.relaunch_command()[0] == [sys.executable]     # a plain restart asks again


def test_continuing_on_the_servers_tv_isnt_offered(app):
    b, m, play, said = app()
    playing = {"idle": False, "state": "PLAYING", "pos": 300, "dur": 1300, "path": EP, "file": "e01.mkv"}
    play.play(EP, 0)
    b.engine.targets["vlc"].state = playing
    b.engine.poll_cast()
    b._changed()
    b.command("target", index=0)
    assert m.banners == []                                   # pressing it could only be refused


# ── before pressing play ──────────────────────────────────────────────────

def test_it_starts_on_vlc_and_marks_the_tvs(app):
    b, m, play, said = app()
    assert play._values["targetIndex"] == 1                      # though the TV comes first
    assert [t["note"] for t in play._values["targets"]] == ["Controlled by the server", ""]
    assert play._values["tvsAt"] == "your VizGui server at 192.0.2.10"


def test_on_its_own_nothing_is_marked_and_the_tv_is_used(app):
    b, m, play, said = app(role="owner", server="")
    assert play._values["targetIndex"] == 0 and play._values["tvsAt"] == ""
    assert [t["note"] for t in play._values["targets"]] == ["", ""]
    play.play(EP, 0)
    assert b.engine.targets["cast"].started == [(EP, 0)] and m.banners == []


def test_the_startup_question_says_casting_needs_the_server():
    from vizgui.qmlbridge.app import QML_DIR
    text = (QML_DIR / "StartupWindow.qml").read_text(encoding="utf-8")
    assert "The server keeps the TVs: to cast, connect to it instead." in text


# ── diagnostics ───────────────────────────────────────────────────────────

def test_the_report_says_who_has_the_tvs_and_the_phone_remote(app, monkeypatch):
    b, m, play, said = app()
    d = DiagnosticsModel(b, run=sync, check=lambda sources, targets: [("ok", "Den TV", "answered")])
    d.collect()
    assert "standalone, TVs controlled by your VizGui server at 192.0.2.10" in d.report
    assert "phone remote: not served by this app, but by your VizGui server" in d.report
    assert "phone remote: on" not in d.report
    d.test()
    assert [r["status"] for r in d.results] == ["ok", "warn"]
    assert "controls the TVs" in d.results[1]["detail"]


def test_the_report_of_an_app_on_its_own_is_unchanged(app):
    app(role="owner", server="")
    text = shared.report(False)
    assert ", standalone\n" in text and "- phone remote: on, port 8950" in text
    assert "not served by this app, but by the server" in shared.report(True)
    assert "- phone remote: on" in diagnostics.collect("server")
