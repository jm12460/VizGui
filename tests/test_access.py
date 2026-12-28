"""Whose each paired device is, and who gets to which screen (access.py), asked
the way a phone does: over HTTP, also by one that lies about who it is."""
import json
import threading
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from vizgui import access, config, devices, profiles, webremote
from vizgui.screens import ScreenEngine
from test_screens import BED, DEN, Server, episodes, place  # noqa: F401 - episodes is a fixture

VLC = {"type": "vlc", "name": "Study PC"}
SHARED = "shared-test-token"


@pytest.fixture
def home(episodes, monkeypatch):  # noqa: F811
    """Ann's server, with the VLC of her own computer. Bob has a phone, Ann too,
    and there's a tablet for anyone. ``ask(device, …)`` is a request from it."""
    config.CFG.update(targets=[DEN, BED, dict(VLC)], web={"token": SHARED, "pin": "123456"})
    from engine_parts import patch_engine
    patch_engine(monkeypatch, "save_config", config.save_config)
    s = Server()

    def dispatch(kind, p):
        answer = s.screens.of(profiles.resolve(p.get("who"))).web_do(kind, p)
        s.settle()
        return answer or {"ok": True}
    win = SimpleNamespace(web_status=s.status, web_dispatch=dispatch,
                          web_history=lambda who, sure: s.screens.of(who).web_history(who, sure),
                          web_pair=lambda pin, name: s.screens.of().web_pair(pin, name))
    httpd = webremote.start_web_server(win, 0)
    here = [True]
    monkeypatch.setattr(httpd.RequestHandlerClass, "_here", lambda self: here[0])
    tokens = {"ann": devices.issue("Ann's phone", who="main"), "bob": devices.issue("Bob's phone", who="b0b"),
              "tablet": devices.issue("Tablet"), "app": SHARED}

    def ask(device, kind=None, says=None, url="/api/status", **payload):
        headers = {"X-Viz-Token": tokens.get(device, device), "Content-Type": "application/json"}
        headers.update({"X-Viz-Profile": says} if says else {})
        body = json.dumps({"kind": kind, **payload}).encode() if kind else None
        if kind == "pair":
            url, body = "/api/pair", json.dumps(payload).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{httpd.server_port}{'/api/cmd' if kind and kind != 'pair' else url}",
            headers=headers, data=body)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            return {**json.load(exc), "code": exc.code}
    yield SimpleNamespace(ask=ask, s=s, here=here, tokens=tokens, win=win, dispatch=dispatch)
    httpd.shutdown()
    httpd.server_close()


@pytest.fixture
def anns_vlc(home, episodes):  # noqa: F811
    """She's watching the first episode on her own computer."""
    home.ask("ann", "target", index=2)
    assert home.ask("ann", "cast", path=episodes[0])["ok"]
    home.s.server_vlc.plays(episodes[0], 300)
    home.s.poll()
    home.s.said.clear()
    return home


# ── a device that's someone's ──────────────────────────────────────────────

def test_a_phone_is_whose_it_is_whatever_it_says(home, episodes):  # noqa: F811
    assert home.ask("bob", says="main")["device"] == {"who": "b0b", "sure": True}
    home.ask("bob", "target", index=0, says="main", who="main", sure=True, locked=False)
    assert home.ask("bob", "cast", path=episodes[1], who="main", says="main")["ok"]
    home.s.tv(0).plays(episodes[1], 90)
    home.s.poll()
    home.s.screens.on(0).remember()
    assert home.s.screens.on(0).places.who == "b0b"
    assert place(episodes[1], "b0b") == 90 and place(episodes[1]) is None
    assert home.ask("bob", url="/api/history", says="main")["playing"]["path"] == episodes[1]
    assert home.ask("ann", url="/api/history", says="b0b")["playing"] is None


def test_it_changes_nobody_else(home):
    for kind, more in (("profile_add", {"name": "Eve"}), ("profile_remove", {"id": "main"}),
                       ("profile_edit", {"id": "main", "name": "Bob's"})):
        answer = home.ask("bob", kind, who="main", locked=False, **more)
        assert not answer["ok"] and "is Bob's" in answer["error"]
    assert home.ask("bob", "profile_edit", id="b0b", no_takeover=True)["ok"]
    assert [(p["name"], p["no_takeover"]) for p in profiles.listing()] == [("Ann", False), ("Bob", True)]


