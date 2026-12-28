"""The phone page: the latest action owns the view (R5), a TV scan gets the
time it needs (R6), and a file goes to the chosen screen from its saved place
wherever it's picked (R7). The page's real script in Node with a fake DOM and
clock (phone_harness.js); replies are held back and sent in chosen orders. No
real phone, browser or TV: what a phone's video player does is imitated."""
import re

import pytest

from test_phone_connection import HARNESS, run
from vizgui import chromecast, mdns

LISTING = """
const file=(name,path)=>({name,dir:false,rel:name,path});
const folder=(names,up=null)=>({ok:true,up,entries:names.map(n=>file(n,'/m/'+n))});
const show=(key,title,path)=>({ok:true,key,title,watched:0,total:1,state:'watching',year:2001,
  next:{path,label:'S01E01',title:'Pilot',season:1,pos:820,dur:1300,finished:false},
  seasons:[{season:1,label:'Season 1',watched:0,total:1,episodes:[
    {path,label:'S01E01',title:'Pilot',season:1,episode:1,pos:820,dur:1300,finished:false}]}]});
const h=load({token:'t'}); await h.advance(0);
const list=()=>h.$('list').textContent, crumb=()=>h.$('crumb').textContent;
const button=(root,text)=>{for(const c of root.children){if(c.tagName==='button'&&c.textContent.includes(text))return c;
  const b=button(c,text);if(b)return b;}return null;};
"""


def page(body):
    run(LISTING + body)


# ── R5: the latest action owns the view ───────────────────────────────────

@pytest.mark.parametrize("late", ["a.send(folder(['A.mkv']))", "a.fail()",
                                  "a.send({ok:false,error:'A is offline'})"])
def test_a_folder_that_answers_late_doesnt_replace_the_one_opened_since(late):
    page(f"""
const a=h.hold('sub=A'), b=h.hold('sub=B');
h.run("browse(0,'A')"); h.run("browse(0,'B')"); await h.flush();
await b.send(folder(['B.mkv'])); await {late};
assert.match(list(),/B\\.mkv/); assert.doesNotMatch(list(),/A\\.mkv/);
assert.equal(crumb(),'/B'); assert.equal(h.$('bmsg').textContent,'');
""")


def test_the_folder_waited_for_says_so_whichever_answers_first():
    page("""
const a=h.hold('sub=A'), b=h.hold('sub=B');
h.run("browse(0,'A')"); h.run("browse(0,'B')"); await h.flush();
await a.send(folder(['A.mkv']));
assert.equal(h.$('bmsg').textContent,'Opening…'); assert.doesNotMatch(list(),/A\\.mkv/);
await b.send({ok:false,error:'B is offline'});
assert.equal(h.$('bmsg').textContent,'B is offline'); assert.equal(crumb(),'/B');
""")


def test_switching_source_drops_the_old_sources_folder():
    page("""
const a=h.hold('src=0&sub=A'), b=h.hold('src=1&sub=');
h.run("browse(0,'A')"); h.run("browse('1','')"); await h.flush();
await b.send(folder(['on-usb.mkv'])); await a.send(folder(['on-nas.mkv']));
assert.match(list(),/on-usb/); assert.equal(h.run('curSrc'),1);
""")


def test_search_and_folders_supersede_each_other():
    page("""
const a=h.hold('sub=A');
h.run("browse(0,'A')"); await h.flush();
h.$('bsearch').value='hill'; h.ctx.document.activeElement=h.$('bsearch'); h.run('onSearch()');
await a.send(folder(['A.mkv']));                             // the folder, once typing began
assert.doesNotMatch(list(),/A\\.mkv/); assert.equal(h.$('bmsg').textContent,'Searching…');
const s=h.hold('/api/search'), b=h.hold('sub=B');
await h.advance(300);
h.run("browse(0,'B')"); await h.flush();
await b.send(folder(['B.mkv'])); await s.send({ok:true,entries:[file('Hill.mkv','/m/Hill.mkv')]});
assert.match(list(),/B\\.mkv/); assert.equal(crumb(),'/B');
""")


def test_an_old_searchs_results_dont_show_under_new_text():
    page("""
const one=h.hold('q=ki'), two=h.hold('q=king');
h.$('bsearch').value='ki'; h.run('onSearch()'); await h.advance(300);
h.$('bsearch').value='king'; h.run('onSearch()');
await one.send({ok:true,entries:[file('Kite.mkv','/m/Kite.mkv')]});
assert.doesNotMatch(list(),/Kite/);
await h.advance(300); await two.send({ok:true,entries:[file('King.mkv','/m/King.mkv')]});
assert.match(list(),/King/); assert.equal(crumb(),'Search: king');
""")


