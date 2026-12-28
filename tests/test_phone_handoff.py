"""The phone page offers to continue on a newly picked screen, as the window
does (2026-12-27: only the window did). Both are given the same statuses here
and must offer the same. The page's real script in Node with a fake DOM and
clock (phone_harness.js); no real phone, browser or TV."""
import json

import pytest

from test_phone_connection import run
from test_qml_notices import model
from vizgui.engine import _display

TARGETS = [{"i": 0, "name": "VLC (this PC)", "type": "vlc", "note": "", "selectable": True},
           {"i": 1, "name": "Den TV (Cast)", "type": "cast", "note": "", "selectable": True},
           {"i": 2, "name": "Attic TV (Cast)", "type": "cast", "note": "", "selectable": True}]
E1, E2 = "Show A - S01E01 - Pilot.mkv", "Show A - S01E02 - Second.mkv"


def at(index, title="", pos=0, state="PLAYING", request=None, handoff=None, note=""):
    targets = [dict(t, note=note if t["i"] == index else "") for t in TARGETS]
    now = {"title": title, "name": _display(title), "path": f"/m/{title}" if title else "",
           "pos": pos, "dur": 1300 if title else 0, "state": state if title else "", "live": False}
    return {"ok": True, "target_index": index, "targets": targets, "now": now, "sources": [],
            "playback_request": {"id": "r", "state": request, "title": title} if request else None,
            "handoff": handoff}


LEFT = {"id": "h1", "path": f"/m/{E2}", "pos": 700, "title": E2, "name": _display(E2)}

EVENINGS = {
    "vlc, then the tv": [at(0, E1, 815), at(0, E1, 820), at(1), at(1)],
    "a tv, then the other": [at(1, E1, 60), at(2), at(2)],
    "a paused tv": [at(1, E1, 60, "PAUSED"), at(0)],
    "nothing played": [at(0), at(1)],
    "it was stopped first": [at(0, E1, 60), at(0), at(1)],
    "it starts there anyway": [at(0, E1, 60), at(1), at(1, E2, 0, request="starting"), at(1, E2, 3)],
    "back again, not taken up": [at(1, E1, 60), at(2), at(0), at(1, E1, 70)],
    "vlc left, then two others": [at(0, E1, 60), at(1), at(2)],
    "while it was loading": [at(1, E1, 0, "", request="accepted"), at(0), at(2)],
    "a computer came from its own vlc": [at(1), at(1, handoff=LEFT), at(1, handoff=LEFT),
                                         at(1, E2, 700, handoff=None)],
    "that, with something playing here": [at(1, E1, 60), at(1, E1, 63, handoff=LEFT)],
    "the server's tv": [at(0, E1, 60), at(1, note="Controlled by the server")],
}


def desktop(statuses):
    m, backend, _, _ = model()
    seen = []
    for status in statuses:
        backend.statusChanged.emit(status)
        banner = next((b for b in m.banners if b["id"] == "handoff"), None)
        seen.append(banner and [banner["title"], banner["body"]])
    return seen


def page(body):
    run("""
const h=load({token:'t'}); await h.advance(0);
const offered=()=>h.shown('handoff')?[h.$('handoff-title').textContent,h.$('handoff-detail').textContent]:null;
const step=async(s)=>{h.server.status=s; await h.advance(1500); return offered();};
""" + body)


@pytest.mark.parametrize("evening", EVENINGS)
def test_the_phone_offers_what_the_window_offers(evening):
    statuses = EVENINGS[evening]
    page(f"""
h.server.status={json.dumps(at(0))}; await h.advance(1500);
const seen=[]; for(const s of {json.dumps(statuses)})seen.push(await step(s));
assert.deepEqual(JSON.parse(JSON.stringify(seen)),{json.dumps(desktop([at(0), *statuses])[1:])});
""")


def test_what_they_offer_isnt_nothing():
    assert desktop(EVENINGS["vlc, then the tv"])[2:] == [
        ["Continue Show A · S1 E1 · Pilot on Den TV (Cast)?", "From 13:40, where it was on VLC (this PC)."]] * 2


def test_continue_here_moves_it():
    page(f"""
await step({json.dumps(at(0, E1, 820))}); assert.ok(await step({json.dumps(at(1))}));
h.run('continueHere()'); await h.flush();
assert.deepEqual(JSON.parse(JSON.stringify(h.sent('cast'))),[{{kind:'cast',path:'/m/{E1}',resume:820,move_from:0,from_screen:'vlc '}}]);
assert.equal(offered(),null);
assert.equal(await step({json.dumps(at(1))}),null);          // not offered again
""")


def test_from_another_computer_theres_no_screen_to_stop():
    page(f"""
await step({json.dumps(at(1))}); assert.ok(await step({json.dumps(at(1, handoff=LEFT))}));
h.run('continueHere()'); await h.flush();
assert.deepEqual(JSON.parse(JSON.stringify(h.sent('cast'))),[{{kind:'cast',path:'/m/{E2}',resume:700}}]);
""")


def test_not_now_and_a_command_that_wasnt_sent():
    page(f"""
const vlc={json.dumps(at(0, E1, 820))}, tv={json.dumps(at(1))};
await step(vlc); await step(tv); h.run('showOffer(null)');
assert.equal(await step(tv),null); assert.equal(h.sent().length,0);
await step(vlc); assert.ok(await step(tv));
const sent=h.hold('/api/cmd'); h.run('continueHere()'); await h.flush(); assert.equal(offered(),null);
await sent.fail(); assert.ok(offered());                     // it can be tried again
""")


def test_what_a_locked_phone_saw_is_too_old():
    page(f"""
await step({json.dumps(at(0, E1, 60))}); h.setHidden(true); await h.advance(3600e3);
h.server.status={json.dumps(at(1))}; h.setHidden(false); await h.advance(3000);
assert.equal(offered(),null);
await step({json.dumps(at(0, E1, 60))}); assert.ok(await step({json.dumps(at(1))}));
h.setHidden(true); await h.advance(60e3); h.setHidden(false); await h.advance(1500);
assert.ok(offered());                                        // a minute later it still stands
h.setHidden(true); await h.advance(3600e3); h.setHidden(false); await h.advance(1500);
assert.equal(offered(),null);
""")


def test_the_phone_says_when_subtitles_couldnt_be_loaded():
    plays = at(1, E1, 60, request="playing")
    plays["playback_request"]["note"] = "Playing without subtitles: they couldn't be loaded"
    page(f"""
await step({json.dumps(plays)});
assert.equal(h.$('compatmsg').textContent,"Playing without subtitles: they couldn't be loaded");
await step({json.dumps(at(1, E2, 5, request="playing"))});
assert.equal(h.$('compatmsg').textContent,'');
""")