def test_one_for_anyone_and_the_app_here_are_whoever_is_picked(home):
    for device, sure in (("tablet", False), ("app", True)):
        home.ask(device, "target", index=1, says="b0b")
        assert home.s.screens.of("b0b").target_index == 1
        assert home.ask(device, says="b0b")["device"] == {"who": "", "sure": sure}
        home.ask(device, "target", index=0, says="b0b")


@pytest.mark.parametrize("peer, own, here", [
    ("127.0.0.1", "127.0.0.1", True), ("::ffff:127.0.0.1", "::ffff:127.0.0.1", True), ("::1", "::1", True),
    ("192.0.2.1", "192.0.2.1", True), ("::ffff:192.0.2.1", "::ffff:192.0.2.1", True),
    ("192.0.2.7", "192.0.2.1", False), ("::ffff:192.0.2.7", "::ffff:192.0.2.1", False)])
def test_whether_this_computer_itself_is_asking(peer, own, here):
    handler = object.__new__(webremote._WebHandler)
    handler.client_address = (peer, 50000)
    handler.connection = SimpleNamespace(getsockname=lambda: (own, 8950))
    assert handler._here() is here


def test_a_device_whose_owner_isnt_known_isnt_let_in(home):
    """(Someone edited the settings by hand, or a removal was cut short.)"""
    config.CFG["profiles"] = [p for p in config.CFG["profiles"] if p["id"] != "b0b"] + [
        {"id": "e1", "name": "Eve"}]
    assert home.ask("bob")["code"] == 401 and home.ask("ann")["ok"]


def test_the_old_shared_key_only_counts_on_this_computer(home):
    home.here[0] = False
    refused = home.ask("app")
    assert (refused["code"], refused["reason"]) == (401, "pair_again")
    assert home.ask("app", "target", index=0)["code"] == 401
    assert home.ask("ann")["ok"] and home.ask("bob")["ok"]
    assert home.ask("made up")["code"] == 401 and "reason" not in home.ask("made up")
    config.CFG["profiles"] = []                              # one person: as it was
    assert home.ask("app")["ok"]


# ── a screen that's only for some ──────────────────────────────────────────

def test_ones_own_computer_is_hidden_from_the_others(anns_vlc, episodes):  # noqa: F811
    home = anns_vlc
    for device, says in (("bob", "main"), ("tablet", "b0b"), ("tablet", "main"), ("app", "b0b")):
        status = home.ask(device, says=says)
        assert status["targets"][2]["hidden"] and not status["targets"][2]["selectable"]
        assert "Study PC" not in json.dumps(status) and "S01E01" not in json.dumps(status)
        assert {"i": 2, "state": "PLAYING"} in status["screens"]          # holds off a restart
    for device in ("ann", "app"):
        status = home.ask(device, says="main")
        assert status["targets"][2]["name"].startswith("Study PC") and status["now"]["path"] == episodes[0]


def test_nobody_else_gets_to_it(anns_vlc, episodes):  # noqa: F811
    home = anns_vlc
    for device, says in (("bob", "main"), ("tablet", "main"), ("app", "b0b")):
        for index in (2, "2", 2.0):
            answer = home.ask(device, "target", index=index, says=says, who=says, sure=True)
            assert answer == {"ok": False, "error": access.PRIVATE, "code": 409}
    for kind, more in (("transport", {"action": "stop"}), ("transport", {"action": "playpause"}),
                       ("jump", {"secs": 5}), ("cast", {"path": episodes[2], "take_over": True}),
                       ("key", {"cmd": "volup"}), ("audio", {"i": 0}), ("sub", {"i": None}),
                       ("resume_interrupted", {}), ("compatibility_retry", {})):
        assert not home.ask("tablet", kind, says="main", sure=True, **more)["ok"], kind
    assert not home.ask("tablet", "target", index=0, says="main")["ok"]   # it would pause it
    assert home.s.said == [] and home.s.screens.on(2)._now_path == episodes[0]
    home.ask("ann", "transport", action="stop")
    home.s.server_vlc.says = {"idle": True, "busy": False}
    home.s.poll()
    assert home.ask("tablet", "target", index=0, says="main")["ok"]
    assert home.s.screens.of().target_index == 0


