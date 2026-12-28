"""Who's watching: each person's own history, and whose a playback is."""
import json
import os
import tempfile
import urllib.error
import urllib.request
from types import SimpleNamespace

import pytest

from vizgui import config, engine as E, history, profiles, server_client, webremote
from vizgui.places import Places, whose
from engine_parts import patch_engine

MEDIA = tempfile.TemporaryDirectory()
A, B, C = (os.path.join(MEDIA.name, name) for name in ("a.mkv", "b.mkv", "c.mkv"))
for _file in (A, B, C):
    open(_file, "wb").close()


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONFIG_PATH", str(tmp_path / "config.json"))
    monkeypatch.setattr(config, "CFG", {"targets": [
        {"type": "cast", "name": "Den TV", "addr": "192.0.2.1"}, {"type": "vlc", "name": "VLC", "people": "everyone"}]})
    return tmp_path


class Player:
    """A target that does as it's told."""
    capabilities = E.TargetCapabilities(audio_selection=True, subtitle_selection=True,
                                        chapters=True, native_playlist=False)
    name, handle = "Player", None

    def __init__(self):
        self.started = []

    def available(self):
        return True, ""

    def needs_advance_on_end(self):
        return True

    def native_skip(self):
        return False

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        self.started.append((path, resume))
        return "playing"

    def status(self):
        return {"idle": True, "busy": True}

    def __getattr__(self, name):
        if name.startswith("_") or name in ("began_at", "start_note", "supports_compatibility_learning"):
            raise AttributeError(name)
        return lambda *a, **k: None


@pytest.fixture
def engine(monkeypatch):
    patch_engine(monkeypatch, "web_path_ok", lambda path: True)
    monkeypatch.setattr(E, "unreadable_media", lambda path: "")
    monkeypatch.setattr(E.probe, "probe", lambda path: {"audio": [], "subs": [], "chapters": [],
                                                        "duration": 1300})
    files = [A, B, C]
    monkeypatch.setattr(E.media, "folder_queue", lambda path: files)
    monkeypatch.setattr(E.media, "next_file", lambda p: (files + [None])[files.index(p) + 1])
    monkeypatch.setattr(E.media, "prev_file", lambda p: None)

    def new():
        def run(fn, done=None):
            result = fn()
            if done:
                done(result)
        made = E.Engine(run_async=run, on_change=lambda: None, on_status=lambda text: None)
        made.targets = {"cast": Player(), "vlc": Player()}
        made.poll_cast = lambda routine=False: None
        made._apply_target(config.CFG["targets"][1])
        made.target_index, made.auto_next = 1, True
        return made
    return new


def reach(e, pos, state="PLAYING"):
    """What plays has got to ``pos``."""
    e._awaiting, e._saw_playing = None, True
    e._np_pos, e._np_dur, e._np_state, e._np_playing = pos, 1300, state, state == "PLAYING"
    if e._playback_request:
        e._playback_request["state"] = "playing"


def two():
    return profiles.add("Bob", first="Ann")


# ── the people ─────────────────────────────────────────────────────────────

def test_with_one_person_nothing_shows_and_nothing_changes(folder, engine):
    assert profiles.listing() == [] and profiles.ids() == ["main"]
    e = engine()
    e.web_do("cast", {"path": A})
    reach(e, 300)
    e.remember()
    assert os.listdir(folder).count("history.json") == 1
    assert not [f for f in os.listdir(folder) if f.startswith("history-")]
    assert e.web_status()["profiles"] == []


def test_adding_the_second_person_names_the_first_too(folder):
    history.record(A, 300, 1300)
    bob = two()
    assert [(p["id"], p["name"]) for p in profiles.listing()] == [("main", "Ann"), (bob, "Bob")]
    assert len({p["color"] for p in profiles.listing()}) == 2
    assert history.resume_pos(A) == 300 and history.resume_pos(A, bob) == 0   # what was watched is Ann's
    assert json.loads((folder / "config.json").read_text())["profiles"][1]["name"] == "Bob"


