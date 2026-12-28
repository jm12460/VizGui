"""An engine for each screen of the server (vizgui/screens.py): what plays on
one has nothing to do with the others. Made-up files and addresses only."""
import json
import os
import time

import pytest

from vizgui import config, engine as E, history
from vizgui.playback.targets import CastTarget, VlcTarget
from vizgui.places import FILE
from vizgui.screens import Screens, ScreenEngine

DEN, BED = ({"type": "cast", "name": f"{name} TV", "addr": f"192.0.2.{n}"}
            for n, name in enumerate(("Den", "Bedroom"), 1))
VLC = {"type": "vlc", "name": "VLC (server)", "people": "everyone"}
GONE = {"idle": True, "busy": True, "error": "i/o timeout"}


class Tv:
    """What the Cast adapter of one engine says and is told."""
    name, capabilities, handle, live = "Cast", CastTarget.capabilities, None, False
    supports_compatibility_learning = True
    device = {}

    def __init__(self, said):
        self.said, self.says = said, {"idle": True, "busy": False}

    def _note(self, what, *args):
        self.said.append((self.device.get("name"), what, *args))

    def available(self):
        return True, ""

    def start_guarded(self, path, items, auto_next, resume=0, audio=None, sub=None, **_):
        self._note("start", os.path.basename(path), int(resume))
        self.plays(path, resume)
        return "playing"

    def plays(self, path, pos, state="PLAYING"):
        self.says = {"idle": False, "state": state, "pos": int(pos), "dur": 1300, "live": False,
                     "file": os.path.basename(path), "content_id": f"http://192.0.2.9:1/{path}"}

    def status(self):
        self._note("status")
        return dict(self.says)

    def seek_to(self, secs):
        self._note("seek_to", secs)
        self.says["pos"] = secs
        return True, ""

    def stop(self):
        self._note("stop")
        self.says = {"idle": True, "busy": False}
        return True, ""

    def stop_left(self, device, content_id=None, handle=None):
        self._note("stop_left")
        if self.says is GONE:
            return {"stopped": False, "error": "i/o timeout"}
        said, self.says = self.says, {"idle": True, "busy": False}
        return {"stopped": not said["idle"], "pos": said.get("pos"), "live": False}

    def shutdown(self):
        self._note("shutdown")

    def needs_advance_on_end(self):
        return True

    def sender_matches_content(self, content_id):
        return True


class Vlc(Tv):
    name, capabilities = "VLC", VlcTarget.capabilities
    device = {"name": "VLC"}

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        self._note("start", os.path.basename(path), int(resume))
        self.plays(path, resume)
        return "playing"

    def plays(self, path, pos, state="PLAYING"):
        super().plays(path, pos, state)
        self.says["path"] = path
        del self.says["content_id"]

    def pause_only(self):
        self._note("pause")
        self.says["state"] = "PAUSED"

    def needs_advance_on_end(self):
        return False


class Server:
    """Screens as the server has them; each one's work waits for ``settle``."""
    def __init__(self, vlc=None):
        self.said, self.jobs, self.now = [], {}, 0.0
        self.server_vlc = vlc or Vlc(self.said)
        self.server_vlc.said = self.said
        self.screens = Screens(self._engine, clock=lambda: self.now)
        self.screens.start([0, 1, 2])
        self.settle()

    def _engine(self, screens):
        jobs = []
        e = ScreenEngine(screens, run_async=lambda fn, done=None: jobs.append((fn, done)))
        self.jobs[e] = jobs
        e.targets = {"cast": Tv(self.said), "vlc": self.server_vlc}
        return e

    def settle(self, *engines):
        """Do the work that waits (of ``engines``, or all of it)."""
        while any(self.jobs[e] for e in engines or self.jobs):
            for e in engines or list(self.jobs):
                if self.jobs[e]:
                    fn, done = self.jobs[e].pop(0)
                    result = fn()
                    if done:
                        done(result)

    def poll(self):
        self.screens.poll()
        self.settle()

    def do(self, kind, settle=True, **payload):
        answer = self.screens.of(payload.get("who") or "main").web_do(kind, payload)
        if settle:
            self.settle()
        return answer

    def play(self, i, path, pos=0, who="main", **payload):
        self.do("target", index=i, who=who)
        return self.do("cast", path=path, resume=pos, who=who, **payload)

    def status(self, who="main"):
        return self.screens.of(who).web_status(who)

    def tv(self, i):
        return self.screens.on(i).targets["cast"]

    def told(self, what):
        return [s for s in self.said if s[1] == what]


