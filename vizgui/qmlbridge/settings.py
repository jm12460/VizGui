"""Settings for QML: where playback runs, switching to the classic window,
text size and display backend, update notices and the phone remote on this
PC. (TVs, folders, the phone's pairing, the server and diagnostics have
their own models: setup, server_sources, phone, server, diagnostics.)"""
from PySide6.QtCore import Property, QObject, Signal, Slot

from .. import __version__

# Interface sizes, as in the classic Setup → Appearance (appearance.SCALES).
SCALES = (("system", "System default"), ("1", "100% · Normal"), ("1.25", "125% · Comfortable"),
          ("1.5", "150% · Large"), ("1.75", "175% · Extra large"), ("2", "200% · Maximum"))
# Display backends (appearance.BACKENDS), as in the classic Setup → Appearance.
DISPLAY_BACKENDS = (("auto", "Automatic"), ("wayland", "Native Wayland"),
                    ("xcb", "X11 / XWayland (compatibility)"))


class SettingsModel(QObject):
    changed = Signal()

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self._backend = backend
        from ..appearance import load
        self._start_display = load()           # (scale, backend) this window started with
        backend.connectionChanged.connect(lambda _: self.changed.emit())
        if hasattr(backend, "sharingChanged"):
            backend.sharingChanged.connect(self.changed)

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

    # ── this computer's VLC, for the other devices ──
    canShareVlc = Property(bool, lambda self: getattr(self._backend, "can_share", False) is True, constant=True)
    sharesVlc = Property(bool, lambda self: getattr(self._backend, "sharing", False) is True, notify=changed)

    def _share_help(self):
        state, error = getattr(self._backend, "link_state", "off"), getattr(self._backend, "link_error", "")
        if error:
            return f"Not possible now: {error}."
        if state == "lost":
            return "On, but the server can't be reached right now."
        return ("Phones and other computers can play on it while VizGui is open here. Only you, "
                "until you add others under TVs → Who can use it.")

    shareVlcHelp = Property(str, _share_help, notify=changed)

    @Slot(bool)
    def setSharesVlc(self, on):
        self._backend.share(bool(on))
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