@pytest.mark.parametrize("name", ["", "   ", "\n", "ann", " BOB "])
def test_a_name_is_needed_and_told_apart(name):
    two()
    before = profiles.listing()
    with pytest.raises(profiles.ProfileError):
        profiles.add(name)
    assert profiles.listing() == before


def test_renaming_keeps_the_history():
    bob = two()
    history.record(A, 300, 1300, who=bob)
    profiles.edit(bob, name="Robert", color=profiles.COLORS[5])
    assert profiles.listing()[1] == {"id": bob, "name": "Robert", "color": profiles.COLORS[5],
                                      "no_takeover": False}
    profiles.edit(bob, name="robert")                    # their own name, written differently
    assert history.resume_pos(A, bob) == 300


def test_removing_someone_takes_their_history_and_only_theirs(folder):
    bob, eve = two(), profiles.add("Eve")
    for who in ("main", bob, eve):
        history.record(A, 300, 1300, who=who)
    profiles.remove(bob)
    assert not (folder / f"history-{bob}.json").exists()
    assert history.resume_pos(A) == history.resume_pos(A, eve) == 300
    assert profiles.resolve(bob) == "main"
    with pytest.raises(profiles.ProfileError):
        profiles.remove("main")
    profiles.remove(eve)
    assert profiles.listing() == []                      # alone again: nothing shows


def test_a_history_file_name_is_never_made_of_anything_else():
    for who in ("../../x", "", "a/b", "é", None, "a.b"):
        with pytest.raises(ValueError):
            history.record(A, 300, 1300, who=who)
        assert profiles.resolve(who) == "main"


@pytest.mark.parametrize("saved", ["people", {"id": 1}, [None, 3, {"id": "../x", "name": "X"},
                                                         {"id": "b0b"}, {"id": "b0b", "name": 4}]])
def test_a_config_written_by_hand_doesnt_break_it(saved):
    config.CFG["profiles"] = saved
    assert profiles.ids() == ["main"]


# ── whose a playback is ────────────────────────────────────────────────────

def test_the_same_episode_has_a_place_for_each(engine):
    bob, e = two(), engine()
    e.web_do("cast", {"path": A})
    reach(e, 900)
    e.web_do("cast", {"path": A, "who": bob, "take_over": True})     # from the start, for Bob
    reach(e, 100)
    e.remember()
    assert history.resume_pos(A) == 900 and history.resume_pos(A, bob) == 100


def test_it_stays_with_whoever_pressed_play(engine):
    """The next episode, Next pressed by someone else, another audio track."""
    bob, e = two(), engine()
    e.web_do("cast", {"path": A, "who": bob})
    reach(e, 1295)
    e.on_ended()                                         # auto-next
    reach(e, 400)
    e.web_do("transport", {"action": "next", "who": "main"})
    assert e.web_status()["now"]["who"] == bob
    reach(e, 200)
    e.select_audio(1)
    reach(e, 250)
    e.remember()
    assert history.load() == {}
    assert {k: v["pos"] for k, v in history.load(bob).items()} == {A: 1295, B: 400, C: 250}


def test_a_restart_still_knows_whose_it_is(engine):
    bob, e = two(), engine()
    e.set_target_index(0)
    e.web_do("cast", {"path": A, "who": bob})
    reach(e, 300)
    e.remember()
    again = engine()
    again.set_target_index(0)
    again.recover_cast_item({"file": "pipe_output", "state": "PLAYING"})
    reach(again, 500)
    again.remember()
    assert history.load() == {} and history.resume_pos(A, bob) == 500
    # Recognized by its name alone: the one who watched it last.
    history.clear_current()
    third = engine()
    third.places = Places(keep=False)
    third.set_target_index(0)
    third.recover_cast_item({"file": "a.mkv", "state": "PLAYING"})
    assert third.places.who == bob


