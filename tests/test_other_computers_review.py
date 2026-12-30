"""What the review of 2026-12-30 found in the VLC on other computers: who gets
to it while things change, and what's kept when it goes away."""
import http.client
import io
import threading
import time
import urllib.error
from types import SimpleNamespace

import pytest

from vizgui import access, computers, config, devices, history, server_identity, streamrelay
from vizgui.computer_link import BUSY, Link
from vizgui.playback import targets
from vizgui.playback.pc_target import NOT_YOURS, PcTarget
from vizgui.server_client import ServerConnectionError
from test_other_computers import PEOPLE, Player, home, pc, playing, ready, until   # noqa: F401
from test_screens import place


def starts(lap):
    return [s for s in lap.vlc.said if s[0] == "start"]


def second_laptop(home, who):       # noqa: F811
    lap = home.laptop(who)
    until(lambda: lap.told and lap.told[0][0] == "on")
    device = lap.told[0][1]
    return lap, next(n for n, t in enumerate(config.CFG["targets"]) if t.get("addr") == device)


# ── who gets to it ─────────────────────────────────────────────────────────

def test_play_on_your_own_vlc_never_plays_what_someone_else_stopped(home):       # noqa: F811
    bobs, i = ready(home)
    anns, j = second_laptop(home, "main")
    playing(home, bobs, i, at=900)
    bobs.client.command("transport", action="stop")
    until(lambda: not bobs.client.status()["now"]["path"])
    ann = home.client("main")
    ann.command("target", index=j)
    ann.command("transport", action="playpause")
    time.sleep(0.3)
    assert not starts(anns) and place(home.files[0], "b0b") == 900
    bobs.client.command("transport", action="playpause")         # and his is still there
    until(lambda: starts(bobs)[-1][1] == 900 and len(starts(bobs)) == 2)


def test_what_was_stopped_is_kept_for_each_vlc_after_a_restart(tmp_path, monkeypatch):
    from vizgui.places import Places
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    item = {"path": "/a.mkv", "pos": 5, "writer": "w", "audio": None, "sub": None}
    first = Places()
    for screen, pos in (({"type": "vlc", "addr": ""}, 1), ({"type": "pc", "addr": "x"}, 2)):
        first.screen = screen
        first.stopped = dict(item, pos=pos)
    first.save()
    again = Places()
    for screen, pos in (({"type": "vlc", "addr": ""}, 1), ({"type": "pc", "addr": "x"}, 2)):
        again.screen = screen
        assert again.stopped["pos"] == pos
    again.screen = {"type": "pc", "addr": "y"}
    assert again.stopped is None


def test_someone_who_lost_the_screen_isnt_gone_on_for_there(home):       # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["cid"])
    cid = home.client("cid")
    playing(home, lap, i, by=cid)
    cid.command("transport", action="stop")
    until(lambda: not cid.status()["now"]["path"])
    access.set_people(i, ["b0b"])
    lap.client.command("target", index=i)
    lap.client.command("transport", action="playpause")
    time.sleep(0.3)
    assert len(starts(lap)) == 1


def test_adding_someone_from_another_computer_adds_only_them(home):      # noqa: F811
    from vizgui.qmlbridge.setup import target_row
    lap, i = ready(home)
    said = {"targets": config.CFG["targets"], "owners": computers.owners()}
    devices_here, config.CFG = config.CFG, {"targets": [], "web": {}, "profiles": []}    # (that computer's own)
    try:
        everybody = [p["id"] for p in PEOPLE]
        row = target_row(said["targets"][i], everybody, said["targets"], said["owners"])
        assert row["people"] == ["b0b"]
        assert target_row(said["targets"][i], everybody, said["targets"], {})["people"] == [""]
    finally:
        config.CFG = devices_here


def test_the_settings_of_another_computer_say_whose_it_was(home):        # noqa: F811
    lap, i = ready(home)
    manager, identity = home.controller.source_manager, server_identity.server_info()

    def ask(**what):
        return manager.handle({**what, "server_id": identity["id"], "instance_id": identity["instance_id"]},
                              local=True)
    setup = ask(action="setup_get")
    device = config.CFG["targets"][i]["addr"]
    assert setup["owners"] == {device: "b0b"}
    access.set_owner(device, "cid")
    setup = {**setup, "revision": ask(action="setup_get")["revision"]}
    answer = ask(action="screen_people", index=i, people=["b0b", "main"], addr=device, owner="b0b",
                 revision=setup["revision"])
    assert answer["ok"] is False and access.people(config.CFG["targets"][i]) == ["cid"]


