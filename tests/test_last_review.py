"""What the last review before 0.11 found (28 December). Each test says what
should happen; the number is the finding's."""
import json
import threading
import time

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtTest import QTest

from vizgui import access, config, devices, engine as E, history
from vizgui.playback.targets import VlcTarget
from vizgui.qmlbridge.keybinds import KeybindsModel
from test_access import home  # noqa: F401
from test_changed_meanwhile import Alone, remove
from test_keybinds import PLAYING, click, find, model, press, window  # noqa: F401
from test_local_vlc import player
from test_places_kept import STOPPED, careful, kept, offline, sent, stopped_at, tell, vlc  # noqa: F401
from test_qml_interface import _items, interface, settle  # noqa: F401
from test_screens import BED, DEN, VLC, Server, episodes, place  # noqa: F401
from test_stop_and_next import EP, NEXT, OPENING, at, qapp, tv  # noqa: F401

HERS, HIS = "main", "b0b"
OPEN_VLC = dict(VLC, people="everyone")


def sent_on(home, episodes, saved=300, now=345):  # noqa: F811
    """She has an episode on her own Bedroom TV, saved at ``saved`` and at
    ``now`` by this moment; then she picks the Den TV."""
    config.CFG["targets"] = [DEN, dict(BED, people=HERS), OPEN_VLC]
    home.ask("ann", "target", index=0); home.ask("ann", "cast", path=episodes[0])
    home.s.tv(0).plays(episodes[0], saved); home.s.poll()
    home.ask("ann", "target", index=1)
    assert home.ask("ann", "cast", path=episodes[0], resume=saved, move_from=0)["ok"]
    bed = home.s.screens.on(1)
    home.s.tv(1).plays(episodes[0], saved); home.s.poll()
    home.ask("ann", "target", index=2)                           # (it's saved then)
    home.s.tv(1).plays(episodes[0], now); bed._last_save = time.time(); home.s.poll()
    assert place(episodes[0]) == saved and bed._reported_position() == now
    home.s.said.clear()


# ── who gets to what ──────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["cast", "take"])
def test_1_an_old_offer_doesnt_reach_a_private_tv(home, episodes, how):  # noqa: F811
    sent_on(home, episodes)
    if how == "cast":
        home.ask("tablet", "cast", says=HERS, path=episodes[0], resume=290, move_from=0)
        assert all(s[3] <= 300 for s in home.s.told("start"))
    else:
        answers = []
        home.s.screens.of(HERS).take_left({"path": episodes[0], "index": 0, "who": HERS, "sure": False}, answers.append)
        home.s.settle()
        assert "345" not in json.dumps(answers)
    assert not home.s.told("stop_left") and home.s.screens.on(1)._now_path == episodes[0]


def test_1_her_own_phone_still_does(home, episodes):  # noqa: F811
    sent_on(home, episodes)
    assert home.ask("ann", "cast", path=episodes[0], resume=290, move_from=0)["ok"]
    assert home.s.told("stop_left") and home.s.told("start")[-1][3] == 345


def test_2_a_private_vlc_that_was_the_last_screen(episodes):  # noqa: F811
    config.CFG["targets"] = [dict(VLC, people=HERS)]
    s = Alone()
    s.play(0, episodes[0]); s.server_vlc.plays(episodes[0], 450); s.poll()
    config.CFG["targets"] = []
    s.engine.init_target(); s.settle(); s.poll(); s.poll()
    seen = s.seen(HIS)
    assert "S01E01" not in json.dumps(seen) and not seen["screens"] and seen["target_index"] == -1
    s.said.clear()
    s.do("transport", action="stop", who=HIS); s.do("transport", action="playpause", who=HERS)
    assert not [w for w in s.said if w[0] == "VLC" and w[1] != "status"] and place(episodes[0]) == 450


def test_3_a_number_isnt_the_tv_it_was(episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, dict(BED, people=HERS), OPEN_VLC]
    s = Alone()
    s.play(1, episodes[0]); s.cast.plays(episodes[0], 456); s.poll()
    s.do("target", index=2)
    config.CFG["targets"] = config.CFG["targets"][1:]            # the Bedroom TV is 0 now, and VLC is 1
    s.engine.init_target(); s.settle(); s.said.clear()
    s.do("cast", path=episodes[0], resume=20, move_from=1, who=HIS, index=1)
    assert not s.told("stop_left") and all(w[3] < 456 for w in s.told("start"))


