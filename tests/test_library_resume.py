"""A first library scan that is cut short (crash, NAS disconnect, app closed)
keeps what it found and carries on from there next time.

Field report: standalone client, ~15 TB on a NAS. The scan was only saved
when it finished, so every restart started again from nothing, with no sign
of progress.
"""
import json
import os

import pytest

from vizgui import library as L

REAL_WALK = L._videos_under
SHOWS = ["Andor", "Arcane", "Bluey", "Dark", "Expanse", "Fargo", "Girls", "Hacks"]


@pytest.fixture
def media(tmp_path):
    root = tmp_path / "media"
    for name in SHOWS:
        d = root / "TV" / name
        d.mkdir(parents=True)
        for e in (1, 2):
            (d / f"{name}.S01E0{e}.mkv").write_bytes(b"")
    (root / "Movies").mkdir()
    (root / "Movies" / "Arrival (2016).mkv").write_bytes(b"")
    (root / "TV" / "Loose.Show.S01E01.mkv").write_bytes(b"")
    return str(root)


class Clock:
    """Each reading is 100 s later, so every unit checkpoints and publishes."""
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 100
        return self.t


def make(media, cache, **kw):
    kw.setdefault("ticker", Clock())
    return L.Library(sources=lambda: [{"name": "NAS", "path": media}],
                     resolve=lambda s: s["path"], load_history=dict,
                     cache_path=str(cache), checkpoint_s=1, publish_s=1, **kw)


def walked(monkeypatch, fail_after=None):
    """Record which show folders get walked; optionally 'crash' after N."""
    seen = []
    real = REAL_WALK

    def spy(root, tick=None, nfos=None):
        if fail_after is not None and len(seen) >= fail_after:
            raise OSError("NAS went away")
        seen.append(os.path.basename(root))
        return real(root, tick, nfos)
    monkeypatch.setattr(L, "_videos_under", spy)
    return seen


def titles(overview):
    return sorted(s["title"] for s in overview["shows"] + overview["movies"])


def full_titles(media):
    shows, movies = L.scan_source(0, os.path.realpath(media))
    return sorted(i["title"] for i in list(shows.values()) + list(movies.values()))


def test_progress_is_saved_during_a_first_scan_and_survives_a_crash(media, tmp_path, monkeypatch):
    cache = tmp_path / "scan.json"
    walked(monkeypatch, fail_after=5)
    with pytest.raises(OSError):
        make(media, cache).overview()
    saved = json.loads(cache.read_text())
    assert saved["complete"] is False
    done = saved["partial"]["0"]["done"]
    assert len([u for u in done if u.startswith("TV" + os.sep) and not u.endswith(".mkv")]) >= 4
    assert not list(tmp_path.glob(".scan-*")), "no half-written temp files left"


def test_restart_shows_saved_part_at_once_and_resumes_where_it_stopped(media, tmp_path, monkeypatch):
    cache = tmp_path / "scan.json"
    walked(monkeypatch, fail_after=5)
    with pytest.raises(OSError):
        make(media, cache).overview()
    seen = walked(monkeypatch)
    jobs = []
    lib = make(media, cache, spawn=jobs.append)
    first = lib.overview()
    assert first["scanning"] is True and len(jobs) == 1
    assert 4 <= len(first["shows"]) < len(SHOWS), "the saved part shows straight away"
    jobs.pop()()
    assert seen and set(seen).isdisjoint({"Andor", "Arcane", "Bluey", "Dark"}), \
        "finished folders are not walked again"
    done = lib.overview()
    assert done["scanning"] is False and titles(done) == full_titles(media)
    assert json.loads(cache.read_text())["complete"] is True


def test_damaged_entries_are_dropped_and_their_folders_rescanned(media, tmp_path, monkeypatch):
    cache = tmp_path / "scan.json"
    walked(monkeypatch, fail_after=6)
    with pytest.raises(OSError):
        make(media, cache).overview()
    saved = json.loads(cache.read_text())
    state = saved["partial"]["0"]
    broken = next(k for k, v in state["shows"].items() if v["title"] == "Arcane")
    state["shows"][broken]["episodes"] = "garbage"       # a damaged entry
    state["done"]["not/a/real/unit"] = {"keys": ["0000000000000000"]}
    cache.write_text(json.dumps(saved))
    seen = walked(monkeypatch)
    jobs = []
    lib = make(media, cache, spawn=jobs.append)
    assert "Arcane" not in titles(lib.overview()), "damaged entry is not shown"
    jobs.pop()()
    assert "Arcane" in seen and "Andor" not in seen
    assert titles(lib.overview()) == full_titles(media)


def test_unreadable_save_is_set_aside_and_scanned_again(media, tmp_path):
    cache = tmp_path / "scan.json"
    cache.write_text('{"v": 2, "items": {')               # cut off mid-write
    lib = make(media, cache)
    assert titles(lib.overview()) == full_titles(media)
    assert (tmp_path / "scan.json.damaged").read_text() == '{"v": 2, "items": {'
    assert json.loads(cache.read_text())["complete"] is True