@pytest.mark.parametrize("change", [
    lambda device: devices.set_owner(device, ""),
    lambda device: config.CFG["web"]["devices"].clear()])
def test_nobodys_computer_is_nobodys_at_once(home, change, monkeypatch):      # noqa: F811
    lap, i = ready(home)
    ann = home.client("main")
    monkeypatch.setattr(home.controller, "_forget_computers", lambda: None)
    change(config.CFG["targets"][i]["addr"])
    assert access.people(config.CFG["targets"][i]) == []
    assert not access.may_use(i, "main") and not access.may_use(i, "b0b")
    try:
        assert ann.status()["targets"][i]["name"] == "Private screen"
    except ServerConnectionError:
        pass                                     # (her phone was taken off the list too)


# ── what waits when it changes ─────────────────────────────────────────────

@pytest.mark.parametrize("kind, what", [
    ("transport", {"action": "playpause"}), ("jump", {"secs": 900}), ("key", {"cmd": "volup"}),
    ("cast", {"take_over": True})])
def test_what_waited_isnt_done_for_someone_who_may_not_anymore(home, kind, what):     # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["main"])
    ann = home.client("main")
    playing(home, lap, i, by=ann)
    go, busy, status = threading.Event(), threading.Event(), lap.vlc.status

    def slow():
        busy.set()
        go.wait(5)
        return status()
    lap.vlc.status = slow
    assert busy.wait(5)
    said = list(lap.vlc.said)
    if kind == "cast":
        what = {**what, "path": home.files[1], "index": i}
    ann.command(kind, **what)
    access.set_people(i, ["b0b"])
    go.set()
    time.sleep(0.6)
    assert lap.vlc.said == said


def test_a_start_thats_being_fetched_isnt_done_for_them_either(home):    # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["main"])
    fetch = lap.client.request_media

    def slow(path, **options):
        access.set_people(i, ["b0b"])
        return fetch(path, **options)
    lap.client.request_media = slow
    home.client("main").command("cast", path=home.files[0], index=i)
    time.sleep(0.5)
    assert not lap.vlc.said


def test_its_told_why():
    links = computers.Links()
    links.join("d", "session")
    token = computers.ASKED.set(lambda device: False)
    try:
        target = PcTarget(links)
        target.configure({"addr": "d"})
        assert target.start("/a.mkv", ["/a.mkv"], False) == NOT_YOURS
        assert target.pause() == (False, NOT_YOURS)
    finally:
        computers.ASKED.reset(token)


def test_a_phone_that_changes_hands_gets_the_new_persons_answer(home, monkeypatch):       # noqa: F811
    phone = home.client("b0b")
    device = devices.find(phone.token)["id"]
    history.record(home.files[0], 400, 1300, who="b0b")
    real = home.controller.web_history

    def slow(who, sure=True):
        found = real(who, sure)
        if who == "b0b":
            devices.set_owner(device, "main")
        return found
    monkeypatch.setattr(home.controller, "web_history", slow)
    assert phone.history()["items"] == []


def test_nothing_follows_for_someone_who_lost_the_screen(home):          # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["cid"])
    playing(home, lap, i, by=home.client("cid"), at=1295)
    access.set_people(i, ["b0b"])
    lap.vlc.says = {"idle": True, "busy": False}
    time.sleep(0.5)
    assert len(starts(lap)) == 1


# ── what's in VLC there ────────────────────────────────────────────────────

def link_with(vlc, media=None, wanted=None):
    client = SimpleNamespace(
        request_media=media or (lambda path: {"ok": True, "url": "/media/x"}),
        computer=wanted or (lambda *a, **k: {"ok": True}))
    relay = SimpleNamespace(add=lambda url, again=None: "http://127.0.0.1:5" + url, stop=lambda: None)
    return Link(client, lambda *said: None, vlc=vlc, relay=relay,
                subtitles=SimpleNamespace(close=lambda: None, fetch=lambda *a: "/tmp/x.srt"))


PLAY = {"do": "play", "id": 1, "path": "/m/a.mkv", "resume": 0}