def test_3_its_followed_again_at_its_new_number(episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, BED, OPEN_VLC]
    s = Alone()
    s.play(1, episodes[0]); s.cast.plays(episodes[0], 456); s.poll()
    s.do("target", index=2)
    config.CFG["targets"] = config.CFG["targets"][1:]
    s.engine.init_target(); s.settle()
    s.do("target", index=0); s.poll()
    assert s.engine._now_path == episodes[0] and s.engine._reported_position() == 456


@pytest.mark.parametrize("after", [[BED, OPEN_VLC], [OPEN_VLC], []])
def test_4_a_status_while_settings_are_being_saved(episodes, after):  # noqa: F811
    config.CFG["targets"] = [dict(DEN, people=HERS), BED, OPEN_VLC]
    s = Alone()
    s.play(0, episodes[0]); s.cast.plays(episodes[0], 456); s.poll()
    before = config.CFG["targets"]
    config.CFG["targets"] = after                                # and the engine isn't told yet
    seen = s.seen(HIS)
    assert "S01E01" not in json.dumps(seen) and "456" not in json.dumps(seen) and seen["target_index"] == -1
    config.CFG["targets"] = before                               # it couldn't be saved
    assert s.seen(HERS)["now"]["pos"] == 456 and s.seen(HERS)["target_index"] == 0


def test_4_the_screen_changes_while_a_status_is_made(episodes, monkeypatch):  # noqa: F811
    s = Alone()
    s.play(0, episodes[0]); s.cast.plays(episodes[0], 456); s.poll()
    real, times = s.engine._status_now, []

    def slowly(who):
        status = real(who)
        if not times:
            s.do("target", index=1)
        times.append(1)
        return status
    monkeypatch.setattr(s.engine, "_status_now", slowly)
    assert s.engine.web_status(HERS)["target_index"] == 1 and len(times) == 2


def test_5_resume_uses_what_that_device_gets_to_see(home, episodes):  # noqa: F811
    sent_on(home, episodes, 345, 390)
    assert home.ask("tablet", "cast", says=HERS, path=episodes[0], saved=True, index=0)["ok"]
    assert home.s.told("start")[-1][3] == 345


@pytest.mark.parametrize("change", ["private", "given away"])
def test_6_a_move_knows_which_device_asked(home, episodes, change):  # noqa: F811
    config.CFG["targets"] = [DEN, BED, OPEN_VLC]
    home.ask("ann", "target", index=0); home.ask("ann", "cast", path=episodes[0])
    home.s.tv(0).plays(episodes[0], 300); home.s.poll()
    home.ask("ann", "target", index=1); home.s.said.clear()
    who = [True]
    home.s.do("cast", settle=False, path=episodes[0], resume=300, move_from=0, who=HERS,
              sure=change != "private", still=lambda: who[0])
    if change == "private":
        config.CFG["targets"][1] = dict(BED, people=HERS)
    else:
        who[0] = False
    home.s.settle()
    assert not home.s.told("start")


def test_7_the_next_screen_doesnt_say_what_the_last_one_was_asked(episodes):  # noqa: F811
    config.CFG["targets"] = [dict(DEN, people=HERS), BED]
    s = Alone()
    s.play(0, episodes[0], 456); s.poll()
    s.engine._playback_request["learned_profile"] = "hevc-4k"
    s.engine._interrupted_playback = {"id": "x1", "path": episodes[0], "pos": 456, "title": "S01E01", "who": HERS}
    s.do("target", settle=False, index=1)
    s.cast.says = dict(STOPPED); s.settle()                      # (the other TV plays nothing)
    request = s.seen(HIS)["playback_request"]
    assert not request["title"] and not request["requested_position"] and "S01E01" not in json.dumps(s.seen(HIS))
    assert "learned_profile" not in s.engine._playback_request
    assert s.engine._interrupted_playback is None


# ── places ────────────────────────────────────────────────────────────────

def test_8_a_late_place_doesnt_bring_back_what_was_removed(tv, monkeypatch):  # noqa: F811
    e, *_ = tv
    tell(e, monkeypatch, 200)
    history.forget(EP); e.places.forget(EP)
    assert tell(e, monkeypatch, 640, seq=5, late=40) == {"ok": True, "stale": True} and kept() == 0


def test_9_an_older_place_that_came_late_doesnt_replace_a_newer_one(tv, monkeypatch):  # noqa: F811
    e, *_ = tv
    tell(e, monkeypatch, 200)
    e._remote_player("progress", dict(path=NEXT, pos=30, dur=1000, player="laptop", session=2, seq=9))
    assert tell(e, monkeypatch, 700, seq=7, late=10) == {"ok": True}
    assert tell(e, monkeypatch, 640, seq=5, late=90) == {"ok": True, "stale": True}
    assert tell(e, monkeypatch, 700, seq=7, late=12) == {"ok": True, "stale": True} and kept() == 700