def test_saved_progress_is_ignored_when_sources_change(media, tmp_path, monkeypatch):
    cache = tmp_path / "scan.json"
    walked(monkeypatch, fail_after=5)
    with pytest.raises(OSError):
        make(media, cache).overview()
    seen = walked(monkeypatch)
    lib = L.Library(sources=lambda: [{"name": "Renamed", "path": media}],
                    resolve=lambda s: s["path"], load_history=dict, cache_path=str(cache))
    assert titles(lib.overview()) == full_titles(media)
    assert "Andor" in seen, "a different source list starts over"


def test_old_finished_saves_still_load(media, tmp_path):
    cache = tmp_path / "scan.json"
    sources = [{"name": "NAS", "path": media}]
    shows, movies = L.scan_source(0, os.path.realpath(media))
    cache.write_text(json.dumps({"v": 1, "sig": L._cache_signature(sources),
                                 "items": {**shows, **movies}, "errors": []}))
    jobs = []
    lib = make(media, cache, spawn=jobs.append)
    assert titles(lib.overview()) == full_titles(media)


def test_interrupted_rescan_keeps_the_finished_save(media, tmp_path, monkeypatch):
    cache = tmp_path / "scan.json"
    jobs = []
    lib = make(media, cache, spawn=jobs.append)
    lib.overview()                                       # first scan, finished
    before = cache.read_text()
    expected = full_titles(media)
    walked(monkeypatch, fail_after=2)
    lib.overview(refresh=True)
    jobs.pop()()                                         # logs and gives up
    assert cache.read_text() == before, "a cut-short rescan never replaces a finished one"
    assert titles(lib.overview()) == expected


def test_first_scan_in_background_shows_titles_as_found(media, tmp_path, monkeypatch):
    cache = tmp_path / "scan.json"
    jobs = []
    lib = make(media, cache, spawn=jobs.append, background_first=True)
    o = lib.overview()
    assert o["scanning"] is True and o["shows"] == [] and len(jobs) == 1
    midway = []
    real = REAL_WALK

    def peek(root, tick=None, nfos=None):
        if os.path.basename(root) == "Expanse":
            midway.append(lib.overview())
        return real(root, tick, nfos)
    monkeypatch.setattr(L, "_videos_under", peek)
    jobs.pop()()
    seen = midway[0]
    assert seen["scanning"] is True and 3 <= len(seen["shows"]) < len(SHOWS)
    assert seen["progress"]["name"] == "NAS" and seen["progress"]["found"] >= 3
    assert lib.overview()["scanning"] is False


def test_a_source_that_stops_answering_is_reported(media, tmp_path):
    now = [0.0]
    jobs = []
    lib = make(media, tmp_path / "scan.json", spawn=jobs.append, background_first=True,
               ticker=lambda: now[0], stall_s=60)
    lib.overview()                                       # scan started, then silence
    now[0] = 30
    assert "stalled" not in lib.overview()
    now[0] = 150
    o = lib.overview()
    assert o["scanning"] is True and o["stalled"] == 150


def test_scan_note_text():
    from vizgui.ui.library import scan_note
    assert scan_note({"scanning": False}) == ""
    assert scan_note({"scanning": True, "progress": {"name": "NAS", "found": 1240}}) == \
        "Scanning NAS… 1,240 shows and movies so far"
    assert scan_note({"scanning": True, "stalled": 130, "progress": {"name": "NAS"}}).startswith(
        "NAS isn't responding (nothing for 2 min)")


def test_empty_state_waits_for_a_first_scan(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from vizgui.ui import library as ui_library
    app = QApplication.instance() or QApplication([])
    answer = {"ok": True, "continue": [], "shows": [], "movies": [], "errors": [],
              "sources": [{"i": 0, "name": "NAS"}], "scanning": True,
              "progress": {"name": "NAS", "found": 0}}

    class Provider:
        def overview(self, refresh=False):
            return dict(answer)
    monkeypatch.setattr(ui_library, "run_async", lambda fn, done: done(fn()))
    monkeypatch.setattr(ui_library.QTimer, "singleShot", lambda *a: None)
    view = ui_library.LibraryView(Provider())
    view.load()
    assert view.empty.isHidden(), "not 'No videos found' while still scanning"
    assert view.msg.text() == "Scanning NAS… 0 shows and movies so far"
    answer.update(scanning=False); answer.pop("progress")
    view.load()
    assert not view.empty.isHidden()
    view.deleteLater(); app.processEvents()


def test_temp_files_from_a_killed_save_are_cleaned_up(media, tmp_path):
    old = tmp_path / ".scan-killed"
    old.write_text("{half")
    os.utime(old, (1, 1))
    fresh = tmp_path / ".scan-inflight"
    fresh.write_text("{")                     # another save still writing: kept
    make(media, tmp_path / "scan.json").overview()
    assert not old.exists() and fresh.exists()
