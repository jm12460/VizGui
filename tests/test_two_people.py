"""Two people, each watching something else: moves, takeovers, places and
restarts that cross each other."""
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal

from vizgui import access, config, engine_tv, history
from test_screens import BED, DEN, GONE, Server, Vlc, episodes, place  # noqa: F401
from test_profile_pickers import page, ui  # noqa: F401
from test_qml_setup import qapp  # noqa: F401


def remove(s, i):
    before = config.CFG["targets"]
    config.CFG["targets"] = before[:i] + before[i + 1:]
    s.screens.targets_updated(before, list(range(len(config.CFG["targets"]))))


def seen(s, who, sure=True):
    return access.shown(s.status(who), who, {"who": who, "sure": sure})


def test_removed_private_tv_isnt_shown(episodes):  # noqa: F811
    config.CFG["targets"][1] = dict(BED, people="main")
    s = Server()
    s.play(1, episodes[0]); s.tv(1).plays(episodes[0], 300); s.poll()
    s.do("target", index=0, who="b0b")
    assert episodes[0] not in str(seen(s, "b0b"))
    remove(s, 1)
    assert episodes[0] not in str(seen(s, "b0b"))


def test_removed_last_tv_cant_be_played_on(episodes):  # noqa: F811
    s = Server()
    s.play(0, episodes[0]); s.said.clear()
    before, config.CFG["targets"] = config.CFG["targets"], []
    s.screens.targets_updated(before, [])
    s.do("cast", path=episodes[1])
    assert not s.told("start")


def test_status_without_any_tv(episodes):  # noqa: F811
    s = Server()
    before, config.CFG["targets"] = config.CFG["targets"], []
    s.screens.targets_updated(before, [])
    s.status("b0b")


def ann_left_vlc(episodes):
    """She left it paused in the server's VLC, at 5:00."""
    s = Server()
    s.play(2, episodes[0]); s.server_vlc.plays(episodes[0], 300); s.poll()
    s.do("target", index=0); s.server_vlc.plays(episodes[0], 300, "PAUSED"); s.poll()
    return s


def test_continue_here_uses_her_own_place(episodes):  # noqa: F811
    s = ann_left_vlc(episodes)
    s.do("target", index=2, who="b0b"); s.poll()
    s.do("cast", path=episodes[0], resume=45, who="b0b", take_over=True)
    s.server_vlc.plays(episodes[0], 45); s.poll()
    # Bob leaves it paused there
    s.do("target", index=1, who="b0b"); s.server_vlc.plays(episodes[0], 45, "PAUSED"); s.poll()
    s.said.clear()
    s.do("cast", path=episodes[0], resume=300, move_from=2)
    assert ("Den TV", "start", "Show S01E01.mkv", 300) in s.said, s.told("start")


def test_continue_here_while_bob_still_plays_it(episodes):  # noqa: F811
    s = ann_left_vlc(episodes)
    s.do("target", index=2, who="b0b"); s.poll()
    s.do("cast", path=episodes[0], resume=45, who="b0b", take_over=True)
    s.server_vlc.plays(episodes[0], 45); s.poll(); s.said.clear()
    s.do("cast", path=episodes[0], resume=300, move_from=2)
    assert ("Den TV", "start", "Show S01E01.mkv", 300) in s.said, s.told("start")


def moving(episodes, at=300, reached=380):
    s = Server()
    s.play(0, episodes[0]); s.tv(0).plays(episodes[0], at); s.poll()
    s.tv(0).plays(episodes[0], reached); s.said.clear()
    return s


def test_continue_here_twice_on_the_same_screen(episodes):  # noqa: F811
    s = moving(episodes)
    s.do("target", index=1)
    for _ in range(2):
        s.do("cast", settle=False, path=episodes[0], resume=300, move_from=0)
    s.settle()
    assert [x[3] for x in s.told("start")][-1] == 380, s.said
    assert len(s.told("start")) == 1