def test_what_vlc_was_left_with_is_still_theirs_after_a_restart(engine):
    bob, e = two(), engine()
    e.places.on(config.CFG["targets"][1])
    e.web_do("cast", {"path": A, "who": bob})            # in the VLC here
    reach(e, 300, "PAUSED")
    e.set_target_index(0)                                # then something for Ann on the TV
    e.web_do("cast", {"path": B})
    e.places.save()
    again = Places()
    assert again.who == "main"
    again.on(config.CFG["targets"][1])
    assert again.who == bob
    profiles.remove(bob)
    again.on(config.CFG["targets"][0]), again.on(config.CFG["targets"][1])
    assert again.who == "main"


def test_play_after_stop_goes_on_for_the_same_person(engine):
    bob, e = two(), engine()
    e.web_do("cast", {"path": A, "who": bob})
    reach(e, 500)
    e._user_stopped = True
    e.on_ended(finished=False)
    e._np_state = ""
    e.web_do("transport", {"action": "playpause", "who": "main"})
    assert e.active.started[-1] == (A, 500) and e.places.who == bob


def test_a_computers_reports_count_for_who_started_it_there(engine):
    bob, e = two(), engine()
    report = {"path": A, "dur": 1300, "player": "laptop", "session": 1, "playing": True}
    e.web_do("progress", dict(report, pos=100, seq=1, who=bob))
    e.web_do("progress", dict(report, pos=160, seq=2, who=bob))
    e.web_do("progress", dict(report, pos=60, seq=3, session=2, who="main"))
    assert history.resume_pos(A) == 60 and history.resume_pos(A, bob) == 160
    place = e.web_do("arrive", {"player": "laptop", "path": A, "who": bob})["place"]
    assert place["pos"] == 160 and place["yours"]


def test_lists_and_clearing_are_ones_own(engine):
    bob, e = two(), engine()
    history.record(B, 100, 1300)
    e.web_do("cast", {"path": A, "who": bob})
    reach(e, 300)
    e.remember()
    assert [i["path"] for i in e.web_history()] == [B]
    assert [(i["path"], i.get("playing")) for i in e.web_history(bob)] == [(A, True)]
    e.web_do("forget", {"path": B, "who": bob})          # not his to forget
    assert history.resume_pos(B) == 100
    e.web_do("clear", {"who": "main"})
    assert history.load() == {} and history.resume_pos(A, bob) == 300
    assert e.places.owner(A, bob) == e.places.writer


def test_someone_removed_while_watching_leaves_no_file_behind(folder, engine):
    bob, e = two(), engine()
    e.web_do("cast", {"path": A, "who": bob})
    reach(e, 300)
    e.remember()
    assert e.web_do("profile_remove", {"id": bob}) == {"ok": True}
    reach(e, 400)
    e.remember()
    assert not (folder / f"history-{bob}.json").exists() and history.load() == {}


def test_names_of_starts_say_whose_they_are():
    p = Places(keep=False)
    p.new_turn(A)
    assert whose(p.writer) == "main" and p.writer.count(":") == 2      # as older versions wrote it
    p.new_turn(A, who="b0b")
    assert whose(p.writer) == "b0b"
    for old in ("server:12ab:3", "player:x:7", "file:/a:b/c:d", "file:x:y:b0b"):
        assert whose(old) == "main"


# ── over the network ───────────────────────────────────────────────────────

@pytest.fixture
def web(engine, monkeypatch):
    e = engine()
    config.CFG["web"] = {"token": "test-token"}
    win = SimpleNamespace(web_status=e.web_status, web_history=e.web_history, web_dispatch=e.web_do)
    monkeypatch.setattr(webremote, "web_library", lambda refresh, who: {"ok": True, "who": who})
    httpd = webremote.start_web_server(win, 0)
    yield e, httpd.server_port
    httpd.shutdown()
    httpd.server_close()


def ask(port, path, who=None, payload=None):
    headers = {"X-Viz-Token": "test-token", "Content-Type": "application/json"}
    headers.update({"X-Viz-Profile": who} if who else {})
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers,
                                     data=payload and json.dumps(payload).encode())
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        return json.load(exc)


