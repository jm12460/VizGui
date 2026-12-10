import subprocess

from vizgui import vlc


def test_http_volume_steps_and_mute_restores(monkeypatch):
    state = {"v": 200}

    def req(params=""):
        if params.startswith("command=volume&val="):
            val = params.split("=", 2)[2]
            state["v"] = state["v"] + int(val) if val[0] in "+-" else int(val)
        return f"<root><volume>{state['v']}</volume></root>"
    monkeypatch.setattr(vlc, "vlc_req", req)
    monkeypatch.setattr(vlc, "_premute", {})
    assert vlc.vlc_volume("up") == {"volume": 213 / 256, "muted": False}
    assert vlc.vlc_volume("down") == {"volume": 200 / 256, "muted": False}
    assert vlc.vlc_volume("mute") == {"volume": 0.0, "muted": True}
    assert vlc.vlc_volume("mute") == {"volume": 200 / 256, "muted": False}


def test_http_volume_when_vlc_is_gone(monkeypatch):
    def req(params=""):
        raise OSError("connection refused")
    monkeypatch.setattr(vlc, "vlc_req", req)
    assert vlc.vlc_volume("up") is None


def test_mpris_volume(monkeypatch):
    state = {"v": 0.6}
    calls = []

    def pctl(*args, timeout=4):
        calls.append(args)
        if args == ("volume",):
            return subprocess.CompletedProcess(args, 0, f"{state['v']}\n", "")
        val = args[1]
        state["v"] = (state["v"] + (0.05 if val.endswith("+") else -0.05)
                      if val[-1] in "+-" else float(val))
        return subprocess.CompletedProcess(args, 0, "", "")
    monkeypatch.setattr(vlc, "_pctl", pctl)
    monkeypatch.setattr(vlc, "_premute", {})
    assert round(vlc.mpris_volume("up")["volume"], 2) == 0.65
    assert vlc.mpris_volume("mute") == {"volume": 0.0, "muted": True}
    assert round(vlc.mpris_volume("mute")["volume"], 2) == 0.65
    assert ("volume", "0.05+") in calls