def test_continue_here_on_two_screens(episodes):  # noqa: F811
    s = moving(episodes)
    s.do("target", index=1)
    s.do("cast", settle=False, path=episodes[0], resume=300, move_from=0)
    s.do("target", settle=False, index=2)
    s.do("cast", settle=False, path=episodes[0], resume=300, move_from=0)
    s.settle(); s.poll()
    playing = [p["i"] for p in s.screens.of().screens_playing()]
    assert len(playing) == 1, (playing, s.said)


def test_bob_leaving_vlc_doesnt_cancel_anns_move(episodes):  # noqa: F811
    s = moving(episodes)
    s.do("target", index=2, who="b0b"); s.do("target", index=2)
    s.do("cast", settle=False, path=episodes[0], resume=300, move_from=0)
    s.do("target", settle=False, index=1, who="b0b")
    s.settle()
    assert [x for x in s.told("start") if x[0] == "VLC"], s.said


def test_a_removed_tv_doesnt_start(episodes):  # noqa: F811
    s = moving(episodes)
    s.do("target", index=1)
    s.do("cast", settle=False, path=episodes[0], resume=300, move_from=0)
    remove(s, 1); s.screens.poll()
    s.settle(); s.poll()
    assert not [x for x in s.told("start") if x[0] == "Bedroom TV"], s.said


@pytest.mark.parametrize("dur", [0, 1300])
def test_stop_halfway_a_converted_video_isnt_finished(episodes, dur):  # noqa: F811
    s = Server()
    s.play(0, episodes[0]); s.tv(0).plays(episodes[0], 300)
    s.tv(0).says.update(live=True, dur=dur); s.poll()
    assert s.screens.on(0).playback_position() == 300
    s.do("transport", action="stop"); s.poll()
    assert history.place(episodes[0], "main") and not history.place(episodes[0], "main")["finished"]
    assert place(episodes[0]) == 300


def test_the_place_said_last_stays(episodes):  # noqa: F811
    s, answers = Server(), []
    s.play(0, episodes[0]); s.tv(0).plays(episodes[0], 300); s.poll()
    s.do("target", index=1)
    s.tv(0).plays(episodes[0], 370)
    s.screens.of().take_left({"path": episodes[0], "index": 0}, answers.append)
    s.settle(); s.poll()
    assert answers == [{"ok": True, "pos": 370}] and place(episodes[0]) == 370


def test_resume_after_asking_is_the_newest_place(episodes):  # noqa: F811
    s = Server()
    s.play(0, episodes[1], who="b0b"); s.tv(0).plays(episodes[1], 50); s.poll()
    history.record(episodes[0], 300, 1300)
    s.do("target", index=0)
    refused = s.do("cast", path=episodes[0], resume=25, saved=True)
    assert refused["reason"] == "in_use"
    history.record(episodes[0], 510, 1300)
    s.said.clear()
    again = {k: refused[k] for k in ("path", "resume", "saved") if refused.get(k) is not None}
    s.do("cast", take_over=True, **again)
    assert s.told("start")[0][3] == 510


class Again(Server):
    says, answer = [], True

    def _engine(self, screens):
        e = super()._engine(screens)

        def status():
            n = int(e.tv["addr"][-1]) - 1
            self.said.append((e.tv["name"], "asked"))
            return dict(self.says[n]) if self.answer else dict(GONE)
        e.targets["cast"].status = status
        return e


def restarted(episodes, answer=True, settle=True):
    s = Server()
    s.play(0, episodes[0]); s.play(1, episodes[2], who="b0b")
    s.tv(0).plays(episodes[0], 300); s.tv(1).plays(episodes[2], 700); s.poll()
    Again.says, Again.answer = [s.tv(0).says, s.tv(1).says], answer
    s.screens.shutdown()
    if settle:
        return Again()
    real, Again.settle = Server.settle, lambda self, *a: None
    try:
        return Again()
    finally:
        del Again.settle


def test_just_after_a_restart_bob_is_asked_too(episodes):  # noqa: F811
    config.CFG["profiles"][0]["no_takeover"] = True
    s = restarted(episodes, settle=False)
    s.do("target", settle=False, index=0, who="b0b")
    answer = s.do("cast", settle=False, path=episodes[3], who="b0b")
    assert answer.get("reason") == "in_use", answer


