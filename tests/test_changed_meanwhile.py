"""What was true when it was asked, or when it was offered, isn't anymore: a
screen was removed or given to someone, a film went on elsewhere, another
person sits there. Each says what should happen then."""
import inspect
import json
import threading
import time
from types import SimpleNamespace

import pytest

from vizgui import access, config, devices, engine as E, history, profiles, source_admin
from test_access import home, anns_vlc  # noqa: F401
from test_in_use import bobs, bobs_phone, REFUSED, TARGETS, status  # noqa: F401
from test_profile_pickers import page, ui  # noqa: F401
from test_qml_setup import _connected, qapp, sync  # noqa: F401
from test_screens import BED, DEN, GONE, VLC, Server, Tv, Vlc, episodes, place  # noqa: F401
from test_source_admin import admin  # noqa: F401
from test_two_people import Connection


def remove(s, i):
    before = config.CFG["targets"]
    config.CFG["targets"] = before[:i] + before[i + 1:]
    s.screens.targets_updated(before, list(range(len(config.CFG["targets"]))))


class Alone(Server):
    """The app without a server: one engine, that goes from screen to screen."""
    def __init__(self):
        self.said, jobs = [], []
        self.engine = E.Engine(run_async=lambda fn, done=None: jobs.append((fn, done)))
        self.jobs, self.server_vlc = {self.engine: jobs}, Vlc(self.said)
        self.engine.targets = {"cast": Tv(self.said), "vlc": self.server_vlc, "airplay": Tv(self.said)}
        self.engine.init_target()
        self.settle()

    def poll(self):
        self.engine.poll_cast()
        self.settle()

    def do(self, kind, settle=True, **payload):
        answer = self.engine.web_do(kind, payload)
        if settle:
            self.settle()
        return answer

    def seen(self, who, sure=True):
        return access.shown(self.engine.web_status(who), who, {"who": who if sure else "", "sure": sure})

    @property
    def cast(self):
        return self.engine.targets["cast"]


def test_a_number_that_isnt_there_plays_nowhere(episodes):  # noqa: F811
    config.CFG["targets"] = [dict(DEN, people="main"), BED]
    s = Alone()
    s.play(0, episodes[0]); s.cast.plays(episodes[0], 300); s.poll()
    config.CFG["targets"] = config.CFG["targets"][:1]
    s.said.clear()
    answer = s.do("cast", path=episodes[1], index=1, who="main", sure=False)
    assert answer and answer["ok"] is False and s.told("start") == [] and s.engine._now_path == episodes[0]


@pytest.mark.parametrize("left", [[], [BED], [BED, DEN]])
def test_alone_a_removed_private_tv_isnt_shown(episodes, left):  # noqa: F811
    den = dict(DEN, people="main") if DEN not in left else DEN
    config.CFG["targets"] = [den, BED]
    s = Alone()
    s.play(0, episodes[0]); s.cast.plays(episodes[0], 300); s.poll()
    config.CFG["targets"] = left
    s.engine.init_target(); s.settle()
    if DEN in left:                      # it's still there, at another number
        s.poll()
        assert s.engine.target_index == 1 and s.engine._now_path == episodes[0]
        return
    s.cast.says = {"idle": True, "busy": False}; s.poll()
    seen = s.seen("b0b")
    assert "S01E01" not in json.dumps(seen) and seen["now"]["pos"] == 0
    s.said.clear(); s.do("transport", action="stop", who="b0b")
    assert ("Den TV", "stop") not in s.said and place(episodes[0]) == 300


def test_what_was_taken_over_isnt_offered_to_a_device_for_anyone(home, episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, dict(BED, name="Attic TV", people="main b0b"), dict(VLC, people="everyone")]
    home.ask("ann", "target", index=1); home.ask("ann", "cast", path=episodes[0])
    home.s.tv(1).plays(episodes[0], 300); home.s.poll()
    home.ask("bob", "target", index=1)
    assert home.ask("bob", "cast", path=episodes[1], take_over=True)["ok"]
    home.ask("tablet", "target", says="main", index=0)
    assert "S01E01" not in json.dumps(home.ask("tablet", says="main"))
    assert home.ask("ann")["taken"]
    home.ask("ann", "target", index=2)
    assert home.ask("ann")["handoff"]["path"] == episodes[0]
    assert not home.ask("tablet", says="main").get("handoff")


