"""Application entry point: build the QApplication and show the main window."""
import os
import sys
from pathlib import Path
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from .qtpopups import show_dialog, message


def wants_qml(argv=None, environ=None, chosen=None):
    """The new (QML) interface is the default. `vizgui --ui=classic`,
    VIZGUI_UI=classic, or "Use the classic interface" in Settings picks the
    classic window; `--ui=qml` / VIZGUI_UI=qml force the new one."""
    argv = sys.argv[1:] if argv is None else argv
    environ = os.environ if environ is None else environ
    if "--ui=classic" in argv:
        return False
    if "--ui=qml" in argv:
        return True
    env = environ.get("VIZGUI_UI", "").lower()
    if env in ("classic", "qml"):
        return env == "qml"
    if chosen is None:
        from .appearance import interface
        chosen = interface()
    return chosen != "classic"


def _start_qml(app, backend, first_run=False):
    """Show the QML interface; None if it couldn't load (caller falls back)."""
    from .qmlbridge.app import QmlInterface
    interface = QmlInterface(backend, first_run=first_run)
    try:
        interface.load()
    except RuntimeError as exc:
        import logging
        logging.getLogger(__name__).error("%s; using the classic window", exc)
        return None
    app._qml_interface = interface
    app.aboutToQuit.connect(interface.close)
    return interface


def _ask_startup(app, where, done):
    """The new-style "a server is running" question; False if it couldn't
    load (the caller asks with the classic box)."""
    from .qmlbridge.startup import ask
    return ask(app, where, done) is not None


def main():
    from .appearance import apply_startup
    apply_startup()
    use_qml = wants_qml()

    app = QApplication([])
    from .qtasync import collect_garbage_on_gui_thread
    collect_garbage_on_gui_thread(app)      # avoids a GIL / Qt-lock deadlock
    from . import platforms, stallwatch
    from .paths import log
    from . import qtdiag
    for helper in (platforms.contain_children,   # Windows: children end with VizGui
                   lambda: stallwatch.start(app),    # a frozen window leaves stacks
                   qtdiag.log_graphics_adapter):     # which adapter draws, in the log
        try:
            helper()
        except Exception:                        # noqa: BLE001 - never stop the app starting
            log.exception("startup helper failed")
    app.aboutToQuit.connect(lambda: log.info("VizGui closing normally"))

    # Identity shared by KDE taskbar, desktop launcher, and Qt windows.
    app.setApplicationName("vizgui")
    app.setApplicationDisplayName("VizGui")
    # In a Flatpak the desktop file is named after the app ID (Wayland icon).
    app.setDesktopFileName(os.environ.get("FLATPAK_ID") or "vizgui")
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("icon.png"))))

    try:
        from . import config
        from .ui import MainWindow
        from .server_client import ServerClient
    except RuntimeError as exc:
        from .paths import CONFIG_PATH
        app.setQuitOnLastWindowClosed(False)     # quit only when a choice is made
        show_dialog(config_error_dialog(exc, CONFIG_PATH), lambda _: None)
        app.exec()
        return 1

    from .ui.theme import apply_theme
    apply_theme(app)
    _smoke_test(app)
    client = ServerClient()
    connected = client.available()
    where = "An existing VizGui server is running."
    if not connected and "remote_server" in config.CFG:
        # A server on another computer this desktop was paired with.
        from .server_client import saved_remote
        remote = saved_remote()
        if remote is not None and remote.available():
            client, connected = remote, True
            remote.timeout = 3
            where = f"The VizGui server at {remote.host} is available."

    if connected:
        def proceed(kind):
            """Open the main window for the answer: "connect", "standalone" or "quit"."""
            if kind == "connect":
                from .remote_controller import RemoteController
                controller = RemoteController(client)
                if use_qml:
                    from .qmlbridge.backend import RemoteBackend
                    if _start_qml(app, RemoteBackend(controller)) is not None:
                        return
                window = MainWindow(remote_controller=controller)
            elif kind == "standalone":
                if use_qml:
                    # The server owns the TV; this app plays on this PC only
                    # and shows what the TV is doing (as the classic window does).
                    from .qmlbridge.backend import EngineBackend
                    server = "" if getattr(client, "local", True) else str(client.host)
                    if _start_qml(app, EngineBackend(playback_role="observer",
                                                     server_name=server)) is not None:
                        return
                window = MainWindow(playback_role="observer", observer_client=client)
            else:
                app.quit()
                return
            app._main_window = window
            window.show()

        from .appearance import startup_choice
        # "Connect to the server" in a standalone window restarts with --connect.
        remembered = "connect" if "--connect" in sys.argv[1:] else startup_choice()
        if remembered in ("connect", "standalone"):
            proceed(remembered)
        elif not (use_qml and _ask_startup(app, where, proceed)):
            choice = QMessageBox()
            choice.setWindowTitle("VizGui Server Detected")
            choice.setText(
                f"{where}\n\n"
                "Connect to its playback session?"
            )
            connect_button = choice.addButton(
                "Connect to Server", QMessageBox.AcceptRole
            )
            standalone_button = choice.addButton(
                "Run Standalone", QMessageBox.ActionRole
            )
            choice.addButton("Quit", QMessageBox.RejectRole)

            def selected(_):
                button = choice.clickedButton()
                proceed("connect" if button is connect_button
                        else "standalone" if button is standalone_button else "quit")

            show_dialog(choice, selected)
    else:
        if use_qml:
            from .qmlbridge.backend import EngineBackend
            if _start_qml(app, EngineBackend(), first_run=config.FRESH_INSTALL) is not None:
                app.exec()
                return
        app._main_window = MainWindow()
        app._main_window.show()
        if config.FRESH_INSTALL:
            app._main_window.open_setup()
    app.exec()


