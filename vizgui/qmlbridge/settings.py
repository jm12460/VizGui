"""Settings for QML: a summary drawn natively, plus the classic Setup and
Sources windows for the flows that haven't been rebuilt yet (pairing a TV,
editing media folders, the phone remote, the TMDB key). Those windows are
the same ones the classic interface uses, so their behaviour is unchanged."""
from PySide6.QtCore import Property, QObject, Signal, Slot

from .. import __version__

# The classic Setup window's tab labels.
TABS = {"tvs": "Playback targets", "sources": "Sources", "phone": "Phone Remote",
        "server": "Server", "library": "Library", "appearance": "Appearance"}


class SettingsModel(QObject):
    changed = Signal()
    saved = Signal()                  # the classic Setup window saved changes

    def __init__(self, backend, parent=None, setup_factory=None, sources_factory=None):
        super().__init__(parent)
        self._backend = backend
        self._setup_factory = setup_factory or self._classic_setup
        self._sources_factory = sources_factory or self._classic_sources
        self._open = {}
        backend.connectionChanged.connect(lambda _: self.changed.emit())

    version = Property(str, lambda self: __version__, constant=True)
    connected = Property(bool, lambda self: self._backend.mode == "connected", constant=True)

    def _where(self):
        if self._backend.mode != "connected":
            return "Playing from this PC"
        client = getattr(getattr(self._backend, "controller", None), "client", None)
        host = getattr(client, "host", None)
        where = f"VizGui server at {host}" if host else "VizGui server on this PC"
        return where + (" · encrypted" if self._backend.connected else " · not reachable")

    where = Property(str, _where, notify=changed)

    restartRequested = Signal()

    @Slot()
    def useClassic(self):
        """Switch to the classic window from the next start, and restart."""
        from ..appearance import set_interface
        if set_interface("classic"):
            self.restartRequested.emit()
        else:
            self._backend.message.emit("error", "Couldn't save the interface choice")

    @Slot(str)
    def openSetup(self, tab=""):
        """The classic Setup window, on one of TABS (e.g. "tvs")."""
        existing = self._open.get("setup")
        if existing is not None and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            if tab in TABS:
                existing.select_tab(TABS[tab])
            return
        self._open["setup"] = self._setup_factory(TABS.get(tab))

    @Slot()
    def openSources(self):
        """Media folders: the server's Sources window when connected (after
        its admin code if it's another computer), Setup → Sources otherwise."""
        if self._backend.mode != "connected":
            self.openSetup("sources")
            return
        if not self._backend.connected:
            self._backend.message.emit("warn", "Connect to the server before managing sources")
            return
        existing = self._open.get("sources")
        if existing is not None and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return
        self._sources_factory()

    # ── the classic windows ────────────────────────────────────────────────

    def _classic_setup(self, tab):
        from PySide6.QtWidgets import QDialog

        from ..qtpopups import show_dialog
        from ..ui.dialogs import SetupDialog
        server = getattr(self._backend, "controller", None) if self._backend.mode == "connected" else None
        dialog = SetupDialog(None, server=server)
        if tab:
            dialog.select_tab(tab)

        def finished(result):
            self._open.pop("setup", None)
            if result == QDialog.Accepted:
                self._apply_saved()
        show_dialog(dialog, finished)
        return dialog

    def _apply_saved(self):
        """Standalone: Setup wrote config.json; reload it the way the classic
        window does. Connected: the server applied it; just refresh."""
        if self._backend.mode != "connected":
            from .. import config
            from ..config import load_config
            config.CFG = load_config()
            engine = getattr(self._backend, "engine", None)
            if engine is not None:
                engine.init_target()
        refresh = getattr(self._backend, "refresh", None)
        if callable(refresh):
            refresh()
        self.saved.emit()

    def _classic_sources(self):
        from ..qtpopups import show_dialog
        from ..ui.admin_pairing import ensure_admin
        controller = self._backend.controller

        def show():
            from ..ui.server_sources import ServerSourcesDialog
            dialog = ServerSourcesDialog(controller, None)
            self._open["sources"] = dialog
            show_dialog(dialog, lambda _: (self._open.pop("sources", None), self.saved.emit()))
            dialog.refresh()
        ensure_admin(None, controller.client, show)