def test_a_private_tv_that_doesnt_answer_isnt_named_to_others(home, episodes):  # noqa: F811
    config.CFG["targets"][1] = dict(BED, people="main")
    home.ask("ann", "target", index=1); home.ask("ann", "cast", path=episodes[0])
    home.s.tv(1).plays(episodes[0], 300); home.s.poll()
    home.ask("ann", "target", index=0); home.s.tv(1).says = GONE
    home.ask("ann", "cast", path=episodes[0], resume=300, move_from=1)
    assert home.ask("ann")["still_playing"] == "Bedroom TV"
    home.ask("bob", "target", index=0)
    assert home.ask("bob")["still_playing"] == ""
    remove(home.s, 1)
    assert "Bedroom" not in json.dumps(home.ask("bob"))


def test_a_status_from_just_before_the_list_changed(home, episodes, monkeypatch):  # noqa: F811
    config.CFG["targets"] = [DEN, dict(BED, people="main"), dict(VLC)]
    home.ask("ann", "target", index=1); home.ask("ann", "cast", path=episodes[0])
    home.s.tv(1).plays(episodes[0], 300); home.s.poll()
    status = home.s.status("b0b")
    config.CFG["targets"] = [DEN, dict(VLC, people="everyone")]
    seen = json.dumps(access.shown(status, "b0b", {"who": "b0b", "sure": True}))
    assert "Bedroom" not in seen and "S01E01" not in seen and BED["addr"] not in seen


def test_a_command_that_waited_while_the_device_was_given_away(home, episodes):  # noqa: F811
    config.CFG["targets"][1] = dict(BED, people="main")
    real = home.dispatch

    def later(kind, p):                      # it's Bob's by the time it's done
        device = next(d for d in devices.listing() if d["name"] == "Ann's phone")
        access.set_owner(device["id"], "b0b")
        return real(kind, p)
    home.win.web_dispatch = later
    assert not home.ask("ann", "target", index=1)["ok"]
    assert home.s.screens.of().target_index != 1 and home.s.screens.of("b0b").target_index != 1


def test_a_known_tv_sent_again_at_a_new_address_stays_one(admin):  # noqa: F811
    identity, original, _, controller = admin
    controller.targets_updated = lambda before: None
    known = {"type": "cast", "name": "Den TV", "addr": "192.0.2.1", "uuid": "ab-12", "people": "main",
             "auth_token": "made-up"}
    saved = source_admin.request("127.0.0.1", identity, "setup_save", revision=0, tmdb_key="", targets=[
        known, {"type": "cast", "name": "Den", "addr": "192.0.2.77", "uuid": "AB12", "cast_port": "8009"}])
    assert saved["ok"] and config.CFG["targets"] == [{**known, "addr": "192.0.2.77", "cast_port": "8009"}]


def test_an_interrupted_video_is_only_offered_to_whom_it_was(episodes):  # noqa: F811
    s = Server()
    engine = s.screens.of()
    engine._interrupted_playback = {"id": "x1", "path": episodes[0], "pos": 300, "title": "a", "who": "main"}
    engine._receiver_idle = True
    s.do("target", index=0, who="b0b"); s.said.clear()
    for kind in ("resume_interrupted", "dismiss_interrupted"):
        assert not s.do(kind, id="x1", target_index=0, who="b0b")["ok"]
    assert engine._interrupted_playback and not s.told("start")
    assert s.do("resume_interrupted", id="x1", target_index=0)["ok"]


def moving(at=300, reached=380):
    s = Server()
    s.play(0, FILES[0]); s.tv(0).plays(FILES[0], at); s.poll()
    s.tv(0).plays(FILES[0], reached); s.said.clear()
    return s


FILES = []


@pytest.fixture(autouse=True)
def files(episodes):  # noqa: F811
    FILES[:] = episodes


def test_a_move_to_a_tv_that_isnt_theirs_anymore():
    s = moving()
    s.do("target", index=1)
    s.do("cast", settle=False, path=FILES[0], resume=300, move_from=0)
    config.CFG["targets"][1] = dict(BED, people="b0b")
    try:
        s.settle()
        assert not s.told("start")
    finally:
        config.CFG["targets"][1] = BED


def test_a_device_for_anyone_doesnt_see_what_plays_on_a_private_screen(home, episodes):  # noqa: F811
    config.CFG["targets"][1] = dict(BED, people="main")
    home.ask("ann", "target", index=1); home.ask("ann", "cast", path=episodes[0])
    home.s.tv(1).plays(episodes[0], 120); home.s.poll(); home.s.screens.on(1).remember()
    home.s.tv(1).plays(episodes[0], 300); home.s.screens.on(1)._last_save = time.time(); home.s.poll()
    assert place(episodes[0]) == 120
    hers = home.ask("ann", url="/api/history")
    assert hers["playing"]["pos"] == 300
    seen = home.ask("tablet", url="/api/history", says="main")
    assert seen["playing"] is None and [i["pos"] for i in seen["items"]] == [120]


