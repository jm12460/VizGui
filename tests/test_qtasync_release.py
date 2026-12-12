"""run_async frees each job, and on the GUI thread.

Each job used to create a QObject whose queued connection referenced it
back, a cycle through C++ the collector cannot see: about 3 KB per job,
never freed (a connected client polls every 2 s, about 135 MB a day), and
everything the callbacks captured stayed alive too. Freeing Qt objects on a
worker thread is what deadlocked CI, so the GUI thread must drop the last
reference to the job's callables, even with automatic collection off.
"""
import gc
import os
import threading
import weakref

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEventLoop, QTimer
from PySide6.QtWidgets import QApplication

from vizgui import qtasync


class Job:
    """A callable standing in for a closure that captures a widget."""
    def __init__(self, result=None):
        self.result = result

    def __call__(self, *args):
        return self.result


def _wait_until(pred, ms=5000):
    loop = QEventLoop()
    poll = QTimer(); poll.setInterval(5)
    poll.timeout.connect(lambda: pred() and loop.quit())
    QTimer.singleShot(ms, loop.quit)
    poll.start(); loop.exec(); poll.stop()
    return pred()


def test_jobs_and_callbacks_are_freed_on_the_gui_thread():
    app = QApplication.instance() or QApplication([])
    gui = threading.get_ident()
    freed_on, delivered = [], []
    was_enabled = gc.isenabled()
    gc.disable()                          # as in the app: refcounting alone must free them
    try:
        for i in range(50):
            work, done = Job(i), Job()
            weakref.finalize(work, lambda: freed_on.append(threading.get_ident()))
            weakref.finalize(done, lambda: freed_on.append(threading.get_ident()))
            qtasync.run_async(work, lambda res, _d=done: delivered.append(res))
            del work, done
        assert _wait_until(lambda: len(delivered) == 50 and len(freed_on) == 100), \
            (len(delivered), len(freed_on))
        assert sorted(delivered) == list(range(50))
        assert set(freed_on) == {gui}, "only the GUI thread frees a job's callables"
    finally:
        gc.enable() if was_enabled else gc.disable()


def test_fire_and_forget_jobs_are_freed_too():
    app = QApplication.instance() or QApplication([])
    ran, freed_on = [], []
    work = Job()
    work.result = None
    original = work
    weakref.finalize(work, lambda: freed_on.append(threading.get_ident()))
    qtasync.run_async(lambda w=original: ran.append(w()))
    del work, original
    assert _wait_until(lambda: ran and freed_on)
    assert freed_on == [threading.get_ident()]


def test_no_qobject_is_created_per_job():
    app = QApplication.instance() or QApplication([])
    from PySide6.QtCore import QObject
    before = sum(isinstance(o, QObject) for o in gc.get_objects())
    delivered = []
    for i in range(200):
        qtasync.run_async(Job(i), delivered.append)
    assert _wait_until(lambda: len(delivered) == 200)
    after = sum(isinstance(o, QObject) for o in gc.get_objects())
    assert after - before <= 1, "at most the one shared dispatcher"