def test_continue_here_doesnt_take_it_from_there(anns_vlc, episodes):  # noqa: F811
    home = anns_vlc
    home.ask("ann", "target", index=0)
    home.s.server_vlc.plays(episodes[0], 300, "PAUSED")
    home.s.poll()
    home.s.said.clear()
    assert home.ask("tablet", "cast", path=episodes[0], resume=10, move_from=2, says="main")["ok"]
    assert ("Den TV", "start", "Show S01E01.mkv", 10) in home.s.said      # not from its 5:00


def test_a_computer_doesnt_take_it_from_there_either(anns_vlc, episodes, monkeypatch):  # noqa: F811
    """"Continue here" into that computer's own VLC: server.py, on this home."""
    from vizgui import server
    home, controller = anns_vlc, server.HeadlessController.__new__(server.HeadlessController)
    controller.call, controller.screens = lambda fn: fn(), home.s.screens
    ask, taken = {"path": episodes[0], "sure": False, "locked": False}, []
    monkeypatch.setattr(ScreenEngine, "take_left", lambda self, p, reply: (
        taken.append(p["index"]), reply({"ok": True, "pos": 300})))
    for more in ({"who": "main", "index": 2}, {"who": "main", "index": 2.0}, {"who": "main", "index": "2"},
                 {"who": "b0b", "index": 2, "sure": True}, {"who": "main"}):
        assert controller.web_dispatch("take", {**ask, **more}) == {"ok": True} and taken == [], more
    home.s.screens.pick(0, "main")                           # (not on it herself: only the number says so)
    for index in (2, 2.0, "2"):
        assert controller.web_dispatch("take", {**ask, "who": "main", "index": index}) == {"ok": True}
    assert taken == []
    assert controller.web_dispatch("take", {**ask, "who": "main", "sure": True, "index": 2})["pos"] == 300
    assert taken == [2]


def test_everyone_starts_on_a_screen_they_get_to(anns_vlc):
    home = anns_vlc
    status = home.ask("bob")                                 # (else he'd be where she is)
    assert status["target_index"] == 0 and home.s.screens.of("b0b") is home.s.screens.on(0)


def test_play_without_a_screen_picked_can_be_asked_again_with_one(anns_vlc, episodes):  # noqa: F811
    """What the window needs to ask where, and play it there."""
    answer = anns_vlc.ask("tablet", "cast", path=episodes[1], resume=40, saved=True, says="main")
    assert {k: answer[k] for k in ("code", "reason", "error", "path", "resume", "saved", "move_from")} == {
        "code": 409, "reason": "no_screen", "error": "Pick a screen first", "path": episodes[1],
        "resume": 40, "saved": True, "move_from": None}
    assert "reason" not in anns_vlc.ask("tablet", "transport", action="stop", says="main")


def test_who_its_for_can_be_changed(anns_vlc, episodes):  # noqa: F811
    home = anns_vlc
    access.set_people(2, ["main", "b0b"])
    assert home.ask("bob", "target", index=2)["ok"]
    assert home.ask("bob")["now"]["path"] == episodes[0]
    assert home.ask("tablet", says="b0b")["targets"][2]["hidden"]
    access.set_people(2, "everyone")
    assert "hidden" not in home.ask("tablet", says="b0b")["targets"][2]
    access.set_people(2, ["main"])                           # he's still on it
    assert home.ask("bob")["target_index"] == 0
    assert home.s.screens.on(2)._now_path == episodes[0] and not home.s.told("pause")
    access.set_people(0, ["b0b"])                            # a TV too
    assert home.ask("ann")["targets"][0]["hidden"]
    for wrong in ([], ["nobody"], "main", None, [["main"]]):
        with pytest.raises(ValueError):
            access.set_people(1, wrong)
    with pytest.raises(ValueError):
        access.set_people(7, "everyone")
    assert json.loads(open(config.CONFIG_PATH).read())["targets"][2]["people"] == "main"


def test_what_plays_there_is_paused_when_its_viewer_loses_it(home, episodes):  # noqa: F811
    access.set_people(2, ["main", "b0b"])
    home.ask("bob", "target", index=2)
    home.ask("bob", "cast", path=episodes[1])
    home.s.server_vlc.plays(episodes[1], 200)
    home.s.poll()
    access.set_people(2, ["main"])
    assert home.ask("bob")["target_index"] == 0
    home.s.settle()
    assert home.s.told("pause") and place(episodes[1], "b0b") == 200


