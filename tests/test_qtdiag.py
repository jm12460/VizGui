"""Slow-window diagnostics: the quick-bind HTTP server, graphics and window
draw logging, flow timings, and the VLC poll that's skipped without VLC.
Fakes and loopback only."""
import logging
import socket
import urllib.request

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from vizgui import qtdiag
from vizgui.httpbase import QuickBindHTTPServer


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def test_http_server_starts_without_a_host_name_lookup(monkeypatch):
    from http.server import BaseHTTPRequestHandler

    def slow_lookup(*a):
        raise AssertionError("getfqdn must not run: it can take 20 s on Windows")
    monkeypatch.setattr(socket, "getfqdn", slow_lookup)

    class Hello(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"hi")

        def log_message(self, *a):
            pass
    httpd = QuickBindHTTPServer(("127.0.0.1", 0), Hello)
    import threading
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        port = httpd.server_address[1]
        assert httpd.server_name == "127.0.0.1" and httpd.server_port == port
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5) as r:
            assert r.read() == b"hi"
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_phone_and_secure_servers_use_it():
    import inspect
    from vizgui import securelink, webremote
    assert "QuickBindHTTPServer" in inspect.getsource(webremote.start_web_server)
    assert "QuickBindHTTPServer" in inspect.getsource(securelink.start_secure_server)
    assert "ThreadingHTTPServer(" not in inspect.getsource(webremote)


class FakeWindow(QObject):
    visibleChanged = Signal(bool)
    frameSwapped = Signal()

    def __init__(self, visible=False):
        super().__init__()
        self._visible = visible

    def isVisible(self):
        return self._visible

    def rendererInterface(self):
        api = type("Api", (), {"name": "Direct3D11"})()
        return type("R", (), {"graphicsApi": lambda self: api})()

    def rhi(self):
        kind = type("T", (), {"name": "CpuDevice"})()
        info = type("I", (), {"deviceName": b"Microsoft Basic Render Driver", "deviceType": kind})()
        return type("Rhi", (), {"driverInfo": lambda self: info})()


def test_window_shown_and_first_frame_are_logged_once_per_showing(caplog):
    now = [10.0]
    w = FakeWindow()
    with caplog.at_level(logging.INFO):
        qtdiag.watch_window(w, "setup window", clock=lambda: now[0], report_api=True)
        w.frameSwapped.emit()                         # not shown yet: nothing
        w.visibleChanged.emit(True)
        now[0] += 0.25
        w.frameSwapped.emit()
        w.frameSwapped.emit()                         # later frames: nothing
        w.visibleChanged.emit(True)
        now[0] += 1.5
        w.frameSwapped.emit()
    text = caplog.text
    assert text.count("setup window shown") == 2
    assert "first frame drawn 0.250 s after" in text and "first frame drawn 1.500 s after" in text
    assert text.count("draws with Direct3D11 on Microsoft Basic Render Driver "
                      "(software, on the CPU)") == 1


def test_graphics_messages_go_to_the_log_and_others_pass_through(monkeypatch, caplog):
    import vizgui.qtdiag as q
    installed = {}
    monkeypatch.setattr(q, "_installed", False)
    from PySide6 import QtCore
    seen = []
    monkeypatch.setattr(QtCore.QLoggingCategory, "setFilterRules", lambda rules: seen.append(rules))
    monkeypatch.setattr(QtCore, "qInstallMessageHandler",
                        lambda h: installed.setdefault("h", h) and None)
    passed = []
    monkeypatch.setattr(q.sys, "stderr", type("E", (), {"write": lambda self, s: passed.append(s)})())
    q.log_graphics_adapter()
    handler = installed["h"]
    ctx = lambda cat: type("C", (), {"category": cat})()
    with caplog.at_level(logging.INFO):
        handler(None, ctx("qt.rhi.general"), "Adapter 0: 'Microsoft Basic Render Driver'")
        handler(None, ctx("qt.qpa.window"), "something else")
    assert "graphics: Adapter 0: 'Microsoft Basic Render Driver'" in caplog.text
    assert passed == ["something else\n"] and "qt.rhi.general.debug=true" in seen[0]


def test_flow_logs_step_and_work_timings(caplog):
    from vizgui.qmlbridge.flows import FlowModel
    from vizgui.setupflows.flow import Ask, Done, Work

    def flow():
        code = yield Work("Asking the TV to show a code…", lambda: "challenge")
        yield Ask("Enter the code", "", "code")
        return Done("Paired", code)
    model = FlowModel(run=lambda fn, done: done(fn()))
    with caplog.at_level(logging.INFO):
        model.start("Pair TV remote", flow())
    text = caplog.text
    assert "flow 'Pair TV remote' started" in text
    assert "work step shown at +" in text and "ask step shown at +" in text
    assert "work 'Asking the TV to show a code…' returned after" in text
    assert "work result reached the window" in text


def test_vlc_isnt_polled_where_there_is_no_vlc(monkeypatch):
    from vizgui.playback import targets
    t = targets.VlcTarget.__new__(targets.VlcTarget)
    t.proc, t.mode = None, "http"
    calls = []
    monkeypatch.setattr(targets, "vlc_any_status", lambda: calls.append(1) or {"error": "x"})
    monkeypatch.setattr(targets.platforms, "supports_mpris", lambda: False)
    monkeypatch.setattr(targets.platforms, "has_vlc", lambda: False)
    assert t.status() == {"idle": True, "busy": False, "closed": True} and calls == []
    monkeypatch.setattr(targets.platforms, "has_vlc", lambda: True)
    t.status()
    assert calls == [1]
    monkeypatch.setattr(targets.platforms, "has_vlc", lambda: False)
    monkeypatch.setattr(targets.platforms, "supports_mpris", lambda: True)   # Linux: may be Flatpak VLC
    t.status()
    assert calls == [1, 1]


def test_adapter_name_is_optional():
    class NoRhi:
        def rhi(self):
            return None

    class OldPySide:
        pass

    class Gpu:
        def rhi(self):
            kind = type("T", (), {"name": "DiscreteDevice"})()
            info = type("I", (), {"deviceName": "NVIDIA GeForce RTX 3090", "deviceType": kind})()
            return type("Rhi", (), {"driverInfo": lambda self: info})()
    assert qtdiag.graphics_adapter(NoRhi()) == "" and qtdiag.graphics_adapter(OldPySide()) == ""
    assert qtdiag.graphics_adapter(Gpu()) == "NVIDIA GeForce RTX 3090 (discrete GPU)"