# ── moves ─────────────────────────────────────────────────────────────────

def anns_vlc_bobs_bed():
    s = Server()
    s.play(2, FILES[0]); s.server_vlc.plays(FILES[0], 300)
    s.play(1, FILES[2], who="b0b"); s.tv(1).plays(FILES[2], 700); s.poll()
    s.said.clear()
    return s


@pytest.mark.parametrize("why", ["in use", "file", "adapter"])
def test_what_is_refused_changes_nothing(why):
    s = anns_vlc_bobs_bed()
    if why == "adapter":
        s.tv(1).available = lambda: (False, "go-chromecast isn't installed")
    answer = s.do("cast", index=1, path=FILES[1] if why != "file" else "/elsewhere/x.mkv",
                  take_over=why != "in use")
    assert not answer["ok"] and (answer.get("reason") == "in_use") is (why == "in use")
    assert s.screens.of() is s.screens.on(2) and s.server_vlc.says["state"] == "PLAYING"
    assert s.screens.on(1)._now_path == FILES[2] and s.screens.on(1).places.who == "b0b"
    assert not s.told("pause") and not s.told("start")


def test_what_is_refused_changes_nothing_in_the_app_without_a_server():
    s = Alone()
    s.play(2, FILES[0]); s.server_vlc.plays(FILES[0], 300); s.poll(); s.said.clear()
    s.cast.available = lambda: (False, "go-chromecast isn't installed")
    assert not s.do("cast", index=0, path=FILES[1])["ok"]
    assert s.engine.target_index == 2 and s.engine._now_path == FILES[0] and not s.told("pause")


def test_take_from_a_tv_that_was_removed():
    from vizgui.server import HeadlessController
    s = Server()
    s.play(1, FILES[0]); s.tv(1).plays(FILES[0], 300); s.poll(); s.do("target", index=2)
    remove(s, 0)
    c = HeadlessController.__new__(HeadlessController)
    c.screens, c.TAKE_S = s.screens, .1
    c.call = lambda fn, *a: (fn(*a), s.settle())[0]
    s.said.clear()
    answer = c.web_dispatch("take", {"path": FILES[0], "index": 0, "screen": "cast " + DEN["addr"], "who": "main"})
    assert answer == {"ok": True} and not s.told("stop_left")


def test_a_stop_for_her_own_doesnt_stop_his():
    s = Server()
    s.play(0, FILES[0], who="b0b"); s.tv(0).plays(FILES[0], 50); s.poll(); s.do("target", index=0)
    s.said.clear()
    s.do("transport", action="stop", path=FILES[0], watcher="main")
    assert not s.told("stop") and s.screens.on(0)._now_path == FILES[0]
    s.do("transport", action="stop", path=FILES[0], watcher="b0b")
    assert s.told("stop")


def test_an_old_offer_finds_it_where_it_went():
    s = moving(300, 300)
    s.do("target", index=1)
    s.do("cast", settle=False, path=FILES[0], resume=260, move_from=0)
    s.settle(s.screens.on(0))                                   # it's stopped; the Bedroom TV hasn't started yet
    s.do("target", settle=False, index=2)
    s.do("cast", settle=False, path=FILES[0], resume=260, move_from=0)
    s.settle(); s.poll()
    playing = [p["i"] for p in s.screens.of().screens_playing()]
    assert playing == [2] and s.told("start")[-1][3] == 300, s.said


def test_the_one_that_isnt_taken_after_all_is_told():
    s, answers = moving(), []
    s.do("target", index=1)
    s.screens.of().take_left({"path": FILES[0], "index": 0}, answers.append)
    s.do("cast", settle=False, path=FILES[0], resume=300, move_from=0)
    s.settle()
    assert len(answers) == 1 and answers[0]["ok"] is False and s.told("start")[-1][3] == 380


def test_the_screen_that_doesnt_get_it_after_all_is_told():
    s, answers = moving(), []
    s.do("target", index=1)
    s.do("cast", settle=False, path=FILES[0], resume=300, move_from=0)
    s.screens.of().take_left({"path": FILES[0], "index": 0}, answers.append)
    s.settle()
    assert answers == [{"ok": True, "pos": 380}] and not s.told("start")
    assert s.screens.on(1)._moving is None


