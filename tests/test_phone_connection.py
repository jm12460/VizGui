"""Phone remote connection feedback (beta readiness P1-7).

Runs the real script from vizgui/remote.html in Node with a fake DOM, a manual
clock and a mocked fetch() (tests/phone_harness.js). No sockets are opened and
no VizGui server is contacted.

Before P1-7 an unreachable server left the last title and progress on screen
forever, button presses failed silently, and Connect did nothing.
"""
from pathlib import Path
import shutil
import subprocess

import pytest

HARNESS = Path(__file__).with_name("phone_harness.js")


def run(body, timeout=20):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not available for the phone remote checks")
    script = (
        "const assert=require('assert');\n"
        f"const {{load}}=require({str(HARNESS)!r});\n"
        "(async()=>{\n" + body + "\n})().then(()=>process.exit(0),"
        "e=>{process.stderr.write(String(e&&e.stack||e));process.exit(1);});\n")
    result = subprocess.run([node, "-e", script], capture_output=True, text=True,
                            timeout=timeout)
    assert result.returncode == 0, result.stderr


def test_banner_appears_after_three_failed_polls_not_one():
    run("""
const h=load({token:'t'});
await h.advance(0);
assert.equal(h.$('np').textContent,'Episode 2');
assert.equal(h.shown('conn'),false);
h.server.mode='down';
await h.advance(1500); await h.advance(1500);
assert.equal(h.shown('conn'),false,'one or two blips must not alarm anyone');
await h.advance(1500);
assert.equal(h.shown('conn'),true);
assert.match(h.$('conn').textContent,/Can't reach VizGui\\./);
assert.match(h.$('conn').textContent,/same Wi.Fi/);
assert.equal(h.$('conn').getAttribute('role'),null);   // role is static markup
assert.ok(h.$('npbar').classList.contains('stale'),'last-known progress is greyed');
""")


def test_recovers_by_itself_and_says_so_once():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.server.mode='down'; await h.advance(20000);
assert.equal(h.shown('conn'),true);
h.server.status={...h.server.status,now:{title:'Back again',pos:1,dur:10,state:'PLAYING'}};
h.server.mode='ok'; await h.advance(10000);
assert.equal(h.shown('conn'),false);
assert.equal(h.$('npbar').classList.contains('stale'),false);
assert.equal(h.$('np').textContent,'Back again');
assert.equal(h.$('toast').textContent,'Reconnected to VizGui.');
await h.advance(5000);
assert.equal(h.shown('toast'),false,'the reconnect note goes away on its own');
await h.advance(30000);
assert.equal(h.shown('toast'),false,'and is not repeated while connected');
""")


def test_polling_backs_off_while_unreachable():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.server.mode='down';
await h.advance(5000);
const start=h.statusPolls();
await h.advance(60000);
const n=h.statusPolls()-start;
assert.ok(n<=8, `polled ${n} times in a minute while unreachable (1.5 s polling would be 40)`);
assert.ok(n>=5, `stopped retrying (${n} polls in a minute)`);
assert.deepEqual(h.intervals,[],'no fixed-rate setInterval polling');
""")


def test_hung_request_is_abandoned_and_counted_as_a_failure():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.server.mode='hang';                    // e.g. the computer went to sleep
await h.advance(30000);
assert.equal(h.shown('conn'),true);
const inflight=h.calls.filter(c=>c.path==='/api/status'&&c.at>0).length;
assert.ok(inflight<=5, `requests piled up: ${inflight}`);
""")


def test_restarting_server_is_explained_differently():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.server.mode='restarting';
await h.advance(6000);
assert.equal(h.shown('conn'),true);
assert.match(h.$('conn').textContent,/VizGui is restarting/);
""")


def test_expired_pairing_asks_to_pair_instead_of_blaming_the_network():
    run("""
const h=load({token:'old-token'});
await h.advance(0);
h.server.mode='unauth';
await h.advance(1500);
assert.equal(h.shown('login'),true);
assert.match(h.$('loginhelp').textContent,/isn't paired any more/);
assert.equal(h.shown('conn'),false,'not a connection problem');
const before=h.statusPolls();
await h.advance(60000);
assert.equal(h.statusPolls(),before,'no polling while waiting for a new PIN');
""")


def test_first_visit_gets_the_normal_pairing_text():
    run("""
const h=load({mode:'unauth'});
await h.advance(0);
assert.equal(h.shown('login'),true);
assert.match(h.$('loginhelp').textContent,/^Scan the QR, or enter the pairing PIN/);
assert.match(h.$('loginhelp').textContent,/VizGui app/);
""")