@pytest.mark.parametrize("more", [{}, {"late": 40}])
def test_10_a_removed_persons_place_isnt_someone_elses(home, episodes, more):  # noqa: F811
    p = dict(path=episodes[2], dur=1300, player="laptop", title="x")
    home.ask("tablet", "progress", says=HIS, pos=100, seq=1, session=1, playing=True, **p)
    assert place(episodes[2], HIS) == 100
    home.ask("ann", "profile_remove", id=HIS)
    for device in ("tablet", "ann"):
        assert home.ask(device, "progress", says=HIS, pos=700, seq=5, session=1 if more else 2,
                        playing=not more, **p, **more)["ok"]
    assert place(episodes[2]) is None
    home.ask("app", "progress", pos=200, seq=6, session=3, playing=True, **p)               # (an older app says no name)
    assert place(episodes[2]) == 200


def test_11_another_soundtrack_is_still_for_whoever_watches():
    p, client, v, _ = player()
    p.play(EP, who=HERS)
    v.state = at(100); p.poll()
    p.tracks = {"audio": [{"label": "One"}, {"label": "Two"}], "subs": []}
    client.profile = HIS                                             # someone else sits there now
    p.select_audio(1)
    v.state = at(120); p.poll()
    assert {c.get("who") for c in sent(client)} == {HERS}


def test_12_play_in_vlc_itself_after_a_rewind(vlc):  # noqa: F811
    e, v, poll = vlc
    stopped_at(vlc, 120, 600)
    poll(at(602))
    assert v.calls == [("seek_to", 120)] and e.playback_position() == 120 and kept() == 120
    poll(at(603))                                                # (it hasn't yet)
    assert e.playback_position() == 120
    poll(at(121), at(140))
    assert e.playback_position() == 140 and v.calls == [("seek_to", 120)]


def test_13_the_retry_timer_is_the_windows():
    p, client, v, now = player()
    p._run = careful
    p.play(EP); v.state = at(100); p.poll()
    offline(client)
    seen, waiting = [], []
    real = p._heard
    p._heard = lambda report, result: (seen.append(threading.current_thread()), real(report, result))

    def later(fn, done=None):                                    # as run_async: only `done` is in the window's thread
        out = []
        t = threading.Thread(target=lambda: careful(fn, out.append)); t.start(); t.join()
        waiting.append((done, out[0]))
    p._run = later
    p.play(EP, saved=True)                                       # (the place goes first then, in the worker)
    for done, result in waiting:
        done(result)
    assert seen and set(seen) == {threading.current_thread()} and p._again.isActive()


def engine_that_waits(vlc):  # noqa: F811
    e, v, poll = vlc
    jobs = []
    e._run = lambda fn, done=None: jobs.append((fn, done))

    def work():
        while jobs:
            fn, done = jobs.pop(0)
            result = fn()
            if done:
                done(result)
    return e, v, jobs, work


def test_14_going_on_in_vlc_doesnt_move_the_next_video(vlc):  # noqa: F811
    stopped_at(vlc)
    e, v, jobs, work = engine_that_waits(vlc)
    v.state = dict(at(302), path=EP)
    e.poll_cast()
    fn, done = jobs.pop(0); done(fn())                           # VLC's answer
    assert jobs and e.playback_position() == 700
    e._launch_generation += 1                                    # another one is started before it's moved on
    work()
    assert ("seek_to", 700) not in v.calls


@pytest.mark.parametrize("meant", [True, False])
def test_14_pausing_what_opened_late_stops_once_something_else_is_asked(meant):
    from vizgui.playback.targets import pause_opening, seek_opened

    class Player:
        said = []

        def pause_only(self):
            self.said.append("pause")

        def seek_to(self, pos):
            self.said.append(pos)

        def status(self):
            return {"idle": False, "state": "PAUSED", "path": EP}
    p = Player(); p.said = []
    pause_opening(p, now=lambda: meant); seek_opened(p, EP, 5, lambda: meant); seek_opened(p, NEXT, 9, lambda: True)
    assert p.said == (["pause", 5] if meant else [])


def test_15_picking_a_shared_vlc_leaves_what_someone_else_paused(episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, BED, OPEN_VLC]
    s = Alone()
    s.play(2, episodes[0]); s.server_vlc.plays(episodes[0], 300); s.poll()
    s.do("target", index=0); s.said.clear()
    his = {"path": episodes[0], "pos": 120, "player": "laptop"}
    s.do("target", index=2, who=HIS, left=his)
    assert not s.told("seek_to") and s.server_vlc.says["pos"] == 300


