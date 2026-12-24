"""UI stall watchdog (vizgui/stallwatch.py) with a fake faulthandler timer and
clock: the real timer is the test suite's own hang guard."""
import os
import time

import pytest
from PySide6.QtWidgets import QApplication

from vizgui import stallwatch


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


class Fakes:
    def __init__(self):
        self.now = 100.0
        self.cpu_now = 3.0
        self.armed = []
        self.cancelled = 0

    def clock(self):
        return self.now

    def cpu(self):
        return self.cpu_now

    def arm(self, seconds, file):
        self.armed.append((seconds, file))

    def cancel(self):
        self.cancelled += 1


def watch(tmp_path, fakes):
    return stallwatch.StallWatch(path=str(tmp_path / "ui-stalls.log"), clock=fakes.clock,
                                 wall=lambda: time.localtime(0), arm=fakes.arm,
                                 cancel=fakes.cancel, cpu=fakes.cpu)


def test_rearms_every_beat_and_notes_a_stall_once(tmp_path):
    fakes = Fakes()
    w = watch(tmp_path, fakes)
    assert w.start()
    assert len(fakes.armed) == 1 and fakes.armed[0][0] == stallwatch.STALL_S
    assert fakes.armed[0][1].name == str(tmp_path / "ui-stalls.log")   # a real file, not stderr
    fakes.now += 1
    w.beat()                                            # a normal beat: no note
    assert w.stalls == 0 and len(fakes.armed) == 2
    fakes.now += 12                                     # the loop was stuck for 12 s
    fakes.cpu_now += 9.5                                # ...mostly busy
    w.beat()
    fakes.now += 1
    w.beat()                                            # running again: nothing more
    assert w.stalls == 1 and len(fakes.armed) == 4
    w.stop()
    text = (tmp_path / "ui-stalls.log").read_text()
    assert text.count("stuck for 12.0 s") == 1 and "used 9.5 s of CPU" in text
    assert fakes.cancelled == 1


def test_real_faulthandler_dump_has_every_thread_and_no_values(tmp_path):
    """What faulthandler writes: stacks with names and lines, no variable values."""
    import faulthandler
    import threading
    secret = "pin-4821-do-not-log"
    path = tmp_path / "dump.txt"
    stop = threading.Event()
    t = threading.Thread(target=lambda: stop.wait(5), name="worker")
    t.start()
    with open(path, "w") as f:
        faulthandler.dump_traceback(file=f, all_threads=True)
    stop.set()
    t.join()
    text = path.read_text()
    assert "test_real_faulthandler_dump_has_every_thread_and_no_values" in text
    assert text.count("Thread 0x") + text.count("Current thread 0x") >= 2
    assert secret not in text


def test_large_log_is_rotated(tmp_path):
    log = tmp_path / "ui-stalls.log"
    log.write_text("x" * (stallwatch.MAX_BYTES + 1))
    fakes = Fakes()
    w = watch(tmp_path, fakes)
    w.start()
    w.stop()
    assert (tmp_path / "ui-stalls.log.1").stat().st_size > stallwatch.MAX_BYTES
    assert log.stat().st_size == 0


def test_cant_open_log_leaves_the_app_alone(tmp_path):
    fakes = Fakes()
    w = stallwatch.StallWatch(path=str(tmp_path / "missing" / "ui-stalls.log"), arm=fakes.arm,
                              cancel=fakes.cancel)
    assert w.start() is False and fakes.armed == []
    w.stop()


def test_off_in_tests_and_never_touches_the_suite_hang_guard(monkeypatch):
    assert os.environ.get("VIZGUI_NO_STALLWATCH")
    assert stallwatch.start(QApplication.instance()) is None


def test_real_arm_repeats_while_stuck(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(stallwatch.faulthandler, "dump_traceback_later",
                        lambda seconds, **kw: calls.append((seconds, kw)))
    w = stallwatch.StallWatch(path=str(tmp_path / "ui-stalls.log"), cancel=lambda: None)
    w.start()
    w.stop()
    (seconds, kw), = calls
    assert seconds == stallwatch.STALL_S and kw["repeat"] is True and kw["exit"] is False


class FakePulse:
    def __init__(self, worst):
        self.worst = worst

    def take(self):
        return self.worst

    def stop(self):
        pass


@pytest.mark.parametrize("others,said", [(0.6, "kept running"), (6.3, "whole computer was paused")])
def test_a_stall_says_whether_the_rest_stopped_too(tmp_path, others, said):
    """A 6.4 s stall with no CPU used and nothing in the stacks (2026-12-24)
    could have been the window or the whole virtual machine."""
    now = [100.0]
    w = stallwatch.StallWatch(path=str(tmp_path / "s.log"), clock=lambda: now[0], arm=lambda *a: None,
                              cancel=lambda: None, cpu=lambda: 0.0, pulse=FakePulse(others))
    assert w.start()
    now[0] += 6.4
    w.beat()
    w.stop()
    assert said in (tmp_path / "s.log").read_text(encoding="utf-8")


def test_the_pulse_counts_a_pause_that_is_still_going_on():
    now = [0.0]
    p = stallwatch.Pulse(clock=lambda: now[0])
    now[0] = 0.5
    p.tick()
    now[0] = 7.0                                             # not woken yet, but the window is
    assert p.take() == 6.5
    p.tick()
    now[0] = 7.5
    p.tick()
    assert p.take() == 6.5 and p.take() == 0.0
