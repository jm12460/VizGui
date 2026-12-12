"""Run work off the Qt UI thread and deliver the result back ON the main thread.

A default/direct signal->callable connection would run the callback on the worker
thread and crash on any widget touch; we pin the signal object to the main thread
and use a queued connection so callbacks may safely touch widgets.
"""
from PySide6.QtCore import Qt, QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import QApplication


class _Sig(QObject):
    done = Signal(object)


POOL = QThreadPool.globalInstance()
_LIVE = set()  # hold signal objects alive until their queued callback fires
_GC_TIMER = None


class _Task(QRunnable):
    """Run a callable off the UI thread; emit its result on `done`."""
    def __init__(self, fn, sig):
        super().__init__()
        self.fn, self.sig = fn, sig

    def run(self):
        try:
            res = self.fn()
        except Exception as e:
            res = {"error": str(e)}
        if self.sig is not None:
            try:
                self.sig.done.emit(res)
            except RuntimeError:
                pass  # app tearing down; receiver already gone


def run_async(fn, on_done=None):
    sig = None
    if on_done is not None:
        sig = _Sig()
        app = QApplication.instance()
        if app is not None:
            sig.moveToThread(app.thread())
        _LIVE.add(sig)

        def _cb(res, _s=sig):
            try:
                on_done(res)
            finally:
                _LIVE.discard(_s)

        sig.done.connect(_cb, Qt.QueuedConnection)
    POOL.start(_Task(fn, sig))


def collect_garbage_on_gui_thread(app, interval_ms=1000):
    """Run Python's cycle collector only on the GUI thread.

    Automatic collection runs on whichever thread happens to allocate, often a
    run_async worker. Collecting Qt objects there disconnects their signals
    from that thread: Qt's connection lock is taken, then the GIL is needed,
    while the GUI thread holds the GIL and waits for that same lock — a
    deadlock (seen in CI). So automatic collection is switched off and a GUI
    thread timer collects whenever the usual thresholds are passed, as
    pyqtgraph's GarbageCollector does. Plain reference counting still frees
    everything else immediately. Returns the timer."""
    import gc
    from PySide6.QtCore import QTimer

    def check():
        limits, counts = gc.get_threshold(), gc.get_count()
        if counts[0] > limits[0]:
            generation = 2 if counts[2] > limits[2] else 1 if counts[1] > limits[1] else 0
            gc.collect(generation)

    global _GC_TIMER
    gc.disable()
    timer = QTimer(app) if isinstance(app, QObject) else QTimer()
    timer.setInterval(interval_ms)
    timer.timeout.connect(check)
    timer.start()
    _GC_TIMER = timer                        # kept alive for the app's lifetime
    return timer