@pytest.fixture
def episodes(monkeypatch, tmp_path):
    files = [str(tmp_path / f"Show S01E0{n}.mkv") for n in range(1, 5)]
    for file in files:
        with open(file, "w") as f:
            f.write("x")
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current_playback.json"))
    monkeypatch.setattr(config, "CFG", {"auto_next": True, "targets": [DEN, BED, VLC], "profiles": [
        {"id": "main", "name": "Ann"}, {"id": "b0b", "name": "Bob"}]})
    from engine_parts import patch_engine
    patch_engine(monkeypatch, "web_path_ok", lambda path: path in files)
    patch_engine(monkeypatch, "save_config", lambda cfg: None)
    tracks = {"audio": [], "subs": [], "chapters": [], "duration": 1300}
    monkeypatch.setattr(E.probe, "probe", lambda path: tracks)
    monkeypatch.setattr(E.probe, "probe_with_profile", lambda path: {
        "tracks": tracks, "profile": None, "elapsed": 0.0})
    monkeypatch.setattr(E.media, "folder_queue", lambda path: [path])
    monkeypatch.setattr(E.media, "next_file", lambda path: (
        files[files.index(path) + 1:] + [None])[0])
    return files


def place(path, who="main"):
    return (history.load(who).get(path) or {}).get("pos")


def notes(name="current_playback.json"):
    with open(os.path.join(os.path.dirname(history.CURRENT_PATH), name)) as f:
        return json.load(f)["screens"]


# ── two at once ───────────────────────────────────────────────────────────

def test_two_tvs_each_keep_their_own_place(episodes):
    s = Server()
    s.play(0, episodes[0], who="main")
    s.play(1, episodes[2], who="b0b")
    s.tv(0).plays(episodes[0], 300)
    s.tv(1).plays(episodes[2], 700)
    s.poll()
    den, bed = s.screens.on(0), s.screens.on(1)
    assert (den._now_path, den.playback_position()) == (episodes[0], 300)
    assert (bed._now_path, bed.playback_position()) == (episodes[2], 700)
    s.screens.shutdown()
    assert place(episodes[0]) == 300 and place(episodes[2], "b0b") == 700
    assert place(episodes[2]) is None and place(episodes[0], "b0b") is None
    assert den.places.writer != bed.places.writer


def test_the_status_says_what_plays_on_every_screen(episodes):
    s = Server()
    s.play(0, episodes[0], who="main")
    s.play(1, episodes[2], who="b0b")
    s.tv(0).plays(episodes[0], 300)
    s.poll()
    mine, theirs = s.status(), s.status("b0b")
    assert mine["target_index"] == 0 and mine["now"]["path"] == episodes[0]
    assert theirs["target_index"] == 1 and theirs["now"]["path"] == episodes[2]
    status = mine
    assert status["screens"] == theirs["screens"]
    assert [(p["i"], p["who"], p["path"], p["state"]) for p in status["screens"]] == [
        (0, "main", episodes[0], "PLAYING"), (1, "b0b", episodes[2], "PLAYING")]
    assert status["screens"][0]["pos"] == 300 and status["screens"][0]["dur"] == 1300


def test_resume_goes_on_from_where_they_are_with_it_by_now(episodes):
    """The page may have been open since before (``resume`` is what it shows)."""
    s = Server()
    history.record(episodes[0], 122, 1312)
    history.record(episodes[0], 700, 1312, who="b0b")
    engine, asked = s.screens.of(), []
    engine._play = lambda who, p: asked.append(p["resume"]) or {"ok": True}
    engine.web_do("cast", {"path": episodes[0], "resume": 25, "saved": True})
    engine.web_do("cast", {"path": episodes[0], "resume": 25, "saved": True, "who": "b0b"})
    engine.web_do("cast", {"path": episodes[0], "resume": 0})        # Start over
    engine.web_do("cast", {"path": episodes[0], "resume": 25})       # an exact place
    history.record(episodes[0], 1312, 1312)
    engine.web_do("cast", {"path": episodes[0], "resume": 25, "saved": True})
    engine.web_do("cast", {"path": episodes[1], "resume": 25, "saved": True})     # forgotten since
    assert asked == [122, 700, 0, 25, 0, 0]
    del engine._play
    s.play(1, episodes[2])                           # playing on another of their screens
    s.tv(1).plays(episodes[2], 306)
    s.poll()
    assert s.screens.of().saved_place(episodes[2]) == 306
    assert s.screens.of("b0b").saved_place(episodes[2], "b0b") == 0


