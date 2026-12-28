"""Someone else is watching where you press Play (Engine._play_for): what the
phone page and the window ask, and what whoever was taken over from sees."""
import pytest
from PySide6.QtCore import QObject

from vizgui.qmlbridge import watching
from vizgui.qmlbridge.playback import describe
from test_profile_pickers import ANN, BOB, page, ui  # noqa: F401 - ui is a fixture
from test_qml_interface import settle

TARGETS = [{"i": 0, "name": "Den TV", "selectable": True}, {"i": 1, "name": "Bedroom TV", "selectable": True},
           {"i": 2, "name": "Loft TV", "selectable": True}]
ANNS = {"i": 0, "who": "main", "path": "/m/a.mkv", "title": "a.mkv", "name": "Show A · S1 E1",
        "state": "PLAYING", "pos": 300, "dur": 1320, "paused_s": 0, "protected": False}
EVES = {**ANNS, "i": 1, "who": "e1", "name": "Show C · S1 E2"}
REFUSED = {"ok": False, "reason": "in_use", "error": "Ann is watching …", "path": "/m/c.mkv",
           "resume": 90, "move_from": None, "screen": ANNS}


def status(**more):
    return {"ok": True, "target_index": 0, "targets": TARGETS, "profiles": [ANN, BOB],
            "screens": [ANNS], "now": {}, **more}


# ── in words ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize("seconds, text", [(5, "1 min"), (1020, "17 min"), (3600, "1 h"), (4340, "1 h 12 min")])
def test_lengths(seconds, text):
    assert watching.length(seconds) == text


@pytest.mark.parametrize("change, text", [
    ({}, "17 min left"), ({"dur": 0}, ""), ({"state": "LOADING"}, "starting"),
    ({"state": "PAUSED", "paused_s": 20}, "paused, 17 min left"),
    ({"state": "PAUSED", "paused_s": 720}, "paused 12 min ago, 17 min left")])
def test_how_far_they_are(change, text):
    assert watching.progress({**ANNS, **change}) == text


def test_the_screens_say_who_watches_what():
    bob, ann = describe(status(target_index=1), "b0b"), describe(status(target_index=1), "main")
    assert [t["watching"] for t in bob["targets"]] == ["Ann is watching Show A · S1 E1", "", ""]
    assert bob["elsewhere"] == ["Ann is watching Show A · S1 E1 on Den TV"]
    assert ann["targets"][0]["watching"] == "Show A · S1 E1 is playing" and ann["elsewhere"] == []
    assert describe(status(), "b0b")["elsewhere"] == []            # it's the screen that's shown


# ── the window ─────────────────────────────────────────────────────────────

@pytest.fixture
def bobs(ui):  # noqa: F811
    """Bob's window, on the Den TV that Ann is watching."""
    made, root = ui
    made.backend.who = "b0b"
    made.backend._set_status(status())
    made.backend.sent.clear()
    return made, root


def test_the_window_asks_and_plays_on_another_screen(bobs):
    made, root = bobs
    dialog = root.findChild(QObject, "inUseDialog")
    assert not dialog.property("visible")
    made.backend.refused.emit(REFUSED)
    settle(300)
    assert dialog.property("visible") and made.in_use.title == "Ann is watching on Den TV"
    assert made.in_use.text == "Show A · S1 E1 · 17 min left. If you take over, their place is saved."
    made.backend._set_status(status(screens=[ANNS, EVES], profiles=[ANN, BOB, {"id": "e1", "name": "Eve"}]))
    assert [(o["name"], o["note"]) for o in made.in_use.others] == [        # free ones first
        ("Loft TV", ""), ("Bedroom TV", "Eve is watching Show C · S1 E2")]
    root.findChild(QObject, "inUseOther").clicked.emit()
    settle(100)
    made.in_use.playOn(2)
    settle(300)
    assert made.backend.sent == [("target", {"index": 2}), ("cast", {"path": "/m/c.mkv", "resume": 90})]
    assert not dialog.property("visible")


NOWHERE = {"ok": False, "reason": "no_screen", "error": "Pick a screen first", "path": "/m/c.mkv",
           "resume": 90, "saved": True, "move_from": None}