def test_a_device_says_whos_watching(web):
    e, port = web
    bob = ask(port, "/api/cmd", payload={"kind": "profile_add", "name": "Bob", "first": "Ann"})["id"]
    assert [p["name"] for p in ask(port, "/api/status")["profiles"]] == ["Ann", "Bob"]
    ask(port, "/api/cmd", bob, {"kind": "cast", "path": A})
    assert ask(port, "/api/status")["now"]["who"] == bob
    assert [ask(port, "/api/library", who)["who"] for who in (bob, None, "nobody", "../x")] == [
        bob, "main", "main", "main"]
    refused = ask(port, "/api/cmd", payload={"kind": "profile_add", "name": "bob"})
    assert refused == {"ok": False, "error": "There's already someone called bob"}


def test_the_app_remembers_who_was_picked(web, folder):
    e, port = web
    bob = two()
    client = server_client.ServerClient(port=port, token="test-token")
    server_client.pick_profile(client, bob)
    client.command("cast", path=A)
    assert e.places.who == bob
    assert json.loads((folder / "config.json").read_text())["profile"] == bob
    assert server_client.ServerClient(port=port, token="test-token").profile == bob
    with pytest.raises(server_client.ServerRefused, match="^There's already someone called Ann$"):
        client.command("profile_add", name="Ann")        # not "HTTP Error 409: Conflict"


def test_a_press_in_the_app_counts_for_who_pressed(web, monkeypatch):
    from vizgui import remote_controller
    waiting, sent = [], []
    client = SimpleNamespace(profile="main", command_for_server=lambda server, kind, **p: sent.append(p["who"]))
    monkeypatch.setattr(remote_controller, "run_async", lambda fn, done=None: waiting.append(fn))
    link = remote_controller.RemoteController(client)
    link.connected, link._server = True, {"id": "s"}
    link.command("transport", action="stop")
    client.profile = "b0b"                               # before it went out
    waiting.pop()()
    assert sent == ["main"]


def test_the_app_on_someones_computer_is_theirs(web, folder):
    """Whoever was picked there before it was said whose it is."""
    from PySide6.QtWidgets import QApplication
    from test_qml_interface import settle
    from vizgui import devices
    from vizgui.qmlbridge.backend import RemoteBackend
    from vizgui.qmlbridge.people import PeopleModel
    from vizgui.remote_controller import RemoteController
    QApplication.instance() or QApplication([])
    _, port = web
    bob = two()
    client = server_client.ServerClient(port=port, token=devices.issue("Bob's", "desktop", who=bob))
    server_client.pick_profile(client, "main")
    link = RemoteController(client)
    window = RemoteBackend(link)
    people = PeopleModel(window)
    link.start()
    try:
        for _ in range(40):
            settle(50)
            if people.locked:
                break
        assert people.locked and client.profile == bob and people.current["name"] == "Bob"
    finally:
        link.stop() if hasattr(link, "stop") else window.close()


def test_the_app_hears_that_someone_else_is_watching(web, folder):
    """All of the way: the server's answer, the connection, the window."""
    from PySide6.QtWidgets import QApplication
    from test_qml_interface import settle
    from vizgui.qmlbridge.backend import RemoteBackend
    from vizgui.qmlbridge.watching import InUseModel
    from vizgui.remote_controller import RemoteController
    QApplication.instance() or QApplication([])
    e, port = web
    bob = two()
    e.web_do("cast", {"path": A})
    client = server_client.ServerClient(port=port, token="test-token")
    server_client.pick_profile(client, bob)
    link = RemoteController(client)
    window = RemoteBackend(link)
    asks, said = InUseModel(window), []
    window.message.connect(lambda tone, text: said.append((tone, text)))
    link.start()
    for _ in range(100):
        settle(20)
        if link.connected and not asks.asking:
            window.command("cast", path=B, resume=0)
        if asks.asking:
            break
    link.close()
    assert asks.asking and asks.title.startswith("Ann is watching on") and e.places.who == "main"
    assert not [s for s in said if s[0] == "error"]
