"""Run work off the Qt UI thread and deliver the result back ON the main thread.

A default/direct signal->callable connection would run the callback on the worker
thread and crash on any widget touch; a dispatcher living on the main thread
receives each result over a queued connection, so callbacks may safely touch
widgets.
"""
from PySide6.QtCore import Qt, QObject, QRunnable, QThreadPool, Signal
from PySide6.QtWidgets import QApplication


class _Dispatcher(QObject):
    """Lives on the GUI thread; workers hand finished jobs to it."""
    deliver = Signal(object)

    def __init__(self):
        super().__init__()
        self.deliver.connect(self._deliver, Qt.QueuedConnection)

    def _deliver(self, box):
        fn, on_done, res = box
        box.clear()          # the job's objects are released here, on the GUI thread
        del fn
        if on_done is not None:
            on_done(res)


POOL = QThreadPool.globalInstance()
_DISPATCHER = None
_GC_TIMER = None


def _dispatcher():
    global _DISPATCHER
    if _DISPATCHER is None:
        _DISPATCHER = _Dispatcher()
        app = QApplication.instance()
        if app is not None:
            _DISPATCHER.moveToThread(app.thread())
    return _DISPATCHER


class _Task(QRunnable):
    """Run a callable off the UI thread; hand its result to the dispatcher.

    One long-lived dispatcher replaces a QObject per job: those were never
    freed (each leaked ~3 KB), and the job's callables, which often hold
    widgets, are passed back so the GUI thread drops the last reference to
    them, never the worker."""
    def __init__(self, box, dispatcher):
        super().__init__()
        self.box, self.dispatcher = box, dispatcher

    def run(self):
        box, self.box = self.box, None
        try:
            res = box[0]()
        except Exception as e:
            res = {"error": str(e)}
        box.append(res)
        del res
        try:
            self.dispatcher.deliver.emit(box)
        except RuntimeError:
            pass  # app tearing down; receiver already gone


def run_async(fn, on_done=None):
    POOL.start(_Task([fn, on_done], _dispatcher()))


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
