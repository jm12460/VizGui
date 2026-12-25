"""Whose place in a file counts, and that a restart doesn't forget it
(vizgui/places.py). Synthetic files only."""
import json
import os
import stat

import pytest

from vizgui import history
from vizgui.places import FILE, Places

A, B = "/media/a.mkv", "/media/b.mkv"
DEN, VLC = {"type": "cast", "name": "Den TV", "addr": "192.0.2.1"}, {"type": "vlc", "name": "VLC"}


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    return tmp_path


STOPPED = {"path": A, "pos": 300, "writer": "server:x:1", "audio": 1, "sub": None}


def place(path=A):
    return (history.place(path) or {}).get("pos")


def test_only_the_last_one_to_start_it_may_move_it_back():
    p = Places()
    p.new_turn(A)
    old = p.writer
    assert p.record(A, 500, 1300, "A")
    p.new_turn(A)
    assert p.record(A, 100, 1300, "A")            # started over
    assert not p.record(A, 90, 1300, "A", old)
    assert place() == 100


def test_a_paused_player_that_repeats_itself_takes_nothing():
    p = Places()
    p.new_turn(A)
    old = p.writer
    p.record(A, 500, 1300, "A")
    p.new_turn(A)
    assert not p.record(A, 500, 1300, "A", old)   # further, but it hasn't moved
    p.record(A, 10, 1300, "A")                    # (too short to keep: no place at all now)
    assert not p.record(A, 500, 1300, "A", old)
    assert place() is None
    assert p.record(A, 512, 1300, "A", old)       # it does play on: its place counts
    assert place() == 512 and p.owner(A) == old


def test_a_jump_makes_it_the_place_that_counts():
    p = Places()
    p.new_turn(A)
    old = p.writer
    p.record(A, 900, 1300, "A")
    p.on(VLC)                                     # paused there since before that
    p.moved_by_hand(A, 400)
    assert p.owner(A) == p.writer != old
    assert p.moved_on(A, 400) is None and p.record(A, 400, 1300, "A")
    mine = p.writer
    p.moved_by_hand(A, 1000)                      # its own already
    assert p.writer == mine and place() == 400
    p.new_turn(A)                                 # started over elsewhere, while that's paused
    p.record(A, 50, 1300, "A")
    assert not p.record(A, 1001, 1300, "A", mine) and place() == 50


def test_a_restart_remembers_whose_place_it_is():
    p = Places()
    p.on(DEN)
    p.new_turn(A)
    old = p.writer
    p.record(A, 100, 1300, "A")
    p.new_turn(A)
    p.record(A, 700, 1300, "A")
    p.save()
    again = Places()
    again.on(DEN)
    assert again.writer == p.writer               # what still plays there is the same playback
    assert not again.record(A, 100, 1300, "A", old)
    assert again.record(A, 650, 1300, "A")        # rewound
    assert place() == 650
    again.new_turn(B)
    assert again.writer not in (p.writer, old)    # new names don't clash with the old ones


def test_after_a_restart_another_screen_isnt_taken_for_the_last_start():
    p = Places()
    p.on(DEN)
    p.new_turn(A)
    p.record(A, 700, 1300, "A")
    p.save()
    again = Places()
    again.on(VLC)                                 # paused in VLC since before that
    assert not again.record(A, 99, 1300, "A")
    assert place() == 700


def test_another_computers_starts_are_counted():
    p = Places()
    assert p.new_start("player:x", A, 1)
    assert not p.new_start("player:x", A, 1)
    assert p.new_start("player:x", A, 2)
    p.save()
    assert not Places().new_start("player:x", A, 2)      # still the same one
    assert p.new_start("file:" + A, A, None)             # an older VizGui doesn't count them
    assert not p.new_start("file:" + A, A, None)


def test_where_a_stopped_player_goes_on():
    p = Places()
    p.new_turn(A)
    mine = p.writer
    p.record(A, 300, 1300, "A")
    assert p.go_on_from(A, 300, mine) == 300
    p.new_turn(A)
    p.record(A, 600, 1300, "A")
    assert p.go_on_from(A, 300, mine) == 600
    p.record(A, 1290, 1300, "A")
    assert p.go_on_from(A, 300, mine) == 0        # watched to the end elsewhere
    assert p.go_on_from(A, 1290, p.writer) == 1290


def test_the_server_starts_on_the_screen_it_was_on():
    p = Places()
    assert p.last_on([DEN, VLC], [0, 1]) == 0
    p.on(DEN)
    p.on(VLC)
    assert Places().last_on([DEN, VLC], [0, 1]) == 1
    assert Places().last_on([VLC, DEN], [0, 1]) == 0     # wherever it is in the list by now
    assert Places().last_on([DEN, VLC], [0]) == 0        # VLC on the server was turned off


def test_a_cleared_history_leaves_no_trace(folder):
    p = Places()
    p.new_turn(A, ["computer"])
    p.new_start("player:x", B, 3)
    p.claim(B, "player:x:3")
    p.stopped = dict(STOPPED)
    p.forget(A)
    assert A not in (folder / FILE).read_text() and B in (folder / FILE).read_text()
    p.clear()
    assert "/media/" not in (folder / FILE).read_text()
    assert not p.new_start("player:x", B, 3)             # a paused one still isn't a new start


@pytest.mark.parametrize("damaged", ["", "{", "[]", "{}", '{"owners": 1}', "null",
                                     '{"owners": {}, "played_for": {}, "reached": {}, '
                                     '"starts": {"x": 1}, "writer": "w", "screen": null}',
                                     '{"owners": {}, "played_for": {}, "reached": {}, "starts": {}, '
                                     '"writer": "w", "screen": null, "stopped": {"path": 1}}'])
def test_a_damaged_file_is_done_without(folder, damaged):
    (folder / FILE).write_text(damaged)
    p = Places()
    p.new_turn(A)
    assert p.record(A, 100, 1300, "A")
    assert json.loads((folder / FILE).read_text())["owners"] == {os.path.normcase(A): p.writer}


def test_what_vlc_stopped_at_is_remembered():
    p = Places()
    p.stopped = dict(STOPPED, by=set())           # (who it played for isn't kept)
    p.save()
    assert Places().stopped == STOPPED
    p.clear()
    assert Places().stopped is None


def test_only_an_engine_that_owns_playback_keeps_it(folder):
    p = Places(keep=False)
    p.on(DEN)
    p.new_turn(A)
    p.save()
    assert not (folder / FILE).exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_its_as_private_as_the_history(folder):
    Places().new_turn(A)
    assert stat.S_IMODE((folder / FILE).stat().st_mode) == 0o600


def test_no_more_than_needed_is_kept():
    p = Places()
    for n in range(300):
        p.new_turn(f"/media/{n}.mkv")
        p.record(f"/media/{n}.mkv", 100, 1300, "x")
    assert len(p.owners) == len(p.reached) == 200 and p.owner("/media/299.mkv") == p.writer
