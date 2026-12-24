"""Regression tests for standalone and connected startup modes."""

from unittest.mock import MagicMock, patch

from PySide6.QtWidgets import QMessageBox

from vizgui import app


def _run_startup(monkeypatch, server_available, selected, ui_choice="classic", started=None):
    """Exercise startup without opening a real GUI or starting services.
    ``ui_choice`` "classic" checks the classic window; "qml" records which
    backend the new interface was started with in ``started``."""
    monkeypatch.setenv("VIZGUI_UI", ui_choice)
    pending = []
    if ui_choice == "qml":
        monkeypatch.setattr(app, "_start_qml", lambda application, backend, first_run=False:
                            started.append((type(backend).__name__,
                                            getattr(backend, "_role", None), first_run)) or object())
        # The new-style question, answered inside the event loop like the box.
        kinds = {"Connect to Server": "connect", "Run Standalone": "standalone"}
        monkeypatch.setattr(app, "_ask_startup", lambda application, where, done:
                            pending.append(lambda _: done(kinds.get(selected, "quit"))) or True)
    from vizgui import appearance
    monkeypatch.setattr(appearance, "apply_startup", lambda: None)
    monkeypatch.setattr(app, "QIcon", lambda path: object())
    application = MagicMock()
    window = MagicMock()
    client = MagicMock()
    client.available.return_value = server_available

    monkeypatch.setattr(app, "QApplication", lambda args: application)
    from vizgui import server_client
    from vizgui import ui

    monkeypatch.setattr(server_client, "ServerClient", lambda: client)
    monkeypatch.setattr(ui, "MainWindow", lambda **kwargs: window)
    from vizgui import config
    monkeypatch.setattr(config, "FRESH_INSTALL", False)

    buttons = {}
    monkeypatch.setattr(app, "show_dialog", lambda dialog, done: pending.append(done))

    def event_loop():
        if pending:
            window.show.assert_not_called()
            pending.pop()(0)

    application.exec.side_effect = event_loop

    class FakeMessageBox:
        AcceptRole = QMessageBox.AcceptRole
        ActionRole = QMessageBox.ActionRole
        RejectRole = QMessageBox.RejectRole

        def setWindowTitle(self, title):
            pass

        def setText(self, text):
            pass

        def addButton(self, text, role):
            button = object()
            buttons[text] = button
            return button

        def exec(self):
            raise AssertionError("Nested event loop")

        def clickedButton(self):
            return buttons.get(selected)

    monkeypatch.setattr(app, "QMessageBox", FakeMessageBox)

    if server_available and selected == "Connect to Server":
        with patch("vizgui.remote_controller.RemoteController") as controller:
            app.main()
            controller.assert_called_once_with(client)
    else:
        app.main()

    return window, application


def test_no_server_launches_standalone(monkeypatch):
    window, application = _run_startup(
        monkeypatch, False, None)
    window.show.assert_called_once()
    application.exec.assert_called_once()


def test_detected_server_can_launch_standalone(monkeypatch):
    window, application = _run_startup(
        monkeypatch, True, "Run Standalone")
    window.show.assert_called_once()
    application.exec.assert_called_once()


def test_detected_server_can_connect(monkeypatch):
    window, application = _run_startup(
        monkeypatch, True, "Connect to Server")
    window.show.assert_called_once()
    application.exec.assert_called_once()


def test_detected_server_can_quit(monkeypatch):
    window, application = _run_startup(
        monkeypatch, True, "Quit")
    window.show.assert_not_called()
    application.exec.assert_called_once()
    application.quit.assert_called_once()