# ── the right video, the right screen ─────────────────────────────────────

@pytest.mark.parametrize("wrong", [{"path": 1}, {"screen": "cast " + BED["addr"]}])
def test_16_a_jump_is_for_what_plays_there(episodes, wrong):  # noqa: F811
    s = Server()
    s.play(0, episodes[0]); s.tv(0).plays(episodes[0], 300); s.poll(); s.said.clear()
    right = {"path": episodes[0], "screen": "cast " + DEN["addr"]}
    s.do("jump", secs=700, **{**right, **{k: episodes[v] if k == "path" else v for k, v in wrong.items()}})
    assert not s.told("seek_to")
    s.do("jump", secs=700, **right); s.do("jump", secs=710)       # (older apps don't say)
    assert [w[2] for w in s.told("seek_to")] == [700, 710]


def test_16_a_jump_that_waits_isnt_for_the_next_screen(episodes):  # noqa: F811
    s = Alone()
    s.play(0, episodes[0]); s.cast.plays(episodes[0], 300); s.poll(); s.said.clear()
    s.do("jump", settle=False, secs=700)
    s.do("target", index=2)
    assert not s.told("seek_to")


def test_16_the_arrows_stop_where_something_newer_was_asked(window):  # noqa: F811
    ui, root, hit = window
    QTest.keyClick(root, Qt.Key_Right)
    ui.playback.seekTo(0.5); settle(80)
    assert [p["secs"] for _, p in ui.backend.sent] == [650]
    ui.backend.sent.clear()
    QTest.keyClick(root, Qt.Key_Right); ui.playback.transport("next"); settle(80)
    assert ui.backend.sent == [("transport", {"action": "next"})]
    ui.backend.sent.clear()
    ui.backend._set_status(dict(ui.backend.status, playback_request={"id": "a", "state": "playing"}))
    QTest.keyClick(root, Qt.Key_Right)
    ui.backend._set_status(dict(ui.backend.status, playback_request={"id": "b", "state": "playing"}))      # played again
    settle(80)
    assert ui.backend.sent == []


def test_17_a_start_goes_on_when_a_screen_before_it_is_removed(episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, BED, OPEN_VLC]
    s = Alone()
    s.do("target", index=1); s.do("cast", settle=False, path=episodes[0])
    config.CFG["targets"] = config.CFG["targets"][1:]
    s.engine.init_target(); s.settle(); s.poll()
    assert s.told("start") and s.engine._now_path == episodes[0] and not s.engine._casting
    assert s.engine.web_status(HERS)["now"]["state"] == "PLAYING"


def test_18_a_file_that_cant_be_read_changes_nothing(episodes):  # noqa: F811
    s = Alone()
    s.play(2, episodes[0]); s.server_vlc.plays(episodes[0], 300); s.poll(); s.said.clear()
    open(episodes[1], "w").close()
    answer = s.do("cast", index=0, path=episodes[1])
    assert not answer["ok"] and "empty" in answer["error"]
    assert s.engine.target_index == 2 and not s.told("pause") and s.server_vlc.says["state"] == "PLAYING"


def test_19_a_vlc_opened_by_hand_has_its_own_menus():
    v = VlcTarget()
    assert v.capabilities.subtitle_selection and v.capabilities.audio_selection
    v.mode = "mpris"
    assert not v.capabilities.subtitle_selection and not v.capabilities.audio_selection and v.capabilities.pause
    v.mode = "http"
    assert v.capabilities == VlcTarget.capabilities


def test_20_an_older_apps_stop_is_for_its_own_persons_video(episodes):  # noqa: F811
    s = Server()
    s.play(0, episodes[0], who=HIS); s.tv(0).plays(episodes[0], 50); s.poll(); s.do("target", index=0)
    s.said.clear()
    s.do("transport", action="stop", path=episodes[0])
    assert not s.told("stop") and s.screens.on(0)._now_path == episodes[0]
    s.do("transport", action="stop", path=episodes[0], who=HIS)
    assert s.told("stop")


def test_21_what_the_server_missed_comes_before_the_next_video():
    p, client, v, now = player()
    p._run = careful
    p.play(EP); v.state = at(100); p.poll()
    back = offline(client)
    now[0] += 60; v.state = at(160); p.poll(); p.play(NEXT)
    assert p._unsent
    back(); count = len(sent(client))
    p.play("/media/e03.mkv")
    after = sent(client)[count:]
    assert after[0]["path"] == EP and after[0]["pos"] == 160 and "late" in after[0] and not p._unsent