def test_vlc_that_played_for_bob_is_followed_after_a_restart(episodes):  # noqa: F811
    s = Server()
    s.play(0, episodes[0]); s.play(2, episodes[2], who="b0b")
    s.server_vlc.plays(episodes[2], 700); s.poll(); s.screens.shutdown()
    vlc = Vlc([]); vlc.plays(episodes[2], 720)
    s = Server(vlc)
    s.poll()
    assert s.screens.vlc is not None and s.screens.vlc._now_path == episodes[2]


def test_a_tv_that_didnt_answer_at_first_is_asked_again(episodes):  # noqa: F811
    s = restarted(episodes, answer=False)
    Again.answer = True
    s.do("target", index=0, who="b0b")          # Bob looks elsewhere
    for _ in range(5):
        s.now += 40; s.poll()
    assert s.screens.on(1) is not None and s.screens.on(1)._now_path == episodes[2]


def test_a_new_video_isnt_paused_for_half_an_hour(episodes):  # noqa: F811
    config.CFG["profiles"][0]["no_takeover"] = True
    s = Server()
    s.play(0, episodes[0]); s.tv(0).plays(episodes[0], 300, "PAUSED"); s.poll()
    s.screens.on(0)._paused_at -= 31 * 60
    s.do("cast", settle=False, path=episodes[1])
    s.do("target", settle=False, index=0, who="b0b")
    answer = s.do("cast", settle=False, path=episodes[3], who="b0b", take_over=True)
    assert answer.get("reason") == "in_use", answer


def test_anns_remote_stays_on_her_tv(episodes):  # noqa: F811
    s = Server()
    s.do("target", index=0); s.do("target", index=2)
    s.do("target", index=1, who="b0b"); s.do("target", index=2, who="b0b")
    assert [s.screens.of(who)._remote(who).tv["addr"] for who in ("main", "b0b")] == [DEN["addr"], BED["addr"]]


def test_vlc_that_was_left_while_it_started_is_paused(episodes):  # noqa: F811
    s = Server()
    s.do("target", index=2)
    s.do("cast", settle=False, path=episodes[0])
    engine = s.screens.on(2)
    launch, done = s.jobs[engine].pop(0)
    result = launch()                                      # VLC opens it; the answer waits
    s.do("target", settle=False, index=0)
    s.do("target", settle=False, index=2, who="b0b")
    done(result)
    s.settle()
    assert s.server_vlc.says["state"] == "PAUSED", s.said


def test_anns_play_isnt_lost_when_bob_starts_something(episodes):  # noqa: F811
    s = ann_left_vlc(episodes)
    pressed = []
    s.server_vlc.pause = lambda: pressed.append(1)
    s.screens.on(2).playpause = lambda: pressed.append(1)
    s.do("target", index=2); s.poll()
    s.do("transport", settle=False, action="playpause")
    s.do("target", settle=False, index=1, who="b0b")
    s.do("cast", settle=False, path=episodes[3], who="b0b")
    s.settle()
    assert pressed == [1]


def test_a_press_of_play_counts_when_what_waited_comes_back(episodes):  # noqa: F811
    """What waited in VLC while she watched on her computer opens again."""
    s = ann_left_vlc(episodes)
    pressed = []
    engine = s.screens.on(2)
    s.do("target", index=2, left={"path": episodes[1], "pos": 30, "player": "annspc"}); s.poll()
    engine.active.pause = lambda: pressed.append(1)
    s.do("transport", settle=False, action="playpause")
    s.do("target", settle=False, index=1, who="b0b")
    s.do("cast", settle=False, path=episodes[3], who="b0b")
    s.settle()
    assert pressed == [1]


def test_a_tv_that_doesnt_answer_doesnt_hold_up_vlc(episodes, monkeypatch):  # noqa: F811
    """Its remote is asked by the TV's own engine, not by VLC's."""
    asked = []
    monkeypatch.setattr(engine_tv, "sc_status", lambda tv: asked.append(tv) or {
        "error": "timeout", "reason": "unreachable"})
    config.CFG["targets"][0] = dict(DEN, smartcast_host="192.0.2.1:7345", auth_token="made-up")
    s = Server()
    s.do("target", index=0); s.do("target", index=2); s.play(2, episodes[0]); s.poll()
    s.screens.poll_tv()
    assert not s.jobs[s.screens.on(2)]
    s.settle()
    assert len(asked) == 1 and s.status()["tv_problem"]