def test_real_startup_chooser_keeps_event_loop_alive(tmp_path):
    """Closing the chooser must not quit the app before its main window opens."""
    import os
    import subprocess
    import sys

    script = '''
from unittest.mock import patch
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QDialog, QMainWindow
from vizgui import app, ui

windows = []
def window(**kwargs):
    w = QMainWindow()
    windows.append(w)
    def verify():
        assert w.isVisible()
        QApplication.instance().exit(0)
    QTimer.singleShot(10, verify)
    return w

original_show = app.show_dialog
def choose(dialog, finished):
    original_show(dialog, finished)
    assert not dialog.isModal()
    QTimer.singleShot(0, lambda: dialog.buttons()[0].click())

with patch('vizgui.appearance.apply_startup'), \\
     patch('vizgui.server_client.ServerClient') as client, \\
     patch('vizgui.remote_controller.RemoteController'), \\
     patch.object(ui, 'MainWindow', window), \\
     patch.object(app, 'show_dialog', choose), \\
     patch.object(QDialog, 'exec', side_effect=AssertionError('nested event loop')):
    client.return_value.available.return_value = True
    app.main()
    assert len(windows) == 1
    assert windows[0].isVisible()
'''
    result = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=15,
        env={**os.environ, "HOME": str(tmp_path), "QT_QPA_PLATFORM": "offscreen",
             "VIZGUI_UI": "classic",
             "XDG_CONFIG_HOME": str(tmp_path / "config"),
             "XDG_CACHE_HOME": str(tmp_path / "cache")},
    )
    assert result.returncode == 0, result.stdout + result.stderr



def _fake_backends(monkeypatch):
    from vizgui.qmlbridge import backend
    class Engine:
        def __init__(self, playback_role="owner", server_name=""):
            self._role = playback_role
    class Remote:
        def __init__(self, controller):
            self._role = "connected"
    monkeypatch.setattr(backend, "EngineBackend", Engine)
    monkeypatch.setattr(backend, "RemoteBackend", Remote)


def test_new_interface_by_default_without_a_server(monkeypatch):
    started = []
    _fake_backends(monkeypatch)
    window, application = _run_startup(monkeypatch, False, None, "qml", started)
    assert started == [("Engine", "owner", False)]
    window.show.assert_not_called()
    application.exec.assert_called_once()


def test_new_interface_connects(monkeypatch):
    started = []
    _fake_backends(monkeypatch)
    window, _ = _run_startup(monkeypatch, True, "Connect to Server", "qml", started)
    assert started == [("Remote", "connected", False)]
    window.show.assert_not_called()


def test_new_interface_runs_standalone_beside_a_server_as_observer(monkeypatch):
    """"Run Standalone" with a server running used to open the classic window."""
    started = []
    _fake_backends(monkeypatch)
    window, _ = _run_startup(monkeypatch, True, "Run Standalone", "qml", started)
    assert started == [("Engine", "observer", False)]
    window.show.assert_not_called()


def test_a_remembered_choice_skips_the_question(monkeypatch):
    from vizgui import appearance
    started = []
    _fake_backends(monkeypatch)
    monkeypatch.setattr(appearance, "startup_choice", lambda: "connect")
    monkeypatch.setattr(app, "_ask_startup", lambda *a: (_ for _ in ()).throw(AssertionError("asked")))
    window, _ = _run_startup(monkeypatch, True, None, "qml", started)
    assert started == [("Remote", "connected", False)]


def test_the_startup_window_answers_and_can_remember(tmp_path):
    from PySide6.QtWidgets import QApplication
    from vizgui.qmlbridge.startup import StartupChoice, ask
    application = QApplication.instance() or QApplication([])
    answers = []
    engine = ask(application, "The VizGui server at 192.0.2.5 is available.", answers.append)
    assert engine is not None
    window = engine.rootObjects()[0]
    assert window.isVisible() and window.title() == "VizGui"
    engine.rootContext().contextProperty("startup").choose("standalone", False)
    assert answers == ["standalone"] and not window.isVisible()
    saved = []
    choice = StartupChoice("x", remember=saved.append)
    choice.choose("connect", True)
    choice.choose("quit", True)                     # quitting is never remembered
    assert saved == ["connect"]
