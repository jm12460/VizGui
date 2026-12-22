"""One playback backend for the QML interface, whichever mode VizGui runs in.

Both modes report the same status snapshot (``Engine.web_status()``, which the
server also returns) and accept the same commands (``Engine.web_do`` kinds,
which ``RemoteController.command`` forwards to the server). These adapters
hide which one is underneath.
"""
from PySide6.QtCore import QObject, QTimer, Signal

from ..qtasync import run_async

_PROBLEM_WORDS = ("fail", "error", "couldn", "can't", "cannot", "unreachable",
                  "unavailable", "refused", "not found", "missing", "lost")


def tone_of(text):
    """Rough tone of an engine status message, for the status card."""
    low = (text or "").lower()
    return "warn" if any(w in low for w in _PROBLEM_WORDS) else "info"


class Backend(QObject):
    """Interface the bridge objects use. ``status`` is the latest snapshot."""
    statusChanged = Signal(dict)
    connectionChanged = Signal(bool)
    message = Signal(str, str)          # tone ("info" | "warn" | "error" | "ok"), text

    mode = ""                            # "standalone" | "connected"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.status = {}
        self.connected = False

    def start(self):
        raise NotImplementedError

    def command(self, kind, **payload):
        raise NotImplementedError

    def provider(self):
        """Library data source (overview, show, art) for this mode."""
        raise NotImplementedError

    def history(self, done):
        """Recent viewing ({path, title, pos, dur, ...} newest first) to ``done``;
        an empty list when it can't be read."""
        done([])

    def close(self):
        pass

    def _set_status(self, status):
        self.status = dict(status or {})
        self.statusChanged.emit(self.status)


class RemoteBackend(Backend):
    """Connected mode: a VizGui server owns playback."""
    mode = "connected"

    def __init__(self, controller, parent=None):
        super().__init__(parent)
        self.controller = controller
        controller.status_changed.connect(self._set_status)
        controller.connection_changed.connect(self._connection)
        controller.error.connect(lambda text: self.message.emit("error", text))
        controller.server_restarted.connect(
            lambda: self.message.emit("info", "Server restarted, playback state refreshed"))

    def _connection(self, ok):
        self.connected = bool(ok)
        self.connectionChanged.emit(self.connected)
        self.message.emit("ok" if ok else "error",
                          "Connected to the VizGui server" if ok
                          else "Lost the connection to the VizGui server")

    def start(self):
        self.controller.start()

    def command(self, kind, **payload):
        self.controller.command(kind, **payload)

    def refresh(self):
        self.controller.refresh()

    def history(self, done):
        client = self.controller.client

        def work():
            try:
                result = client.history()
            except Exception:                    # noqa: BLE001 - offline: no history
                return []
            return result.get("items") or [] if isinstance(result, dict) and result.get("ok") else []
        run_async(work, done)

    def provider(self):
        from ..ui.library import ServerProvider
        controller = self.controller
        return ServerProvider(controller.client,
                              lambda: (controller.snapshot or {}).get("server"))

    def close(self):
        self.controller.close()


class EngineBackend(Backend):
    """Standalone mode: this process owns playback through an Engine."""
    mode = "standalone"

    TV_POLL_MS = 5000
    CAST_POLL_MS = 3000
    TICK_MS = 1000

    def __init__(self, engine_factory=None, playback_role="owner", parent=None):
        super().__init__(parent)
        if engine_factory is None:
            from ..engine import Engine
            engine_factory = Engine
        self.engine = engine_factory(run_async=run_async, on_change=self._changed,
                                     on_status=self._engine_status,
                                     playback_role=playback_role)
        self.connected = True
        self._timers = []
        self.phone_error = ""
        # The phone web server (webremote) talks to its "window" through these.
        from ..ui.webbridge import WebBridge
        self.web_bridge = WebBridge(self)
        self.web_bridge.do.connect(self._phone_do)      # HTTP thread -> GUI thread
        self.phone = None

    def _changed(self):
        self._set_status(self.engine.web_status())

    def _engine_status(self, text):
        if text:
            self.message.emit(tone_of(text), str(text))

    def start(self):
        self.engine.init_target()
        for interval, fn in ((self.TV_POLL_MS, self.engine.poll_tv),
                             (self.CAST_POLL_MS, self.engine.poll_cast),
                             (self.TICK_MS, self.engine.tick)):
            timer = QTimer(self)
            timer.timeout.connect(fn)
            timer.start(interval)
            self._timers.append(timer)
        self._changed()
        self.engine.poll_tv()
        self.engine.poll_cast()
        from .phone import PhoneServer
        self.phone = PhoneServer(self, self)
        self.phone.start()

    # ── the phone remote's view of this app (see webremote) ──
    def web_status(self):
        return self.engine.web_status()       # cached state only: HTTP-thread safe

    def web_history(self):
        return self.engine.web_history()

    def history(self, done):
        from .. import history
        done(history.watch_recent())

    def web_pair(self, pin, name="Phone"):
        return self.engine.web_pair(pin, name)

    def _phone_do(self, kind, payload):
        self.engine.web_do(kind, payload)
        self._changed()

    def refresh(self):
        self._changed()

    def command(self, kind, **payload):
        result = self.engine.web_do(kind, payload)
        if isinstance(result, dict) and result.get("ok") is False and result.get("error"):
            self.message.emit("error", str(result["error"]))
        elif isinstance(result, dict) and result.get("message"):
            self.message.emit("info", str(result["message"]))
        self._changed()

    def provider(self):
        from ..ui.library import LocalProvider
        return LocalProvider()

    def close(self):
        for timer in self._timers:
            timer.stop()
        if self.phone is not None:
            self.phone.stop()
        self.engine.shutdown()