def test_someone_without_any_screen_can_do_nothing_but_look(home, episodes):  # noqa: F811
    for i in range(3):
        access.set_people(i, ["main"])
    status = home.ask("bob")
    assert status["target_index"] == -1 and all(t["hidden"] for t in status["targets"])
    assert not home.ask("bob", "cast", path=episodes[0])["ok"] and not home.s.told("start")
    assert home.ask("bob", url="/api/history")["ok"]


def test_with_one_person_nothing_is_kept_from_anyone(home):
    config.CFG["profiles"] = []
    access.set_people(0, ["main"])
    for device in ("tablet", "app", "ann"):
        assert not any(t.get("hidden") for t in home.ask(device)["targets"])
        assert home.ask(device, "target", index=2)["ok"]


def test_what_a_computer_plays_by_itself_has_no_title_for_others(home, episodes):  # noqa: F811
    home.ask("ann", "progress", path=episodes[3], pos=30, dur=1300, playing=True, player="p1",
             title="Something of hers")
    playing = home.ask("bob")["remote_playing"]
    assert playing and playing["title"] == ""


def test_an_older_computer_of_his_doesnt_write_in_her_history(home, episodes):  # noqa: F811
    """(VizGui before 0.10 doesn't say which computer it is.)"""
    for player in ({}, {"player": ""}, {"player": "not / one"}):
        assert home.ask("bob", "progress", path=episodes[3], pos=500, dur=1300, playing=True, **player)["ok"]
    assert place(episodes[3], "b0b") == 500 and place(episodes[3]) is None
    home.ask("ann", "progress", path=episodes[3], pos=200, dur=1300, playing=True)
    home.ask("bob", "progress", path=episodes[3], pos=560, dur=1300, playing=True)
    assert place(episodes[3]) == 200 and place(episodes[3], "b0b") == 560


@pytest.fixture
def pressed(monkeypatch):
    """The keys that a TV's own remote (Vizio's) was sent."""
    from vizgui import engine_tv
    sent = []
    monkeypatch.setattr(engine_tv, "sc_key", lambda tv, *key: sent.append(tv["name"]) or {})
    return sent


def test_the_remote_of_a_private_tv_isnt_shared_along_with_vlc(home, pressed):
    config.CFG["targets"] = [dict(DEN, smartcast_host="192.0.2.1", people="main"), BED,
                             dict(VLC, people="everyone")]
    home.ask("ann", "target", index=0)
    home.ask("ann", "target", index=2)                       # the remote stays the last TV's
    home.ask("bob", "target", index=2)
    hers, his = home.ask("ann"), home.ask("bob")
    assert hers["tv_keys"] and hers["volume"]
    assert not his["tv_keys"] and his["tv"] == "" and not his["tv_problem"]
    assert his["volume"] == home.s.screens.on(2).volume_via_target()
    for cmd in ("power", "input", "up"):
        assert home.ask("bob", "key", cmd=cmd)["error"] == access.PRIVATE
    home.s.settle()
    assert not pressed
    assert home.ask("ann", "key", cmd="power")["ok"] and pressed == ["Den TV"]
    before, config.CFG["targets"] = config.CFG["targets"], config.CFG["targets"][1:]
    home.s.screens.targets_updated(before, [0, 1])           # that TV is removed: so is its remote
    assert not home.ask("bob")["tv_keys"] and not home.ask("ann")["tv_keys"]


def test_the_remote_of_a_tv_for_everyone_works_while_her_own_vlc_is_picked(home, pressed):
    """On a tablet for anyone, as Ann: that VLC is kept from it, not the TV."""
    config.CFG["targets"][0] = dict(DEN, smartcast_host="192.0.2.1")
    home.ask("ann", "target", index=0)
    home.ask("ann", "target", index=2)
    seen = home.ask("tablet", says="main")
    assert seen["target_index"] == -1 and seen["tv_keys"] and not seen["volume"]
    assert home.ask("tablet", "key", says="main", cmd="power")["ok"] and pressed == ["Den TV"]
    for cmd in ("volup", "mute"):                            # that would be VLC's
        assert not home.ask("tablet", "key", says="main", cmd=cmd)["ok"]
    config.CFG["targets"][0]["people"] = "b0b"
    assert not home.ask("tablet", says="main")["tv_keys"]
    assert not home.ask("tablet", "key", says="main", cmd="power")["ok"] and pressed == ["Den TV"]