def test_a_tv_that_was_removed_while_it_starts():
    s = moving()
    s.do("target", index=1)
    s.do("cast", settle=False, path=FILES[0], resume=300, move_from=0)
    s.settle(s.screens.on(0))
    remove(s, 1)
    s.settle(); s.poll()
    assert not s.told("start"), s.said


def test_a_tv_that_was_removed_while_the_film_is_being_sent_to_it():
    s = Server()
    s.do("cast", settle=False, path=FILES[0], resume=300)
    jobs = s.jobs[s.screens.on(0)]
    at = next(n for n, (fn, _) in enumerate(jobs) if "_launch(" in "".join(inspect.getsource(fn)))
    fn, done = jobs.pop(at)
    answer = fn()                        # the TV has it by now
    ended = []
    s.tv(0).end_start = lambda target, handle: ended.append(target["name"])
    remove(s, 0)
    done(answer); s.settle()
    assert ended == ["Den TV"]


@pytest.mark.parametrize("protected", [False, True])
def test_whats_about_to_go_on_there_asks_first(protected):
    config.CFG["profiles"][0]["no_takeover"] = protected
    s = moving()
    s.do("target", index=1)
    s.do("cast", settle=False, path=FILES[0], resume=300, move_from=0)
    s.do("target", settle=False, index=1, who="b0b")
    answer = s.do("cast", settle=False, path=FILES[2], who="b0b")
    assert answer.get("reason") == "in_use" and answer["screen"]["protected"] is protected
    assert answer["screen"]["path"] == FILES[0] and s.status("b0b")["target_index"] == 1
    s.settle(); s.poll()
    assert s.screens.on(1)._now_path == FILES[0]


def test_left_twice_while_it_opens():
    s = Server()
    s.do("target", index=2)
    s.do("cast", settle=False, path=FILES[0])
    launch, done = s.jobs[s.screens.on(2)].pop(0)
    result = launch()
    s.do("target", settle=False, index=0)
    s.do("target", settle=False, index=2, who="b0b"); s.do("target", settle=False, index=1, who="b0b")
    done(result)
    s.settle()
    assert s.server_vlc.says["state"] == "PAUSED", s.said


def test_a_server_without_screens_starts(monkeypatch):
    from vizgui import server
    config.CFG["targets"] = []
    c = server.HeadlessController()
    try:
        config.CFG["targets"] = [DEN]
        c.targets_updated([])
        assert c.screens.of()._remote("main") is not None and c.screens.of().target_index in (-1, 0)
        c.screens.pick(0)
        assert c.screens.of().tv["addr"] == DEN["addr"]
    finally:
        c.screens.shutdown(); c.workers.shutdown()


# ── places and settings ───────────────────────────────────────────────────

def test_who_can_use_a_screen_isnt_saved_over_another_change(admin):  # noqa: F811
    identity, original, _, controller = admin
    controller.targets_updated = lambda before: None
    with open(config.CONFIG_PATH) as f:
        disk = json.load(f)
    disk["targets"] = disk["targets"] + [{"type": "cast", "name": "Attic TV", "addr": "192.0.2.5"}]
    with open(config.CONFIG_PATH, "w") as f:
        json.dump(disk, f)
    answer = source_admin.request("127.0.0.1", identity, "screen_people", revision=0, index=0, people="everyone")
    with open(config.CONFIG_PATH) as f:
        assert json.load(f)["targets"] == disk["targets"]
    assert not answer["ok"]


def test_a_jump_while_paused_since_before_a_restart():
    s = Server()
    s.play(2, FILES[0]); s.server_vlc.plays(FILES[0], 330, "PAUSED"); s.poll(); s.screens.shutdown()
    vlc = Vlc([]); vlc.plays(FILES[0], 330, "PAUSED")
    s = Server(vlc); s.poll()
    vlc.plays(FILES[0], 430, "PAUSED"); s.poll()
    assert place(FILES[0]) == 430


@pytest.mark.parametrize("stopped", [False, True])
def test_a_converted_video_that_ends(stopped, monkeypatch):
    config.CFG["auto_next"] = False
    s = Server()
    s.play(0, FILES[0]); s.tv(0).plays(FILES[0], 1290)
    s.tv(0).says.update(live=True, dur=1295); s.poll()
    engine = s.screens.on(0)
    engine.remember()                    # (as it does every few seconds)
    monkeypatch.setattr(engine, "source_duration", lambda: 0)
    engine._user_stopped = stopped
    engine.on_ended()
    assert history.place(FILES[0], "main")["finished"] is not stopped


