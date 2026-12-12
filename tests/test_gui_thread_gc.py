"""Python's cycle collector runs only on the GUI thread (qtasync).

CI caught a deadlock: automatic collection started on a run_async worker,
freed Qt objects there (taking Qt's connection lock, then waiting for the
GIL) while the GUI thread held the GIL and waited for that lock.
"""
import gc
import os
import threading

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from vizgui import qtasync


class Cycle:
    freed_on = []

    def __init__(self):
        self.me = self

    def __del__(self):
        Cycle.freed_on.append(threading.get_ident())


def test_collection_happens_on_the_gui_thread_only(monkeypatch):
    app = QApplication.instance() or QApplication([])
    was_enabled = gc.isenabled()
    monkeypatch.setattr(gc, "get_threshold", lambda: (5, 10, 10))
    try:
        timer = qtasync.collect_garbage_on_gui_thread(app, interval_ms=10)
        assert not gc.isenabled(), "no automatic collection on any thread"

        def make_garbage():                  # in a worker, like run_async jobs
            for _ in range(500):
                Cycle()
        worker = threading.Thread(target=make_garbage)
        worker.start(); worker.join()
        assert Cycle.freed_on == [], "nothing collected on the worker"

        loop = QEventLoop(); QTimer.singleShot(100, loop.quit); loop.exec()
        assert Cycle.freed_on, "the GUI-thread timer collected it"
        assert set(Cycle.freed_on) == {threading.get_ident()}
        timer.stop(); timer.deleteLater()
    finally:
        gc.enable() if was_enabled else gc.disable()
        Cycle.freed_on.clear()
