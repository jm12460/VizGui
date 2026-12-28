"""A server started while a desktop app owns playback waits and takes over."""
import os
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest import mock

import pytest

from vizgui import server, server_handoff


@pytest.fixture
def runtime(tmp_path, monkeypatch):
    run = tmp_path / "run"
    run.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(run))
    return run


def test_marker_round_trip(runtime):
    assert not server_handoff.waiting(8950)
    assert server_handoff.announce(8950)
    assert server_handoff.waiting(8950) and not server_handoff.waiting(8951)
    assert oct(os.stat(server_handoff.marker_path(8950)).st_mode & 0o777) == "0o600"
    server_handoff.clear(8950, pid=os.getpid() + 1)          # never another's marker
    assert server_handoff.waiting(8950)
    server_handoff.clear(8950)
    assert not server_handoff.waiting(8950)


def test_dead_server_is_not_waiting(runtime):
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    server_handoff.announce(8950, pid=proc.pid)
    assert not server_handoff.waiting(8950)


def test_shared_runtime_dir_is_refused(tmp_path, monkeypatch):
    shared = tmp_path / "shared"
    shared.mkdir(mode=0o755)
    shared.chmod(0o755)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(shared))
    assert server_handoff.marker_path(8950) is None
    assert not server_handoff.announce(8950)


def _controller():
    from vizgui import config
    with mock.patch.object(config, "CFG", {
            "targets": [{"type": "cast", "addr": "127.0.0.1", "name": "Test TV"}],
            "web": {"pin": "123456", "token": "token"}}), \
         mock.patch.object(server.ScreenEngine, "set_target_index"):
        ctl = server.HeadlessController()
    ctl.PORT_RETRY = 0.05
    return ctl


def test_server_waits_for_a_busy_port_then_binds(runtime):
    holder = socket.socket()
    holder.bind(("0.0.0.0", 0))
    holder.listen()
    port = holder.getsockname()[1]
    ctl = _controller()
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("httpd", ctl._bind(port, True)))
    t.start()
    for _ in range(100):
        if server_handoff.waiting(port):
            break
        threading.Event().wait(0.02)
    assert server_handoff.waiting(port) and t.is_alive()
    holder.close()                                        # the app hands over
    t.join(5)
    httpd = result["httpd"]
    assert httpd is not None and not server_handoff.waiting(port)
    httpd.shutdown(); httpd.server_close()
    ctl.workers.shutdown(wait=True)


def test_server_stopped_while_waiting_cleans_up(runtime):
    holder = socket.socket()
    holder.bind(("0.0.0.0", 0))
    holder.listen()
    port = holder.getsockname()[1]
    ctl = _controller()
    ctl.stop()
    assert ctl._bind(port, True) is None
    assert not server_handoff.waiting(port)
    with pytest.raises(OSError):
        ctl._bind(port, False)                            # tests / --port users fail fast
    holder.close()
    ctl.workers.shutdown(wait=True)


def _window(target="cast", now=None, casting=False):
    from vizgui.ui import mainwindow
    httpd = mock.Mock(server_address=("0.0.0.0", 8950))
    w = SimpleNamespace(
        httpd=httpd, _handoff_noted=False, _handoff_timer=mock.Mock(),
        engine=SimpleNamespace(playback_role="owner", target=target,
                               _now_path=now, _casting=casting),
        web_label=mock.Mock(), _render=mock.Mock(), statuses=[], observers=[])
    w._status = w.statuses.append
    w._start_observer = w.observers.append
    return mainwindow, w


def test_idle_app_hands_playback_to_waiting_server(monkeypatch):
    mainwindow, w = _window()
    monkeypatch.setattr(mainwindow.server_handoff, "waiting", lambda port: port == 8950)
    monkeypatch.setattr(mainwindow, "run_async", lambda fn: fn())
    httpd = w.httpd
    mainwindow.MainWindow._check_server_handoff(w)
    httpd.shutdown.assert_called_once(); httpd.server_close.assert_called_once()
    assert w.httpd is None and w.engine.playback_role == "observer"
    assert w.observers[0].port == 8950
    assert "now controls the TV" in w.statuses[-1]
    w._handoff_timer.stop.assert_called()


def test_app_casting_waits_until_playback_ends(monkeypatch):
    mainwindow, w = _window(now="/m/ep1.mkv")
    monkeypatch.setattr(mainwindow.server_handoff, "waiting", lambda port: True)
    monkeypatch.setattr(mainwindow, "run_async", lambda fn: fn())
    mainwindow.MainWindow._check_server_handoff(w)
    mainwindow.MainWindow._check_server_handoff(w)
    assert w.engine.playback_role == "owner" and w.httpd is not None
    assert len(w.statuses) == 1 and "when playback here ends" in w.statuses[0]
    w.engine._now_path = None
    mainwindow.MainWindow._check_server_handoff(w)
    assert w.engine.playback_role == "observer"


def test_local_vlc_playback_does_not_block_handoff(monkeypatch):
    mainwindow, w = _window(target="vlc", now="/m/movie.mkv")
    monkeypatch.setattr(mainwindow.server_handoff, "waiting", lambda port: True)
    monkeypatch.setattr(mainwindow, "run_async", lambda fn: fn())
    mainwindow.MainWindow._check_server_handoff(w)
    assert w.engine.playback_role == "observer"


def test_no_waiting_server_changes_nothing(monkeypatch):
    mainwindow, w = _window()
    monkeypatch.setattr(mainwindow.server_handoff, "waiting", lambda port: False)
    mainwindow.MainWindow._check_server_handoff(w)
    assert w.engine.playback_role == "owner" and w.httpd is not None and not w.statuses