# ── a list that changed since a page read it ──────────────────────────────

def test_a_number_from_an_older_list_means_the_same_screen(episodes):  # noqa: F811
    s = Server()
    s.do("target", index=2)
    remove(s, 0)                                     # (the Bedroom TV was 1, and is 0)
    s.do("target", index=1, screen="cast " + BED["addr"])
    assert s.screens.of().tv["addr"] == BED["addr"]
    assert "anymore" in s.do("target", index=0, screen="cast " + DEN["addr"])["error"]
    assert s.screens.of().tv["addr"] == BED["addr"]


def test_the_app_names_a_screen_as_the_server_does():
    from vizgui import places
    from vizgui.helpers import screen_id
    targets = [DEN, BED, {"type": "vlc", "name": "VLC"}, {"type": "local_vlc", "name": "VLC on this PC"}]
    for i, target in enumerate(targets[:3]):
        assert screen_id({"targets": targets}, i) == places.screen_key(places.screen_of(target))
    assert [screen_id({"targets": targets}, i) for i in (3, 4, -1, None)] == [""] * 4


# ── the window ────────────────────────────────────────────────────────────

class Connection(QObject):
    status_changed, connection_changed, error = Signal(dict), Signal(bool), Signal(str)
    refused, told, server_restarted = Signal(dict), Signal(str, str), Signal()

    def __init__(self):
        super().__init__()
        self.sent, self.client = [], SimpleNamespace(local=False, profile="main", owned=False)

    def command(self, kind, **payload):
        self.sent.append((kind, payload))


def test_going_on_here_doesnt_stop_someone_elses(qapp):  # noqa: F811
    """She goes on with it on her computer. On the TV, Bob watches it by now."""
    from vizgui.qmlbridge.backend import RemoteBackend
    server = Connection()
    local = SimpleNamespace(changed=server.server_restarted, message=server.told, auto_next=True,
                            now={}, request={})
    backend = RemoteBackend(server, local=local)
    backend._server_status = {"target_index": 0, "now": {"path": "/m/e1.mkv", "pos": 45, "who": "b0b"}}
    assert backend._take_over({"path": "/m/e1.mkv", "resume": 300, "move_from": 0}) == (300, None)
    assert server.sent == []



def waiting():
    """A server whose answers wait until they're sent: [(asked for, answer)]."""
    asked = []
    server = SimpleNamespace(
        overview=lambda refresh=False: ("overview",), show=lambda key: ("show", key), movie=lambda key: ("movie", key),
        history=lambda got: asked.append((("history",), got)))
    return server, asked, lambda fn, done=None: asked.append((fn(), done))


def answer(asked, what, *results):
    """The oldest question first, each with its own answer."""
    for result, (_, done) in zip(results, [a for a in asked if a[0] and a[0][0] == what], strict=True):
        done(result)


def film(pos):
    return {"path": "/m/a.mkv", "title": "a", "pos": pos, "dur": 1300}


def test_the_window_doesnt_show_the_last_persons_recent_list(qapp):  # noqa: F811
    from vizgui.qmlbridge.recent import RecentModel
    server, asked, _ = waiting()
    recent = RecentModel(server)
    recent.load()
    recent.someone_else()                        # before Ann's list has come
    assert recent.items == []
    answer(asked, "history", [film(300)], [])
    assert recent.items == []


def test_the_window_opens_the_same_show_for_the_next_person(qapp):  # noqa: F811
    from vizgui.qmlbridge.library import LibraryModel
    server, asked, run = waiting()
    library = LibraryModel(server, run=run)
    library.openShow("k")
    show = {"ok": True, "key": "k", "title": "Show A", "seasons": []}
    answer(asked, "show", show)
    library.catch_up()                           # something stopped; Bob is picked meanwhile
    library.someone_else()
    answer(asked, "show", show, {**show, "title": "Ann's"}, {**show, "title": "Bob's"})
    assert library.currentShow["title"] == "Bob's"