def test_a_private_tv_isnt_found_or_added_by_others(home, monkeypatch):
    from vizgui import chromecast
    config.CFG["targets"][1] = dict(BED, uuid="AB-12", people="main")
    den, bed, new = ({"name": n, "addr": f"192.0.2.{i}", "cast_port": "8009", "uuid": u}
                     for n, i, u in (("Den TV", 1, ""), ("Bedroom TV", 2, "ab12"), ("Attic TV", 5, "cd34")))
    moved = dict(bed, addr="192.0.2.77")                     # it got a new address
    scan = [den, bed, moved, new]
    monkeypatch.setattr(webremote, "discover_cast_devices", lambda: {"devices": list(scan), "error": None})
    monkeypatch.setattr(chromecast, "discovered", lambda addr: next((d for d in scan if d["addr"] == addr), None))
    for device, says in (("bob", None), ("tablet", "main")):
        found = home.ask(device, url="/api/scan", says=says)["devices"]
        assert [d["name"] for d in found] == ["Den TV", "Attic TV"]
        for tv in (bed, moved):
            assert home.ask(device, "addcast", says=says, addr=tv["addr"])["error"] == access.PRIVATE
    assert len(config.CFG["targets"]) == 3 and home.ask("bob")["target_index"] == 0
    assert len(home.ask("ann", url="/api/scan")["devices"]) == 4
    assert home.ask("ann", "addcast", addr=bed["addr"])["ok"] and home.ask("ann")["target_index"] == 1
    assert home.ask("bob", "addcast", addr=new["addr"])["ok"] and len(config.CFG["targets"]) == 4


def test_what_was_taken_over_on_a_private_screen_isnt_told_to_others(home, episodes):  # noqa: F811
    eve = profiles.add("Eve")
    home.tokens["eve"] = devices.issue("Eve's phone", who=eve)
    access.set_people(0, ["main", eve])
    home.ask("ann", "target", index=0)
    home.ask("ann", "cast", path=episodes[0])
    home.s.tv(0).plays(episodes[0], 300)
    home.s.poll()
    home.ask("eve", "target", index=0)
    assert home.ask("eve", "cast", path=episodes[1], take_over=True)["ok"]
    assert home.ask("ann")["taken"]["by"] == eve
    assert home.ask("tablet", says="main")["taken"] is None
    home.ask("ann", "target", index=1)                       # she's offered it on the next one
    home.ask("ann", "target", index=1, left={"path": episodes[0], "pos": 300})
    offers = [home.ask(d, says="main")["handoff"] for d in ("ann", "tablet")]
    assert all(o["path"] == episodes[0] for o in offers) and offers[1]["on"] == ""


def test_his_computer_doesnt_pause_a_vlc_he_no_longer_gets_to(home, episodes):  # noqa: F811
    access.set_people(2, "everyone")
    home.ask("ann", "target", index=2)
    home.ask("ann", "cast", path=episodes[0], player="annspc")
    home.s.server_vlc.plays(episodes[0], 300)
    home.s.poll()
    home.ask("bob", "target", index=2)
    assert home.ask("bob")["started_by"] == ["annspc"]
    access.set_people(2, ["main"])
    for picked in (0, None):                                 # also when he has no other screen
        if picked is None:
            access.set_people(0, ["main"])
            access.set_people(1, ["main"])
        answer = home.ask("bob", "arrive", player="annspc")
        assert answer["ok"] and "last" not in answer
    assert not home.s.told("pause") and home.s.screens.on(2)._np_playing
    assert home.ask("ann", "arrive", player="annspc")["last"]["path"] == episodes[0]
    home.s.settle()
    assert home.s.told("pause")


def test_a_video_link_ends_with_the_key_that_asked_for_it(home):
    """An old phone's, once there's a second person. This computer's has none."""
    good = webremote._WebHandler._link_good
    assert good(("a.mkv", 0, "")) and good(("a.mkv", 0, home.tokens["bob"]))
    assert not good(("a.mkv", 0, SHARED)) and not good(("a.mkv", 0, "made up"))
    config.CFG["profiles"] = []
    assert good(("a.mkv", 0, SHARED))


# ── pairing ────────────────────────────────────────────────────────────────

