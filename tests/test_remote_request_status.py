"""Run the phone's polling renderer with a minimal DOM and fake API data."""
import json
from pathlib import Path
import shutil
import subprocess

import pytest


@pytest.mark.parametrize("state", ["starting", "failed", "playing", "unreachable",
                                   "interrupted", "interrupted-replaced"])
def test_phone_renders_playback_request_result_as_text(state):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not available for the phone renderer check")
    html = (Path(__file__).resolve().parents[1] / "vizgui/remote.html").read_text()
    formatting = html[html.index("function fmt(s)"):html.index("function syncRecovery(d)")]
    polling = html[html.index("async function poll(){"):html.index("function toggleAN()")]
    status = {"ok": True, "targets": [], "sources": [], "target_index": 0,
              "now": {"title": "Episode", "pos": 60, "dur": 600, "state": "PLAYING"},
              "playback_request": {"id": "test-request", "state": state,
                                   "title": "New episode", "error": "<b>device failed</b>"}}
    if state == "unreachable":
        status["receiver_unreachable"] = True
    if state == "interrupted":
        status["now"] = {"title": "", "pos": 0, "dur": 0, "state": ""}
    if state.startswith("interrupted"):
        status["playback_request"]["state"] = "interrupted"
    script = """
const nodes={};
function $(id){return nodes[id]||(nodes[id]={style:{},textContent:'',value:'',
  classList:{toggle(){}},replaceChildren(){},setAttribute(){}});}
let lastTargets=null,lastSources=null,anState=false,CHAPTERS=[],AUDIO={},SUBS={};
let pollSeq=0, fails=0, lost=false;          // connection state poll() reads (P1-7)
function setLost(){} function toast(){} const LOST_AFTER=3, NET_MSG="";
function syncRecovery(){} function syncHandoff(){} function ownDevice(){} function syncPeople(){} function syncScreens(){} function follow(){} const PEOPLE=null, WHO='';
const I_PAUSE='',I_PLAY='';
function opt(){return {};}
""" + "const api=async()=>(" + json.dumps(status) + ");\n" + formatting + polling + """
poll().then(()=>process.stdout.write(JSON.stringify({
  title:$('np').textContent,time:$('time').textContent,width:$('prog').style.width
}))).catch(error=>{process.stderr.write(String(error));process.exit(1);});
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    rendered = json.loads(result.stdout)
    if state == "starting":
        assert rendered["title"] == "Starting: New episode…"
        assert rendered["time"] == "Waiting for playback confirmation"
    elif state == "failed":
        assert rendered["title"] == "Playback failed: New episode"
        assert rendered["time"] == "<b>device failed</b>"
    elif state == "unreachable":
        assert rendered["time"] == "Cast receiver unreachable · last known position 1:00"
    elif state == "interrupted":
        assert rendered["title"] == "Stopped early: New episode"
        assert rendered["time"] == "<b>device failed</b>"
    else:
        assert rendered["title"] == "Episode"
        assert rendered["time"] == "1:00 / 10:00"


@pytest.mark.parametrize("saved,reset,visible", [(True, False, ""), (False, False, "none"),
                                                   (True, True, "none")])
def test_phone_compatibility_reset_button_tracks_saved_state(saved, reset, visible):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not available for the phone renderer check")
    html = (Path(__file__).resolve().parents[1] / "vizgui/remote.html").read_text()
    formatting = html[html.index("function fmt(s)"):html.index("function syncRecovery(d)")]
    polling = html[html.index("async function poll(){"):html.index("function toggleAN()")]
    status = {"ok": True, "targets": [], "sources": [], "target_index": 0,
              "now": {"title": "Episode", "pos": 60, "dur": 600, "state": "PLAYING"},
              "playback_request": {"id": "request-a", "state": "playing",
                                   "compatibility_mode": "1080p",
                                   "compatibility_saved": saved,
                                   "compatibility_reset": reset}}
    script = """
const nodes={};
function $(id){return nodes[id]||(nodes[id]={style:{},textContent:'',value:'',
  classList:{toggle(){}},replaceChildren(){},setAttribute(){}});}
let lastTargets=null,lastSources=null,anState=false,CHAPTERS=[],AUDIO={},SUBS={};
let pollSeq=0,compatRequest=null, fails=0, lost=false;   // connection state poll() reads (P1-7)
function setLost(){} function toast(){} const LOST_AFTER=3, NET_MSG="";
function syncRecovery(){} function syncHandoff(){} function ownDevice(){} function syncPeople(){} function syncScreens(){} function follow(){} const PEOPLE=null, WHO='';
const I_PAUSE='',I_PLAY='';
function opt(){return {};}
""" + formatting + "const api=async()=>(" + json.dumps(status) + ");\n" + polling + """
poll().then(()=>process.stdout.write(JSON.stringify({visibility:$('compatbtn').style.display,
  message:$('compatmsg').textContent}))).catch(error=>{process.stderr.write(String(error));process.exit(1);});
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    rendered = json.loads(result.stdout)
    assert rendered["visibility"] == visible
    assert ("Saved 1080p choice cleared" in rendered["message"]) is reset