def test_without_a_screen_picked_the_window_asks_where_and_plays_there(bobs):
    made, root = bobs
    own = {"name": "VLC on this PC", "type": "local_vlc", "selectable": True}
    private = {"i": 1, "name": "Private screen", "selectable": False, "hidden": True, "note": "Private"}
    made.backend._set_status(status(target_index=-1, targets=[TARGETS[0], private, own]))
    made.backend.refused.emit(NOWHERE)
    settle(300)
    dialog = root.findChild(QObject, "inUseDialog")
    assert dialog.property("visible") and dialog.property("picking")          # the list, right away
    assert (made.in_use.title, made.in_use.text) == ("Where should it play?", "No screen is picked yet.")
    assert not root.findChild(QObject, "inUseTakeOver").property("visible")
    made.in_use.takeOver()
    assert made.backend.sent == [] and [o["name"] for o in made.in_use.others] == ["VLC on this PC", "Den TV"]
    made.in_use.playOn(2)
    settle(300)
    assert made.backend.sent == [("target", {"index": 2}),
                                 ("cast", {"path": "/m/c.mkv", "resume": 90, "saved": True})]
    assert not dialog.property("visible") and made.status.latest == {}


def test_without_any_screen_to_pick_the_window_just_says_so(bobs):
    made, _ = bobs
    made.backend._set_status(status(target_index=-1, targets=[]))
    made.backend.refused.emit(NOWHERE)
    assert not made.in_use.asking and made.status.latest["text"] == "Pick a screen first"


def test_an_error_is_gone_from_the_card_once_they_went_on(bobs):
    made, _ = bobs
    at = [1000.0]
    made.status._now = lambda: at[0]
    said = lambda: made.status.latest.get("text")                             # noqa: E731
    made.backend._set_status(status(target_index=-1))
    made.backend.message.emit("error", "Pick a screen first")
    made.backend._set_status(status(target_index=-1))
    assert said() == "Pick a screen first"
    at[0] += 1
    made.backend._set_status(status(target_index=1))
    assert said() == "Pick a screen first"              # just now: it may be about this very screen
    at[0] += 10
    made.backend._set_status(status(target_index=1, now={"path": "/m/a.mkv", "title": "a.mkv"}))
    assert said() is None and made.status.events[0]["text"] == "Pick a screen first"
    made.backend.message.emit("error", "Pick a screen first")                 # again: it's said again
    assert said() == "Pick a screen first"
    at[0] += 10
    made.backend.message.emit("warn", "The folder is missing")
    made.backend._set_status(status(target_index=2))
    assert said() == "The folder is missing"
    made.backend.connectionChanged.emit(False)
    made.backend.message.emit("error", "Lost the connection to the VizGui server")
    at[0] += 10
    made.backend._set_status(status(target_index=0))
    assert said() == "Lost the connection to the VizGui server"


def test_the_window_says_that_they_left_it_paused(bobs):
    made, _ = bobs
    made.backend.refused.emit({**REFUSED, "screen": {**ANNS, "state": "PAUSED", "paused_s": 60, "left": True}})
    assert made.in_use.title == "Ann left something paused on Den TV" and made.in_use.canTakeOver
    assert made.in_use.text == ("Show A · S1 E1 · paused 1 min ago, 17 min left. "
                                "If you take over, their place is saved.")


def test_the_window_takes_over(bobs):
    made, root = bobs
    made.backend.refused.emit({**REFUSED, "move_from": 1})
    settle(100)
    root.findChild(QObject, "inUseTakeOver").clicked.emit()
    assert made.backend.sent == [("cast", {"path": "/m/c.mkv", "resume": 90, "move_from": 1, "take_over": True})]


def test_the_window_offers_no_take_over_when_they_dont_want_it(bobs):
    made, root = bobs
    made.backend.refused.emit({**REFUSED, "screen": {**ANNS, "protected": True}})
    settle(300)
    assert made.in_use.text.endswith("Ann doesn't want others to take over.")
    assert not root.findChild(QObject, "inUseTakeOver").property("visible")
    made.in_use.takeOver()
    root.findChild(QObject, "inUseDialog").close()                 # Escape
    settle(300)
    assert made.backend.sent == [] and not made.in_use.asking


def test_the_window_says_that_it_was_taken_over(ui):  # noqa: F811
    made, _ = ui
    made.backend.who = "main"
    taken = {"id": "t1", "by": "b0b", "on": "Den TV", "i": 0, "path": "/m/a.mkv", "title": "a.mkv",
             "name": "Show A · S1 E1", "pos": 300}
    made.backend._set_status(status(taken=taken))
    def banner():
        found = next(b for b in made.notices.banners if b["id"] == "taken")
        return found["title"], found["body"], [a["id"] for a in found["actions"]]
    assert banner() == ("Bob took over Den TV", "Your place in Show A · S1 E1 is saved at 5:00. "
                        "Pick another screen to go on there.", ["ok"])
    made.backend._set_status(status(taken=taken, target_index=1))
    assert banner()[1:] == ("Your place in Show A · S1 E1 is saved at 5:00.", ["continue", "ok"])
    made.notices.act("taken", "ok")
    assert made.backend.sent[-1] == ("taken_ok", {})
    made.backend._set_status(status(taken=taken))                  # the server hasn't heard yet
    assert not any(b["id"] == "taken" for b in made.notices.banners)