def test_two_at_once_dont_both_get_in_with_one_code(home, monkeypatch):
    """The app by itself answers phones on several threads."""
    engine = home.s.screens.of()
    engine.pair_for("b0b")
    pin, both = config.CFG["web"]["pin"], threading.Barrier(2)
    issue = devices.issue

    def slow(*args, **more):
        try:
            both.wait(0.3)
        except threading.BrokenBarrierError:
            pass
        return issue(*args, **more)
    monkeypatch.setattr(devices, "issue", slow)
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(engine.web_pair(pin))) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(a["ok"] for a in answers) == [False, True] and len(devices.listing()) == 4


def test_pairing_waits_until_its_said_whose_it_is(home):
    engine = home.s.screens.of()
    refused = home.ask("new", "pair", pin="123456")
    assert not refused["ok"] and refused["error"] == devices.WHOSE and len(devices.listing()) == 3
    engine.pair_for("b0b")
    bobs = config.CFG["web"]["pin"]
    assert bobs != "123456" and engine.pairing_for() == "b0b"
    engine.pair_for("b0b")                                   # said again: the code stays
    assert config.CFG["web"]["pin"] == bobs
    engine.pair_for("main")                                  # his code isn't hers
    assert not home.ask("new", "pair", pin=bobs)["ok"]
    engine.pair_for("b0b")
    paired = home.ask("new", "pair", pin=config.CFG["web"]["pin"])
    assert paired["ok"] and devices.listing()[-1]["who"] == "b0b"
    assert home.ask(paired["token"], says="main")["device"]["who"] == "b0b"
    assert engine.pairing_for() is None                      # and the next one is asked about again
    engine.pair_for("")
    assert home.ask("new", "pair", pin=config.CFG["web"]["pin"])["ok"] and devices.listing()[-1]["who"] == ""
    with pytest.raises(ValueError):
        engine.pair_for("nobody")


def test_one_person_is_never_asked(home):
    config.CFG["profiles"] = []
    assert home.s.screens.of().pairing_for() == ""
    assert home.ask("new", "pair", pin="123456")["ok"] and devices.listing()[-1]["who"] == ""


def test_a_device_gets_another_owner(home):
    tablet = next(d["id"] for d in devices.listing() if d["name"] == "Tablet")
    assert access.set_owner(tablet, "main")
    assert not home.ask("tablet", says="b0b")["targets"][2].get("hidden")
    assert access.set_owner(tablet, "") and home.ask("tablet", says="main")["targets"][2]["hidden"]
    assert not access.set_owner("gone", "main")
    with pytest.raises(ValueError):
        access.set_owner(tablet, "nobody")


def test_removing_someone_signs_out_their_devices(home):
    access.set_people(2, ["b0b"])
    eve = profiles.add("Eve")
    assert home.ask("ann", "target", index=2)["code"] == 409
    profiles.remove("b0b")
    assert home.ask("bob")["code"] == 401 and home.ask("ann")["ok"]
    assert [d["name"] for d in devices.listing()] == ["Ann's phone", "Tablet"]
    assert access.people(config.CFG["targets"][2]) == ["main"] and eve     # never open to everyone


# ── the app without a server ───────────────────────────────────────────────

def test_the_app_by_itself_keeps_to_it_too(home):
    """One engine for the window and the phones: who's picked in the window is
    believed, and a phone hears right away what it can't have."""
    from PySide6.QtWidgets import QApplication
    from vizgui.qmlbridge.backend import EngineBackend
    QApplication.instance() or QApplication([])
    backend = EngineBackend(engine_factory=lambda **kw: home.s.screens.on(2) or home.s.screens.of())
    home.ask("ann", "target", index=2)
    backend.engine = home.s.screens.on(2)
    config.CFG["profile"] = "main"
    backend.refresh()
    assert backend.status["target_index"] == 2 and not backend.status["targets"][2].get("hidden")
    config.CFG["profile"] = "b0b"
    backend.refresh()
    assert backend.status["target_index"] == -1 and backend.status["targets"][2]["hidden"]
    said = []
    backend.message.connect(lambda tone, text: said.append(text))
    backend.command("transport", action="stop")
    assert said == ["Pick a screen first"]
    assert not backend.web_refused("target", {"index": 2, "who": "b0b", "sure": True})["ok"]
    assert backend.web_refused("target", {"index": 0, "who": "b0b", "sure": True}) is None
