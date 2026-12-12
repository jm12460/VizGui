"""Application entry point: build the QApplication and show the main window."""
import os
from pathlib import Path
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from .qtpopups import show_dialog, message


def main():
    from .appearance import apply_startup
    apply_startup()

    app = QApplication([])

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
        message(
            None,
            "VizGui Configuration Error",
            chr(10).join([
                "VizGui could not load its configuration.",
                "",
                str(exc),
                "",
                "Your existing configuration has not been replaced. "
                "Check the file and its permissions before trying again.",
            ]), QMessageBox.Critical,
            finished=lambda _: app.quit(),
        )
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
            if button is connect_button:
                from .remote_controller import RemoteController
                controller = RemoteController(client)
                window = MainWindow(remote_controller=controller)
            elif button is standalone_button:
                window = MainWindow(playback_role="observer", observer_client=client)
            else:
                app.quit()
                return
            app._main_window = window
            window.show()

        show_dialog(choice, selected)
    else:
        app._main_window = MainWindow()
        app._main_window.show()
        if config.FRESH_INSTALL:
            app._main_window.open_setup()
    app.exec()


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
        from . import __version__, platforms
        found = {name: platforms.find_tool(name) for name in ("ffmpeg", "ffprobe", "go-chromecast")}
        windows = [w.windowTitle() for w in QApplication.topLevelWidgets() if w.isVisible()]
        with open(target, "w", encoding="utf-8") as f:
            json.dump({"version": __version__, "frozen": bool(getattr(sys, "frozen", False)),
                       "tools": found, "windows": windows}, f, indent=2)
        app.quit()
    QTimer.singleShot(5000, report)


if __name__ == "__main__":
    main()