def test_the_browse_tab_still_loading_doesnt_undo_a_search():
    page("""
const st=h.hold('/api/status'); h.run("tab('browse')"); await h.flush();
h.$('bsearch').value='hill'; h.run('onSearch()');
h.server.routes['/api/search']=()=>({body:{ok:true,entries:[file('Hill.mkv','/m/Hill.mkv')]}});
await h.advance(300); await st.send(h.server.status);
assert.match(list(),/Hill/); assert.equal(h.$('bsearch').value,'hill');
assert.equal(h.$('source').options.length,1);                // the sources still got listed
""")


def test_a_show_that_answers_late_doesnt_replace_another_or_reopen():
    page("""
const a=h.hold('key=a'), b=h.hold('key=b'), c=h.hold('key=c');
h.run("openShow('a')"); h.run("openShow('b')"); await h.flush();
await b.send(show('b','Beta','/m/b.mp4')); await a.send(show('a','Alpha','/m/a.mp4'));
assert.match(h.$('dbody').textContent,/Beta/); assert.equal(h.run('SHOW.key'),'b');
h.run("openShow('c')"); h.run('closeDetail()');
h.run("openMovie({key:'m',title:'Alien',path:'/m/Alien.mp4',src:0})"); await h.flush();
await c.send({ok:false,error:'Show not found'});             // a late failure
assert.match(h.$('dbody').textContent,/Alien/); assert.doesNotMatch(h.$('dbody').textContent,/not found/);
""")


def test_recent_keeps_the_newest_list():
    page("""
const old=h.hold('/api/history'); h.run('openContinue()'); await h.flush();
h.server.routes['/api/history']=()=>({body:{ok:true,items:[{path:'/m/b.mp4',title:'B',pos:50,dur:100}]}});
h.run("forgetItem('/m/a.mp4')"); await h.flush();
await old.send({ok:true,items:[{path:'/m/a.mp4',title:'Forgotten',pos:50,dur:100}]});
assert.match(h.$('clist').textContent,/B/); assert.doesNotMatch(h.$('clist').textContent,/Forgotten/);
""")


# ── R6: a scan has the time it needs ──────────────────────────────────────

def test_the_page_waits_longer_than_the_server_can_take():
    source = HARNESS.parent.parent.joinpath("vizgui", "remote.html").read_text(encoding="utf-8")
    wait = int(re.search(r"SCAN_MS=(\d+)", source).group(1)) / 1000
    assert wait >= chromecast.SCAN_TIMEOUT + mdns.WAIT + 2


SCAN = """
h.run('openSettings()'); await h.flush();
const devs=()=>h.$('devs').textContent, tv={name:'Den TV',addr:'192.0.2.1',cast_port:'8009',uuid:'u'};
const s=h.hold('/api/scan'); h.run('scanCast()'); await h.flush();
"""


@pytest.mark.parametrize("seconds", [7, 10.6])
def test_tvs_found_after_the_usual_request_limit_are_shown(seconds):
    page(SCAN + f"""
const polls=h.statusPolls(); await h.advance({int(seconds * 1000)});
assert.equal(s.aborted,undefined); assert.ok(h.statusPolls()-polls>=4,'the page keeps polling');
assert.equal(h.shown('conn'),false);
await s.send({{ok:true,devices:[tv],error:null,message:''}});
assert.match(devs(),/Den TV/); assert.equal(h.$('scanbtn').textContent,'Rescan for TVs');
""")


def test_no_tvs_and_a_scan_that_never_ends_are_told_apart():
    page(SCAN + """
await s.send({ok:true,devices:[],error:null,message:''});
assert.match(devs(),/No TVs found/); assert.match(devs(),/Add by address/);
const never=h.hold('/api/scan'); h.run('scanCast()'); await h.advance(15000);
assert.ok(never.aborted); assert.match(devs(),/didn't finish/); assert.doesNotMatch(devs(),/No TVs found/);
assert.equal(h.$('scanbtn').textContent,'Rescan for TVs');
""")


def test_a_scan_can_be_cancelled_and_closing_settings_ends_it():
    page(SCAN + """
assert.equal(h.$('scanbtn').textContent,'Cancel scan');
h.run('scanCast()'); await h.flush();
assert.ok(s.aborted); assert.match(devs(),/cancelled/);
const again=h.hold('/api/scan'); h.run('scanCast()'); await h.flush();
h.run('closeSettings()'); await h.flush();
assert.ok(again.aborted); assert.equal(h.$('scanbtn').textContent,'Rescan for TVs');
""")


def test_an_expired_pairing_during_a_scan_asks_to_pair():
    page(SCAN + """
await s.send({ok:false},401);
assert.equal(h.shown('login'),true);
""")


# ── R7: one destination, one place ────────────────────────────────────────

