"""Regressions from the Dec 10 hardware recovery matrix."""

import json
import os
import urllib.error
import urllib.request
from unittest import mock

import pytest

from vizgui import config, engine as E, server_identity, webremote
from vizgui.server import HeadlessController
from test_engine import CFG, _live_engine, make_engine


def _playing(e, path="/m/now.mkv"):
    e._now_path = path; e.now_title = os.path.basename(path)
    e._np_state = "PLAYING"; e._saw_playing = True
    e._playback_request = {"id": "r1", "state": "playing", "title": e.now_title,
                           "error": None, "error_code": None}


# ---- 1: an empty or unreadable file is refused before current playback stops ----

@pytest.mark.parametrize("make_bad", ["empty", "unreadable"])
def test_unplayable_file_is_refused_without_touching_current_show(tmp_path, make_bad):
    bad = tmp_path / "bad.mp4"
    if make_bad == "empty":
        bad.write_bytes(b"")
    else:
        bad.write_bytes(b"data")
        bad.chmod(0)
        if os.access(bad, os.R_OK):
            pytest.skip("running as a user that can read mode-000 files")
    e, _, statuses = make_engine()
    _playing(e)
    with mock.patch.object(E.history, "record") as record:
        assert e.cast(str(bad)) is False
    assert e.active.started is None
    record.assert_not_called()
    assert e._now_path == "/m/now.mkv"
    assert e._playback_request["state"] == "playing"
    assert e._message.startswith(("This file is empty", "This file can't be read"))
    assert statuses[-1] == e._message


def test_readable_and_non_local_paths_pass_the_check(tmp_path):
    good = tmp_path / "ok.mp4"
    good.write_bytes(b"\0\0\0\x18ftyp")
    assert E.unreadable_media(str(good)) is None
    assert E.unreadable_media(str(tmp_path / "missing.mp4")) is None
    assert E.unreadable_media("http://example.invalid/live") is None
    assert E.unreadable_media(str(tmp_path)) is None


def test_web_cast_of_empty_file_returns_the_friendly_reason(tmp_path):
    bad = tmp_path / "bad.mp4"
    bad.write_bytes(b"")
    e, _, _ = make_engine()
    e.target_index = 0
    cfg = {**CFG, "sources": [{"name": "Media", "path": str(tmp_path)}]}
    with mock.patch.object(E.config, "CFG", cfg), \
         mock.patch.object(webremote.config, "CFG", cfg):
        result = e.web_do("cast", {"path": str(bad)})
    assert result == {"ok": False, "error": E.unreadable_media(str(bad))}


# ---- 3: the playback request stops saying "playing" once playback ends ----

def test_early_stop_marks_request_interrupted_and_survives_idle_polls():
    e = _live_engine(pos=25)
    e._playback_request = {"id": "r1", "state": "playing", "title": "ep13.mkv",
                           "error": None, "error_code": None}
    with mock.patch.object(E.history, "record"), \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.history, "capture_interrupted", return_value=None):
        e._poll_done({"idle": True, "busy": False})
        e._poll_done({"idle": True, "busy": False})      # later polls clear _message
    request = e.web_status()["playback_request"]
    assert request["state"] == "interrupted"
    assert "stopped playback at 15:48, before the end" in request["error"]


def test_normal_end_and_stop_settle_the_request():
    e = _live_engine(pos=425)
    e.auto_next = False
    e._playback_request = {"id": "r1", "state": "playing", "title": "ep13.mkv",
                           "error": None, "error_code": None}
    with mock.patch.object(E.history, "record"), \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.history, "mark_finished"):
        e._poll_done({"idle": True, "busy": False})
    assert e._playback_request["state"] == "ended"

    e, _, _ = make_engine()
    _playing(e)
    e.active.stop = lambda: None
    with mock.patch.object(e, "_supports", return_value=True), \
         mock.patch.object(E.history, "record"), \
         mock.patch.object(E.history, "clear_current"), \
         mock.patch.object(E.history, "clear_interrupted"):
        e.stop()
    assert e._playback_request["state"] == "stopped"
    assert e._playback_request["error"] is None


def test_failed_request_is_not_overwritten_by_settling():
    e, _, _ = make_engine()
    e._playback_request = {"id": "r1", "state": "failed", "error": "boom"}
    e._settle_playback_request("stopped")
    assert e._playback_request == {"id": "r1", "state": "failed", "error": "boom"}


# ---- 4: requests that race a shutdown get 503, not a traceback ----

class StoppingController:
    def web_status(self, who=None):
        raise webremote.ServerStopping("Server is stopping")

    def web_history(self, who="main", sure=True):
        return []

    def web_dispatch(self, kind, payload):
        raise webremote.ServerStopping("Server is stopping")


@pytest.fixture
def stopping_server(tmp_path):
    with mock.patch.object(config, "CFG", {"web": {"token": "t"}, "sources": []}), \
         mock.patch.object(server_identity, "IDENTITY_PATH", str(tmp_path / "id.json")):
        httpd = webremote.start_web_server(StoppingController(), 0)
        try:
            yield f"http://127.0.0.1:{httpd.server_port}"
        finally:
            httpd.shutdown()
            httpd.server_close()


@pytest.mark.parametrize("path,payload", [("/api/status", None),
                                          ("/api/cmd", {"kind": "transport"})])
def test_stopping_server_answers_503(stopping_server, path, payload):
    headers = {"X-Viz-Token": "t"}
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode()
    req = urllib.request.Request(stopping_server + path, data=data, headers=headers)
    with pytest.raises(urllib.error.HTTPError) as err:
        urllib.request.urlopen(req, timeout=3)
    assert err.value.code == 503
    assert json.load(err.value)["error"].startswith("The server is restarting")


def test_headless_call_raises_server_stopping():
    srv = HeadlessController.__new__(HeadlessController)
    srv.stop_event = mock.Mock(is_set=lambda: True)
    with pytest.raises(webremote.ServerStopping):
        srv.call(lambda: None)