def test_phone_reset_action_sends_current_request_id():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not available for the phone renderer check")
    html = (Path(__file__).resolve().parents[1] / "vizgui/remote.html").read_text()
    action = html[html.index("async function resetCompatibility(){"):
                  html.index("/* ---- chapters (overlay) ---- */")]
    script = """
const nodes={};
function $(id){return nodes[id]||(nodes[id]={disabled:false,textContent:''});}
const calls=[]; let compatRequest={id:'request-a'};
const cmd=async value=>(calls.push(value),{ok:true});
function setTimeout(){}
function poll(){}
""" + action + """
resetCompatibility().then(()=>process.stdout.write(JSON.stringify(calls)))
  .catch(error=>{process.stderr.write(String(error));process.exit(1);});
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [{"kind": "compatibility_reset", "request_id": "request-a"}]


@pytest.mark.parametrize("available,mode,visible", [(True, None, ""), (False, None, "none"),
                                                     (True, "1080p", "none")])
def test_phone_manual_1080p_retry_button_tracks_eligible_request(available, mode, visible):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not available for the phone renderer check")
    html = (Path(__file__).resolve().parents[1] / "vizgui/remote.html").read_text()
    formatting = html[html.index("function fmt(s)"):html.index("function syncRecovery(d)")]
    polling = html[html.index("async function poll(){"):html.index("function toggleAN()")]
    request = {"id": "request-c", "state": "playing", "compatibility_available": available}
    if mode:
        request["compatibility_mode"] = mode
    status = {"ok": True, "targets": [], "sources": [], "target_index": 0,
              "now": {"title": "Episode", "pos": 60, "dur": 600, "state": "PLAYING"},
              "playback_request": request}
    script = """
const nodes={};
function $(id){return nodes[id]||(nodes[id]={style:{},textContent:'',value:'',
  classList:{toggle(){}},replaceChildren(){},setAttribute(){}});}
let lastTargets=null,lastSources=null,anState=false,CHAPTERS=[],AUDIO={},SUBS={};
let pollSeq=0,compatRequest=null, fails=0, lost=false;   // connection state poll() reads (P1-7)
function setLost(){} function toast(){} const LOST_AFTER=3, NET_MSG="";
function syncRecovery(){} function syncHandoff(){} function ownDevice(){} function syncPeople(){} function syncScreens(){} function follow(){} const PEOPLE=null, WHO='';
const I_PAUSE='',I_PLAY='';
function opt(){return {};}
""" + formatting + "const api=async()=>(" + json.dumps(status) + ");\n" + polling + """
poll().then(()=>process.stdout.write(JSON.stringify($('retry1080btn').style.display)))
  .catch(error=>{process.stderr.write(String(error));process.exit(1);});
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == visible


def test_phone_manual_1080p_retry_action_sends_current_request_id():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not available for the phone renderer check")
    html = (Path(__file__).resolve().parents[1] / "vizgui/remote.html").read_text()
    action = html[html.index("async function retryAt1080p(){"):
                  html.index("/* ---- chapters (overlay) ---- */")]
    script = """
const nodes={};
function $(id){return nodes[id]||(nodes[id]={disabled:false,textContent:''});}
const calls=[]; let compatRequest={id:'request-c'};
const cmd=async value=>(calls.push(value),{ok:true});
function setTimeout(){}
function poll(){}
""" + action + """
retryAt1080p().then(()=>process.stdout.write(JSON.stringify(calls)))
  .catch(error=>{process.stderr.write(String(error));process.exit(1);});
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == [{"kind": "compatibility_retry", "request_id": "request-c"}]


@pytest.mark.parametrize("tv_keys,volume,tv_shown,vol_shown,card_shown,note", [
    (True, True, "", "", "", ""),
    (False, True, "none", "", "", "Volume keys control the Cast device."),
    (False, False, "none", "none", "none", ""),
    (None, None, "", "", "", ""),            # older server: show everything
])
def test_phone_hides_vizio_keys_without_smartcast(tv_keys, volume, tv_shown, vol_shown,
                                                   card_shown, note):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node.js is not available for the phone renderer check")
    html = (Path(__file__).resolve().parents[1] / "vizgui/remote.html").read_text()
    formatting = html[html.index("function fmt(s)"):html.index("function syncRecovery(d)")]
    polling = html[html.index("async function poll(){"):html.index("function toggleAN()")]
    status = {"ok": True, "targets": [], "sources": [], "target_index": 0,
              "now": {"title": "", "pos": 0, "dur": 0, "state": ""}}
    if tv_keys is not None:
        status.update(tv_keys=tv_keys, volume=volume)
    script = """
const nodes={};
function $(id){return nodes[id]||(nodes[id]={style:{},textContent:'',value:'',
  classList:{toggle(){}},replaceChildren(){},setAttribute(){}});}
let lastTargets=null,lastSources=null,anState=false,CHAPTERS=[],AUDIO={},SUBS={};
let pollSeq=0, fails=0, lost=false;          // connection state poll() reads (P1-7)
function setLost(){} function toast(){} const LOST_AFTER=3, NET_MSG="";
function syncRecovery(){} function syncHandoff(){} function ownDevice(){} function syncPeople(){} function syncScreens(){} function follow(){} const PEOPLE=null, WHO='';
const I_PAUSE='',I_PLAY='';
function opt(){return {};}
""" + "const api=async()=>(" + json.dumps(status) + ");\n" + formatting + polling + """
poll().then(()=>process.stdout.write(JSON.stringify({
  tv:['tvpw','tvpad','tvgrid','tvinfo'].map(i=>$(i).style.display),
  vol:$('volrow').style.display, card:$('rcard').style.display, note:$('tv').textContent
}))).catch(error=>{process.stderr.write(String(error));process.exit(1);});
"""
    result = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    rendered = json.loads(result.stdout)
    assert rendered == {"tv": [tv_shown] * 4, "vol": vol_shown, "card": card_shown, "note": note}
