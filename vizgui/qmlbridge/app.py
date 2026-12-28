"""Start the QML interface (``vizgui --ui=qml``) on top of a playback backend."""
import logging
import os
from pathlib import Path

from PySide6.QtCore import Property, QObject, QSettings, QUrl, Signal, Slot
from PySide6.QtQml import QQmlApplicationEngine

from . import settings_rows
from .diagnostics import DiagnosticsModel
from .files import FilesModel, SearchModel
from .flows import FlowModel
from .keybinds import KeybindsModel
from .library import ArtProvider, LibraryModel, NoiseProvider, StillProvider
from .notices import NoticesModel
from .people import PeopleModel
from .phone import PhoneModel, QrProvider
from .playback import PlaybackModel
from .recent import RecentModel
from .server import ServerModel
from .server_sources import ServerSourcesModel
from .settings import SettingsModel
from .setup import SetupModel
from .status import StatusFeed
from .watching import InUseModel

log = logging.getLogger(__name__)
QML_DIR = Path(__file__).resolve().parent.parent / "qml"


def tv_health(status):
    """'none' (no TV remote set up), 'off' (its status check failed: see the
    status's "tv" text for why) or 'ok'."""
    if not status.get("tv_keys", bool(status.get("tv"))):
        return "none"
    if "tv_problem" in status:
        return "off" if status["tv_problem"] else "ok"
    return "off" if "unreachable" in (status.get("tv") or "").lower() else "ok"  # older servers


def load_fonts(qml_dir=QML_DIR):
    """Manrope (SIL Open Font License, vizgui/qml/fonts), the typeface of the
    designs; Theme falls back to a system font when it's missing."""
    from PySide6.QtGui import QFontDatabase
    for path in sorted((qml_dir / "fonts").glob("*.ttf")):
        if QFontDatabase.addApplicationFont(str(path)) < 0:
            log.warning("couldn't load the font %s", path.name)


class AppState(QObject):
    """Interface preferences that live with this desktop, not the server."""
    changed = Signal()

    def __init__(self, settings=None, parent=None, first_run=False):
        super().__init__(parent)
        self._settings = settings if settings is not None else QSettings("vizgui", "vizgui-qml")
        self._first_run = bool(first_run)

    glass = Property(bool, lambda self: self._settings.value("glass", True, type=bool), notify=changed)

    firstRun = Property(bool, lambda self: self._first_run, notify=changed)

    @Slot()
    def finishFirstRun(self):
        self._first_run = False
        self.changed.emit()

    @Slot(bool)
    def setGlass(self, on):
        self._settings.setValue("glass", bool(on))
        self.changed.emit()