# ── the window and the phone page ─────────────────────────────────────────

def test_a_button_on_the_phone_means_the_screen_it_names():
    bobs_phone("""
const T=[{i:0,name:'Den TV',type:'cast',addr:'192.0.2.1'},{i:1,name:'Bedroom TV',type:'cast',addr:'192.0.2.2'},{i:2,name:'Loft TV',type:'cast',addr:'192.0.2.3'}];
await set({targets:T}); await refuse({}); h.run('listScreens()'); const b=find(h.$('inuse-list'),'Bedroom TV');
await set({targets:[T[0],Object.assign({},T[2],{i:1})]});
b.click(); await h.advance(50);
assert.equal(cmds().pop().screen,'cast 192.0.2.2');
""")


def test_a_screen_of_the_server_isnt_this_computers_vlc(qapp):  # noqa: F811
    from vizgui.qmlbridge.backend import RemoteBackend
    server = Connection()
    played = []
    local = SimpleNamespace(changed=server.server_restarted, message=server.told, auto_next=True, now={}, request={},
                            player="thispc", play=lambda *a, **k: played.append(a), enter=lambda: played.append("enter"),
                            leave=lambda: None, pickable=lambda: {}, sub=None, audio=None)
    backend = RemoteBackend(server, local=local)
    backend._server_status = {"targets": [{"name": "Den TV", "type": "cast", "addr": "192.0.2.1"}]}
    backend.command("cast", index=1, screen="cast 192.0.2.2", path="/m/a.mkv", resume=9, take_over=True)
    assert played == [] and server.sent[-1][0] == "cast" and server.sent[-1][1]["screen"] == "cast 192.0.2.2"


def test_the_window_says_which_screen_it_was(bobs):  # noqa: F811
    made, _ = bobs
    listed = [{**t, "type": "cast", "addr": f"192.0.2.{n}"} for n, t in enumerate(TARGETS, 1)]
    made.backend._set_status(status(targets=listed))
    made.backend.refused.emit(REFUSED)
    others = made.in_use.others
    made.backend._set_status(status(targets=listed[1:]))
    made.in_use.playOn(others[-1]["index"], others[-1]["screen"])
    sent = made.backend.sent[-1][1]
    assert sent["screen"] == others[-1]["screen"].strip() != "" and sent["index"] == others[-1]["index"]


def test_the_window_says_whose_it_stops(qapp):  # noqa: F811
    from vizgui.qmlbridge.backend import RemoteBackend
    server = Connection()
    local = SimpleNamespace(changed=server.server_restarted, message=server.told, auto_next=True, now={}, request={})
    backend = RemoteBackend(server, local=local)
    backend._server_status = {"target_index": 0, "now": {"path": "/m/e1.mkv", "pos": 45, "who": "main"}}
    backend._take_over({"path": "/m/e1.mkv", "resume": 300, "move_from": 0})
    assert server.sent == [("transport", {"action": "stop", "path": "/m/e1.mkv", "watcher": "main"})]


def test_a_vlc_setting_that_wasnt_saved_isnt_saved_later():
    away = []

    def server(action, payload):
        if away:
            return {"ok": False, "error": "timed out"}
        if action == "setup_get":
            return {"ok": True, "targets": [{"type": "cast", "name": "Den TV", "addr": "192.0.2.1"}],
                    "tmdb_key": "", "server_vlc": False, "revision": 7, "server": {"id": "s", "instance_id": "i"}}
        return {"ok": True, "revision": 8}
    model, controller, _ = _connected(server)
    model.load()
    away.append(1)
    model.setServerVlc(True)
    away.clear()
    model.rename(0, "Den 2")
    assert [p["server_vlc"] for a, p in controller.calls if a == "setup_save"] == [True, False]


@pytest.mark.parametrize("kind", ["in_use", "no_screen"])
def test_an_answer_for_the_last_person_asks_nobody(kind):
    page("""
const T=[{i:0,name:'Den TV'},{i:1,name:'Loft TV'}]; h.server.status=Object.assign({},S,{profiles:[ANN,BOB],targets:T}); await h.advance(1500);
const held=h.hold('/api/cmd'); h.run("castTo('/m/c.mkv',90,'c')"); await h.flush();
h.run("pickWho('b0b')"); await h.flush();
await held.send({ok:false,reason:'%s',error:'no',path:'/m/c.mkv',resume:90,screen:{i:0,who:'b0b',path:'/m/a.mkv',state:'PLAYING'}},409);
await h.advance(50); assert.equal(h.shown('inuse'),false);
""" % kind, who="main")