# ── the window ────────────────────────────────────────────────────────────

def test_22_the_tab_key_goes_through_the_remotes_buttons(window):  # noqa: F811
    ui, root, hit = window
    remote = next(o for o in _items(root) if o.objectName() == "remotePanel" and o.property("visible"))
    up = next(o for o in _items(remote) if o.property("tip") == "Up")
    up.forceActiveFocus(Qt.TabFocusReason); settle()
    assert root.property("tabbed") and not root.property("remoteHasKeys")
    assert hit(Qt.Key_Return) == [("key", {"cmd": "up"})] and hit(Qt.Key_Space) == [("key", {"cmd": "up"})]
    assert hit(Qt.Key_Down) == []
    hit(Qt.Key_Tab)
    assert root.property("tabbed") and root.property("activeFocusItem") is not up


def test_23_a_tooltip_isnt_a_menu(window):  # noqa: F811
    ui, root, hit = window
    stop = next(o for o in _items(root) if o.property("tip") == "Stop" and o.property("visible"))
    from PySide6.QtCore import QPoint, QPointF
    mid = stop.mapToScene(QPointF(stop.width() / 2, stop.height() / 2))
    QTest.mouseMove(root, QPoint(int(mid.x()), int(mid.y()))); settle(1200)
    assert find(root, "keysHelp") and not root.property("menuOpen")
    assert hit(Qt.Key_Space) == [("transport", {"action": "playpause"})]


def test_23_every_menu_has_the_keys():
    import pathlib
    import re
    qml = pathlib.Path(E.__file__).parent / "qml"
    for file in qml.glob("*.qml"):
        text = file.read_text()
        for found in re.finditer(r"\bPopup \{(.{0,700})", text, re.S):
            if "id: remotePopup" not in found[1]:
                assert "focus: true" in found[1], (file.name, found[1][:80])


def test_24_back_on_another_key(window):  # noqa: F811
    ui, root, hit = window
    press(ui.keys, "leave", Qt.Key_B); settle()
    hit(Qt.Key_F, Qt.ControlModifier)
    field = next(o for o in _items(root) if o.property("cursorPosition") is not None and o.property("visible"))
    field.forceActiveFocus(); settle()
    assert root.property("typing")
    hit(Qt.Key_B)
    assert root.property("typing") and "b" in field.property("text")
    for _ in range(3):
        if root.property("typing"):
            hit(Qt.Key_Escape)
    assert not root.property("typing")
    hit(Qt.Key_O, Qt.ControlModifier)
    assert root.property("page") == "files"
    hit(Qt.Key_Escape)
    assert root.property("page") == "files"
    hit(Qt.Key_B)
    assert root.property("page") != "files"


def test_25_two_windows_dont_give_one_key_to_two_things(tmp_path):
    def opened():
        return KeybindsModel(QSettings(str(tmp_path / "keys.ini"), QSettings.IniFormat))
    one, two = opened(), opened()
    press(one, "next", Qt.Key_J); press(two, "stop", Qt.Key_J)
    for m in (two, opened()):
        assert m.keys()["stop"] == "J" and m.keys()["next"] == "" and [s["id"] for s in m.sequences if s["sequence"] == "J"] == ["stop"]
    press(one, "play", Qt.Key_K)
    assert opened().keys()["stop"] == "J" and opened().keys()["play"] == "K"


def test_25_a_key_saved_twice_counts_once(tmp_path):
    settings = QSettings(str(tmp_path / "keys.ini"), QSettings.IniFormat)
    settings.setValue("keys/next", "J"); settings.setValue("keys/stop", "J")
    keys = KeybindsModel(settings).keys()
    assert sorted((keys["next"], keys["stop"])) == ["", "J"]


def test_26_the_chosen_screen_stays_chosen(window):  # noqa: F811
    ui, root, hit = window
    targets = [{"name": n, "selectable": True} for n in ("Den TV", "Loft TV", "VLC")]
    ui.backend._set_status(dict(ui.backend.status, target_index=0, targets=targets)); settle()
    assert hit(Qt.Key_T) == [] and hit(Qt.Key_Down) == [] and hit(Qt.Key_Down) == []
    ui.backend._set_status(dict(ui.backend.status, targets=[dict(t, note="on") for t in targets])); settle(80)
    assert hit(Qt.Key_Return) == [("target", {"index": 2})]
