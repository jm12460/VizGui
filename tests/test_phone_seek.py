"""The phone's position bar: tap or drag it to go to a time, also in a
converted video, for which the TV gives no length (2026-12-27: that one showed
a full bar and "live"). The page's real script in Node (phone_harness.js); its
bar is 100 wide, so x is a percentage."""
import json

import pytest

from test_phone_connection import run

NOW = {"title": "E1.mkv", "name": "Show A · S1 E1", "path": "/m/E1.mkv", "pos": 297, "dur": 31,
       "state": "PLAYING", "live": True, "source_dur": 1300}


def status(request=None, **now):
    return {"ok": True, "target_index": 0, "sources": [],
            "targets": [{"i": 0, "name": "Den TV", "type": "cast"}],
            "now": dict(NOW, **now), "playback_request": request}


def page(first, body):
    run(f"""
const h=load({{token:'t'}}); const S={json.dumps(status())};
const now=(o,r)=>{{h.server.status=Object.assign({{}},S,{{now:Object.assign({{}},S.now,o),playback_request:r||null}});}};
const say=()=>[h.$('prog').style.width,h.$('time').textContent];
const jumps=()=>h.calls.filter(c=>c.opts.method==='POST').map(c=>JSON.parse(c.opts.body)).filter(b=>b.kind==='jump').map(b=>b.secs);
const at=x=>({{clientX:x,pointerId:1,button:0}}), bar=h.$('seek');
now({json.dumps(first)}); await h.advance(1600);
""" + body)


def test_a_converted_video_shows_its_real_length():
    page({"pos": 325}, """
assert.deepEqual(say(),['25%','5:25 / 21:40']);
assert.equal(h.$('badge').style.display,'none'); assert.ok(bar.classList.contains('can'));
now({pos:650,state:'PAUSED'}); await h.advance(1600);
assert.deepEqual(say(),['50%','10:50 / 21:40  ·  paused']);
now({pos:1304}); await h.advance(1600);                   // never past its end
assert.deepEqual(say(),['100%','21:40 / 21:40']);
""")


@pytest.mark.parametrize("first, shown", [
    ({"source_dur": 0}, ["100%", "4:57  ·  live"]),                      # really live
    ({"live": False, "dur": 594, "source_dur": 0}, ["50%", "4:57 / 9:54"]),
    ({"live": False, "dur": 0, "source_dur": 594}, ["50%", "4:57 / 9:54"])])
def test_other_videos(first, shown):
    page(first, f"""
assert.deepEqual(say(),{json.dumps(shown)});
assert.equal(bar.classList.contains('can'),{json.dumps(shown[0] != "100%")});
bar.fire('pointerdown',at(10)); bar.fire('pointerup',at(10)); await h.advance(0);
assert.equal(jumps().length,{0 if shown[0] == "100%" else 1});
""")


def test_dragging_shows_the_time_and_goes_there_when_let_go():
    page({}, """
bar.fire('pointerdown',at(30)); bar.fire('pointermove',at(60));
assert.deepEqual(say(),['60%','13:00 / 21:40']); assert.deepEqual(jumps(),[]);
assert.ok(bar.classList.contains('drag')); assert.equal(h.$('bubble').textContent,'13:00');
now({pos:300}); await h.advance(1600);                    // a poll doesn't pull it away
assert.deepEqual(say(),['60%','13:00 / 21:40']);
bar.fire('pointermove',at(50)); bar.fire('pointerup',at(50)); await h.advance(0);
assert.ok(!bar.classList.contains('drag')); assert.equal(h.$('bubble').textContent,'10:50');
assert.deepEqual(jumps(),[650]);
now({pos:0,state:''},{id:'r',state:'starting',title:'E1'}); await h.advance(1600);
assert.deepEqual(say(),['50%','Going to 10:50…']);         // the TV starts it again there
now({pos:0}); await h.advance(1600); assert.deepEqual(say(),['50%','10:50 / 21:40']);
now({pos:652}); await h.advance(1600); now({pos:700}); await h.advance(1600);
assert.equal(say()[1],'11:40 / 21:40');
""")


def test_the_very_end_isnt_asked_for_and_a_tap_outside_counts_as_the_edge():
    page({}, """
bar.fire('pointerdown',at(99)); bar.fire('pointermove',at(140));
assert.equal(h.$('bubble').textContent,'21:35'); bar.fire('pointerup',at(140));
await h.advance(0); assert.deepEqual(jumps(),[1295]);
bar.fire('pointerdown',at(5)); bar.fire('pointerup',at(-20)); await h.advance(0);
assert.deepEqual(jumps(),[1295,0]);
""")


@pytest.mark.parametrize("meanwhile", [
    "bar.fire('pointercancel',at(60));",                                     # it became a scroll
    "now({path:'/m/E2.mkv',pos:3}); await h.advance(1600); bar.fire('pointerup',at(60));",
    "now({title:'',path:'',dur:0,source_dur:0,live:false,state:''}); await h.advance(1600); bar.fire('pointerup',at(60));"])
def test_a_drag_that_came_to_nothing_changes_nothing(meanwhile):
    page({}, "bar.fire('pointerdown',at(30)); bar.fire('pointermove',at(60));" + meanwhile + """
await h.advance(0); assert.deepEqual(jumps(),[]); assert.doesNotMatch(say()[1],/13:00/);
assert.ok(!bar.classList.contains('drag'));
""")


def test_a_time_that_wasnt_reached_isnt_shown_for_ever():
    page({}, """
bar.fire('pointerdown',at(80)); bar.fire('pointerup',at(80)); await h.advance(3000);
assert.equal(say()[0],'80%');
await h.advance(31000); assert.equal(say()[1],'4:57 / 21:40');
""")


def test_the_keyboard_works_and_a_screen_reader_hears_the_time():
    page({}, """
bar.fire('keydown',{key:'ArrowRight'}); await h.advance(0); bar.fire('keydown',{key:'PageDown'}); await h.advance(0);
bar.fire('keydown',{key:'a'}); await h.advance(0);
assert.deepEqual(jumps(),[307,247]); assert.equal(bar.getAttribute('aria-valuetext'),'4:07 of 21:40');
assert.equal(bar.getAttribute('aria-disabled'),'false');
""")


def test_a_target_that_cant_seek_has_no_handle():
    page({}, """
S.capabilities={seek:false}; now({}); await h.advance(1600);
assert.deepEqual(say(),[(100*297/1300)+'%','4:57 / 21:40']); assert.ok(!bar.classList.contains('can'));
bar.fire('pointerdown',at(10)); bar.fire('pointerup',at(10)); await h.advance(0); assert.deepEqual(jumps(),[]);
""")


def test_the_page_leaves_room_for_the_tab_bar_of_an_iphone():
    """Its tab bar is taller by the safe area; what's fixed above it and the
    end of every tab have to count that (2026-12-27: the TV's line was hidden)."""
    from test_phone_connection import HARNESS
    css = (HARNESS.parents[1] / "vizgui/remote.html").read_text(encoding="utf-8").split("</style>")[0]
    safe = "env(safe-area-inset-bottom)"
    for rule in ("body{", "#toast{", "nav{"):
        assert safe in css[css.index("\n" + rule):].split("}")[0], rule
