"""The password of a VLC that VizGui opened: a new one for each, kept in a
private file, and only ever sent to that VLC."""
import base64
import json
import os
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

import pytest

from vizgui import platforms, vlc
from vizgui.playback import targets

XML = "<root><state>playing</state><time>42</time><length>100</length></root>"


class Listener:
    """Something listening on a port of this computer. ``password`` None:
    it takes any."""
    def __init__(self, password=None, port=0):
        self.asked = asked = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                sent = self.headers.get("Authorization", "")
                asked.append((self.path, sent))
                good = "Basic " + base64.b64encode(f":{password}".encode()).decode()
                self.send_response(200 if password is None or sent == good else 401)
                self.end_headers()
                self.wfile.write(XML.encode())

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.server.server_port
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def control_file(tmp_path, monkeypatch):
    path = tmp_path / "vlc-control.json"
    monkeypatch.setattr(vlc, "CONTROL_PATH", str(path))
    return path


def process(running=True):
    return mock.Mock(pid=os.getpid(), poll=lambda: None if running else 0)


def forget():
    """VizGui restarted: only the file is left."""
    vlc._launched = None


def test_every_vlc_gets_its_own_password(control_file):
    first, second = vlc.new_control(), vlc.new_control()
    assert first["password"] != second["password"] and len(first["password"]) == 48


def test_control_goes_on_after_a_restart(control_file):
    it = Listener("right")
    try:
        assert "error" in vlc.vlc_status()                      # nothing opened yet
        vlc.launched(process(), {"port": it.port, "password": "right"})
        assert vlc.vlc_status()["pos"] == 42
        forget()
        assert vlc.vlc_status()["pos"] == 42
        if os.name == "posix":
            assert control_file.stat().st_mode & 0o777 == 0o600
    finally:
        it.close()


def test_the_other_program_keeps_its_own_vlc(control_file):
    """The app opened a second VLC: the server still controls the first."""
    one, two = Listener("one"), Listener("two")
    try:
        vlc.launched(process(), {"port": one.port, "password": "one"})
        control_file.write_text(json.dumps({"port": two.port, "password": "two", "pid": os.getpid()}))
        assert vlc.vlc_status()["pos"] == 42 and one.asked and not two.asked
        vlc._launched = (process(running=False), vlc._launched[1])     # its own closed
        assert vlc.vlc_status()["pos"] == 42 and two.asked
    finally:
        one.close()
        two.close()


def test_whatever_listens_after_vlc_closed_is_told_nothing(control_file, monkeypatch):
    it = Listener()                                              # takes any password
    try:
        vlc.launched(process(), {"port": it.port, "password": "secret"})
        forget()
        monkeypatch.setattr(vlc.platforms, "still_listening", lambda pid, port: False)
        assert "error" in vlc.vlc_status()
        assert not vlc.vlc_cmd("in_play&input=/media/Film.mkv")[0]
        assert vlc.vlc_playlist_path() == "" and vlc.vlc_volume("up") is None
        assert it.asked == []
    finally:
        it.close()


@pytest.mark.parametrize("text", [
    "", "{", "[]", "null", "{}", '{"port": 9099, "password": "x"}',
    '{"pid": 1, "port": 0, "password": "x"}', '{"pid": 1, "port": "9099", "password": "x"}',
    '{"pid": true, "port": 9099, "password": "x"}', '{"pid": 1, "port": 9099, "password": null}'])
def test_a_damaged_file_means_no_vlc(control_file, text):
    control_file.write_text(text)
    assert vlc._control() is None and "error" in vlc.vlc_status()


def test_a_taken_port_is_left_alone(control_file, monkeypatch):
    it = Listener()
    try:
        monkeypatch.setattr(vlc, "VLC_PORT", it.port)
        assert vlc.new_control()["port"] != it.port
        assert it.asked == []
    finally:
        it.close()
    assert vlc.new_control()["port"] == it.port                  # free again


def test_a_file_that_cannot_be_written_only_affects_the_others(control_file, monkeypatch):
    it = Listener("right")
    try:
        monkeypatch.setattr(vlc, "CONTROL_PATH", str(control_file / "no" / "folder"))
        vlc.launched(process(), {"port": it.port, "password": "right"})
        assert vlc.vlc_status()["pos"] == 42
        forget()
        assert "error" in vlc.vlc_status()
    finally:
        it.close()


@pytest.mark.skipif(not shutil.which("vlc") or os.name != "posix", reason="needs VLC")
def test_real_vlc(control_file, tmp_path, monkeypatch, caplog):
    """Opened beside something else on the usual port, found again after a
    restart, with the password in no log."""
    squatter, out = Listener(), tmp_path / "vlc.log"
    film = tmp_path / "Film.wav"
    film.write_bytes(b"RIFF\xff\xff\xff\x7fWAVEfmt \x10\0\0\0\1\0\1\0\x40\x1f\0\0\x40\x1f\0\0"
                     b"\1\0\x08\0data\xff\xff\xff\x7f" + b"\x80" * 8000 * 120)
    quiet = tmp_path / "vlc-without-a-window"
    quiet.write_text(f'#!/bin/sh\nexec {shutil.which("vlc")} "$@" -vv --intf dummy '
                     "--vout dummy --aout dummy --no-dbus\n")
    quiet.chmod(0o700)
    monkeypatch.setattr(vlc, "VLC_PORT", squatter.port)
    monkeypatch.setattr(targets, "CASTER_LOG", str(out))
    monkeypatch.setattr(targets, "mpris_running", lambda *a: False)
    monkeypatch.setattr(vlc, "mpris_status", lambda: {"error": "no player"})
    monkeypatch.setattr(platforms, "vlc_exe", lambda: str(quiet))
    monkeypatch.setattr(platforms, "desktop_env", lambda: (None, True))
    ours = targets.VlcTarget()
    try:
        assert ours.start(str(film), [str(film)], True, resume=20) == "playing"
        control = json.loads(control_file.read_text())
        assert control["port"] != squatter.port and squatter.asked == []
        forget()
        after = targets.VlcTarget()
        until = time.monotonic() + 10
        while after.status().get("pos", 0) < 20 and time.monotonic() < until:
            time.sleep(0.2)
        assert after.status()["pos"] >= 20 and after.status()["path"] == str(film)
        control_file.write_text(json.dumps({**control, "password": "vizgui"}))
        with pytest.raises(OSError):                             # the password of old
            vlc.vlc_req()
        logged = out.read_text(errors="replace") + caplog.text
        assert logged and control["password"] not in logged
    finally:
        squatter.close()
        if ours.proc:
            ours.proc.kill()
            ours.proc.wait(5)


def test_windows_asks_whether_the_program_still_runs(monkeypatch):
    import ctypes

    from vizgui.platforms import windows

    def k32(handle, wait=0):
        return mock.Mock(OpenProcess=mock.Mock(return_value=handle),
                         WaitForSingleObject=mock.Mock(return_value=wait), CloseHandle=mock.Mock())
    runs, ended = k32(7, 0x102), k32(7, 0)
    assert windows.still_listening(12, 9099, kernel32=runs) is True
    assert windows.still_listening(12, 9099, kernel32=ended) is False
    runs.CloseHandle.assert_called_once_with(7)
    for error, answer in ((87, False), (5, False), (8, None)):
        monkeypatch.setattr(ctypes, "get_last_error", lambda e=error: e, raising=False)
        assert windows.still_listening(12, 9099, kernel32=k32(None)) is answer
