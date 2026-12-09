"""Headless mode smoke tests: no display or real Chromecast required."""
from unittest import mock
import threading


def test_webremote_has_no_qt_dependency():
    import sys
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
        with mock.patch.object(server.Engine, "set_target_index"):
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


def _engine(index):
    from vizgui.playback import CastTarget
    return mock.Mock(target_index=index, targets={"cast": CastTarget}, _changed=mock.Mock(),
                     set_target_index=mock.Mock())


def test_targets_updated_keeps_or_reselects_receiver(monkeypatch):
    from types import SimpleNamespace
    from vizgui import config, server
    tv = {"type": "cast", "name": "TV", "addr": "10.0.0.5"}
    other = {"type": "cast", "name": "Den", "addr": "10.0.0.6"}
    # Same receiver moved: index follows it without re-applying (no playback disruption).
    monkeypatch.setattr(config, "CFG", {"targets": [other, tv]})
    ctl = SimpleNamespace(engine=_engine(0))
    server.HeadlessController.targets_updated(ctl, [tv])
    assert ctl.engine.target_index == 1
    ctl.engine.set_target_index.assert_not_called()
    # Re-paired (changed dict, same address): re-applied at its index.
    repaired = dict(tv, auth_token="test-token")
    monkeypatch.setattr(config, "CFG", {"targets": [other, repaired]})
    ctl = SimpleNamespace(engine=_engine(0))
    server.HeadlessController.targets_updated(ctl, [tv])
    ctl.engine.set_target_index.assert_called_once_with(1)
    # Removed: falls back to the first server-managed target.
    monkeypatch.setattr(config, "CFG", {"targets": [{"type": "vlc"}, other]})
    ctl = SimpleNamespace(engine=_engine(0))
    server.HeadlessController.targets_updated(ctl, [tv])
    ctl.engine.set_target_index.assert_called_once_with(1)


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