def test_the_history_has_the_place_by_now_of_every_screen_of_ones_own(episodes):
    s = Server()
    for i, path, who in ((0, episodes[0], "main"), (1, episodes[2], "main"), (2, episodes[1], "b0b")):
        s.play(i, path, who=who)
    s.tv(0).plays(episodes[0], 300)
    s.tv(1).plays(episodes[2], 200)
    s.poll()
    for engine in s.screens.engines:
        engine.remember()
    s.tv(0).plays(episodes[0], 306)                          # since it was saved
    s.poll()
    items = {i["path"]: i for i in s.screens.of().web_history()}
    assert items[episodes[2]]["pos"] == 200 and items[episodes[2]]["playing"]      # the one picked
    assert items[episodes[0]]["pos"] == 306 and "playing" not in items[episodes[0]]
    assert episodes[1] not in items


def test_a_tv_that_isnt_picked_goes_on_to_the_next_episode_for_its_own_viewer(episodes):
    s = Server()
    s.play(0, episodes[0], who="b0b")
    s.play(1, episodes[3], who="main")
    s.tv(0).plays(episodes[0], 1299)
    s.poll()
    s.tv(0).says = {"idle": True, "busy": False}
    s.poll()
    assert ("Den TV", "start", "Show S01E02.mkv", 0) in s.said
    assert s.screens.on(0).places.who == "b0b"
    assert s.screens.on(1)._now_path == episodes[3]
    assert history.load("b0b")[episodes[0]]["finished"]