def config_error_dialog(exc, config_path, open_folder=None, quit_app=None):
    """The settings file can't be used: say why, and offer a way forward
    (open its folder, or set it aside and start fresh), never changing it
    without being asked."""
    import time
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    folder = os.path.dirname(config_path)
    open_folder = open_folder or (lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(folder)))
    quit_app = quit_app or (lambda: QApplication.instance().quit())
    box = QMessageBox(QMessageBox.Critical, "VizGui can't read its settings",
                      "VizGui couldn't load its settings, so it didn't start.")
    box.setInformativeText(
        f"{exc}\n\nThe file hasn't been changed. You can fix it by hand, or set it "
        "aside and start fresh: VizGui then sets up again from the beginning "
        "(media folders, TVs and phone pairing), and the old file is kept.")
    b_open = box.addButton("Open settings folder", QMessageBox.ActionRole)
    b_fresh = box.addButton("Set it aside and start fresh", QMessageBox.DestructiveRole)
    box.setEscapeButton(box.addButton("Quit", QMessageBox.RejectRole))

    def chosen(_):
        if box.property("vizgui_answered"):      # finished can arrive twice
            return
        box.setProperty("vizgui_answered", True)
        clicked = box.clickedButton()
        if clicked is b_open:
            open_folder()
        elif clicked is b_fresh:
            kept = f"{config_path}.damaged-{time.strftime('%Y%m%d-%H%M%S')}"
            try:
                os.replace(config_path, kept)
            except OSError as move_error:
                text = (f"VizGui couldn't move the settings file ({move_error}). Move or "
                        f"delete it yourself, then start VizGui again:\n{config_path}")
            else:
                text = ("Done. Start VizGui again to set it up fresh. The old settings "
                        f"are kept as:\n{kept}")
            message(None, "VizGui settings", text, QMessageBox.Information,
                    finished=lambda _: quit_app())
            return
        quit_app()
    box.finished.connect(chosen)
    return box


def _smoke_test(app):
    """VIZGUI_SMOKE_TEST=<file>: once the window is up, write what this build
    can find there and quit. The Windows installer build runs the packaged
    VizGui.exe this way to prove it starts and finds its bundled tools."""
    target = os.environ.get("VIZGUI_SMOKE_TEST")
    if not target:
        return
    import json
    import sys
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication

    def report():
        from PySide6.QtGui import QGuiApplication
        from . import __version__, platforms
        found = {name: platforms.find_tool(name) for name in ("ffmpeg", "ffprobe", "go-chromecast")}
        windows = [w.windowTitle() for w in QApplication.topLevelWidgets() if w.isVisible()]
        # The QML interface is a QWindow, not a widget.
        windows += [w.title() for w in QGuiApplication.topLevelWindows()
                    if w.isVisible() and w.title() and w.title() not in windows]
        with open(target, "w", encoding="utf-8") as f:
            json.dump({"version": __version__, "frozen": bool(getattr(sys, "frozen", False)),
                       "tools": found, "windows": windows,
                       "interface": "qml" if getattr(app, "_qml_interface", None) else "classic"},
                      f, indent=2)
        app.quit()
    QTimer.singleShot(5000, report)


if __name__ == "__main__":
    main()
