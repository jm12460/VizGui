"""UI stall watchdog: when the interface thread stops running its event loop
for STALL_S seconds, write every thread's Python stack to ui-stalls.log in the
logs folder, so a freeze nobody can explain leaves a trace.

A Qt timer on the interface thread re-arms ``faulthandler.dump_traceback_later``
every second. If the thread doesn't come back in time, faulthandler's own C
thread writes the stacks: it needs neither the interface thread nor Python's
lock, so it also works when the stuck thread holds the GIL or is blocked inside
Qt. It writes to a real file, never sys.stderr (None in the windowed Windows
build). Only file names, functions and line numbers are written, never values,
so no pairing codes or tokens can end up in the file.

While a stall lasts, stacks are written every STALL_S seconds (a 25 s stall
leaves five samples, so it shows where the time went, not just where it
started). When the loop runs again a line says how long it was stuck and how
much CPU time the process used meanwhile: high means drawing or layout work,
low means waiting. It also says whether a second thread, which only keeps
time, stopped as well: if so it wasn't the window alone, but the computer (a
paused or overloaded virtual machine, sleep) or whatever held Python's lock.

faulthandler has one such timer per process, so this is for the app only;
the test suite uses its own (tests/conftest.py) and tests pass fakes here.
"""
import faulthandler
import os
import threading
import time

from .paths import LOG_DIR, log

STALL_S = 5
BEAT_MS = 1000
PATH = os.path.join(LOG_DIR, "ui-stalls.log")
MAX_BYTES = 1_000_000          # then the file is kept as ui-stalls.log.1 and started again


class Pulse(threading.Thread):
    """Wakes twice a second and remembers the longest time it couldn't."""
    EVERY_S = 0.5

    def __init__(self, clock=time.monotonic):
        super().__init__(daemon=True, name="stall-pulse")
        self._clock, self._end = clock, threading.Event()
        self._last, self._worst = clock(), 0.0

    def run(self):
        while not self._end.wait(self.EVERY_S):
            self.tick()

    def tick(self):
        now = self._clock()
        self._worst, self._last = max(self._worst, now - self._last), now

    def take(self):
        """The longest pause since asked last, one still going on included."""
        worst, self._worst = max(self._worst, self._clock() - self._last), 0.0
        return worst

    def stop(self):
        self._end.set()


class StallWatch:
    def __init__(self, path=PATH, stall_s=STALL_S, beat_ms=BEAT_MS, clock=time.monotonic,
                 wall=time.localtime, arm=None, cancel=None, cpu=time.process_time, pulse=None):
        self.path, self.stall_s, self.beat_ms = path, stall_s, beat_ms
        self._clock, self._wall, self._cpu = clock, wall, cpu
        self._arm_fn = arm or (lambda seconds, file: faulthandler.dump_traceback_later(
            seconds, repeat=True, file=file, exit=False))
        self._cancel_fn = cancel or faulthandler.cancel_dump_traceback_later
        self._file = None
        self._timer = None
        self._last = None
        self._last_cpu = 0.0
        self._pulse = pulse
        self.stalls = 0

    def start(self, parent=None):
        """Open the log and start watching. Never raises: a watchdog that
        can't start must not stop the app."""
        try:
            self._rotate()
            self._file = open(self.path, "a", encoding="utf-8")
        except OSError as exc:
            log.warning("UI stall watchdog off: can't open %s: %s", self.path, exc)
            return False
        from PySide6.QtCore import QTimer
        self._timer = QTimer(parent)
        self._timer.setInterval(self.beat_ms)
        self._timer.timeout.connect(self.beat)
        self._timer.start()
        self._last, self._last_cpu = self._clock(), self._cpu()
        if self._pulse is None:
            self._pulse = Pulse()
            self._pulse.start()
        self._arm()
        return True

    def _rotate(self):
        try:
            if os.path.getsize(self.path) > MAX_BYTES:
                os.replace(self.path, self.path + ".1")
        except OSError:
            pass                                    # no file yet

    def _arm(self):
        try:
            self._arm_fn(self.stall_s, self._file)   # replaces the previous timer
        except (OSError, ValueError, RuntimeError) as exc:
            log.warning("UI stall watchdog: can't arm: %s", exc)

    def beat(self):
        """Runs on the interface thread whenever its event loop runs."""
        now, cpu = self._clock(), self._cpu()
        gap = now - self._last if self._last is not None else 0
        others = self._pulse.take() if self._pulse is not None else 0
        if gap >= self.stall_s:
            self.stalls += 1
            used = cpu - self._last_cpu
            alone = ("its other threads kept running" if others < self.stall_s * 0.8 else
                     f"its other threads stopped too ({others:.1f} s), so probably the whole "
                     "computer was paused or overloaded")
            when = time.strftime("%Y-%m-%d %H:%M:%S", self._wall())
            try:
                self._file.write(f"--- {when}: the window was stuck for {gap:.1f} s; stacks above "
                                 f"every {self.stall_s} s from {self.stall_s} s in; VizGui used "
                                 f"{used:.1f} s of CPU meanwhile; {alone} ---\n\n")
                self._file.flush()
            except (OSError, ValueError):
                pass
            log.warning("The window was stuck for %.1f s (%.1f s of CPU used; %s); stacks are in %s",
                        gap, used, alone, os.path.basename(self.path))
        self._last, self._last_cpu = now, cpu
        self._arm()

    def stop(self):
        if self._timer is not None:
            self._timer.stop()
        if self._pulse is not None:
            self._pulse.stop()
        try:
            self._cancel_fn()
        except (OSError, ValueError, RuntimeError):
            pass
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None


_WATCH = None


def start(app):
    """Watch the app's interface thread until it quits."""
    global _WATCH
    if _WATCH is not None or os.environ.get("VIZGUI_NO_STALLWATCH"):
        return _WATCH
    watch = StallWatch()
    if watch.start(app):
        app.aboutToQuit.connect(watch.stop)
        _WATCH = watch
    return _WATCH
