"""A large library loads quickly and Rescan never blocks it (field report:
standalone client, ~15 TB on a NAS, Rescan greyed out and slow restarts).

Cause: every library load asked for each item's display title, and each
lookup re-read and re-parsed the whole artwork meta.json. 4,000 items took
21 s per load here; the desktop reloads every 60 s and every 3 s while
rescanning, disabling Rescan each time.
"""
import json
import os

import pytest

from vizgui import artwork
from vizgui import library as L


@pytest.fixture
def meta_file(tmp_path, monkeypatch):
    path = tmp_path / "meta.json"
    monkeypatch.setattr(artwork, "ART_DIR", str(tmp_path))
    monkeypatch.setattr(artwork, "META_PATH", str(path))
    entries = {f"{i:016x}": {"name": f"TMDB {i}", "overview": "x" * 300} for i in range(2000)}
    path.write_text(json.dumps(entries))
    parses = []
    real = json.load
    monkeypatch.setattr(artwork.json, "load", lambda f: parses.append(1) or real(f))
    return path, parses


def test_titles_for_a_whole_library_parse_meta_once(meta_file):
    _, parses = meta_file
    titles = [artwork.display_title({"key": f"{i:016x}", "title": "parsed"}) for i in range(2000)]
    assert titles[5] == "TMDB 5"
    assert len(parses) == 1                    # was 2000


def test_meta_changes_are_seen_straight_away(meta_file):
    _, parses = meta_file
    key = f"{7:016x}"
    assert artwork.meta(key)["name"] == "TMDB 7"
    artwork._save_meta_entry(key, {"name": "Renamed"})
    assert artwork.display_title({"key": key, "title": "parsed"}) == "Renamed"
    artwork.forget(key)
    assert artwork.meta(key) == {}
    assert artwork.meta(f"{8:016x}")["name"] == "TMDB 8"


def test_readers_cannot_change_the_cached_copy(meta_file):
    key = f"{3:016x}"
    d = artwork._load_meta()
    d[key] = {"name": "not saved"}
    assert artwork.meta(key)["name"] == "TMDB 3"


def test_missing_or_damaged_meta_is_empty(meta_file):
    path, _ = meta_file
    path.write_text("{not json")
    os.utime(path, ns=(1, 1))
    assert artwork.meta(f"{1:016x}") == {}
    path.unlink()
    assert artwork.meta(f"{1:016x}") == {}


@pytest.fixture
def media(tmp_path):
    root = tmp_path / "media"
    (root / "Show").mkdir(parents=True)
    (root / "Show" / "Show.S01E01.mkv").write_bytes(b"")
    return str(root)


def test_rescan_with_a_library_loaded_runs_in_the_background(media):
    calls, jobs = [], []
    lib = L.Library(sources=lambda: [{"path": media}],
                    resolve=lambda s: calls.append(1) or s["path"],
                    load_history=dict, spawn=jobs.append)
    lib.overview()
    assert len(calls) == 1
    o = lib.overview(refresh=True)
    assert o["shows"] and o["scanning"] is True and len(calls) == 1
    lib.overview(refresh=True)                 # clicked again while it runs
    assert len(jobs) == 1, "one rescan at a time"
    jobs.pop()()
    assert len(calls) == 2 and lib.overview()["scanning"] is False


def test_first_scan_still_waits_for_results(media):
    jobs = []
    lib = L.Library(sources=lambda: [{"path": media}], resolve=lambda s: s["path"],
                    load_history=dict, spawn=jobs.append)
    assert lib.overview(refresh=True)["shows"] and not jobs


def test_rescan_button_explains_a_running_scan(monkeypatch):
    from PySide6.QtWidgets import QApplication
    from vizgui.ui import library as ui_library
    app = QApplication.instance() or QApplication([])
    answer = {"ok": True, "continue": [], "shows": [], "movies": [], "errors": [],
              "scanning": True}

    class Provider:
        def overview(self, refresh=False):
            return dict(answer)

    monkeypatch.setattr(ui_library, "run_async", lambda fn, done: done(fn()))
    monkeypatch.setattr(ui_library.QTimer, "singleShot", lambda ms, fn: None)
    view = ui_library.LibraryView(Provider())
    view.load()
    assert view.b_rescan.text() == "⟳ Scanning…" and not view.b_rescan.isEnabled()
    assert "keep browsing" in view.b_rescan.toolTip()
    answer["scanning"] = False
    view.load()
    assert view.b_rescan.text() == "⟳ Rescan" and view.b_rescan.isEnabled()
    view.deleteLater(); app.processEvents()