class QmlInterface(QObject):
    """Owns the bridge objects and the QML engine for one window."""

    def __init__(self, backend, qml_dir=QML_DIR, settings=None, parent=None, first_run=False):
        super().__init__(parent)
        self.backend = backend
        # The engine first: children are deleted in creation order, so QML is
        # gone before the objects its bindings read.
        self.engine = QQmlApplicationEngine(self)
        if settings is None:
            settings = QSettings("vizgui", "vizgui-qml")
        self.status = StatusFeed(self)
        self.playback = PlaybackModel(backend, self)
        self.library = LibraryModel(backend.provider(), self, store=settings)
        self.files = FilesModel(backend, backend.provider(), self)
        self.search = SearchModel(backend.provider(), self.library, self.files, self)
        self.settings = SettingsModel(backend, self)
        self.flows = FlowModel(self)
        self.setup = SetupModel(backend, self, flows=self.flows)
        self.server_sources = ServerSourcesModel(backend, self.flows, self)
        self.diagnostics = DiagnosticsModel(backend, self)
        self.server = ServerModel(backend, self.flows, self)
        self.phone = PhoneModel(backend, self)
        self.notices = NoticesModel(backend, self.playback, self)
        self.recent = RecentModel(backend, self)
        self.recent.forgotten.connect(self.library.reload)
        self.people = PeopleModel(backend, self)
        self.in_use = InUseModel(backend, self)
        for one in (self.library.someone_else, self.recent.someone_else, self.playback.someone_else,
                    self.notices.someone_else, self.in_use.leave, backend.refresh):
            self.people.switched.connect(one)
        self.notices.restartRequested.connect(lambda: self.restart())
        self.notices.connectRequested.connect(lambda: self.restart(connect=True))
        self.setup.saved.connect(self.library.reload)
        backend.statusChanged.connect(self.library.follow)
        self.setup.saved.connect(self.files.reload)
        self.settings.restartRequested.connect(lambda: self.restart())
        for entered in (self.setup.codeEntered, self.server.codeEntered):
            entered.connect(lambda: self.server_sources.load())
            entered.connect(self.phone.loadDevices)
        self.setup.codeEntered.connect(self.server.changed)
        self.server.codeEntered.connect(lambda: self.setup.load())
        self.server_sources.saved.connect(lambda _: self.library.reload())
        self.server_sources.saved.connect(lambda _: self.files.reload())
        # A setup change that worked is said in the status card, which also
        # retires any warning before it (e.g. a folder that was missing).
        self.setup.saved.connect(lambda: self.status.add("ok", self.setup.status))
        self.server_sources.saved.connect(lambda text: self.status.add("ok", text))
        self.engine.addImageProvider("art", ArtProvider(backend.provider()))
        self.engine.addImageProvider("noise", NoiseProvider())
        self.engine.addImageProvider("qr", QrProvider())
        self.engine.addImageProvider("still", StillProvider(backend.provider()))
        self.state = AppState(settings, self, first_run=first_run)
        self.keys = KeybindsModel(settings, self)
        self.schema = settings_rows.model(self.playback, self.state, self.settings, self.phone,
                                          self.setup, self.server, self)

        backend.message.connect(self.status.add)
        self.playback.picking.connect(self.status.picks)
        backend.connectionChanged.connect(self.status.set_server)
        self._went_on_to = (None, None)
        backend.statusChanged.connect(self._went_on)
        backend.statusChanged.connect(lambda s: self.status.set_tv(
            tv_health(s), (s.get("tv") or "") if tv_health(s) == "off" else ""))
        self.library.problem.connect(lambda text: self.status.add("warn", text))
        self.library.renamed.connect(lambda text: self.status.add("ok", text))
        self.files.problem.connect(lambda text: self.status.add("warn", text))
        self.library.changed.connect(lambda: self.status.set_media(bool(self.library.error)))
        backend.connectionChanged.connect(lambda ok: ok and self.library.reload())

        ctx = self.engine.rootContext()
        ctx.setContextProperty("playback", self.playback)
        ctx.setContextProperty("library", self.library)
        ctx.setContextProperty("files", self.files)
        ctx.setContextProperty("search", self.search)
        ctx.setContextProperty("settings", self.settings)
        ctx.setContextProperty("schema", self.schema)
        ctx.setContextProperty("setup", self.setup)
        ctx.setContextProperty("flow", self.flows)
        ctx.setContextProperty("serverSources", self.server_sources)
        ctx.setContextProperty("diagnostics", self.diagnostics)
        ctx.setContextProperty("serverSetup", self.server)
        ctx.setContextProperty("phone", self.phone)
        ctx.setContextProperty("notices", self.notices)
        ctx.setContextProperty("recent", self.recent)
        ctx.setContextProperty("people", self.people)
        ctx.setContextProperty("inUse", self.in_use)
        ctx.setContextProperty("statusFeed", self.status)
        ctx.setContextProperty("appState", self.state)
        ctx.setContextProperty("keys", self.keys)
        self.qml_dir = Path(qml_dir)

    def _load_fonts(self):
        load_fonts(self.qml_dir)

    def _watch_drawing(self, root):
        """Log when the main window and the setup-flow window are shown and
        first drawn, and the graphics API (for slow-window reports)."""
        from PySide6.QtQuick import QQuickWindow
        from .. import qtdiag
        try:
            qtdiag.watch_window(root, "main window", report_api=True)
            flow_window = root.findChild(QQuickWindow, "flowWindow")
            if flow_window is not None:
                qtdiag.watch_window(flow_window, "setup window")
        except Exception:                            # noqa: BLE001 - diagnostics only
            log.exception("couldn't watch window drawing")

    def _went_on(self, status):
        """Another screen is picked, or something else plays: see StatusFeed."""
        index, path = status.get("target_index"), (status.get("now") or {}).get("path")
        before = self._went_on_to
        index = before[0] if index in (None, -1) else index
        self._went_on_to = (index, path)
        if index != before[0] or (path and path != before[1]):
            self.status.went_on()

    def load(self):
        self._load_fonts()
        self.engine.warnings.connect(
            lambda warnings: [log.warning("QML: %s", w.toString()) for w in warnings])
        self.engine.load(QUrl.fromLocalFile(str(self.qml_dir / "Main.qml")))
        if not self.engine.rootObjects():
            raise RuntimeError("The QML interface failed to load (see the log)")
        root = self.engine.rootObjects()[0]
        self._watch_drawing(root)
        self._start_media_keys(root)
        self.backend.start()
        self.notices.start()
        if self.backend.mode == "standalone":
            self.library.reload()
        return root

    @Slot()
    def restart(self, connect=False):
        """Start a fresh VizGui once this one has exited (so the phone remote's
        port is free), then quit. Used after an update, and with ``connect``
        to become a window of the running server."""
        import atexit
        import subprocess
        from PySide6.QtWidgets import QApplication
        from .. import platforms, updates
        argv, cwd = updates.relaunch_command(connect=connect)
        atexit.register(lambda: subprocess.Popen(argv, cwd=cwd, start_new_session=True,
                                                 **platforms.no_window()))
        self.close()
        QApplication.instance().quit()

    def _start_media_keys(self, root):
        """MPRIS on Linux: media keys and desktop media controls.
        VIZGUI_NO_MPRIS=1 turns it off (the tests set it, so they never put
        a player on the desktop's session bus)."""
        self.mpris = None
        if os.environ.get("VIZGUI_NO_MPRIS"):
            return
        try:
            from .mpris import Mpris
        except ImportError:                        # no QtDBus in this Qt build
            return

        def raise_window():
            root.show()
            root.raise_()
            root.requestActivate()
        self.mpris = Mpris(self.playback, raise_window, self)
        if not self.mpris.register():
            log.info("media keys: no MPRIS (no session bus, or not Linux)")

    def close(self):
        if getattr(self, "mpris", None) is not None:
            self.mpris.unregister()
        self.backend.close()
