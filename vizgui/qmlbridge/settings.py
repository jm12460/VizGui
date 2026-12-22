"""Settings for QML: a summary drawn natively, plus the classic Setup and
Sources windows for the flows that haven't been rebuilt yet (pairing a TV,
editing media folders, the phone remote, the TMDB key). Those windows are
the same ones the classic interface uses, so their behaviour is unchanged."""
from PySide6.QtCore import Property, QObject, Signal, Slot

from .. import __version__

# Interface sizes, as in the classic Setup → Appearance (appearance.SCALES).
SCALES = (("system", "System default"), ("1", "100% · Normal"), ("1.25", "125% · Comfortable"),
          ("1.5", "150% · Large"), ("1.75", "175% · Extra large"), ("2", "200% · Maximum"))
# Display backends (appearance.BACKENDS), as in the classic Setup → Appearance.
DISPLAY_BACKENDS = (("auto", "Automatic"), ("wayland", "Native Wayland"),
                    ("xcb", "X11 / XWayland (compatibility)"))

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
        from ..appearance import load
        self._start_display = load()           # (scale, backend) this window started with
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
    def restart(self):
        self.restartRequested.emit()

    # ── text size (applies from the next start, like the classic window) ──
    def _scale(self):
        from ..appearance import load
        return load()[0]

    scaleOptions = Property("QVariantList", lambda self: [
        {"index": i, "label": label} for i, (_, label) in enumerate(SCALES)], constant=True)
    scaleLabel = Property(str, lambda self: dict(SCALES).get(self._scale(), SCALES[0][1]), notify=changed)
    # Text size and display backend apply from the next start.
    displayNeedsRestart = Property(bool, lambda self: self._display() != self._start_display,
                                   notify=changed)
    scaleNeedsRestart = Property(bool, lambda self: self._display()[0] != self._start_display[0],
                                 notify=changed)
    backendNeedsRestart = Property(bool, lambda self: self._display()[1] != self._start_display[1],
                                   notify=changed)

    def _display(self):
        from ..appearance import load
        return load()

    @Slot(int)
    def setScale(self, index):
        from ..appearance import load, save
        if not 0 <= int(index) < len(SCALES):
            return
        try:
            save(SCALES[int(index)][0], load()[1])
        except (OSError, ValueError) as exc:
            self._backend.message.emit("error", f"Couldn't save the text size: {exc}")
            return
        self.changed.emit()

    # ── display backend (Wayland / X11; from the next start) ──
    backendOptions = Property("QVariantList", lambda self: [
        {"index": i, "label": label} for i, (_, label) in enumerate(DISPLAY_BACKENDS)], constant=True)
    backendIndex = Property(int, lambda self: next(
        (i for i, (v, _) in enumerate(DISPLAY_BACKENDS) if v == self._display()[1]), 0), notify=changed)

    @Slot(int)
    def setBackend(self, index):
        from ..appearance import load, save
        if not 0 <= int(index) < len(DISPLAY_BACKENDS):
            return
        try:
            save(load()[0], DISPLAY_BACKENDS[int(index)][0])
        except (OSError, ValueError) as exc:
            self._backend.message.emit("error", f"Couldn't save the display backend: {exc}")
            return
        self.changed.emit()

    # ── update notices ──
    def _update_check(self):
        from ..appearance import update_check_enabled
        return update_check_enabled()

    updateCheck = Property(bool, _update_check, notify=changed)

    @Slot(bool)
    def setUpdateCheck(self, on):
        from ..appearance import set_update_check
        set_update_check(bool(on))
        self.changed.emit()

    # ── the phone remote on this PC (standalone; a server serves its own) ──
    def _phone_enabled(self):
        from .. import config
        return bool(config.CFG.get("web", {}).get("enabled", True))

    phoneEnabled = Property(bool, _phone_enabled, notify=changed)

    @Slot(bool)
    def setPhoneEnabled(self, on):
        """Turn the phone page on or off now (saved like Setup → Phone Remote)."""
        if self._backend.mode == "connected" or bool(on) == self._phone_enabled():
            return
        from copy import deepcopy
        from .. import config, devices
        from ..config import save_config
        try:
            with devices.locked():
                updated = deepcopy(config.CFG)
                updated.setdefault("web", {})["enabled"] = bool(on)
                save_config(updated)
                config.CFG = updated
        except Exception as exc:                          # noqa: BLE001 - shown to the user
            self._backend.message.emit("error", f"Couldn't save the phone remote setting: {exc}")
            return
        server = getattr(self._backend, "phone", None)
        self._backend.phone_error = ""
        if server is not None:
            if on and server.httpd is None:
                server.start()
            elif not on:
                server.stop()
        self.changed.emit()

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
