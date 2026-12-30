"""The VLC on another computer as a screen of the server (computers.py,
computer_link.py): who gets to it, what it can be told, and what happens when
it comes and goes. The real encrypted port, client and server queue, with
made-up players, people, tokens and files."""
import os
import shutil
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from vizgui import access, computers, config, devices, engine as E, history, platforms, server, vlc, webremote
from vizgui.computer_link import BUSY, Link
from vizgui.playback import targets
from vizgui.playback.pc_target import GONE, PcTarget
from vizgui.server_client import ServerClient, ServerConnectionError
from test_screens import DEN, Tv, Vlc, place

PEOPLE = [{"id": "main", "name": "Ann"}, {"id": "b0b", "name": "Bob"}, {"id": "cid", "name": "Cid"}]


def until(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        found = check()
        if found:
            return found
        time.sleep(0.01)
    raise AssertionError("it didn't happen")


class Player(Vlc):
    """VLC on the laptop: it says the link it plays, not the server's file."""
    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        self.said.append(("start", int(resume), audio, sub))
        self.plays(path, resume)
        return "playing"

    def _note(self, what, *args):
        if what != "status":
            self.said.append((what, *args))

    def pause(self):
        self._note("playpause")
        self.says["state"] = "PAUSED" if self.says.get("state") == "PLAYING" else "PLAYING"

    def seek(self, secs):
        self._note("seek", secs)
        self.says["pos"] += secs

    def volume(self, action):
        self._note("volume", action)
        return {"volume": 0.5, "muted": False}

    def at(self, pos, state="PLAYING"):
        self.says.update(pos=pos, state=state)


@pytest.fixture
def home(tmp_path, monkeypatch, request):
    """A server with a TV, Bob's laptop, and a phone for each."""
    media = tmp_path / "media"
    media.mkdir()
    files = []
    for n in range(1, 4):
        file = media / f"Show S01E0{n}.mkv"
        file.write_bytes(b"x" * 100)
        files.append(str(file))
    (media / "Show S01E01.en.srt").write_text("1\n")
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    monkeypatch.setattr(config, "CFG", {
        "auto_next": True, "targets": [dict(DEN)], "profiles": [dict(p) for p in PEOPLE],
        "sources": [{"name": "Media", "path": str(media)}], "web": {"token": "the-shared-one", "pin": "1"}})
    tracks = {"audio": [], "chapters": [], "duration": 1300, "subs": [
        {"i": 0, "si": 0, "label": "English"},
        {"i": 1, "label": "Show S01E01.en.srt", "external": str(media / "Show S01E01.en.srt")}]}
    monkeypatch.setattr(E.probe, "probe", lambda path: tracks)
    monkeypatch.setattr(E.probe, "probe_with_profile", lambda path: {
        "tracks": tracks, "profile": None, "elapsed": 0.0})
    monkeypatch.setattr(E, "CastTarget", lambda: Tv([]))
    monkeypatch.setattr(E, "VlcTarget", lambda: Vlc([]))
    monkeypatch.setattr(computers, "LINKS", computers.Links())
    monkeypatch.setattr(computers, "WAIT_S", 0.3)
    controller = server.HeadlessController()
    httpd = webremote.start_secure_web_server(controller, 0, str(tmp_path), bind="127.0.0.1")
    from vizgui import securelink
    port = httpd.server_address[1]
    pinned = securelink.peer_fingerprint("127.0.0.1", port, timeout=5)

    def owner():
        while not controller.stop_event.is_set():
            controller._forget_computers()
            controller.screens.poll()
            end = time.monotonic() + 0.05
            while time.monotonic() < end:
                try:
                    controller._process(*controller.events.get(timeout=0.01))
                except server.queue.Empty:
                    pass
    thread = threading.Thread(target=owner, daemon=True)
    thread.start()
    links = []

    def client(who, kind="phone", name="A device"):
        token = devices.issue(name, kind, who=who)
        c = ServerClient(host="127.0.0.1", port=1, token=token, timeout=5, cert=pinned, secure_port=port)
        c.profile = who or None
        return c

    def laptop(who="b0b", c=None, **parts):
        c = c or client(who, "desktop", "Laptop")
        lap = SimpleNamespace(client=c, vlc=Player([]), told=[], subtitles=[])
        relay = SimpleNamespace(add=lambda url, again=None: "http://127.0.0.1:5" + url, stop=lambda: None)
        fetched = SimpleNamespace(close=lambda: None, fetch=lambda path, name: (
            lap.subtitles.append((path, name)) or "/tmp/fetched.srt"))
        lap.link = Link(c, lambda *said: lap.told.append(said), vlc=lap.vlc, relay=relay, subtitles=fetched)
        links.append(lap.link)
        lap.link.start()
        return lap

    def done():
        for link in links:
            link.stop()
        controller.stop_event.set()
        computers.LINKS.close()
        thread.join(5)
        httpd.shutdown()
        httpd.server_close()
        controller.workers.shutdown(wait=True, cancel_futures=True)
    request.addfinalizer(done)
    return SimpleNamespace(controller=controller, files=files, client=client, laptop=laptop, port=port)


def pc(client):
    """The laptop as this device sees it: (its number, its entry), or None."""
    return next(((t["i"], t) for t in client.status()["targets"] if t["type"] == "pc"), None)


def ready(home, who="b0b"):
    lap = home.laptop(who)
    until(lambda: lap.told and lap.told[0][0] == "on")
    i, entry = until(lambda: pc(lap.client))
    assert entry["selectable"] and "VLC on " in entry["name"]
    return lap, i


def playing(home, lap, i, by=None, file=0, at=300):
    (by or lap.client).command("cast", path=home.files[file], index=i, resume=0)
    until(lambda: lap.vlc.said and not lap.vlc.says["idle"])
    lap.vlc.at(at)
    until(lambda: (by or lap.client).status()["now"].get("pos") == at)


# ── who gets to it ─────────────────────────────────────────────────────────

def test_only_its_owner_gets_to_it(home):
    lap, i = ready(home)
    phone = home.client("b0b")
    assert pc(phone)[1]["selectable"]
    for other in (home.client("main"), home.client("cid"), home.client("")):
        hidden = other.status()["targets"][i]
        assert hidden["name"] == "Private screen" and not hidden["selectable"] and not hidden["addr"]


def test_others_cant_tell_it_anything(home):
    lap, i = ready(home)
    playing(home, lap, i)
    said, ann = list(lap.vlc.said), home.client("main")
    for kind, what in (("target", {}), ("cast", {"path": home.files[1]}),
                       ("cast", {"path": home.files[1], "take_over": True})):
        with pytest.raises(ServerConnectionError):
            ann.command(kind, index=i, **what)
    assert ann.command("take", index=i, path=home.files[0]) == {"ok": True}      # (without a place)
    for kind, what in (("transport", {"action": "stop"}), ("transport", {"action": "playpause"}),
                       ("jump", {"secs": 5}), ("key", {"cmd": "volup"})):
        try:
            ann.command(kind, screen=f"pc {config.CFG['targets'][i]['addr']}", **what)
        except ServerConnectionError:
            pass
    time.sleep(0.2)
    assert lap.vlc.said == said and lap.vlc.says["state"] == "PLAYING"
    assert home.files[0] not in str(ann.status()) and "Show" not in str(ann.status()["screens"])


def test_someone_who_says_theyre_the_owner_isnt_believed(home):
    lap, i = ready(home)
    anyone = home.client("")
    anyone.profile = "b0b"
    assert anyone.status()["targets"][i]["name"] == "Private screen"
    with pytest.raises(ServerConnectionError):
        anyone.command("cast", path=home.files[0], index=i)
    assert not lap.vlc.said


def test_someone_who_was_added_can_and_the_owner_always(home):
    lap, i = ready(home)
    access.set_people(i, ["main"])
    home.client("main").command("cast", path=home.files[0], index=i)
    until(lambda: lap.vlc.said)
    assert pc(lap.client)[1]["selectable"]                       # she didn't shut him out of his own
    assert home.client("cid").status()["targets"][i]["name"] == "Private screen"


def test_taken_away_again_it_cant_be_used(home):
    lap, i = ready(home)
    access.set_people(i, ["main"])
    ann = home.client("main")
    playing(home, lap, i, by=ann)
    access.set_people(i, ["b0b"])
    said = list(lap.vlc.said)
    with pytest.raises(ServerConnectionError):
        ann.command("cast", path=home.files[1], index=i)
    ann.status()                                                 # (this puts her on another screen)
    try:
        ann.command("transport", action="stop")
    except ServerConnectionError:
        pass
    time.sleep(0.2)
    assert [s for s in lap.vlc.said[len(said):] if s[0] != "pause"] == []


def test_given_to_someone_else_its_only_theirs(home):
    lap, i = ready(home)
    access.set_people(i, ["main", "b0b"])
    assert access.set_owner(config.CFG["targets"][i]["addr"], "cid")
    assert access.people(config.CFG["targets"][i]) == ["cid"]


def test_a_computer_for_anyone_isnt_a_screen_with_several_people(home):
    lap = home.laptop("")
    state, why = until(lambda: lap.told and lap.told[0])
    assert state == "refused" and "whose computer" in why
    assert all(t["type"] != "pc" for t in config.CFG["targets"])


def test_with_one_person_it_needs_no_owner_until_theres_another(home):
    config.CFG["profiles"] = []
    lap, i = ready(home, "")
    config.CFG["profiles"] = [dict(p) for p in PEOPLE]
    until(lambda: all(t["type"] != "pc" for t in config.CFG["targets"]))
    until(lambda: lap.told[-1][0] == "refused")


def test_a_phone_or_the_shared_key_cant_pass_for_it(home):
    phone = home.client("b0b")
    assert phone.computer("offer", "s" * 16, 5, name="x")["ok"] is False
    shared = home.client("b0b", "desktop")
    shared.token = "the-shared-one"
    with pytest.raises(ServerConnectionError):
        shared.computer("offer", "s" * 16, 5, name="x")
    assert all(t["type"] != "pc" for t in config.CFG["targets"])


def test_one_computer_cant_answer_for_another(home):
    lap, i = ready(home)
    other = home.client("main", "desktop", "Other")
    assert other.computer("next", lap.link._session, 5)["reason"] == "join"


def test_only_over_the_encrypted_port():
    sent = []
    handler = SimpleNamespace(win=SimpleNamespace(computer_offers=lambda *a: 1 / 0),
                              server=SimpleNamespace(secure=False), _json=lambda *a: sent.append(a))
    webremote._WebHandler._computer(handler)
    assert sent[0][1] == 403


# ── it plays there ─────────────────────────────────────────────────────────

def test_played_from_the_phone(home):
    lap, i = ready(home)
    history.record(home.files[0], 400, 1300, who="b0b")
    phone = home.client("b0b")
    phone.command("cast", path=home.files[0], index=i, saved=True)
    until(lambda: lap.vlc.said)
    assert lap.vlc.said[0] == ("start", 400, None, None)
    now = until(lambda: phone.status()["now"].get("state") == "PLAYING" and phone.status()["now"])
    assert now["path"] == home.files[0] and now["title"] == "Show S01E01.mkv" and now["who"] == "b0b"
    for what, says in ((("transport", {"action": "forward"}), ("seek", 30)),
                       (("transport", {"action": "playpause"}), ("playpause",)),
                       (("jump", {"secs": 700}), ("seek_to", 700)),
                       (("key", {"cmd": "volup"}), ("volume", "up")),
                       (("transport", {"action": "stop"}), ("stop",))):
        phone.command(what[0], **what[1])
        until(lambda says=says: says in lap.vlc.said)
        if what[0] == "jump":                # (Stop before VLC said so: see BACKLOG.md)
            until(lambda: phone.status()["now"]["pos"] == 700)
    until(lambda: not phone.status()["now"]["path"])
    assert place(home.files[0], "b0b") == 700 and place(home.files[0], "main") is None


def test_the_next_episode_follows(home):
    lap, i = ready(home)
    playing(home, lap, i, at=1295)
    lap.vlc.says = {"idle": True, "busy": False}
    until(lambda: len([s for s in lap.vlc.said if s[0] == "start"]) == 2)
    until(lambda: lap.client.status()["now"]["path"] == home.files[1])


def test_closed_near_the_end_nothing_follows(home):
    lap, i = ready(home)
    playing(home, lap, i, at=1295)
    lap.vlc.says = {"idle": True, "busy": False, "closed": True}
    until(lambda: not lap.client.status()["now"]["path"])
    time.sleep(0.2)
    assert len([s for s in lap.vlc.said if s[0] == "start"]) == 1


def test_subtitles_are_fetched_by_name(home):
    lap, i = ready(home)
    playing(home, lap, i)
    until(lambda: lap.client.status()["subs"]["tracks"])
    lap.client.command("sub", i=1)
    until(lambda: lap.subtitles)
    assert lap.subtitles == [(home.files[0], "Show S01E01.en.srt")]
    assert lap.vlc.said[-1] == ("start", 300, None, {"external": "/tmp/fetched.srt"})
    lap.client.command("sub", i=0)
    until(lambda: lap.vlc.said[-1] == ("start", 300, None, {"si": 0}))
    lap.client.command("sub", i=None)
    until(lambda: lap.vlc.said[-1] == ("start", 300, None, False))


def test_left_for_the_tv_its_paused_and_goes_on_there(home):
    lap, i = ready(home)
    playing(home, lap, i)
    lap.client.command("target", index=0)
    until(lambda: ("pause",) in lap.vlc.said)
    lap.client.command("cast", path=home.files[0], resume=300, move_from=i)
    until(lambda: lap.client.status()["now"].get("path") == home.files[0])
    assert lap.client.status()["target_index"] == 0 and lap.client.status()["now"]["pos"] == 300


def test_someone_watching_there_is_asked_about(home):
    lap, i = ready(home)
    access.set_people(i, ["main"])
    playing(home, lap, i)
    ann = home.client("main")
    refused = ann.command("cast", path=home.files[1], index=i)
    assert refused["reason"] == "in_use" and refused["screen"]["who"] == "b0b"
    ann.command("cast", path=home.files[1], index=i, take_over=True)
    until(lambda: ann.status()["now"].get("path") == home.files[1])
    assert lap.client.status()["taken"]["path"] == home.files[0] and place(home.files[0], "b0b") == 300


# ── it comes and goes ──────────────────────────────────────────────────────

def test_gone_it_cant_be_picked_and_the_place_is_saved(home):
    lap, i = ready(home)
    playing(home, lap, i)
    lap.link.stop()
    assert ("pause",) in lap.vlc.said
    entry = until(lambda: not pc(lap.client)[1]["selectable"] and pc(lap.client)[1])
    assert "isn't open" in entry["note"]
    until(lambda: place(home.files[0], "b0b") == 300)
    with pytest.raises(ServerConnectionError, match="isn't open"):
        home.client("b0b").command("cast", path=home.files[1], index=i)


def test_back_again_its_the_same_screen(home):
    lap, i = ready(home)
    access.set_people(i, ["main"])
    lap.link.stop()
    until(lambda: not pc(lap.client)[1]["selectable"])
    again = home.laptop(c=lap.client)
    until(lambda: pc(again.client)[1]["selectable"])
    assert len([t for t in config.CFG["targets"] if t["type"] == "pc"]) == 1
    assert sorted(access.people(config.CFG["targets"][i])) == ["b0b", "main"]


def test_turned_off_its_no_screen_anymore(home):
    lap, i = ready(home)
    lap.link.stop(withdraw=True)
    assert all(t["type"] != "pc" for t in config.CFG["targets"])


def test_unpaired_its_gone_and_its_app_is_told(home):
    lap, i = ready(home)
    devices.remove(config.CFG["targets"][i]["addr"])
    until(lambda: all(t["type"] != "pc" for t in config.CFG["targets"]))
    until(lambda: lap.told[-1][0] == "refused")


def test_the_server_was_started_again(home):
    lap, i = ready(home)
    computers.LINKS._links.clear()
    until(lambda: len([t for t in lap.told if t[0] == "on"]) == 2)
    lap.client.command("cast", path=home.files[0], index=i)
    until(lambda: lap.vlc.said)


# ── what's opened there by hand ────────────────────────────────────────────

def test_what_was_opened_by_hand_is_never_told_or_touched(home):
    lap, i = ready(home)
    lap.vlc.plays("/home/bob/private.mkv", 50)
    lap.client.command("target", index=i)
    time.sleep(0.2)
    assert "private" not in str(lap.client.status()) and not lap.client.status()["now"]["path"]
    lap.client.command("cast", path=home.files[0], index=i)
    until(lambda: (lap.client.status()["playback_request"] or {}).get("error") == BUSY)
    lap.client.command("transport", action="stop")
    lap.client.command("transport", action="playpause")
    time.sleep(0.2)
    assert not lap.vlc.said and lap.vlc.says["path"] == "/home/bob/private.mkv"


@pytest.mark.parametrize("command", [
    {"do": "start"}, {"do": "_serve"}, {"do": "stop_all"}, {"do": ["play"]}, {"do": "play", "path": 5},
    {"do": "play", "path": "/x.mkv", "resume": -5}, {"do": "play", "path": "/x.mkv", "audio": "1 --x"},
    {"do": "seek_to", "secs": "5&command=x"}, {"do": "play"}, {"do": "volume", "action": {}}])
def test_only_what_it_may_be_told(command):
    vlc = Player([])
    vlc.volume = lambda action: None
    client = SimpleNamespace(request_media=lambda path: {"ok": False, "error": "no"})
    link = Link(client, print, vlc=vlc, relay=SimpleNamespace(), subtitles=SimpleNamespace())
    assert link._do(command)["ok"] is False
    assert not vlc.said


# ── what the server believes ───────────────────────────────────────────────

class Says:
    def __init__(self, answer):
        self.answer = answer

    def there(self, device):
        return True

    def call(self, device, do, timeout, **what):
        return self.answer


@pytest.mark.parametrize("path", ["/etc/passwd", None, 5, "", "http://x/y"])
def test_a_file_thats_not_the_servers_isnt_followed(home, path):
    target = PcTarget(Says({"idle": False, "state": "PLAYING", "pos": 5, "dur": 9, "path": path}))
    assert target.status() == {"idle": True, "busy": False, "closed": True}


def test_odd_numbers_from_it_do_no_harm(home):
    target = PcTarget(Says({"idle": False, "state": {}, "pos": "9", "dur": float("nan"), "path": home.files[0]}))
    said = target.status()
    assert (said["state"], said["pos"], said["dur"]) == ("", 0, 0)


# ── the link itself ────────────────────────────────────────────────────────

def test_what_wasnt_picked_up_in_time_is_never_done():
    links = computers.Links()
    links.join("d", "session")
    with pytest.raises(computers.NoAnswer):
        links.call("d", "stop", 0.05)
    assert links.exchange("d", "session", wait=0) == {}


def test_not_heard_from_its_gone():
    now = [0.0]
    links = computers.Links(clock=lambda: now[0])
    links.join("d", "session")
    now[0] = computers.GONE_S - 1
    assert links.there("d")
    now[0] += 2
    assert not links.there("d")
    with pytest.raises(computers.NoAnswer):
        links.call("d", "status", 5)


def test_a_command_isnt_given_to_a_device_that_was_removed():
    links = computers.Links()
    links.join("d", "session")
    got = []
    thread = threading.Thread(target=lambda: got.append(
        links.exchange("d", "session", wait=5, still=lambda: False)))
    thread.start()
    with pytest.raises(computers.NoAnswer):
        links.call("d", "play", 2)
    thread.join(5)
    assert got == [None]


def test_unconfigured_its_not_there():
    assert PcTarget(computers.Links()).available() == (False, GONE)


# ── all the way, with real VLC ─────────────────────────────────────────────

@pytest.mark.skipif(not (shutil.which("vlc") and shutil.which("ffmpeg")) or os.name != "posix",
                    reason="needs VLC and ffmpeg")
def test_with_real_vlc(home, tmp_path, monkeypatch):
    """Without a window or sound, on a port of its own, and never the VLC that
    someone has open on this computer."""
    for file in home.files[:2]:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc=s=160x90:r=10:d=60",
                        "-f", "lavfi", "-i", "sine=440:d=60", "-c:v", "mpeg4", "-c:a", "flac", file],
                       check=True, timeout=60)
    monkeypatch.setattr(E.probe, "probe", lambda path: {
        "audio": [], "subs": [], "chapters": [], "duration": 60})
    quiet = tmp_path / "vlc-without-a-window"
    quiet.write_text(f'#!/bin/sh\nexec {shutil.which("vlc")} "$@" --intf dummy --vout dummy '
                     '--aout dummy --no-dbus\n')
    quiet.chmod(0o700)
    monkeypatch.setattr(vlc, "VLC_PORT", 0)
    monkeypatch.setattr(vlc, "CONTROL_PATH", str(tmp_path / "vlc-control.json"))
    monkeypatch.setattr(targets, "CASTER_LOG", str(tmp_path / "vlc.log"))
    monkeypatch.setattr(targets, "mpris_running", lambda *a: False)
    monkeypatch.setattr(targets, "vlc_any_status", lambda: {"error": "none"})
    monkeypatch.setattr(platforms, "vlc_exe", lambda: str(quiet))
    monkeypatch.setattr(platforms, "desktop_env", lambda: (None, True))
    own, told = targets.VlcTarget(), []
    link = Link(home.client("b0b", "desktop", "Laptop"), lambda *said: told.append(said), vlc=own)
    link.start()
    phone = home.client("b0b")

    def now(state="PLAYING", low=0, high=60, file=0):
        def check():
            n = phone.status()["now"]
            return n["path"] == home.files[file] and n["state"] == state and low <= n["pos"] <= high and n
        return until(check, 20)
    try:
        i, _ = until(lambda: pc(phone))
        phone.command("cast", path=home.files[0], index=i, resume=10)
        now(low=11, high=20)
        phone.command("jump", secs=30)
        now(low=31, high=40)
        phone.command("transport", action="playpause")
        at = now("PAUSED", low=31)["pos"]
        phone.command("transport", action="playpause")
        now(low=at + 1)
        phone.command("target", index=0)                 # left for the TV: paused
        until(lambda: own.status().get("state") == "PAUSED")
        phone.command("target", index=i)
        now("PAUSED", low=31)
        phone.command("transport", action="playpause")
        phone.command("jump", secs=56)
        now(low=0, high=20, file=1)                      # its end, and the next episode
        phone.command("transport", action="stop")
        until(lambda: own.status()["idle"])
        assert place(home.files[0], "b0b") is None or history.place(home.files[0], "b0b")["finished"]
        assert vlc.vlc_playlist_path() == "" or home.files[0] not in vlc.vlc_playlist_path()
    finally:
        link.stop()
        if own.proc:
            own.proc.kill()
            own.proc.wait(5)