def test_auto_next_is_one_setting_for_every_screen(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.play(1, episodes[2])
    s.do("autonext", on=False)
    assert [e.auto_next for e in s.screens.engines] == [False, False]


def test_stop_only_stops_the_screen_thats_picked(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.play(1, episodes[2])
    s.do("transport", action="stop")
    s.poll()
    assert [who for who, *_ in s.told("stop")] == ["Bedroom TV"]
    assert s.screens.on(0)._now_path == episodes[0] and s.screens.on(1)._now_path is None


def test_a_tv_that_doesnt_answer_holds_up_no_other(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.play(1, episodes[2])
    den, bed = s.screens.on(0), s.screens.on(1)
    s.screens.poll()                             # the Den's answer doesn't come
    s.do("jump", secs=600, settle=False)
    s.settle(bed)
    assert s.jobs[den] and not s.jobs[bed]
    assert ("Bedroom TV", "seek_to", 600) in s.said and bed.playback_position() == 600


def test_only_screens_in_use_are_asked(episodes):
    s = Server()
    s.do("target", index=1)
    s.said.clear()
    s.poll()
    assert [who for who, *_ in s.told("status")] == ["Bedroom TV"]


def test_a_tv_thats_gone_is_asked_less_often(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.do("target", index=1)
    s.tv(0).says = GONE
    s.poll()
    assert s.screens.on(0)._receiver_unreachable
    for gone, times in ((10, 10), (300, 1)):     # just now it may be back any moment
        s.said.clear()
        for n in range(10):
            s.now = time.monotonic() + gone + 3 * n
            s.poll()
        asked = [who for who, *_ in s.told("status")]
        assert asked.count("Bedroom TV") == 10 and asked.count("Den TV") == times


# ── someone else is watching there ────────────────────────────────────────

@pytest.fixture
def ann_in_the_den(episodes):
    """Ann ("main") is at 5:00 of the first episode there; Bob picks that TV."""
    s = Server()
    s.play(0, episodes[0], who="main")
    s.tv(0).plays(episodes[0], 300)
    s.poll()
    s.do("target", index=0, who="b0b")
    s.said.clear()
    return s


def test_play_where_someone_else_is_watching_is_refused_with_what_they_watch(ann_in_the_den, episodes):
    s = ann_in_the_den
    answer = s.do("cast", path=episodes[2], who="b0b")
    assert (answer["ok"], answer["reason"]) == (False, "in_use")
    found = answer["screen"]
    assert (found["who"], found["path"], found["pos"], found["dur"], found["state"]) == (
        "main", episodes[0], 300, 1300, "PLAYING")
    assert "Ann is watching" in answer["error"] and "Den TV" in answer["error"]
    assert not s.told("start") and s.screens.on(0)._now_path == episodes[0]


def test_taking_over_saves_their_place_and_tells_them(ann_in_the_den, episodes):
    s = ann_in_the_den
    s.tv(0).plays(episodes[0], 345)
    s.poll()
    assert s.do("cast", path=episodes[2], who="b0b", take_over=True)["ok"]
    assert ("Den TV", "start", "Show S01E03.mkv", 0) in s.said
    assert place(episodes[0]) == 345 and place(episodes[0], "b0b") is None
    taken = s.status()["taken"]
    assert (taken["by"], taken["on"], taken["path"], taken["pos"]) == ("b0b", "Den TV", episodes[0], 345)
    assert s.status("b0b")["taken"] is None
    s.do("taken_ok")
    assert s.status()["taken"] is None


def test_whoever_was_taken_over_can_go_on_on_another_screen(ann_in_the_den, episodes):
    s = ann_in_the_den
    s.do("cast", path=episodes[2], who="b0b", take_over=True)
    s.do("target", index=1)
    offer = s.status()["handoff"]
    assert (offer["path"], offer["pos"], offer["on"]) == (episodes[0], 300, "Den TV")
    assert s.status()["taken"] is None and s.status("b0b")["handoff"] is None
    s.do("cast", path=offer["path"], resume=offer["pos"])
    assert ("Bedroom TV", "start", "Show S01E01.mkv", 300) in s.said
    assert s.screens.on(0)._now_path == episodes[2]          # Bob's goes on


def test_it_goes_both_ways(ann_in_the_den, episodes):
    s = ann_in_the_den
    s.do("cast", path=episodes[2], who="b0b", take_over=True)
    assert s.do("cast", path=episodes[0])["reason"] == "in_use"
    assert s.do("cast", path=episodes[0], resume=300, take_over=True)["ok"]
    assert s.status("b0b")["taken"]["by"] == "main" and s.status()["taken"] is None


def test_your_own_and_a_free_screen_never_ask(ann_in_the_den, episodes):
    s = ann_in_the_den
    assert s.do("cast", path=episodes[1])["ok"]              # Ann, another episode
    s.do("target", index=1, who="b0b")
    assert s.do("cast", path=episodes[2], who="b0b")["ok"]   # Bob, on the other TV
    s.do("transport", action="stop")
    s.poll()
    s.do("target", index=0, who="b0b")
    assert s.do("cast", path=episodes[3], who="b0b")["ok"]   # she has stopped


def test_anyone_can_still_pause_and_stop_it(ann_in_the_den, episodes):
    s = ann_in_the_den
    s.do("transport", action="stop", who="b0b")
    s.poll()
    assert s.told("stop") and s.screens.on(0)._now_path is None and place(episodes[0]) == 300


def test_dont_let_others_take_over_counts_until_its_paused_for_half_an_hour(ann_in_the_den, episodes):
    s = ann_in_the_den
    assert s.do("profile_edit", id="main", no_takeover=True)["ok"]
    refused = s.do("cast", path=episodes[2], who="b0b", take_over=True)
    assert refused["reason"] == "in_use" and refused["screen"]["protected"]
    s.tv(0).plays(episodes[0], 300, "PAUSED")
    s.poll()
    den = s.screens.on(0)
    den._paused_at -= 29 * 60
    assert s.status("b0b")["screens"][0]["protected"]
    den._paused_at -= 2 * 60
    shown = s.status("b0b")["screens"][0]
    assert not shown["protected"] and shown["paused_s"] >= 31 * 60
    assert s.do("cast", path=episodes[2], who="b0b", take_over=True)["ok"]


def test_continue_here_doesnt_stop_what_someone_else_has_started_there(ann_in_the_den, episodes):
    s, answers = ann_in_the_den, []
    s.do("cast", path=episodes[0], who="b0b", take_over=True)    # the same episode
    s.tv(0).plays(episodes[0], 20)
    s.poll()
    s.do("target", index=1)
    s.said.clear()
    s.do("cast", path=episodes[0], resume=300, move_from=0)
    assert ("Bedroom TV", "start", "Show S01E01.mkv", 300) in s.said
    s.screens.of().take_left({"path": episodes[0], "index": 0, "who": "main"}, answers.append)
    assert answers == [{"ok": True}] and s.screens.on(0)._now_path == episodes[0]
    assert not [said for said in s.said if said[0] == "Den TV" and said[1].startswith("stop")]


def test_a_look_at_someones_vlc_doesnt_pause_it(episodes):
    s = Server()
    s.play(2, episodes[0], who="main")
    s.do("target", index=2, who="b0b")
    s.do("target", index=1, who="b0b")
    assert not s.told("pause")
    s.do("target", index=1, who="main")
    assert s.told("pause")
    s.do("target", index=2, who="b0b")                       # she left it: it's not shown
    s.poll()
    assert s.status("b0b")["now"]["path"] == "" and not s.status("b0b")["screens"]


@pytest.fixture
def ann_left_vlc(episodes):
    """Ann was at 5:00 in the server's VLC, and picked the Den TV; Bob picks VLC."""
    s = Server()
    s.play(2, episodes[0], who="main")
    s.server_vlc.plays(episodes[0], 300)
    s.poll()
    s.do("target", index=0, who="main")
    s.server_vlc.plays(episodes[0], 300, "PAUSED")
    s.poll()
    s.do("target", index=2, who="b0b")
    s.poll()
    s.said.clear()
    return s


def test_what_someone_left_paused_in_vlc_asks_too(ann_left_vlc, episodes):
    s = ann_left_vlc
    answer = s.do("cast", path=episodes[2], who="b0b")
    found = answer["screen"]
    assert (answer["ok"], answer["reason"], found["left"], found["protected"]) == (False, "in_use", True, False)
    assert (found["i"], found["who"], found["path"], found["pos"], found["dur"], found["state"]) == (
        2, "main", episodes[0], 300, 1300, "PAUSED")
    assert "Ann left" in answer["error"] and not s.told("start")
    assert s.do("cast", path=episodes[2], who="b0b", take_over=True)["ok"]
    assert ("VLC", "start", "Show S01E03.mkv", 0) in s.said and place(episodes[0]) == 300
    assert s.status()["taken"] is None                       # she had gone elsewhere herself


def test_what_someone_left_in_vlc_says_how_long_its_been_paused_and_is_never_kept(ann_left_vlc, episodes):
    s = ann_left_vlc
    s.do("profile_edit", id="main", no_takeover=True)
    s.do("target", index=2)                                  # she looks in, and leaves again
    s.poll()
    s.do("target", index=0)
    s.poll()
    s.screens.on(2)._parked["since"] -= 720
    found = s.do("cast", path=episodes[2], who="b0b")["screen"]
    assert 720 <= found["paused_s"] < 730 and not found["protected"]     # one screen each


def test_what_was_left_in_vlc_doesnt_ask_once_its_watched_elsewhere(ann_left_vlc, episodes):
    s = ann_left_vlc
    s.do("cast", path=episodes[0], resume=300)               # Ann goes on with it on the Den TV
    s.tv(0).plays(episodes[0], 400)
    s.poll()
    assert s.do("cast", path=episodes[2], who="b0b")["ok"]


def test_ones_own_video_left_in_vlc_or_a_closed_vlc_doesnt_ask(ann_left_vlc, episodes):
    s = ann_left_vlc
    s.server_vlc.says = {"idle": True, "busy": False}        # closed by hand
    s.poll()
    assert s.do("cast", path=episodes[3], who="b0b")["ok"]
    s = Server()
    s.play(2, episodes[0], who="b0b")
    s.do("target", index=0, who="b0b")
    s.do("target", index=2, who="b0b")
    assert s.do("cast", path=episodes[2], who="b0b")["ok"]


def test_everyones_screen_is_remembered_and_forgotten_with_them(episodes):
    s = Server()
    s.do("target", index=0, who="main")
    s.do("target", index=1, who="b0b")
    s = Server()
    assert s.status()["target_index"] == 0 and s.status("b0b")["target_index"] == 1
    assert s.do("profile_remove", id="b0b")["ok"]
    assert "b0b" not in s.screens._picked
    with open(os.path.join(os.path.dirname(history.CURRENT_PATH), FILE)) as f:
        assert set(json.load(f)["picked"]) == {"main"}


# ── from one screen to another ────────────────────────────────────────────

def test_continue_here_takes_it_from_a_tv_thats_still_followed(episodes):
    s = Server()
    s.play(0, episodes[0], who="b0b")
    s.do("target", index=1, who="b0b")
    s.tv(0).plays(episodes[0], 450)              # further than it was last seen
    s.do("cast", path=episodes[0], resume=400, move_from=0, who="b0b")
    assert [x for x in s.said if x[1] in ("start", "stop_left")][-2:] == [
        ("Den TV", "stop_left"), ("Bedroom TV", "start", "Show S01E01.mkv", 450)]
    s.poll()
    assert s.screens.on(0)._now_path is None and s.screens.on(1)._now_path == episodes[0]
    assert s.screens.of().web_status()["still_playing"] == ""
    assert ("Den TV", "start", "Show S01E02.mkv", 0) not in s.said    # stopped, not ended


def test_continue_here_from_a_tv_that_has_just_ended_uses_the_place_it_had(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.do("target", index=1)
    s.tv(0).plays(episodes[0], 900)
    s.poll()
    s.tv(0).says = {"idle": True, "busy": False}
    s.do("cast", path=episodes[0], resume=400, move_from=0)
    assert ("Bedroom TV", "start", "Show S01E01.mkv", 900) in s.said


def test_continue_here_from_a_tv_thats_gone_says_it_may_still_play(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.tv(0).plays(episodes[0], 450)
    s.poll()
    s.do("target", index=1)
    s.tv(0).says = GONE
    s.do("cast", path=episodes[0], resume=440, move_from=0)
    assert ("Bedroom TV", "start", "Show S01E01.mkv", 450) in s.said
    assert s.screens.of().web_status()["still_playing"] == "Den TV"


def test_continue_here_on_the_screen_it_came_from_lets_it_play(episodes):
    """Someone else picked that one again just before."""
    s = Server()
    s.play(0, episodes[0])
    s.tv(0).plays(episodes[0], 780)
    s.poll()
    s.said.clear()
    assert s.do("cast", path=episodes[0], resume=0, move_from=0)["ok"]
    assert not s.told("start") and s.screens.of().playback_position() == 780


def test_a_start_goes_on_when_another_screen_is_picked(episodes):
    s = Server()
    s.do("cast", path=episodes[0], resume=100, settle=False)
    s.do("target", index=1)
    s.poll()
    assert ("Den TV", "start", "Show S01E01.mkv", 100) in s.said and not s.told("stop")
    assert s.screens.on(0)._now_path == episodes[0] and s.screens.on(1)._now_path is None


def test_a_start_thats_continued_elsewhere_is_ended_where_it_was(episodes):
    s = Server()
    s.do("cast", path=episodes[0], resume=100, settle=False)
    s.do("target", index=1, settle=False)
    s.do("cast", path=episodes[0], resume=100, move_from=0)
    s.poll()
    assert s.told("start")[-1] == ("Bedroom TV", "start", "Show S01E01.mkv", 100)
    assert ("Den TV", "stop") in s.said and s.screens.on(0)._now_path is None
    assert s.screens.on(0).web_status()["playback_request"]["error"] is None


def test_vlc_is_paused_when_its_left_and_shown_again_when_its_picked(episodes):
    s = Server()
    s.play(2, episodes[0])
    s.server_vlc.plays(episodes[0], 250)
    s.poll()
    s.do("target", index=0)
    assert s.told("pause") and place(episodes[0]) == 250
    s.poll()
    assert not s.screens.of().web_status()["screens"]     # nothing plays anywhere
    s.do("target", index=2)
    now = s.screens.of().web_status()["now"]
    assert (now["path"], now["state"], now["pos"]) == (episodes[0], "PAUSED", 250)


def test_what_vlc_was_paused_at_isnt_shown_once_something_else_has_played(episodes):
    s = Server()
    s.play(2, episodes[0])
    s.server_vlc.plays(episodes[0], 250)
    s.poll()
    s.play(0, episodes[2])
    s.do("target", index=2)
    s.poll()
    assert s.screens.of().web_status()["now"]["path"] == ""
    s.server_vlc.says["state"] = "PLAYING"       # by hand: then it is
    s.poll()
    assert s.screens.of().web_status()["now"]["path"] == episodes[0]


def test_continue_here_from_vlc_starts_where_it_was_paused(episodes):
    s = Server()
    s.play(2, episodes[0])
    s.server_vlc.plays(episodes[0], 250)
    s.poll()
    s.do("target", index=0)
    s.do("cast", path=episodes[0], resume=240, move_from=2)
    assert ("Den TV", "start", "Show S01E01.mkv", 250) in s.said


def test_vlc_opened_as_it_was_left_is_paused_too(episodes, monkeypatch):
    opened = []
    monkeypatch.setattr(E, "pause_opening", opened.append)
    s = Server()
    s.do("target", index=2)
    s.do("cast", path=episodes[0], resume=100, settle=False)
    s.do("target", index=0)                      # while it's still being opened
    assert opened == [s.server_vlc]
    s.do("target", index=2)
    s.do("cast", path=episodes[1], settle=False)
    s.do("target", index=0, settle=False)
    s.do("target", index=2)                      # back before it was: it plays on
    assert opened == [s.server_vlc]


def test_an_answer_about_what_vlc_had_until_this_start_isnt_taken_for_moving_on(episodes):
    s = Server()
    s.play(2, episodes[0])
    s.server_vlc.plays(episodes[0], 250)
    s.poll()
    vlc = s.screens.on(2)
    vlc.places.record(episodes[0], 688, 1300, "A", "player:x:1")     # further on another computer since
    s.do("cast", path=episodes[2], resume=100, settle=False)
    vlc._poll_done(dict(s.server_vlc.says))
    assert vlc._now_path == episodes[2] and place(episodes[0]) == 688


def test_vlc_played_on_by_hand_is_followed_again(episodes):
    s = Server()
    s.play(2, episodes[0], who="b0b")
    s.server_vlc.plays(episodes[0], 250)
    s.poll()
    s.play(0, episodes[2], who="main")
    s.server_vlc.plays(episodes[0], 400)         # Play in VLC itself
    s.poll()
    s.screens.shutdown()
    assert place(episodes[0], "b0b") == 400 and place(episodes[0]) is None


def test_a_computers_own_vlc_takes_over_from_a_tv_thats_not_picked(episodes):
    s, answers = Server(), []
    s.play(0, episodes[0])
    s.do("target", index=1)
    s.tv(0).plays(episodes[0], 450)
    s.screens.of().take_left({"path": episodes[0], "index": 0}, answers.append)
    s.settle()
    assert answers == [{"ok": True, "pos": 450}] and ("Den TV", "stop_left") in s.said


# ── a restart ─────────────────────────────────────────────────────────────

def test_a_restart_goes_on_on_every_screen(episodes):
    s = Server()
    s.play(0, episodes[0], who="main")
    s.play(1, episodes[2], who="b0b")
    s.tv(0).plays(episodes[0], 300)
    s.tv(1).plays(episodes[2], 700)
    s.poll()
    assert {k: (n["path"], n["who"]) for k, n in notes().items()} == {
        "cast 192.0.2.1": (episodes[0], "main"), "cast 192.0.2.2": (episodes[2], "b0b")}
    says = [s.tv(0).says, s.tv(1).says]
    s.screens.shutdown()

    class Again(Server):
        def _engine(self, screens):
            e = super()._engine(screens)
            e.targets["cast"].status = lambda: dict(says[int(e.tv["addr"][-1]) - 1])
            return e
    s = Again()
    s.poll()
    assert s.screens.of() is s.screens.on(0) and s.screens.of("b0b") is s.screens.on(1)
    assert [(e._now_path, e.places.who) for e in (s.screens.on(0), s.screens.on(1))] == [
        (episodes[0], "main"), (episodes[2], "b0b")]
    assert ("Den TV", "start", "Show S01E01.mkv", 300) in s.said
    assert ("Bedroom TV", "start", "Show S01E03.mkv", 700) in s.said


def test_a_stream_thats_sent_again_doesnt_take_the_place_from_a_screen_thats_further(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.play(1, episodes[0])
    s.tv(0).plays(episodes[0], 300)
    s.tv(1).plays(episodes[0], 200)
    s.poll()
    s.tv(0).plays(episodes[0], 310)
    s.poll()
    s.screens.on(0).remember()
    assert place(episodes[0]) == 310 and s.screens.on(1).places.is_elsewhere(episodes[0])
    s.screens.on(1).cast(episodes[0], 210, _picked_up=True)
    s.settle()
    s.screens.on(1).remember()
    assert place(episodes[0]) == 310


def test_a_tv_that_ended_while_the_server_was_away_offers_its_place_when_picked(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.tv(0).plays(episodes[0], 300)
    s.poll()
    s.do("target", index=1)
    s.screens.shutdown()
    s = Server()                                             # the TV shows nothing by now
    s.poll()
    assert s.screens.of().web_status()["interrupted"] is None
    s.do("target", index=0)
    assert s.screens.of().web_status()["interrupted"]["path"] == episodes[0]
    s.do("target", index=1)
    s.do("forget", path=episodes[0])                         # from any screen
    s.do("target", index=0)
    assert s.screens.of().web_status()["interrupted"] is None


def test_an_interrupted_video_is_only_offered_to_whoever_watched_it(episodes):
    s = Server()
    s.play(0, episodes[0], who="b0b")
    s.tv(0).plays(episodes[0], 300)
    s.poll()
    s.screens.shutdown()
    s = Server()
    for who in ("main", "b0b"):
        s.do("target", index=0, who=who)
    s.poll()
    assert s.status("b0b")["interrupted"]["path"] == episodes[0] and s.status()["interrupted"] is None


def test_files_from_before_there_were_several_screens_still_count(episodes):
    folder = os.path.dirname(history.CURRENT_PATH)
    history.record(episodes[0], 300, 1300)
    with open(history.CURRENT_PATH, "w") as f:
        json.dump({"path": episodes[0], "title": "", "resume_base": 0, "who": "main"}, f)
    with open(os.path.join(folder, FILE), "w") as f:
        json.dump({"writer": "server:x:3", "owners": {}, "reached": {}, "starts": {},
                   "played_for": {}, "screen": {"type": "cast", "addr": "192.0.2.2"},
                   "stopped": None}, f)
    s = Server()
    assert s.screens.of() is s.screens.on(1) and s.screens.on(0) is None
    assert s.screens.of()._interrupted_playback["path"] == episodes[0]


# ── Setup changes the list of targets ─────────────────────────────────────

def test_screens_keep_what_they_play_when_the_list_changes(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.play(1, episodes[2])
    den, bed = s.screens.on(0), s.screens.on(1)
    before = config.CFG["targets"]
    paired = dict(DEN, name="Family room", smartcast_host="192.0.2.1", smartcast_token="made-up")
    config.CFG["targets"] = [VLC, dict(BED), paired]
    s.screens.targets_updated(before, [0, 1, 2])
    assert s.screens.of() is bed and bed.target_index == 1 and den.target_index == 2
    assert den.has_tv_keys() and den.active_target_name() == "Family room"
    assert [e._now_path for e in (den, bed)] == [episodes[0], episodes[2]] and not s.told("stop")


def test_a_target_thats_removed_plays_to_its_end_and_is_let_go(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.play(1, episodes[2])
    before, config.CFG["targets"] = config.CFG["targets"], [DEN, VLC]
    s.screens.targets_updated(before, [0, 1])
    s.settle()
    assert s.screens.of() is s.screens.on(0) and len(s.screens.engines) == 2
    s.poll()
    gone = next(e for e in s.screens.engines if e.target_index == -1)
    gone.targets["cast"].says = {"idle": True, "busy": False}
    gone._np_pos = 600                                       # (not at its end: no next episode)
    s.poll()
    s.poll()
    assert s.screens.engines == [s.screens.on(0)] and place(episodes[2]) == 600


def without_the_den(s):
    """It's removed in Setup, so the others move up."""
    before, config.CFG["targets"] = config.CFG["targets"], [BED, VLC]
    s.screens.targets_updated(before, [0, 1])


@pytest.mark.parametrize("sent", [False, True])
def test_a_start_goes_on_when_a_screen_before_it_is_removed(episodes, sent):
    s = Server()
    s.do("target", index=1)
    s.do("cast", settle=False, path=episodes[2], resume=0)
    bed = s.screens.on(1)
    if sent:
        fn, done = s.jobs[bed].pop(0)
        res = fn()
    without_the_den(s)
    if sent:
        done(res)
    s.poll()
    assert bed.target_index == 0 and not bed._casting and len(s.told("start")) == 1
    assert s.status()["now"]["state"] == "PLAYING" and not s.told("stop_left")


def test_a_press_and_a_recovery_go_on_when_a_screen_before_it_is_removed(episodes):
    s = Server()
    s.play(1, episodes[2])
    bed = s.screens.on(1)
    pressed = []
    bed._press(lambda: pressed.append("pause"))
    bed._network_recovery = {"content_id": s.tv(1).says["content_id"], "path": episodes[2],
                             "where": bed.where(), "generation": bed._poll_generation,
                             "minimum": 5, "buffering_since": None}
    without_the_den(s)
    bed._watch_recovery({"state": "BUFFERING", "content_id": s.tv(0).says["content_id"]})
    assert bed._network_recovery["buffering_since"] is not None
    s.settle()
    assert pressed == ["pause"]


def test_a_tv_thats_removed_doesnt_go_on_to_the_next_episode(episodes):
    s = Server()
    s.play(1, episodes[1])
    s.tv(1).plays(episodes[1], 1290)
    s.poll()
    tv = s.tv(1)
    before, config.CFG["targets"] = config.CFG["targets"], [DEN, VLC]
    s.screens.targets_updated(before, [0, 1])
    s.settle()
    tv.says = {"idle": True, "busy": False}
    for _ in range(4):
        s.poll()
    assert len(s.told("start")) == 1 and s.screens.engines == [s.screens.on(0)]
    assert history.load()[episodes[1]]["finished"]


def test_the_place_shown_is_where_they_got_to_last_not_what_another_tv_plays_on_with(episodes):
    s = Server()
    s.play(0, episodes[0])
    s.tv(0).plays(episodes[0], 100)
    s.poll()
    s.play(1, episodes[0])                                   # the same one, further on
    s.tv(1).plays(episodes[0], 900)
    s.poll()
    s.do("transport", action="stop")
    s.tv(0).says["pos"] = 130
    s.poll()
    shown = next(it for it in s.screens.of().web_history() if it["path"] == episodes[0])
    assert shown["pos"] == place(episodes[0]) == 900 and not shown.get("playing")
    s.do("target", index=0)                                  # it's still what plays on this one
    shown = next(it for it in s.screens.of().web_history() if it["path"] == episodes[0])
    assert shown["pos"] == 900 and shown["playing"]


def test_the_tv_remote_stays_the_last_tvs_while_vlc_plays(episodes):
    config.CFG["targets"] = [DEN, dict(BED, smartcast_host="192.0.2.2"), VLC]
    s = Server()
    s.do("target", index=2)
    assert not s.screens.of().has_tv_keys()
    s.do("target", index=1)
    s.do("target", index=2)
    assert s.screens.of().has_tv_keys() and s.screens.of().tv["name"] == "Bedroom TV"
