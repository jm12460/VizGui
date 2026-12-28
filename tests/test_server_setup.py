"""The background server, admin codes and other computers' servers
(vizgui.setupflows.server, vizgui.qmlbridge.server), with a fake service
and fake servers; nothing installs, starts or connects for real."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from vizgui import config
from vizgui.setupflows import Done, Failed, run_sync
from vizgui.setupflows import server as shared


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def sync(fn, done):
    done(fn())


def test_service_states_in_words():
    assert shared.service_summary({"supported": True})["text"] == "Not installed."
    running = shared.service_summary({"supported": True, "installed": True, "managed": True,
                                      "current": True, "active": "active", "enabled": True})
    assert running["text"] == "Running · starts when you log in" and running["running"]
    assert running["install"] == "Reinstall"
    custom = shared.service_summary({"supported": True, "installed": True, "managed": False})
    assert custom["custom"] and custom["install"] == "Replace the custom service"
    moved = shared.service_summary({"supported": True, "installed": True, "managed": True, "current": False})
    assert "Reinstall" in moved["text"]
    assert "systemd" in shared.service_summary({"supported": False})["text"]


def test_connecting_to_another_computers_server_asks_again_until_it_works():
    def parse(text):
        if " " in text or not text:
            raise ValueError("Invalid address")
        return text, 8950
    tries = iter([{"ok": False, "error": "That PIN isn't right."}, {"ok": True}])
    end, asked = run_sync(shared.connect_flow(parse, lambda h, p, pin: next(tries)),
                          ["bad host", "192.0.2.20", "000000", "123456"])
    assert isinstance(end, Done) and end.result == "192.0.2.20"
    assert asked[1].error == "Invalid address" and asked[3].error == "That PIN isn't right."


def test_pair_remote_saves_only_a_working_pairing():
    remembered = []

    class Client:
        def __init__(self, host, port, token):
            self.host = host
        def secure_pair(self, kind, code):
            return {"ok": code == "1"} if code != "lock" else {"ok": False, "locked": True, "retry_after": 60}
        def status(self):
            return {"ok": True}
    assert shared.pair_remote("h", 1, "1", Client, remembered.append) == {"ok": True} and len(remembered) == 1
    assert "Too many wrong PINs" in shared.pair_remote("h", 1, "lock", Client, remembered.append)["error"]
    assert shared.pair_remote("h", 1, "2", Client, remembered.append)["ok"] is False and len(remembered) == 1


def test_admin_code_flow_retries_wrong_codes_and_stops_when_locked():
    class Client:
        host = "192.0.2.20"
        def __init__(self, replies):
            self.replies = iter(replies)
        def secure_pair(self, kind, code):
            assert kind == "admin"
            return next(self.replies)
    saved = []
    end, asked = run_sync(shared.admin_flow(Client([{"ok": False}, {"ok": True}]), saved.append), ["x", "ABCD-1234"])
    assert isinstance(end, Done) and asked[1].error == "That admin code isn't right." and len(saved) == 1
    end, _ = run_sync(shared.admin_flow(Client([{"ok": False, "locked": True, "retry_after": 30}]), saved.append), ["x"])
    assert isinstance(end, Failed) and "Too many wrong codes" in end.text


class FakeService:
    def __init__(self):
        self.st = {"supported": True, "installed": False, "managed": False, "current": False,
                   "active": "inactive", "enabled": False}
        self.calls = []

    def status(self):
        return dict(self.st)

    def ready(self, cfg):
        return (True, "") if cfg.get("targets") else (False, "Add a Chromecast or SmartCast TV first (Settings → TVs).")

    def install(self, replace=False):
        self.calls.append(("install", replace))
        self.st.update(installed=True, managed=True, current=True, active="active")
        return True, "Installed and started."

    def control(self, action):
        self.calls.append(action)
        self.st["active"] = "inactive" if action == "stop" else "active"
        return True, f"{action}ed"

    def uninstall(self):
        self.calls.append("remove")
        self.st.update(installed=False, active="inactive")
        return True, "Removed."


class Standalone(QObject):
    message = Signal(str, str)
    statusChanged = Signal(dict)
    mode = "standalone"
    def refresh(self): pass


def test_installing_and_controlling_the_background_server(monkeypatch):
    from vizgui.qmlbridge.server import ServerModel
    monkeypatch.setattr(config, "CFG", {"targets": []})
    svc = FakeService()
    model = ServerModel(Standalone(), run=sync, service=svc,
                        local_admin=lambda action: {"ok": True, "code": "ABCD-1234"})
    model.refresh()
    assert model.serviceText == "Not installed." and model.installLabel == "Install and start"
    model.install()
    assert "Settings → TVs" in model.note and svc.calls == []          # not ready: says why
    config.CFG["targets"] = [{"type": "cast"}]
    model.install()
    assert svc.calls == [("install", False)] and model.running and model.note == "Installed and started."
    model.control("stop")
    model.control("bogus")
    assert svc.calls[-1] == "stop" and not model.running
    model.loadAdminCode()
    assert model.adminCode == "ABCD-1234"
    model.remove()
    assert svc.calls[-1] == "remove" and not model.installed


def test_a_failing_service_call_says_why():
    from vizgui.qmlbridge.server import ServerModel
    svc = FakeService()
    svc.st.update(installed=True, managed=True, active="active")
    svc.control = lambda action: (_ for _ in ()).throw(OSError("systemctl missing"))
    model = ServerModel(Standalone(), run=sync, service=svc)
    model.refresh()
    model.control("restart")
    assert "systemctl missing" in model.note and not model.busy


class Remote(QObject):
    message = Signal(str, str)
    statusChanged = Signal(dict)
    mode = "connected"

    def __init__(self):
        super().__init__()
        self.refreshed = 0
        client = type("Client", (), {"host": "192.0.2.20", "local": False, "needs_admin": True})()
        self.controller = type("C", (), {"client": client, "snapshot": {}})()

    def refresh(self):
        self.refreshed += 1


def test_a_remote_server_is_managed_after_its_admin_code():
    from vizgui.qmlbridge.flows import FlowModel
    from vizgui.qmlbridge.server import ServerModel
    backend = Remote()
    flows = FlowModel(run=sync)
    model = ServerModel(backend, flows, run=sync, service=FakeService())
    assert model.remote and model.needsAdmin and not model.supported
    assert "192.0.2.20" in model.serviceText
    model.install()                                  # its service is on that computer: ignored
    model.loadAdminCode()
    assert model.adminCode == ""
    model.enterAdminCode()
    assert flows.active and flows.fieldLabel == "Admin code"
    flows.cancel()


def test_forgetting_the_saved_remote_server(monkeypatch):
    from vizgui.qmlbridge.server import ServerModel
    monkeypatch.setattr(config, "CFG", {"remote_server": {"host": "192.0.2.20", "token": "t"}})
    monkeypatch.setattr(config, "save_config", lambda cfg: None)
    model = ServerModel(Standalone(), run=sync, service=FakeService())
    assert model.savedRemote == "192.0.2.20"
    model.forgetRemote()
    assert model.savedRemote == "" and "remote_server" not in config.CFG


def test_vlc_on_the_server_is_saved_where_the_server_reads_it(monkeypatch):
    from vizgui.qmlbridge.setup import SetupModel

    class Backend(Standalone):
        engine = None
    monkeypatch.setattr(config, "CFG", {"targets": [], "sources": [], "web": {"pin": "keep"}})
    saved = []
    model = SetupModel(Backend(), run=sync, save_config=lambda cfg: saved.append(cfg["server"]["vlc"]))
    model.setServerVlc(True)
    assert saved == [True] and model.serverVlc and config.CFG["web"]["pin"] == "keep"


def test_the_tmdb_key_is_saved_and_artwork_looked_up_again(monkeypatch):
    from vizgui import artwork
    from vizgui.qmlbridge.setup import SetupModel

    class Backend(Standalone):
        engine = None
    monkeypatch.setattr(config, "CFG", {"targets": [], "sources": [], "library": {"tmdb_key": ""}})
    forgot = []
    monkeypatch.setattr(artwork, "forget_misses", lambda: forgot.append(True))
    saved = []
    model = SetupModel(Backend(), run=sync, save_config=lambda cfg: saved.append(cfg["library"]["tmdb_key"]))
    model.setTmdbKey("  abc123 ")
    model.setTmdbKey("abc123")                    # unchanged: not saved again
    assert saved == ["abc123"] and model.tmdbKey == "abc123" and forgot == [True]