def test_the_window_goes_on_with_it_on_the_screen_thats_picked(ui):  # noqa: F811
    made, _ = ui
    made.backend._set_status(status(target_index=1, taken={
        "id": "t1", "by": "b0b", "on": "Den TV", "i": 0, "path": "/m/a.mkv", "title": "a.mkv", "pos": 300}))
    made.notices.act("taken", "continue")
    assert made.backend.sent[-1] == ("cast", {"path": "/m/a.mkv", "resume": 300})


def test_the_window_offers_only_ones_own_on_another_screen(bobs):
    made, _ = bobs
    now = {"title": "a.mkv", "path": "/m/a.mkv", "pos": 300, "state": "PLAYING", "who": "main"}
    made.backend._set_status(status(now=now))
    made.backend._set_status(status(target_index=1))
    assert not any(b["id"] == "handoff" for b in made.notices.banners)
    made.backend._set_status(status(target_index=1, now={**now, "who": "b0b"}))
    made.backend._set_status(status(target_index=2))
    assert any(b["id"] == "handoff" for b in made.notices.banners)


def test_the_switch_in_the_window(bobs):
    made, _ = bobs
    assert [p["noTakeover"] for p in made.people.people] == [False, False]
    made.people.edit("b0b", "Bob", "#ff6b8b", True)
    assert made.backend.sent[-1] == ("profile_edit", {
        "id": "b0b", "name": "Bob", "color": "#ff6b8b", "no_takeover": True})


# ── the phone page ─────────────────────────────────────────────────────────

def bobs_phone(body):
    page("""
const TARGETS=[{i:0,name:'Den TV'},{i:1,name:'Bedroom TV'},{i:2,name:'Loft TV'}];
const ANNS={i:0,who:'main',path:'/m/a.mkv',title:'a.mkv',name:'Show A',state:'PLAYING',pos:300,dur:1320,paused_s:0,protected:false};
const REFUSED={ok:false,reason:'in_use',error:'no',path:'/m/c.mkv',resume:90,move_from:null,screen:ANNS};
const set=async(more)=>{h.server.status=Object.assign({},S,{profiles:[ANN,BOB],targets:TARGETS,target_index:0,screens:[ANNS],now:{}},more); await h.advance(1500);};
const cmds=()=>h.calls.filter(c=>c.path==='/api/cmd').map(c=>JSON.parse(c.opts.body));
const refuse=async(d)=>{h.run('showInUse('+JSON.stringify(Object.assign({},REFUSED,d))+')'); await h.flush();};
await set({});
""" + body, who="b0b")


def test_the_phone_says_who_watches_where():
    bobs_phone("""
assert.deepEqual(h.$('target').options.map(o=>o.textContent),['Den TV \\u00b7 Ann is watching','Bedroom TV','Loft TV']);
assert.equal(h.$('others').textContent,'');                          // it's the one that's shown
await set({target_index:1});
assert.equal(h.$('others').textContent,'Ann is watching Show A on Den TV');
await set({target_index:1,screens:[Object.assign({},ANNS,{who:'b0b'})]});
assert.equal(h.$('others').textContent,''); assert.equal(h.$('target').options[0].textContent,'Den TV');
""")


def test_the_phone_asks_and_plays_on_another_screen():
    bobs_phone("""
h.server.routes['/api/cmd']=()=>({status:409,body:REFUSED});
h.run("castTo('/m/c.mkv',90,'c')"); await h.advance(50); delete h.server.routes['/api/cmd'];
assert.ok(h.shown('inuse')); assert.equal(h.shown('toast'),false);
assert.equal(h.$('inuse-head').textContent,'Ann is watching on Den TV');
assert.equal(h.$('inuse-text').textContent,'Show A \\u00b7 17 min left. If you take over, their place is saved.');
h.run('listScreens()'); find(h.$('inuse-list'),'Loft TV').click(); await h.advance(50);
assert.deepEqual(cmds().slice(1),[{kind:'target',index:2},{kind:'cast',path:'/m/c.mkv',resume:90}]);
assert.equal(h.shown('inuse'),false);
""")