def test_failed_command_shows_the_servers_reason():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.server.routes['/api/cmd']=()=>({status:409,body:{ok:false,error:'The TV did not respond.'}});
h.run("key('up')"); await h.flush();
assert.equal(h.shown('toast'),true);
assert.equal(h.$('toast').textContent,'The TV did not respond.');
""")


def test_unsent_command_while_unreachable_does_not_stack_messages():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.server.mode='down';
for(let i=0;i<5;i++){h.run("tr('playpause')");await h.flush();}
assert.equal(h.$('toast').textContent,"Not sent \\u2014 can't reach VizGui.");
assert.equal(h.$('toast').children.length,0,'one message, replaced, never stacked');
await h.advance(4100);
assert.equal(h.shown('toast'),false);
""")


def test_quiet_commands_report_in_place_only():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.server.routes['/api/cmd']=()=>({status:409,body:{ok:false,error:'Could not add it.'}});
await h.run("addCast({name:'TV',addr:'192.0.2.5'})");
assert.equal(h.$('devs').textContent,'Could not add it.');
assert.equal(h.shown('toast'),false);
""")


def test_pairing_when_the_server_is_unreachable_says_so():
    run("""
const h=load({mode:'unauth'});
await h.advance(0);
h.server.mode='down';
h.$('pinin').value='123456';
await h.run('pair()');
assert.match(h.$('pinmsg').textContent,/Can't reach VizGui/);
assert.equal(h.$('pairbtn').disabled,false,'Connect can be tried again');
assert.equal(h.shown('login'),true);
""")


def test_wrong_pin_and_locked_messages():
    run("""
const h=load({mode:'unauth'});
await h.advance(0);
h.server.routes['/api/pair']=()=>({status:200,body:{ok:false,locked:false}});
await h.run("pairWith('000000')");
assert.match(h.$('pinmsg').textContent,/^Wrong PIN\\./);
h.server.routes['/api/pair']=()=>({status:200,body:{ok:false,locked:true,retry_after:300}});
await h.run("pairWith('000000')");
assert.match(h.$('pinmsg').textContent,/wait 5 min/);
await h.run("pairWith('  ')");
assert.equal(h.$('pinmsg').textContent,'Enter the PIN shown in VizGui.');
""")


def test_successful_pairing_resumes_polling():
    run("""
const h=load({token:'old',mode:'unauth'});
await h.advance(0);
assert.equal(h.shown('login'),true);
h.server.routes['/api/pair']=()=>({status:200,body:{ok:true,token:'fresh'}});
h.server.mode='ok';
await h.run("pairWith('123456')");
assert.equal(h.shown('login'),false);
assert.equal(h.store.get('viztoken'),'fresh');
const before=h.statusPolls();
await h.advance(4600);
assert.ok(h.statusPolls()>=before+3,'polling again after pairing');
assert.equal(h.calls.at(-1).opts.headers['X-Viz-Token'],'fresh');
""")


def test_hidden_page_stops_polling_and_resumes_when_shown():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.setHidden(true);
const before=h.statusPolls();
await h.advance(60000);
assert.equal(h.statusPolls(),before,'no polling in a background tab');
h.setHidden(false); await h.flush();
assert.equal(h.statusPolls(),before+1,'polls straight away when shown again');
""")


def test_unreachable_views_say_so_instead_of_looking_empty():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.server.mode='down';
await h.run("loadSources()");
assert.equal(h.$('bmsg').textContent,"Can't reach VizGui.");
await h.run("loadContinue()");
assert.equal(h.$('cmsg').textContent,"Can't reach VizGui.");
await h.run("loadLibrary(false)");
assert.equal(h.$('lmsg').textContent,"Can't reach VizGui.");
""")


def test_empty_library_says_how_to_add_media():
    run("""
const h=load({token:'t'});
await h.advance(0);
await h.run("loadLibrary(false)");
assert.match(h.$('lbody').textContent,/No videos found yet\\. Add a media folder on the computer/);
h.server.status={...h.server.status,sources:[]};
h.server.routes['/api/library']=()=>({body:{ok:true,shows:[],movies:[],continue:[],sources:[]}});
await h.run("loadLibrary(true)");
assert.match(h.$('lbody').textContent,/No media folders yet/);
await h.run("loadSources()");
assert.match(h.$('bmsg').textContent,/Settings \\u2192 Media sources/);
""")


def test_library_scan_progress_and_stall_are_explained():
    run("""
const h=load({token:'t'});
await h.advance(0);
h.server.routes['/api/library']=()=>({body:{ok:true,shows:[],movies:[],continue:[],
  sources:[{i:0,name:'NAS'}],scanning:true,progress:{name:'NAS',found:1240}}});
await h.run("loadLibrary(false)");
assert.match(h.$('lmsg').textContent,/^Scanning NAS\\u2026 1.240 shows and movies so far$/);
assert.equal(h.$('lbody').textContent,'','no "No videos found" while the first scan runs');
h.server.routes['/api/library']=()=>({body:{ok:true,shows:[],movies:[],continue:[],
  sources:[{i:0,name:'NAS'}],scanning:true,stalled:125,progress:{name:'NAS',found:1240}}});
await h.run("loadLibrary(false)");
assert.match(h.$('lmsg').textContent,/^NAS isn't responding \\(nothing for 2 min\\)/);
""")