def test_a_stream_opened_by_hand_isnt_taken_for_the_servers(monkeypatch):
    vlc = targets.VlcTarget()
    has = {"uri": "http://127.0.0.1:5/media/x"}
    monkeypatch.setattr(targets.platforms, "has_vlc", lambda: True)
    monkeypatch.setattr(targets, "vlc_any_status", lambda: {
        "_mode": "http", "state": "PLAYING", "pos": 5, "dur": 90, "file": "x"})
    monkeypatch.setattr(targets, "vlc_playlist_path", lambda: has["uri"])
    monkeypatch.setattr(vlc, "start", lambda *a, **k: "playing", raising=False)
    link = link_with(vlc)
    link._url = has["uri"]
    link._given[link._url] = "/m/a.mkv"
    assert link._status({})["path"] == "/m/a.mkv"
    has["uri"] = "https://example.invalid/private"
    assert link._status({})["idle"] is True
    assert link._do({"do": "pause"})["ok"] is False and link._do(PLAY)["error"] == BUSY


def test_not_saying_what_it_has_isnt_its_end():
    now, vlc = [100.0], Player([])
    link = link_with(vlc)
    link._clock = lambda: now[0]
    link._do(PLAY)
    vlc.says["path"] = ""
    assert link._status({}) == {"ok": True, "idle": True, "busy": True, "closed": False}
    now[0] += 100
    assert link._status({})["closed"] is True


def test_opened_by_hand_while_the_server_was_asked_it_stays():
    vlc = Player([])

    def media(path):
        vlc.plays("/home/bob/private.mkv", 5)
        return {"ok": True, "url": "/media/x"}
    assert link_with(vlc, media)._do(PLAY)["error"] == BUSY
    assert not vlc.said


def test_stopped_before_vlc_had_opened_it():
    vlc = Player([])
    vlc.start = lambda *a, **k: "playing"
    link = link_with(vlc)
    assert link._do(PLAY)["ok"]
    assert link._do({"do": "stop"})["ok"]
    vlc.plays("http://127.0.0.1:5/media/x", 0)
    vlc.said.clear()
    assert link._status({})["idle"] is True and ("stop",) in vlc.said


def test_turned_off_while_its_being_fetched_nothing_opens():
    vlc, box = Player([]), {}

    def media(path):
        box["link"].stop()                       # (this doesn't wait for the server either)
        return {"ok": True, "url": "/media/x"}
    box["link"] = link_with(vlc, media)
    assert box["link"]._do(PLAY)["ok"] is False and not vlc.said


def test_a_vlc_that_takes_no_tracks_says_so(home):      # noqa: F811
    lap, i = ready(home)
    lap.vlc.capabilities = targets.VlcTarget.BY_HAND
    playing(home, lap, i)
    until(lambda: lap.client.status()["capabilities"]["subtitle_selection"] is False)
    count = len(starts(lap))
    lap.client.command("sub", i=0)
    time.sleep(0.2)
    assert len(starts(lap)) == count
    by_hand = Player([])
    by_hand.capabilities = targets.VlcTarget.BY_HAND
    assert "own menus" in link_with(by_hand)._do({**PLAY, "sub": {"si": 0}})["note"]


# ── what's kept ────────────────────────────────────────────────────────────

def test_a_take_over_that_fails_takes_nothing(home):    # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["main"])
    playing(home, lap, i)
    fetch = lap.client.request_media
    lap.client.request_media = lambda path, **k: {"ok": False, "error": "no"}
    ann = home.client("main")
    ann.command("cast", path=home.files[1], index=i, take_over=True)
    until(lambda: (ann.status()["playback_request"] or {}).get("state") == "failed")
    lap.vlc.at(700)
    now = until(lambda: lap.client.status()["now"].get("pos") == 700 and lap.client.status()["now"])
    assert now["who"] == "b0b" and now["path"] == home.files[0]
    assert not lap.client.status()["taken"]
    lap.client.request_media = fetch
    lap.client.command("transport", action="stop")
    until(lambda: place(home.files[0], "b0b") == 700)
    assert place(home.files[0], "main") is None and place(home.files[1], "main") is None