def test_a_question_about_resuming_closes_for_the_next_person(ui):  # noqa: F811
    made, root = ui
    over = []
    made.playback.resumeOver.connect(lambda: over.append(1))
    made.people.switched.emit()
    assert over == [1]


def test_an_error_from_the_screen_before_goes_when_another_is_picked():
    from vizgui.qmlbridge.status import StatusFeed
    now = [100.0]
    feed = StatusFeed(now=lambda: now[0])
    feed.add("error", "Den TV isn't answering")
    now[0] += 1                                  # (one from just now would stay)
    feed.picks()
    now[0] += 1
    feed.went_on()
    assert feed.latest == {}
    feed.add("error", "The Bedroom TV isn't answering")
    now[0] += 1
    feed.went_on()
    assert feed.latest["text"] == "The Bedroom TV isn't answering"


# ── the phone page ────────────────────────────────────────────────────────

def test_the_phone_doesnt_show_the_last_persons_lists():
    page("""
await people([ANN,BOB]);
const row=(pos)=>({path:'/m/a.mkv',title:'a',pos,dur:1300,finished:false});
const RECENT={ok:true,items:[row(300)]};
const LIBRARY={ok:true,continue:[],shows:[],movies:[{kind:'movie',key:'m',path:'/m/b.mkv',title:'Movie B',src:0}],sources:[]};
h.server.routes['/api/history']=()=>({body:RECENT}); h.server.routes['/api/library']=()=>({body:LIBRARY});
h.run('loadLibrary(false)'); h.run('loadContinue()'); await h.flush();
assert.ok(h.$('clist').children.length>0); assert.ok(h.$('lbody').textContent.includes('Movie B'));
const recent=h.hold('/api/history'), library=h.hold('/api/library');
h.run('loadLibrary(false)'); h.run('loadContinue()'); await h.flush();  // Ann's, still on their way
h.run("pickWho('b0b')"); await h.flush();
const none=()=>{assert.equal(h.$('clist').children.length,0); assert.equal(h.$('lbody').textContent.includes('Movie B'),false);};
none(); await recent.send(RECENT); await library.send(LIBRARY); await h.flush(); none();
""", who="main")


def test_the_phone_says_which_screen_it_means():
    page("""
h.server.status=Object.assign({},S,{profiles:[ANN,BOB],target_index:0,targets:[
 {i:0,name:'Den TV',type:'cast',addr:'192.0.2.1'},{i:1,name:'VLC on nas',type:'vlc'}],
 now:{path:'/m/a.mkv',title:'a',pos:300,dur:1300,state:'PLAYING'}}); await h.advance(1500);
const last=k=>{const all=h.sent(k);return all[all.length-1];};
h.run('setTarget(1)'); await h.flush(); assert.deepEqual(last('target'),{kind:'target',index:1,screen:'vlc '});
h.run('setTarget(0)'); await h.flush(); assert.deepEqual(last('target'),{kind:'target',index:0,screen:'cast 192.0.2.1'});
""", who="main")


@pytest.mark.parametrize("opened", [True, False])
def test_the_phones_library_catches_up_when_something_stops(opened):
    page("""
const n=h=>h.calls.filter(c=>c.path.startsWith('/api/library')).length;
await h.advance(1500); %s await h.advance(1500);
const before=n(h);
const play=async(now)=>{h.server.status=Object.assign({},S,{profiles:[ANN,BOB],now}); await h.advance(4000);};
await play({path:'/m/a.mkv',title:'a',pos:300,dur:1300,state:'PLAYING'});
await play({path:'/m/a.mkv',title:'a',pos:310,dur:1300,state:'PLAYING'});
const playing=n(h); await play({});
assert.deepEqual([playing-before,n(h)-playing],%s);                     // once each, not at every poll
""" % (("h.run(\"tab('library')\");", "[1,1]") if opened else ("", "[0,0]")), who="main")
