"""Settings → Server and phone, the server half, for QML: the background
server on this computer (install, start, stop, restart, remove), its admin
code (shown only on this computer), a saved server on another computer
(connect, forget), and entering a remote server's admin code so this
desktop can manage it. Slow work runs off the UI thread; the flows open in
the flow window."""
from PySide6.QtCore import Property, QObject, Signal, Slot

from ..qtasync import run_async
from ..setupflows import server as shared


class ServerModel(QObject):
    changed = Signal()
    codeEntered = Signal()                # as SetupModel's

    def __init__(self, backend, flows=None, parent=None, run=run_async, service=None,
                 local_admin=None):
        super().__init__(parent)
        self._backend = backend
        self._flows = flows
        self._run = run
        self._service = service              # None: vizgui.service
        self._local_admin = local_admin      # (action) -> reply; None: this computer's server
        self._status = None                  # service.status() dict, or None before loading
        self._busy = False
        self._note = ""
        self._code = ""
        self._code_note = ""

    # ── state for QML ──────────────────────────────────────────────────────

    def _client(self):
        return getattr(getattr(self._backend, "controller", None), "client", None)

    def _remote(self):
        """Connected to a server on another computer (its service and admin
        code live there)."""
        client = self._client()
        return self._backend.mode == "connected" and client is not None and not client.local

    def _summary(self):
        return shared.service_summary(self._status) if self._status is not None else {
            "text": "Checking…", "supported": False, "installed": False, "running": False,
            "custom": False, "install": "Install and start"}

    remote = Property(bool, _remote, notify=changed)
    host = Property(str, lambda self: str(getattr(self._client(), "host", "") or ""), notify=changed)
    serviceText = Property(str, lambda self: (
        f"It runs on {self.host}; its background service is managed on that computer."
        if self._remote() else self._summary()["text"]), notify=changed)
    supported = Property(bool, lambda self: not self._remote() and self._summary()["supported"], notify=changed)
    installed = Property(bool, lambda self: self._summary()["installed"], notify=changed)
    running = Property(bool, lambda self: self._summary()["running"], notify=changed)
    installLabel = Property(str, lambda self: self._summary()["install"], notify=changed)
    busy = Property(bool, lambda self: self._busy, notify=changed)
    note = Property(str, lambda self: self._note, notify=changed)
    adminCode = Property(str, lambda self: self._code, notify=changed)
    adminNote = Property(str, lambda self: self._code_note, notify=changed)
    needsAdmin = Property(bool, lambda self: self._remote()
                          and getattr(self._client(), "needs_admin", False) is True, notify=changed)

    def _saved_remote(self):
        from .. import config
        saved = config.CFG.get("remote_server")
        return str(saved.get("host", "")) if isinstance(saved, dict) else ""

    savedRemote = Property(str, _saved_remote, notify=changed)

    def _svc(self):
        if self._service is not None:
            return self._service
        from .. import service
        return service

    # ── the background service ─────────────────────────────────────────────

    @Slot()
    def refresh(self):
        if self._remote():
            self.changed.emit()
            return
        svc = self._svc()

        def done(st):
            if isinstance(st, dict):
                self._status = st
                self.changed.emit()
        self._run(svc.status, done)

    def _do(self, call, working):
        if self._busy:
            return
        self._busy = True
        self._note = working
        self.changed.emit()

        def safe():
            try:
                return call()
            except Exception as exc:              # noqa: BLE001 - shown on the row
                return (False, str(exc))

        def done(result):
            self._busy = False
            ok, message = result if isinstance(result, tuple) else (False, str(result))
            self._note = message if ok else f"That didn't work: {message}"
            self.changed.emit()
            self.refresh()
        self._run(safe, done)

    @Slot()
    def install(self):
        if self._remote():
            return
        from .. import config
        svc = self._svc()
        ok, reason = svc.ready(config.CFG)
        if not ok:
            self._note = reason
            self.changed.emit()
            return
        replace = bool(self._summary()["custom"])
        self._do(lambda: svc.install(replace=replace), "Installing the background server…")

    @Slot(str)
    def control(self, action):
        if action in ("start", "stop", "restart") and not self._remote():
            svc = self._svc()
            self._do(lambda: svc.control(action), {"start": "Starting…", "stop": "Stopping…",
                                                   "restart": "Restarting…"}[action])

    @Slot()
    def remove(self):
        if not self._remote():
            self._do(self._svc().uninstall, "Removing…")

    # ── the admin code (only ever shown on the server's own computer) ──────

    def _admin(self, action, done):
        if self._remote():
            done({"ok": False, "error": "shown on the server computer"})
            return
        if self._local_admin is not None:
            call = lambda: self._local_admin(action)          # noqa: E731
        elif self._backend.mode == "connected":
            controller = getattr(self._backend, "controller", None)
            if controller is None:
                done({"ok": False, "error": "not connected to a server"})
                return
            call = lambda: controller.client.manage_sources(  # noqa: E731
                (controller.snapshot or {}).get("server") or {}, action)
        else:
            def call():
                from ..server_client import ServerClient
                client = ServerClient()
                return client.manage_sources(client.connection_status().get("server") or {}, action)

        def safe():
            try:
                return call()
            except Exception as exc:                  # noqa: BLE001 - shown on the row
                return {"ok": False, "error": str(exc)}
        self._run(safe, done)

    def _show_code(self, result):
        if isinstance(result, dict) and result.get("ok") is True and result.get("code"):
            self._code, self._code_note = str(result["code"]), ""
        else:
            self._code = ""
            self._code_note = ("Start the background server to see it." if self._backend.mode != "connected"
                               else "Couldn't get it: " + str((result or {}).get("error", "no answer")))
        self.changed.emit()

    @Slot()
    def loadAdminCode(self):
        self._admin("admin_code_get", self._show_code)

    @Slot()
    def newAdminCode(self):
        """A new code; other computers that manage this server enter it again."""
        self._admin("admin_code_new", self._show_code)

    # ── servers on other computers ─────────────────────────────────────────

    @Slot()
    def connectRemote(self):
        if self._flows is not None:
            self._flows.start("Connect to a server on another computer", shared.connect_flow(),
                              lambda host: self.changed.emit())

    @Slot()
    def forgetRemote(self):
        from ..server_client import forget_remote
        try:
            forget_remote()
        except Exception as exc:                      # noqa: BLE001 - shown on the row
            self._note = f"Couldn't forget it: {exc}"
        self.changed.emit()

    @Slot()
    def enterAdminCode(self):
        client = self._client()
        if self._flows is not None and client is not None and self.needsAdmin:
            self._flows.start(f"Manage {client.host}", shared.admin_flow(client),
                              lambda _: (self.changed.emit(), self._backend.refresh(), self.codeEntered.emit()))
