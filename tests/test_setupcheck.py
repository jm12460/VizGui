"""Setup → Test connection."""
import socket
from unittest.mock import Mock

import pytest

from vizgui import setupcheck as S


@pytest.fixture
def listener():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(4)
    yield sock.getsockname()[1]
    sock.close()


@pytest.fixture
def closed_port():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def test_probe_tells_open_refused_and_down(listener, closed_port, monkeypatch):
    assert S._probe("127.0.0.1", listener) == "open"
    assert S._probe("127.0.0.1", closed_port) == "refused"
    monkeypatch.setattr(S.socket, "create_connection",
                        Mock(side_effect=socket.timeout("timed out")))
    assert S._probe("192.0.2.1", 8009) == "down"
    assert S._probe(None, 8009) == "down"


def test_cast_target_states(listener, closed_port):
    ok = S.check_target({"type": "cast", "name": "TV", "addr": "127.0.0.1",
                         "cast_port": str(listener)})
    assert ok[0] == S.OK
    refused = S.check_target({"type": "cast", "name": "TV", "addr": "127.0.0.1",
                              "cast_port": closed_port})
    assert refused[0] == S.FAIL and "isn't accepting Cast" in refused[2]


def test_cast_target_down_suggests_rescan(monkeypatch):
    monkeypatch.setattr(S, "_probe", lambda *a, **k: "down")
    status, name, detail = S.check_target({"type": "cast", "name": "Den", "addr": "10.9.9.9"})
    assert (status, name) == (S.FAIL, "Den") and "Scan again" in detail


def test_airplay_refused_still_means_the_tv_is_there(monkeypatch):
    monkeypatch.setattr(S, "_probe", lambda *a, **k: "refused")
    assert S.check_target({"type": "airplay", "name": "LG", "addr": "x"})[0] == S.OK


def test_vlc_and_unknown_targets(monkeypatch):
    monkeypatch.setattr(S.platforms, "has_vlc", lambda: False)
    assert S.check_target({"type": "vlc", "name": "VLC"})[0] == S.FAIL
    assert S.check_target({"type": "dlna", "name": "Box"})[0] == S.WARN


def test_folder_source_finds_videos_a_few_folders_down(tmp_path):
    season = tmp_path / "TV" / "Show" / "Season 1"
    season.mkdir(parents=True)
    (tmp_path / "notes.txt").write_text("x")
    assert S.check_source({"name": "Media", "path": str(tmp_path)})[0] == S.WARN
    (season / "ep1.MKV").write_bytes(b"x")
    status, name, detail = S.check_source({"name": "Media", "path": str(tmp_path)})
    assert (status, name, detail) == (S.OK, "Media", "Opens fine, and has videos.")


def test_empty_and_missing_folders(tmp_path):
    assert S.check_source({"name": "E", "path": str(tmp_path)})[0] == S.WARN
    missing = S.check_source({"name": "M", "path": str(tmp_path / "gone")})
    assert missing[0] == S.FAIL and "not found" in missing[2]


def test_hung_folder_times_out(monkeypatch, tmp_path):
    import threading
    gate = threading.Event()
    monkeypatch.setattr(S.os.path, "isdir", lambda p: gate.wait(5))
    monkeypatch.setattr(S, "FOLDER_TIMEOUT", 0.2)
    try:
        result = S.check_source({"name": "NAS", "path": str(tmp_path)})
    finally:
        gate.set()
    assert result[0] == S.FAIL and "isn't responding" in result[2]


def test_smb_source_connects_and_lists(monkeypatch, tmp_path):
    (tmp_path / "a.mkv").write_bytes(b"x")
    monkeypatch.setattr(S, "_probe", lambda *a, **k: "open")
    mount = Mock(return_value=str(tmp_path))
    monkeypatch.setattr(S.platforms, "mount_share", mount)
    source = {"name": "NAS", "kind": "smb",
              "smb": {"server": "nas", "share": "media", "user": "u", "password": "p"}}
    status, _, detail = S.check_source(source)
    assert status == S.OK and detail.startswith("Connected.")
    assert mount.call_args.kwargs == {"server": "nas", "share": "media", "user": "u",
                                      "domain": "", "password": "p", "guest": False,
                                      "timeout": S.SMB_TIMEOUT}


def test_smb_failures_never_echo_the_password(monkeypatch):
    monkeypatch.setattr(S, "_probe", lambda *a, **k: "open")
    monkeypatch.setattr(S.platforms, "mount_share",
                        Mock(side_effect=RuntimeError("access denied")))
    source = {"name": "NAS", "kind": "smb",
              "smb": {"server": "nas", "share": "media", "password": "hunter2"}}
    status, _, detail = S.check_source(source)
    assert status == S.FAIL and "access denied" in detail and "hunter2" not in detail
    monkeypatch.setattr(S, "_probe", lambda *a, **k: "down")
    assert "Can't reach nas" in S.check_source(source)[2]


def test_smartcast_remote_checked_only_when_paired(monkeypatch):
    monkeypatch.setattr(S, "_probe", lambda host, port, **k: "open" if port == "7345" else "down")
    assert S.check_tv_remote({"type": "cast", "addr": "1.2.3.4"}) is None
    paired = {"type": "cast", "name": "TV", "smartcast_host": "1.2.3.4:7345",
              "auth_token": "t"}
    assert S.check_tv_remote(paired)[0] == S.OK


def test_run_and_summary(monkeypatch, tmp_path):
    monkeypatch.setattr(S, "_probe", lambda *a, **k: "down")
    monkeypatch.setattr(S.platforms, "has_tool", lambda name, *a: name == "ffmpeg")
    results = S.run([{"name": "Media", "path": str(tmp_path)}],
                    [{"type": "cast", "name": "TV", "addr": "1.2.3.4"}])
    names = [r[1] for r in results]
    assert names == ["Media", "TV", "go-chromecast"]
    text = S.summary(results)
    assert text.startswith("2 problems found.") and "✗  TV:" in text
    assert S.summary([]).startswith("Nothing to test yet")
    assert S.summary([(S.OK, "A", "fine")]).startswith("Everything checks out.")