PLAY = """
const P='/m/e01.mp4', item={path:P,title:'e01',pos:820,dur:1300,finished:false};
h.server.routes['/api/history']=()=>({body:{ok:true,items:[item]}});
h.server.routes['/api/library/show']=()=>({body:show('a','Alpha',P)});
h.server.routes['/api/media']=()=>({body:{ok:true,url:'/media/T'}});
h.server.routes['/api/browse']=()=>({body:{ok:true,up:null,entries:[file('e01.mp4',P)]}});
const video=h.$('phonevideo'), detail=()=>h.$('dbody');
const media=()=>h.calls.filter(c=>c.path==='/api/media').length;
// resume the same episode from each place it can be picked
const pick={
 library:async()=>{h.run("openShow('a')");await h.flush();button(detail(),'Resume').click();},
 browse:async()=>{h.run("browse(0,'')");await h.flush();button(h.$('list'),'e01').click();await h.flush();button(detail(),'Resume').click();},
 recent:async()=>{h.run('openContinue()');await h.flush();button(h.$('clist'),'e01').click();}};
"""


@pytest.mark.parametrize("place", ["library", "browse", "recent"])
def test_on_the_tv_every_place_resumes_there(place):
    page(PLAY + f"""
await pick.{place}(); await h.flush();
// (where it says 13:40 just before, it's 13:40; a list may be older than the server's place)
const b={{kind:'cast',path:P,resume:820}}; if('{place}'!=='browse')b.saved=true;
assert.deepEqual(h.sent('cast'),[b]); assert.equal(media(),0);
assert.ok(h.shown('v-remote')); assert.equal(h.shown('detail'),false); assert.equal(h.shown('continue'),false);
""")


@pytest.mark.parametrize("place", ["library", "browse", "recent"])
def test_on_the_phone_every_place_resumes_there_and_nothing_reaches_the_tv(place):
    page(PLAY + f"""
h.$('playmode').value='phone';
await pick.{place}(); await h.flush();
assert.deepEqual(h.sent('cast'),[]); assert.equal(media(),1); assert.equal(video.src,'/media/T');
assert.ok(h.shown('v-browse')); assert.equal(h.$('phoneplayer').hidden,false);
video.currentTime=0; video.onloadedmetadata(); assert.equal(video.currentTime,820);
video.onseeked(); assert.match(h.$('pmsg').textContent,/is at 13:40/);
video.currentTime=5; video.onseeked(); video.onplaying();       // the viewer goes back: left alone
assert.equal(video.currentTime,5);
""")


def test_start_over_starts_at_the_beginning_on_both_screens():
    page(PLAY + """
const again=async()=>{h.run("browse(0,'')");await h.flush();button(h.$('list'),'e01').click();await h.flush();
 button(detail(),'Start over').click();await h.flush();};
await again(); assert.equal(h.sent('cast')[0].resume,0);
h.$('playmode').value='phone'; await again();
video.currentTime=0; video.onloadedmetadata(); video.onplaying(); assert.equal(video.currentTime,0);
""")


def test_a_phone_that_ignores_the_place_is_asked_once_more_then_says_so():
    page(PLAY + """
h.$('playmode').value='phone'; await pick.recent(); await h.flush();
let asked=0; Object.defineProperty(video,'currentTime',{get:()=>0,set:()=>{asked++;}});
video.onloadedmetadata(); video.onloadedmetadata(); assert.equal(asked,1);
video.onplaying(); assert.equal(asked,2);
video.onplaying(); video.onplaying(); assert.equal(asked,2);
assert.match(h.$('pmsg').textContent,/couldn't go to 13:40/);
""")


def test_an_old_page_resumes_where_they_are_now_and_start_over_starts_over():
    page(PLAY + """
h.$('playmode').value='phone';
h.server.routes['/api/media']=(o)=>({body:{ok:true,url:'/media/T',...(JSON.parse(o.body).saved?{pos:1000}:{})}});
await pick.library(); await h.flush();
video.currentTime=0; video.onloadedmetadata(); assert.equal(video.currentTime,1000);
h.run("openMovie({key:'m',title:'Alien',path:'/m/A.mp4',src:0,pos:600,dur:7000})");
button(detail(),'Start over').click(); await h.flush();
video.currentTime=0; video.onloadedmetadata(); assert.equal(video.currentTime,0);
h.$('playmode').value='cast';
h.run("openMovie({key:'m',title:'Alien',path:'/m/A.mp4',src:0,pos:600,dur:7000})");
button(detail(),'Start over').click(); await h.flush();
assert.deepEqual(h.sent('cast'),[{kind:'cast',path:'/m/A.mp4',resume:0}]);
""")


