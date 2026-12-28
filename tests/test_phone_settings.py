"""The phone remote's settings: port, firewall help and paired devices
(vizgui.setupflows.phone, PhoneModel), with fake firewalls, devices and a
fake server; no network, no real settings."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from vizgui import config
from vizgui.setupflows import phone as phone_setup


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def sync(fn, done):
    done(fn())


def test_port_must_be_a_usable_number():
    assert phone_setup.port_problem("8950") is None
    assert "number" in phone_setup.port_problem("eighty")
    assert "1024" in phone_setup.port_problem("80") and phone_setup.port_problem("65535")


def test_firewall_help_names_both_ports_or_says_none_is_needed():
    seen = []
    cmd = lambda cidr, port, last: seen.append((cidr, port, last)) or f"allow {cidr} {port}:{last}"
    help_ = phone_setup.firewall_help(8950, cidr="192.168.1.0/24", command=cmd)
    assert help_["command"] == "allow 192.168.1.0/24 8950:8951" and "8951" in help_["text"]
    assert seen == [("192.168.1.0/24", 8950, 8951)]
    none = phone_setup.firewall_help(8950, cidr="x", command=lambda *a: None)
    assert none["command"] == "" and "No active firewall" in none["text"]


def test_device_rows_say_what_and_when():
    row = phone_setup.device_row({"id": 7, "name": "Pixel", "added": 100, "last_seen": 200},
                                 ago=lambda t: f"{t}s ago")
    assert row == {"id": "7", "name": "Pixel", "kind": "phone", "who": "", "detail": "added 100s ago · used 200s ago"}
    assert phone_setup.device_row({"kind": "desktop"}, ago=str)["detail"] == "Computer"


class Standalone(QObject):
    message = Signal(str, str)
    mode = "standalone"

    def __init__(self):
        super().__init__()
        self.phone_error = "Phone remote off: port in use"
        self.engine = SimpleNamespace(pairing_for=lambda: "")
        self.calls = []
        test = self

        class Server:
            httpd = None
            def stop(self): test.calls.append("stop")
            def start(self): test.calls.append(("start", config.CFG["web"]["port"]))
        self.phone = Server()


@pytest.fixture
def standalone(monkeypatch):
    from vizgui.qmlbridge.phone import PhoneModel
    monkeypatch.setattr(config, "CFG", {"web": {"enabled": True, "port": 8950, "pin": "123456",
                                                "devices": [{"id": "a", "name": "Pixel", "kind": "phone"},
                                                            {"id": "b", "name": "Laptop", "kind": "desktop"}]}})
    saved = []
    monkeypatch.setattr(config, "save_config", lambda cfg: saved.append(cfg["web"].get("port")))
    monkeypatch.setattr(phone_setup, "firewall_help", lambda port: {"command": f"open {port}", "text": "t"})
    backend = Standalone()
    return PhoneModel(backend, run=sync), backend, saved


def test_a_new_port_is_saved_and_the_phone_page_moves_there_now(standalone):
    model, backend, saved = standalone
    model.setPort("70")                                      # refused: not saved
    model.setPort(" 9100 ")
    assert saved == [9100] and config.CFG["web"]["pin"] == "123456"
    assert backend.calls == ["stop", ("start", 9100)] and backend.phone_error == ""
    assert model.port == 9100 and model.firewallCommand == "open 9100"


def test_paired_devices_are_listed_and_removed_one_at_a_time(standalone):
    model, _, _ = standalone
    model.loadDevices()
    assert [d["name"] for d in model.devices] == ["Pixel", "Laptop"]
    assert model.devices[1]["kind"] == "desktop"
    model.removeDevice("a")
    assert [d["name"] for d in model.devices] == ["Laptop"]
    assert [d["id"] for d in config.CFG["web"]["devices"]] == ["b"]


def test_copying_the_firewall_command(standalone):
    from PySide6.QtGui import QGuiApplication
    model, backend, _ = standalone
    messages = []
    backend.message.connect(lambda tone, text: messages.append(text))
    model.loadFirewall()
    model.copyFirewall()
    assert QGuiApplication.clipboard().text() == "open 8950" and messages == ["Copied the firewall command"]


class Connected(QObject):
    message = Signal(str, str)
    mode = "connected"

    def __init__(self, host):
        super().__init__()
        self.sent = []
        test = self

        class Client:
            def manage_sources(self, server, action, **payload):
                test.sent.append((action, payload))
                if action == "device_remove":
                    return {"ok": True, "devices": []}
                return {"ok": True, "devices": [{"id": "p", "name": "Phone"}]}
        Client.host = host
        self.controller = type("C", (), {"client": Client(), "snapshot": {"server": {}}})()


def test_connected_devices_are_the_servers_and_the_firewall_only_if_it_is_this_pc(monkeypatch):
    from vizgui.qmlbridge.phone import PhoneModel
    monkeypatch.setattr(phone_setup, "firewall_help", lambda port: {"command": "open", "text": "t"})
    monkeypatch.setattr(config, "CFG", {"web": {"port": 8950}})
    remote = Connected("192.0.2.9")
    model = PhoneModel(remote, run=sync)
    model.loadDevices()
    assert model.devices[0]["name"] == "Phone" and remote.sent[0][0] == "devices_list"
    model.removeDevice("p")
    assert remote.sent[-1] == ("device_remove", {"id": "p"}) and model.devices == []
    model.loadFirewall()
    assert not model.local and model.firewallCommand == ""
    model.setPort("9000")                                    # the server's setting: ignored here
    assert config.CFG["web"]["port"] == 8950
    here = PhoneModel(Connected("127.0.0.1"), run=sync)
    here.loadFirewall()
    assert here.local and here.firewallCommand == "open"
