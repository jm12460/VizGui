"""history.json is never lost to a damaged file or a failed save
(beta readiness P1-6). Everything runs in a temporary folder."""
import json
import os

import pytest

from vizgui import history

GOOD = {"/m/a.mkv": {"pos": 600, "dur": 3000, "title": "a", "ts": 1, "finished": False},
        "/m/b.mkv": {"pos": 900, "dur": 3000, "title": "b", "ts": 2, "finished": False}}


@pytest.fixture
def hist(tmp_path, monkeypatch):
    path = tmp_path / "history.json"
    monkeypatch.setattr(history, "HISTORY_PATH", str(path))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current_playback.json"))
    return path


def _kept(path):
    return sorted(path.parent.glob(path.name + ".damaged-*"))


def _leftovers(path):
    return [p for p in path.parent.iterdir() if p.name.endswith(".tmp")]


@pytest.mark.parametrize("damage", [
    json.dumps(GOOD)[:-7].encode(),          # truncated by a crash
    b"",                                      # empty file
    b"\xff\xfe not utf-8",                    # garbage bytes
    b"[1, 2, 3]",                             # valid JSON, wrong shape
], ids=["truncated", "empty", "binary", "not-an-object"])
def test_damaged_history_is_kept_aside_not_overwritten(hist, damage):
    hist.write_bytes(damage)
    history.record("/m/c.mkv", 120, 3000, "c")
    (kept,) = _kept(hist)
    assert kept.read_bytes() == damage                 # original bytes preserved
    # New history holds only what really happened since: nothing guessed back.
    assert list(json.loads(hist.read_text())) == ["/m/c.mkv"]


def test_reading_alone_also_keeps_the_damaged_file(hist):
    hist.write_bytes(b"{not json")
    assert history.load() == {} and history.resume_pos("/m/a.mkv") == 0
    (kept,) = _kept(hist)
    assert kept.read_bytes() == b"{not json"
    assert not hist.exists()                           # nothing invented in its place


def test_repeated_damage_never_overwrites_an_earlier_kept_copy(hist):
    for content in (b"first damage", b"second damage"):
        hist.write_bytes(content)
        history.load()
    assert sorted(p.read_bytes() for p in _kept(hist)) == [b"first damage", b"second damage"]


@pytest.mark.parametrize("action", [
    lambda: history.record("/m/c.mkv", 120, 3000, "c"),
    lambda: history.mark_finished("/m/a.mkv"),
    lambda: history.forget("/m/a.mkv"),
    lambda: history.clear(),
], ids=["record", "mark_finished", "forget", "clear"])
def test_unreadable_history_is_left_alone(hist, monkeypatch, action):
    hist.write_text(json.dumps(GOOD))
    real_open = open

    def deny(path, *a, **k):
        if os.fspath(path) == str(hist):
            raise PermissionError(13, "Permission denied", str(hist))
        return real_open(path, *a, **k)
    with monkeypatch.context() as m:
        m.setattr("builtins.open", deny)
        action()
    assert json.loads(hist.read_text()) == GOOD
    assert _kept(hist) == []


def test_save_interrupted_mid_write_keeps_the_previous_file(hist, monkeypatch):
    hist.write_text(json.dumps(GOOD))

    def crash(data, f, **kwargs):
        f.write('{"/m/c.mkv": {"pos"')               # partial output, then failure
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(history.json, "dump", crash)
        history.record("/m/c.mkv", 120, 3000, "c")
    assert json.loads(hist.read_text()) == GOOD
    assert _leftovers(hist) == []


def test_failed_rename_keeps_the_previous_file(hist, monkeypatch):
    hist.write_text(json.dumps(GOOD))

    def no_replace(src, dst):
        raise PermissionError(1, "Operation not permitted")
    with monkeypatch.context() as m:
        m.setattr(history.os, "replace", no_replace)
        history.record("/m/c.mkv", 120, 3000, "c")
    assert json.loads(hist.read_text()) == GOOD
    assert _leftovers(hist) == []


def test_data_is_flushed_to_disk_before_the_rename(hist, monkeypatch):
    events = []
    real_fsync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(history.os, "fsync", lambda fd: (events.append("fsync"), real_fsync(fd)))
    monkeypatch.setattr(history.os, "replace",
                        lambda a, b: (events.append("replace"), real_replace(a, b)))
    history.record("/m/a.mkv", 600, 3000, "a")
    assert events[:2] == ["fsync", "replace"]
    assert json.loads(hist.read_text())["/m/a.mkv"]["pos"] == 600


def test_normal_saves_still_round_trip(hist):
    history.record("/m/a.mkv", 600, 3000, "a")
    history.record("/m/b.mkv", 900, 3000, "b")
    history.forget("/m/a.mkv")
    assert list(history.load()) == ["/m/b.mkv"]
    assert _kept(hist) == [] and _leftovers(hist) == []


def test_current_cast_note_is_written_atomically(hist, monkeypatch):
    history.set_current("/m/a.mkv", "a")
    before = history.current()

    def crash(*a, **k):
        raise OSError(28, "No space left on device")
    with monkeypatch.context() as m:
        m.setattr(history.json, "dump", crash)
        history.set_current("/m/b.mkv", "b")
    assert history.current() == before


def test_diagnostics_mention_kept_damaged_history(hist):
    from vizgui import diagnostics
    assert diagnostics._history() == []
    hist.write_bytes(b"{broken")
    history.load()
    (line,) = diagnostics._history()
    assert line.startswith("- damaged watch history kept as: history.json.damaged-")