def test_asleep_its_place_is_where_it_last_said(home, monkeypatch):      # noqa: F811
    lap, i = ready(home)
    playing(home, lap, i, at=1150)
    engine = home.controller.screens.on(i)
    link = computers.LINKS._links[config.CFG["targets"][i]["addr"]]
    go = threading.Event()
    monkeypatch.setattr("vizgui.playback.pc_target.SOON_S", 0.2)
    monkeypatch.setattr(lap.vlc, "status", lambda: go.wait(5) and {"idle": True})
    try:
        for _ in range(100):
            home.controller.call(engine.tick)
        until(lambda: engine._receiver_unreachable)
        assert engine.playback_position() == 1150
        for _ in range(100):
            home.controller.call(engine.tick)
        link.seen -= computers.GONE_S
        until(lambda: not engine._now_path)
        found = history.place(home.files[0], "b0b")
        assert found["pos"] == 1150 and not found["finished"]
        assert len(starts(lap)) == 1
    finally:
        go.set()


# ── it comes and goes ──────────────────────────────────────────────────────

def test_the_stream_goes_on_when_the_server_was_started_again():
    known = {"/media/old": b"0123456789"}
    asked = []

    def open_url(request, timeout):
        path = request.full_url.removeprefix("http://server")
        asked.append(path)
        if path not in known:
            raise urllib.error.HTTPError(path, 404, "gone", {}, io.BytesIO())
        answer = io.BytesIO(known[path])
        answer.status, answer.headers = 200, {"Content-Length": "10"}
        return answer

    def again():
        known["/media/new"] = b"0123456789"
        return "/media/new"
    relay = streamrelay.StreamRelay(open_url, lambda path: "http://server" + path)
    try:
        url = relay.add("/media/old", again)
        for _ in range(2):
            host = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
            host.request("GET", "/" + url.rsplit("/", 1)[1])
            assert host.getresponse().read() == b"0123456789"
            host.close()
            known.pop("/media/old", None)
        assert asked == ["/media/old", "/media/old", "/media/new"]
        known.clear()
        other = relay.add("/media/gone")         # without a way to get another
        host = http.client.HTTPConnection("127.0.0.1", relay.port, timeout=5)
        host.request("GET", "/" + other.rsplit("/", 1)[1])
        assert host.getresponse().status == 404
        host.close()
    finally:
        relay.stop()


def test_what_plays_there_is_found_again_after_a_restart(home):          # noqa: F811
    lap, i = ready(home)
    playing(home, lap, i, at=600)
    screens = home.controller.screens

    def restart():
        """The engines of a new server: nothing but what's on disk."""
        from vizgui.places import Places
        screens._engines.clear()
        screens._picked.clear()
        screens.places = Places()
        screens.start(home.controller._managed())
    home.controller.call(restart)
    lap.vlc.at(700)
    engine = until(lambda: screens.on(i))
    until(lambda: engine._now_path == home.files[0])
    assert engine.places.who == "b0b"


def test_an_answer_that_broke_off_doesnt_end_the_link(home):             # noqa: F811
    lap, i = ready(home)
    real, broke = lap.client._open, []

    class Half:
        def __init__(self, answer):
            self.answer = answer

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.answer.close()

        def read(self, *_):
            raise http.client.IncompleteRead(b"{")

    def once(request, timeout, pinned=None):
        answer = real(request, timeout, pinned)
        if not broke:
            broke.append(1)
            return Half(answer)
        return answer
    lap.client._open = once
    until(lambda: len([t for t in lap.told if t[0] == "on"]) == 2)


def test_turned_off_and_on_again_the_late_goodbye_does_nothing(home):    # noqa: F811
    lap, i = ready(home)
    access.set_people(i, ["main"])
    old = lap.link._session
    again = home.laptop(c=lap.client)
    until(lambda: again.told and again.told[0][0] == "on")
    lap.client.computer("withdraw", old, 5)
    assert sorted(access.people(config.CFG["targets"][i])) == ["b0b", "main"]
    assert pc(lap.client)[1]["selectable"]


def test_two_with_the_same_pairing_dont_fight(home):    # noqa: F811
    lap, i = ready(home)
    again = home.laptop(c=lap.client)
    state, why = until(lambda: lap.told[-1][0] == "refused" and lap.told[-1])
    assert "same pairing" in why
    time.sleep(1.2)
    assert [t[0] for t in again.told] == ["on"]
    playing(home, again, i)
    assert not lap.vlc.said


def test_gone_it_isnt_picked_and_what_you_have_plays_on(home):           # noqa: F811
    lap, i = ready(home)
    phone = home.client("b0b")
    phone.command("target", index=0)
    lap.link.stop()
    with pytest.raises(ServerConnectionError, match="isn't open"):
        phone.command("target", index=i)
    assert phone.status()["target_index"] == 0
