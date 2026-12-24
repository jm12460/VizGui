"""The Diagnostics window for QML: Test connection (each TV and source, with
why it failed) and the redacted report for a bug report (Copy, Save, Open
logs folder). Everything slow runs off the UI thread."""
from PySide6.QtCore import Property, QObject, Signal, Slot

from .. import setupcheck
from ..qtasync import run_async
from ..setupflows import diagnostics as shared


class DiagnosticsModel(QObject):
    changed = Signal()

    def __init__(self, backend, parent=None, run=run_async, check=None, save=None, open_logs=None):
        super().__init__(parent)
        self._backend = backend
        self._run = run
        self._check = check or setupcheck.run
        self._save = save                     # (text) -> saved path or None; None: a file dialog
        self._open_logs = open_logs
        self._open = False
        self._testing = False
        self._results = None                  # setupcheck results, or None before a test
        self._collecting = False
        self._report = ""
        self._note = ""

    open = Property(bool, lambda self: self._open, notify=changed)
    testing = Property(bool, lambda self: self._testing, notify=changed)
    tested = Property(bool, lambda self: self._results is not None, notify=changed)
    results = Property("QVariantList", lambda self: shared.test_rows(self._results or []), notify=changed)
    headline = Property(str, lambda self: shared.headline(self._results)
                        if self._results is not None else "", notify=changed)
    collecting = Property(bool, lambda self: self._collecting, notify=changed)
    report = Property(str, lambda self: self._report, notify=changed)
    note = Property(str, lambda self: self._note, notify=changed)

    def _connected(self):
        return self._backend.mode == "connected"

    def _tvs_at(self):
        """The server that has the TVs while this app runs beside it, or ""."""
        return (getattr(self._backend, "status", None) or {}).get("tvs_at") or ""

    @Slot()
    def show(self):
        self._open = True
        self.changed.emit()

    @Slot()
    def close(self):
        self._open = False
        self.changed.emit()

    def _say(self, text):
        self._note = text
        self.changed.emit()

    @Slot()
    def test(self):
        """Check every source and TV this computer can reach (connected: the
        server's TVs, from here; its folders are on the server)."""
        if self._testing:
            return
        self._testing = True
        self.changed.emit()
        connected, tvs_at = self._connected(), self._tvs_at()
        controller = getattr(self._backend, "controller", None)
        check = self._check

        def work():
            if connected:
                server = (controller.snapshot or {}).get("server") or {}
                setup = controller.client.manage_sources(server, "setup_get")
                if not isinstance(setup, dict) or setup.get("ok") is not True:
                    raise RuntimeError((setup or {}).get("error", "the server didn't answer"))
                return check([], setup.get("targets") or []) + [shared.server_note()]
            from .. import config
            targets = config.CFG.get("targets", [])
            has_tv = any(t.get("type") in ("cast", "airplay") for t in targets)
            return check(config.CFG.get("sources", []), targets) + (
                [shared.tvs_note(tvs_at)] if tvs_at and has_tv else [])

        def safe():
            try:
                return work()
            except Exception as exc:                  # noqa: BLE001 - shown in the window
                return exc

        def done(results):
            self._testing = False
            if isinstance(results, Exception):
                self._results = [(setupcheck.FAIL, "The test", f"couldn't run: {results}")]
            else:
                self._results = list(results)
            self.changed.emit()
        self._run(safe, done)

    @Slot()
    def collect(self):
        if self._collecting:
            return
        self._collecting = True
        self._say("")
        connected, tvs_at = self._connected(), self._tvs_at()
        controller = getattr(self._backend, "controller", None)

        def work():
            try:
                fetch = (shared.server_report_from(controller.client,
                                                   (controller.snapshot or {}).get("server"))
                         if connected and controller is not None else None)
                return shared.report(connected, fetch, tvs_at)
            except Exception as exc:                  # noqa: BLE001 - shown in the window
                return f"Couldn't collect the report: {exc}"

        def done(text):
            self._collecting = False
            self._report = text if isinstance(text, str) else "Couldn't collect the report."
            self.changed.emit()
        self._run(work, done)

    @Slot()
    def copy(self):
        from PySide6.QtGui import QGuiApplication
        if self._report:
            QGuiApplication.clipboard().setText(self._report)
            self._say("Copied. Paste it into the bug report.")

    @Slot()
    def saveReport(self):
        if not self._report:
            return
        from .. import diagnostics
        if self._save is not None:
            path = self._save(self._report)
        else:
            from PySide6.QtWidgets import QFileDialog
            path, _ = QFileDialog.getSaveFileName(None, "Save diagnostics",
                                                  diagnostics.default_report_name(), "Text (*.txt)")
            if path:
                try:
                    diagnostics.save_report(self._report, path)
                except OSError as exc:
                    self._say(f"Couldn't save it: {exc}")
                    return
        if path:
            self._say(f"Saved to {path}")

    @Slot()
    def openLogs(self):
        if self._open_logs is not None:
            self._open_logs()
            return
        import os
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from ..paths import LOG_DIR
        os.makedirs(LOG_DIR, exist_ok=True)
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(LOG_DIR)):
            self._say(f"The logs are in {LOG_DIR}")
