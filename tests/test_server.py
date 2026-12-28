"""Headless mode smoke tests: no display or real Chromecast required."""
from unittest import mock
import pytest
import threading


def test_webremote_has_no_qt_dependency():
    from vizgui import webremote
    assert not hasattr(webremote, "WebBridge")
    assert "PySide6" not in webremote.__dict__


def test_headless_controller_routes_actions_on_owner_thread():
    from vizgui import config
    from vizgui import server
    with mock.patch.object(config, "CFG", {
        "targets": [{"type": "cast", "addr": "127.0.0.1", "name": "Test TV"}],
        "web": {"pin": "123456", "token": "token"},
        "auto_next": True,
    }):
        with mock.patch.object(server.ScreenEngine, "set_target_index"):
            controller = server.HeadlessController()
        observed = []
        controller.events.put((lambda: observed.append(threading.get_ident()), (), None))
        fn, args, response = controller.events.get_nowait()
        controller._process(fn, args, response)
        assert observed == [threading.get_ident()]
        controller.stop()
        controller.workers.shutdown(wait=True)


def test_headless_entrypoint_exists():
    from vizgui.server import main
    assert callable(main)


def test_server_vlc_setting_adds_a_saved_vlc_target(monkeypatch):
    from vizgui import config, server
    cfg = {"targets": [{"type": "cast", "addr": "1.2.3.4"}], "server": {"vlc": True}}
    saved = []
    monkeypatch.delenv(server.DEV_SERVER_VLC_ENV, raising=False)
    monkeypatch.setattr(config, "CFG", cfg)
    monkeypatch.setattr(config, "save_config", lambda c: saved.append(c))
    monkeypatch.setattr(server.platforms, "has_vlc", lambda: True)
    server._configure_dev_server_targets()
    assert [t["type"] for t in cfg["targets"]] == ["cast", "vlc"] and saved
    cfg["server"]["vlc"] = False
    assert not server._dev_server_vlc_enabled()


@pytest.mark.parametrize("on", [True, False])
def test_vlc_here_is_turned_on_and_off_by_a_restart(monkeypatch, tmp_path, on):
    """Not right away: that would pause what plays in it."""
    from types import SimpleNamespace
    from vizgui import config, history, server
    vlc = {"type": "vlc", "name": "VLC (server)"}
    monkeypatch.setattr(config, "CFG", {"targets": [{"type": "cast", "addr": "192.0.2.1"}, vlc],
                                        "server": {"vlc": on}})
    monkeypatch.setattr(config, "save_config", lambda c: None)
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current_playback.json"))
    monkeypatch.setattr(server.platforms, "has_vlc", lambda: True)
    monkeypatch.delenv(server.DEV_SERVER_VLC_ENV, raising=False)
    controller = server.HeadlessController()
    try:
        managed = controller._managed()
        assert managed == ([0, 1] if on else [0])
        config.CFG["server"]["vlc"] = not on
        assert controller._managed() == managed
        monkeypatch.setattr(controller, "call", lambda fn, *args: fn(*args))
        monkeypatch.setattr(controller, "_screen_for", lambda payload: SimpleNamespace(
            web_do=lambda kind, payload: {"ok": True}))
        for kind in ("target", "cast"):          # (an answer that says so: nothing was picked)
            assert controller.web_dispatch(kind, {"index": 1})["ok"] is on
    finally:
        controller.screens.shutdown()
        controller.workers.shutdown(wait=False, cancel_futures=True)