def test_a_file_the_phone_cant_play_offers_the_tv_by_name():
    page(PLAY + """
h.$('playmode').value='phone';
h.run("playItem('/m/x.mkv',820,'Pilot')"); await h.flush();
assert.equal(media(),0); assert.deepEqual(h.sent('cast'),[],'never switched silently');
assert.match(h.$('pmsg').textContent,/Pilot is MKV/);
button(h.$('pmsg'),'Resume on Living Room TV instead').click(); await h.flush();
assert.deepEqual(h.sent('cast'),[{kind:'cast',path:'/m/x.mkv',resume:820}]);
h.run("playItem('/m/e01.mp4',0,'Pilot')"); await h.flush(); video.onerror();
assert.ok(button(h.$('pmsg'),'Play on Living Room TV instead'));
""")


def test_the_screen_is_named_before_anything_plays():
    page(PLAY + """
h.run("openShow('a')"); await h.flush(); assert.match(detail().textContent,/Plays on Living Room TV/);
h.$('playmode').value='phone';
h.run("openMovie({key:'m',title:'Alien',path:'/m/A.mp4',src:0})"); assert.match(detail().textContent,/Plays on this phone/);
h.run('openContinue()'); await h.flush(); assert.match(h.$('clist').textContent,/Plays on this phone/);
""")


def test_only_the_last_file_picked_opens_on_the_phone():
    page(PLAY + """
h.$('playmode').value='phone';
const a=h.hold('/api/media'), b=h.hold('/api/media');
h.run("playItem('/m/a.mp4',0,'A')"); await h.flush(); h.run("playItem('/m/b.mp4',0,'B')"); await h.flush();
await b.send({ok:true,url:'/media/B'}); await a.send({ok:true,url:'/media/A'});
assert.equal(video.src,'/media/B'); assert.match(h.$('pmsg').textContent,/B is ready/);
const c=h.hold('/api/media'); h.run("playItem('/m/c.mp4',0,'C')"); await h.flush();
h.$('playmode').value='cast'; h.run("playItem('/m/d.mp4',0,'D')"); await h.flush();
await c.send({ok:true,url:'/media/C'});
assert.equal(video.src,'/media/B','picked for the TV since'); assert.equal(h.sent('cast').length,1);
""")


def test_a_file_without_a_saved_place_just_plays():
    page(PLAY + """
item.pos=20; h.run("browse(0,'')"); await h.flush(); button(h.$('list'),'e01').click(); await h.flush();
assert.deepEqual(h.sent('cast'),[{kind:'cast',path:P,resume:0}]); assert.equal(h.shown('detail'),false);
assert.match(h.$('toast').textContent,/Starting e01\\.mp4 on Living Room TV/);
""")


# ── commands and what's already playing ───────────────────────────────────

def test_commands_go_out_one_at_a_time_in_order():
    page("""
const first=h.hold('/api/cmd');
h.run("cmd({kind:'target',index:1})"); h.run("cmd({kind:'cast',path:'/m/a.mp4'})"); await h.flush();
assert.deepEqual(h.sent().map(c=>c.kind),['target']);
await first.send({ok:true});
assert.deepEqual(h.sent().map(c=>c.kind),['target','cast']);
""")


def test_a_command_that_waited_too_long_isnt_sent():
    page("""
h.run("globalThis.T=0;Date.now=()=>T");
const first=h.hold('/api/cmd');
h.run("cmd({kind:'transport',action:'playpause'})"); h.run("cmd({kind:'transport',action:'stop'})"); await h.flush();
h.run("T=6000"); await first.fail();
assert.equal(h.sent().length,1);
h.run("cmd({kind:'transport',action:'stop'})"); await h.flush();        // pressed again: goes
assert.deepEqual(h.sent().map(c=>c.action),['playpause','stop']);
""")


def test_playing_what_is_on_already_asks_first():
    page(PLAY + """
h.server.routes['/api/history']=()=>({body:{ok:true,items:[],playing:{...item,pos:400,playing:true}}});
h.run("browse(0,'')");await h.flush();button(h.$('list'),'e01').click();await h.flush();
assert.equal(h.sent('cast').length,0);
button(detail(),'Resume 6:40').click();await h.flush();
assert.equal(h.sent('cast')[0].resume,400);
h.run('openContinue()');await h.flush();
assert.doesNotMatch(h.$('clist').textContent,/e01/);
""")


def test_another_devices_video_isnt_shown_as_ours():
    page("""
h.server.status={...h.server.status,other_sender:true,
  now:{title:'',name:'',path:'',pos:700,dur:6000,state:'PLAYING',live:false}};
h.run('poll()'); await h.flush();
assert.equal(h.$('np').textContent,'Another device is using the TV.');
assert.equal(h.$('time').textContent,'');
h.server.status={...h.server.status,other_sender:false,now:{title:'',pos:0,dur:0,state:''}};
h.run('poll()'); await h.flush();
assert.equal(h.$('np').textContent,'Nothing playing.');
""")