def test_the_last_persons_offer_isnt_shown_when_it_couldnt_be_sent():
    page("""
h.server.status=Object.assign({},S,{profiles:[ANN,BOB]}); await h.advance(1500);
h.run("showOffer({path:'/m/a.mkv',pos:300,name:'a',title:'a',at:Date.now()})");
const held=h.hold('/api/cmd'); h.run('continueHere()'); await h.flush(); h.run("pickWho('b0b')"); await h.flush();
await held.fail(); await h.advance(50); assert.equal(h.run('offer'),null);
""", who="main")


def test_the_interrupted_question_goes_with_the_person():
    page("""
h.server.status=Object.assign({},S,{profiles:[ANN,BOB],target_index:0,server:{id:'s',instance_id:'i'},
 interrupted:{id:'x1',title:'a',pos:300}}); await h.advance(1500);
assert.equal(h.run('recoveryContext').id,'x1');
h.hold('/api/status'); h.run("pickWho('b0b')"); await h.flush(); assert.equal(h.run('recoveryContext'),null);
""", who="main")


def test_the_interrupted_question_goes_with_the_person_in_the_window(bobs):  # noqa: F811
    made, _ = bobs
    made.notices._banners["interrupted"] = {"id": "interrupted"}
    made.people.switched.emit()
    assert "interrupted" not in made.notices._banners


class Client:
    profile, local = "main", False

    def command_for_server(self, server, kind, **payload):
        return {"ok": False, "reason": "in_use", "path": "/m/c.mkv", "screen": {"i": 0}}


def controller(monkeypatch):
    from vizgui import remote_controller as rc
    jobs = []
    monkeypatch.setattr(rc, "run_async", lambda fn, done=None: jobs.append((fn, done)))
    c = rc.RemoteController(Client())
    c.client.connection_status = lambda: None
    c._closed, c.connected, c._server = False, True, {"id": "s", "instance_id": "i", "ok": True}
    return c, jobs


def test_an_answer_for_the_last_person_asks_nobody_in_the_window(qapp, monkeypatch):  # noqa: F811
    c, jobs = controller(monkeypatch)
    asked = []
    c.refused.connect(asked.append)
    c.command("cast", path="/m/c.mkv")
    fn, done = jobs.pop(0)
    result = fn()
    c.client.profile = "b0b"
    done(result)
    assert asked == []


def test_a_status_for_the_last_person_isnt_shown(qapp, monkeypatch):  # noqa: F811
    c, jobs = controller(monkeypatch)
    shown = []
    c.status_changed.connect(shown.append)
    c.refresh()
    _, done = jobs.pop(0)
    c.client.profile = "b0b"
    c.refresh()                                  # (one is still on its way)
    done({"ok": True, "server": {"ok": True, "id": "s", "instance_id": "i"}, "now": {"path": "/m/anns.mkv"}})
    assert shown == [] and len(jobs) == 1        # it's asked again right away
    jobs.pop(0)[1]({"ok": True, "server": {"ok": True, "id": "s", "instance_id": "i"}, "now": {}})
    assert len(shown) == 1


def test_the_phone_notices_a_computers_own_vlc():
    page("""
const n=()=>h.calls.filter(c=>c.path.startsWith('/api/library')).length;
await h.advance(1500); h.run("tab('library')"); await h.advance(1500); const before=n();
const play=async(more)=>{h.server.status=Object.assign({},S,{profiles:[ANN,BOB]},more); await h.advance(4000);};
await play({remote_playing:{title:'',pos:0,dur:0}}); await play({remote_playing:{title:'',pos:0,dur:0}});
const playing=n(); await play({remote_playing:null});
assert.deepEqual([playing-before,n()-playing],[1,1]);
""", who="main")


def test_the_row_stays_where_it_was():
    page("""
await h.advance(1500);
h.run(`LIB={ok:true,shows:[],movies:[],sources:[],continue:[{kind:'movie',key:'m',path:'/m/b.mkv',title:'B',src:0,pos:5,dur:9}]}`);
h.run('renderLibrary()'); const row=()=>h.$('lbody').children.find(c=>c.className==='lrow');
const first=row(); first.scrollLeft=140; h.run('renderLibrary()');
assert.notEqual(row(),first); assert.equal(row().scrollLeft,140);
""", who="main")
