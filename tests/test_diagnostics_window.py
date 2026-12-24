"""The Diagnostics window's model (vizgui.qmlbridge.diagnostics) with fake
checks, reports and a fake server; nothing touches the network."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from vizgui import config, setupcheck
from vizgui.setupflows import diagnostics as shared


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def sync(fn, done):
    done(fn())


class Standalone(QObject):
    message = Signal(str, str)
    mode = "standalone"


def test_the_test_checks_this_pcs_sources_and_tvs(monkeypatch):
    from vizgui.qmlbridge.diagnostics import DiagnosticsModel
    monkeypatch.setattr(config, "CFG", {"sources": [{"name": "media"}], "targets": [{"name": "TV"}]})
    seen = []

    def check(sources, targets):
        seen.append((sources, targets))
        return [(setupcheck.OK, "media", "opens"), (setupcheck.FAIL, "TV", "doesn't answer: is it on?")]
    model = DiagnosticsModel(Standalone(), run=sync, check=check)
    assert not model.tested
    model.test()
    assert seen == [([{"name": "media"}], [{"name": "TV"}])]
    assert model.headline == "1 problem found." and model.results[1] == {
        "status": "fail", "name": "TV", "detail": "doesn't answer: is it on?"}


def test_a_test_that_cant_run_says_why():
    from vizgui.qmlbridge.diagnostics import DiagnosticsModel
    model = DiagnosticsModel(Standalone(), run=sync, check=lambda s, t: 1 / 0)
    model.test()
    assert model.results[0]["status"] == "fail" and "couldn't run" in model.results[0]["detail"]


class Connected(QObject):
    message = Signal(str, str)
    mode = "connected"

    def __init__(self):
        super().__init__()
        self.actions = []
        test = self

        class Client:
            def manage_sources(self, server, action, **payload):
                test.actions.append(action)
                if action == "setup_get":
                    return {"ok": True, "targets": [{"name": "Basement TV"}]}
                return {"ok": True, "report": "server report"}
        self.controller = type("C", (), {"client": Client(), "snapshot": {"server": {"id": "s"}}})()


def test_connected_checks_the_servers_tvs_from_here_and_says_what_it_cant(monkeypatch):
    from vizgui.qmlbridge.diagnostics import DiagnosticsModel
    backend = Connected()
    seen = []
    model = DiagnosticsModel(backend, run=sync,
                             check=lambda s, t: seen.append((s, t)) or [(setupcheck.OK, "Basement TV", "answers")])
    model.test()
    assert seen == [([], [{"name": "Basement TV"}])]
    assert model.results[-1]["name"] == "The server's folders and shares"
    monkeypatch.setattr("vizgui.diagnostics.collect", lambda mode, **k: f"report ({mode})")
    model.collect()
    assert model.report == "report (connected desktop)\n\n# Server\n\nserver report"


def test_report_copy_save_and_logs(monkeypatch):
    from PySide6.QtGui import QGuiApplication
    from vizgui.qmlbridge.diagnostics import DiagnosticsModel
    monkeypatch.setattr("vizgui.diagnostics.collect", lambda mode, **k: "the report")
    saved, opened = [], []
    model = DiagnosticsModel(Standalone(), run=sync, save=lambda text: saved.append(text) or "/tmp/r.txt",
                             open_logs=lambda: opened.append(True))
    model.saveReport()                                      # nothing collected yet
    model.collect()
    assert model.report == "the report"
    model.copy()
    assert QGuiApplication.clipboard().text() == "the report" and "Copied" in model.note
    model.saveReport()
    assert saved == ["the report"] and model.note == "Saved to /tmp/r.txt"
    model.openLogs()
    assert opened == [True]


def test_a_server_that_cant_report_is_noted_in_the_report(monkeypatch):
    monkeypatch.setattr("vizgui.diagnostics.collect", lambda mode, **k: "here")

    def broken():
        raise RuntimeError("offline")
    assert shared.report(True, broken) == "here\n\n# Server\n\nServer report unavailable: offline"
