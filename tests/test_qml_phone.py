"""Phone remote in the QML interface: pairing details, QR, and the
standalone phone server's start and hand-over. Fakes only; no sockets."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, QSize, Signal
from PySide6.QtWidgets import QApplication

from vizgui import config
from vizgui.qmlbridge import phone as P


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def sync(fn, done):
    done(fn())


class Standalone(QObject):
    message = Signal(str, str)
    mode = "standalone"

    def __init__(self):
        super().__init__()
        self.phone_error = ""
        self.engine = type("E", (), {"playback_role": "owner", "target": "cast", "_now_path": None,
                                     "_casting": False, "rotated": 0})()
        self.engine.new_pairing = lambda: setattr(self.engine, "rotated", self.engine.rotated + 1)


def test_standalone_pairing_comes_from_this_apps_config(monkeypatch):
    monkeypatch.setattr(config, "CFG", {"web": {"enabled": True, "port": 8950, "pin": "123456"}})
    monkeypatch.setattr("vizgui.net.local_ip", lambda: "192.0.2.5")
    model = P.PhoneModel(Standalone(), run=sync)
    model.refresh()
    assert model.address == "http://192.0.2.5:8950" and model.pin == "123456"
    assert model.qr.startswith("image://qr/") and model.error == ""
    model.newPairing()
    assert model._backend.engine.rotated == 1


def test_phone_remote_turned_off_says_so(monkeypatch):
    monkeypatch.setattr(config, "CFG", {"web": {"enabled": False}})
    model = P.PhoneModel(Standalone(), run=sync)
    model.refresh()
    assert model.address == "" and "turned off" in model.error and model.qr == ""


class Client:
    def __init__(self, replies):
        self.replies = replies
        self.token = "old"

    def manage_sources(self, server, action, **payload):
        return self.replies[action]


class Connected(QObject):
    message = Signal(str, str)
    mode = "connected"

    def __init__(self, client):
        super().__init__()
        self.controller = type("C", (), {"snapshot": {"server": {"id": "s"}}, "client": client})()


def test_connected_pairing_and_new_code_switch_this_desktop_to_the_new_token():
    client = Client({"pairing_get": {"ok": True, "host": "10.0.0.140", "port": 8950, "pin": "111111", "token": "t1"},
                     "pairing_new": {"ok": True, "host": "10.0.0.140", "port": 8950, "pin": "222222", "token": "t2"}})
    model = P.PhoneModel(Connected(client), run=sync)
    model.refresh()
    assert (model.address, model.pin) == ("http://10.0.0.140:8950", "111111")
    model.newPairing()
    assert model.pin == "222222" and client.token == "t2"


def test_qr_provider_draws_the_code():
    pytest.importorskip("qrcode")
    url = P.qr_url("http://10.0.0.140:8950/#p=111111")
    image = P.QrProvider().requestImage(url[len("image://qr/"):], QSize(), QSize())
    assert image.width() > 100 and image.width() == image.height()


def test_without_a_code_the_provider_returns_a_blank():
    blank = P.QrProvider().requestImage("not-base64!!", QSize(), QSize())
    assert blank.width() == 1


def test_phone_server_starts_and_reports_a_busy_port(monkeypatch):
    monkeypatch.setattr(config, "CFG", {"web": {"enabled": True, "port": 8950}})
    backend = Standalone()
    started = []
    server = P.PhoneServer(backend, start=lambda win, port: started.append((win, port)) or
                           type("H", (), {"server_address": ("0.0.0.0", port)})())
    server.start()
    assert started == [(backend, 8950)] and server.httpd is not None
    messages = []
    busy = Standalone()
    busy.message.connect(lambda tone, text: messages.append(text))
    def refuse(win, port):
        raise OSError("Address already in use")
    P.PhoneServer(busy, start=refuse).start()
    assert "Phone remote off" in busy.phone_error and messages


def test_hand_over_to_a_waiting_server_only_once_idle(monkeypatch):
    monkeypatch.setattr(config, "CFG", {"web": {"enabled": True, "port": 8950}})
    monkeypatch.setattr(P, "run_async", lambda fn, done=None: fn())
    backend = Standalone()
    closed = []
    httpd = type("H", (), {"server_address": ("0.0.0.0", 8950),
                           "shutdown": lambda self: closed.append("shutdown"),
                           "server_close": lambda self: closed.append("close")})()
    server = P.PhoneServer(backend, start=lambda win, port: httpd, waiting=lambda port: True)
    handed = []
    server.handedOver.connect(lambda: handed.append(1))
    server.start()
    backend.engine._now_path = "/tv/x.mkv"                # casting: wait
    server._check_handoff()
    assert handed == [] and server.httpd is httpd
    backend.engine._now_path = None                       # idle: hand over
    server._check_handoff()
    assert handed == [1] and server.httpd is None and closed == ["shutdown", "close"]
    assert backend.engine.playback_role == "observer"