def test_without_a_screen_picked_the_phone_asks_where_and_plays_there():
    bobs_phone("""
const NOWHERE={ok:false,reason:'no_screen',error:'Pick a screen first',path:'/m/c.mkv',resume:90,saved:true,move_from:null};
await set({target_index:-1,targets:[TARGETS[0],{i:1,name:'Private screen',selectable:false,hidden:true,note:'x'},TARGETS[2]]});
h.server.routes['/api/cmd']=()=>({status:409,body:NOWHERE});
h.run("castTo('/m/c.mkv',90,'c',true)"); await h.advance(50); delete h.server.routes['/api/cmd'];
assert.ok(h.shown('inuse')); assert.equal(h.shown('toast'),false);
assert.equal(h.$('inuse-head').textContent,'Where should it play?');
assert.equal(h.$('inuse-over').style.display,'none'); assert.equal(h.$('inuse-other').style.display,'none');
assert.equal(h.$('inuse-list').children.length,2);
find(h.$('inuse-list'),'Loft TV').click(); await h.advance(50);
assert.deepEqual(cmds().slice(1),[{kind:'target',index:2},{kind:'cast',path:'/m/c.mkv',resume:90,saved:true}]);
assert.equal(h.shown('inuse'),false);
await set({target_index:-1,targets:[]});
h.server.routes['/api/cmd']=()=>({status:409,body:NOWHERE});
h.run("castTo('/m/c.mkv',90,'c',true)"); await h.advance(50);
assert.equal(h.shown('inuse'),false); assert.ok(h.shown('toast'));
""")


def test_the_phone_says_that_they_left_it_paused():
    bobs_phone("""
await refuse({screen:Object.assign({},ANNS,{state:'PAUSED',paused_s:60,left:true})});
assert.equal(h.$('inuse-head').textContent,'Ann left something paused on Den TV');
assert.equal(h.$('inuse-text').textContent,'Show A \\u00b7 paused 1 min ago, 17 min left. If you take over, their place is saved.');
h.run('takeOver()'); await h.advance(50);
assert.deepEqual(cmds(),[{kind:'cast',path:'/m/c.mkv',resume:90,take_over:true}]);
""")


def test_the_phone_takes_over_unless_they_dont_want_it():
    bobs_phone("""
await refuse({move_from:1}); h.run('takeOver()'); await h.advance(50);
assert.deepEqual(cmds(),[{kind:'cast',path:'/m/c.mkv',resume:90,move_from:1,take_over:true}]);
await refuse({screen:Object.assign({},ANNS,{protected:true,state:'PAUSED',paused_s:720})});
assert.equal(h.$('inuse-over').style.display,'none');
assert.equal(h.$('inuse-text').textContent,"Show A \\u00b7 paused 12 min ago, 17 min left. Ann doesn't want others to take over.");
h.run('closeInUse()'); assert.equal(h.shown('inuse'),false); assert.equal(cmds().length,1);
""")


def test_the_phone_says_that_it_was_taken_over():
    bobs_phone("""
const taken={id:'t1',by:'main',on:'Den TV',i:0,path:'/m/c.mkv',title:'c.mkv',name:'Show C',pos:300};
await set({taken});
assert.ok(h.shown('taken')); assert.equal(h.$('taken-title').textContent,'Ann took over Den TV');
assert.equal(h.$('taken-detail').textContent,'Your place in Show C is saved at 5:00. Pick another screen to go on there.');
assert.equal(h.$('taken-here').style.display,'none');
await set({taken,target_index:1}); assert.equal(h.$('taken-here').style.display,'');
h.run('takenOk()'); await h.advance(1500);
assert.deepEqual(cmds(),[{kind:'taken_ok'}]); assert.equal(h.shown('taken'),false);
await set({target_index:1,handoff:{id:'t1',path:'/m/c.mkv',pos:300,title:'c.mkv',name:'Show C',on:'Den TV'}});
assert.ok(h.shown('handoff')); assert.equal(h.$('handoff-detail').textContent,'From 5:00, where it was on Den TV.');
""")


def test_the_phone_offers_only_ones_own_on_another_screen():
    bobs_phone("""
const now={title:'a.mkv',path:'/m/a.mkv',pos:300,state:'PLAYING',who:'main'};
await set({now}); await set({target_index:1}); assert.equal(h.shown('handoff'),false);
await set({target_index:1,now:Object.assign({},now,{who:'b0b'})}); await set({target_index:2});
assert.ok(h.shown('handoff'));
""")


def test_the_switch_on_the_phone():
    bobs_phone("""
h.run('openSettings()'); await h.flush(); find(h.$('people'),'Bob').click();
inputs().find(i=>i.type==='checkbox').checked=true; find(h.$('people'),'Save').click(); await h.advance(50);
assert.equal(h.sent('profile_edit')[0].no_takeover,true);
""")
