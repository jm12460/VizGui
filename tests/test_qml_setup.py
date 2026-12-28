"""Native TV and folder setup (vizgui/qmlbridge/setup.py) with fake TVs,
scans and config writes; no network, no real settings file."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from vizgui import config
from vizgui.qmlbridge.flows import FlowModel
from vizgui.qmlbridge.setup import SetupModel, source_row, target_row
from vizgui.setupflows import tvpairing


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def sync(fn, done):
    done(fn())


class Standalone(QObject):
    message = Signal(str, str)
    statusChanged = Signal(dict)
    mode = "standalone"

    def __init__(self):
        super().__init__()
        self.refreshed = 0
        self.engine = type("E", (), {"init_target": lambda self: None})()

    def refresh(self):
        self.refreshed += 1


@pytest.fixture
def standalone(monkeypatch, tmp_path):
    cfg = {"targets": [{"type": "cast", "name": "Basement TV", "addr": "192.0.2.10"}],
           "sources": [{"name": "media", "path": str(tmp_path)}], "web": {"token": "keep-me"}}
    monkeypatch.setattr(config, "CFG", cfg)
    writes = []
    backend = Standalone()
    model = SetupModel(backend, run=sync, save_config=lambda c: writes.append(
        {"targets": [dict(t) for t in c["targets"]], "sources": list(c["sources"])}),
        discover=lambda: {"devices": [{"name": "Basement TV", "addr": "192.0.2.10"},
                                      {"name": "Living Room TV", "addr": "192.0.2.11",
                                       "cast_port": "8009", "uuid": "u-11"}]},
        pair_calls={"vizio_start": lambda addr, port: ("req-token", 1),
                    "vizio_finish": lambda addr, port, token, code, challenge: "auth-" + code},
        flows=FlowModel(run=sync))
    model.load()
    return model, backend, writes, cfg


def test_scan_marks_tvs_already_added_and_adds_new_ones(standalone):
    model, backend, writes, cfg = standalone
    model.scan()
    assert [(d["name"], d["added"]) for d in model.found] == [("Basement TV", True), ("Living Room TV", False)]
    assert "1 not added yet" in model.status
    model.addFound(1)
    assert cfg["targets"][-1] == {"type": "cast", "name": "Living Room TV", "addr": "192.0.2.11",
                                  "cast_port": "8009", "uuid": "u-11"}
    assert model.found[1]["added"] and model.status == "Added Living Room TV"
    model.addFound(1)                                   # twice: no duplicate
    assert len(cfg["targets"]) == 2 and len(writes) == 1
    assert cfg["web"] == {"token": "keep-me"}           # other settings untouched
    assert backend.refreshed == 1


def test_rename_remove_and_vlc(standalone):
    model, _, writes, cfg = standalone
    model.rename(0, "  Den   TV ")
    assert cfg["targets"][0]["name"] == "Den TV"
    model.rename(0, "")                                 # empty names are ignored
    model.addVlc()
    model.addVlc()
    assert [t["type"] for t in cfg["targets"]] == ["cast", "vlc"] and model.hasVlc
    model.remove(0)
    assert [t["type"] for t in cfg["targets"]] == ["vlc"] and len(writes) == 3


def test_pairing_runs_in_the_flow_window_and_saves_the_token(standalone):
    model, _, _, cfg = standalone
    flow = model._flows
    model.pairRemote(0)
    assert flow.active and flow.kind == "ask" and flow.choices[0] == "Vizio SmartCast"
    flow.choose([k for k, _ in tvpairing.BRANDS].index("vizio"))
    assert flow.fieldLabel == "Code"
    model.rename(0, "Den TV")                       # changed while pairing: kept
    flow.submit("1234")
    target = cfg["targets"][0]
    assert target["auth_token"] == "auth-1234" and target["smartcast_host"] == "192.0.2.10:7345"
    assert target["name"] == "Den TV" and flow.kind == "done" and model.targets[0]["paired"]
    model.forgetRemote(0)
    assert "auth_token" not in cfg["targets"][0] and not model.targets[0]["paired"]


def test_failed_or_cancelled_pairing_saves_nothing(standalone):
    model, _, writes, _ = standalone
    flow = model._flows
    model._pair_calls = dict(model._pair_calls, vizio_start=lambda addr, port: (_ for _ in ()).throw(OSError("refused")))
    model.pairRemote(0)
    flow.choose(0)
    assert flow.kind == "failed" and "refused" in flow.text and writes == []
    model.pairRemote(0)
    flow.cancel()
    assert not flow.active and writes == []


def test_a_tv_removed_while_pairing_isnt_brought_back(standalone):
    model, _, _, cfg = standalone
    flow = model._flows
    model.pairRemote(0)
    flow.choose(0)
    model.remove(0)
    flow.submit("1234")
    assert cfg["targets"] == [] and "removed meanwhile" in model.status


def test_failed_save_leaves_everything_as_it_was(standalone, tmp_path):
    model, _, _, cfg = standalone
    def broken(_):
        raise OSError("disk full")
    model._save_config = broken
    before = ([dict(t) for t in cfg["targets"]], list(cfg["sources"]))
    model.remove(0)
    folder = tmp_path / "Movies"
    folder.mkdir()
    model.addFolder(str(folder))
    assert "disk full" in model.status
    assert (cfg["targets"], cfg["sources"]) == before and len(model.targets) == 1 and len(model.sources) == 1


def test_folders(standalone, tmp_path):
    model, _, _, cfg = standalone
    movies = tmp_path / "Movies"
    movies.mkdir()
    model.addFolder("file://" + str(movies))
    assert cfg["sources"][-1] == {"name": "Movies", "path": str(movies)}
    model.addFolder(str(movies))
    assert model.status == "That folder is already a source" and len(cfg["sources"]) == 2
    model.addFolder(str(tmp_path / "missing"))
    assert model.status == "Choose an existing folder"
    model.removeFolder(1)
    assert [s["name"] for s in cfg["sources"]] == ["media"]


class Controller:
    def __init__(self, result):
        self.snapshot = {"server": {"id": "s", "instance_id": "i"}}
        self.calls = []
        self.client = self
        self.result = result
        self.refreshed = 0

    def manage_sources(self, server, action, **payload):
        self.calls.append((action, payload))
        return self.result(action, payload)

    def refresh(self):
        self.refreshed += 1


class Connected(QObject):
    message = Signal(str, str)
    statusChanged = Signal(dict)
    mode = "connected"

    def __init__(self, controller):
        super().__init__()
        self.controller = controller

    def refresh(self):
        self.controller.refresh()


def test_connected_mode_saves_to_the_server_with_its_revision_and_settings():
    def server(action, payload):
        if action == "setup_get":
            return {"ok": True, "targets": [{"type": "cast", "name": "Basement TV", "addr": "192.0.2.10"}],
                    "tmdb_key": "secret-key", "server_vlc": True, "revision": 7,
                    "server": {"id": "s", "instance_id": "i"}}
        return {"ok": True, "revision": payload["revision"] + 1}
    controller = Controller(server)
    model = SetupModel(Connected(controller), run=sync)
    model.load()
    assert model.loaded and model.targets[0]["name"] == "Basement TV"
    model.rename(0, "Den")
    action, payload = controller.calls[-1]
    assert action == "setup_save" and payload["revision"] == 7
    assert payload["tmdb_key"] == "secret-key" and payload["server_vlc"] is True   # kept as they were
    assert payload["targets"][0]["name"] == "Den" and controller.refreshed == 1
    model.rename(0, "Den 2")
    assert controller.calls[-1][1]["revision"] == 8                               # the new revision


def test_connected_save_refused_reloads_what_the_server_has():
    state = {"saves": 0}
    def server(action, payload):
        if action == "setup_get":
            return {"ok": True, "targets": [{"type": "vlc", "name": "VLC"}], "revision": 1,
                    "tmdb_key": "", "server_vlc": False, "server": {"id": "s", "instance_id": "i"}}
        state["saves"] += 1
        return {"ok": False, "error": "Server configuration changed"}
    controller = Controller(server)
    model = SetupModel(Connected(controller), run=sync)
    model.load()
    model.addVlc()                                     # already has VLC: nothing sent
    assert state["saves"] == 0
    model.remove(0)
    assert state["saves"] == 1 and model.targets[0]["name"] == "VLC"
    assert [c[0] for c in controller.calls] == ["setup_get", "setup_save", "setup_get"]


def test_rows():
    assert target_row({"type": "vlc", "name": "VLC (this PC)"})["detail"] == "VLC"
    paired = target_row({"type": "cast", "name": "TV", "addr": "1.2.3.4", "auth_token": "x",
                         "smartcast_host": "1.2.3.4:7345"})
    assert paired["paired"] and "remote keys: Vizio SmartCast" in paired["detail"]
    assert source_row({"name": "nas", "kind": "smb", "smb": {"host": "h", "share": "tv"}})["network"]


def test_airplay_tv_is_added_from_its_flow(standalone):
    from vizgui.setupflows import airplay as airplay_flow
    model, _, _, cfg = standalone
    model._airplay_calls = {
        "discover": lambda: {"devices": [{"name": "Bedroom TV", "address": "192.0.2.40", "identifier": "ID-1"}]},
        "start": lambda device, mode: airplay_flow.Pairing("r", "s", True),
        "finish": lambda pairing, code: "creds", "close": lambda pairing: None,
        "error": lambda exc, stage: str(exc)}
    model.addAirplay("auto")
    model._flows.choose(0)
    model._flows.submit("1234")
    assert cfg["targets"][-1]["identifier"] == "ID-1" and cfg["targets"][-1]["airplay_credentials"] == "creds"
    assert model.targets[-1]["kind"] == "airplay"


# ── adding a TV by address ────────────────────────────────────────────────

def _with_probe(model, result):
    calls = []

    def probe(text):
        calls.append(text)
        return result
    model._probe = probe
    return calls


def test_add_by_address_checks_then_saves_like_a_scanned_tv(standalone):
    model, backend, writes, cfg = standalone
    calls = _with_probe(model, {"ok": True, "device": {"name": "Den TV", "addr": "192.0.2.21",
                                                       "cast_port": "8009", "uuid": "u-21"}})
    model.addByAddress(" 192.0.2.21 ")
    assert calls == [" 192.0.2.21 "]
    assert cfg["targets"][-1] == {"type": "cast", "name": "Den TV", "addr": "192.0.2.21",
                                  "cast_port": "8009", "uuid": "u-21"}
    assert model.status == "Added Den TV" and not model.checking and len(writes) == 1
    assert model.targets[-1]["canPair"]                 # remote pairing works as for a scanned TV


def test_add_by_address_refuses_bad_duplicate_and_unreachable(standalone):
    model, _, writes, cfg = standalone
    calls = _with_probe(model, {"ok": False, "error": "Nothing answered at 192.0.2.30:8009."})
    model.addByAddress("not an address")
    assert "IP address" in model.status and calls == []
    model.addByAddress("192.0.2.10")                    # Basement TV is already there
    assert model.status == "192.0.2.10 is already in your TVs" and calls == []
    model.addByAddress("192.0.2.30")
    assert calls == ["192.0.2.30"] and model.status.startswith("Nothing answered")
    assert len(cfg["targets"]) == 1 and writes == [] and not model.checking


def test_empty_scan_names_find_tvs_and_add_by_address(standalone):
    model, *_ = standalone
    model._discover = lambda: {"devices": [], "error": None, "message": ""}
    model.scan()
    assert "“Find TVs”" in model.status and "Add by address" in model.status
    assert "Scan for Cast devices" not in model.status


# ── adding a TV from a connected desktop ──────────────────────────────────

class StartedFlows:
    """Records the flows started; finish() completes the last one."""
    def __init__(self):
        self.started = []

    def start(self, title, flow, on_done=None):
        self.started.append((title, on_done))

    def finish(self, result=None):
        title, on_done = self.started[-1]
        if on_done:
            on_done(result)


def _connected(server, needs_admin=False):
    controller = Controller(server)
    controller.needs_admin = needs_admin
    controller.host = "192.0.2.1"
    backend = Connected(controller)
    backend.status = {"targets": [{"name": "Basement TV (Cast)", "type": "cast", "addr": "192.0.2.10"},
                                  {"name": "VLC on this PC", "type": "local_vlc"}]}
    flows = StartedFlows()
    model = SetupModel(backend, run=sync, flows=flows,
                       discover=lambda: {"devices": [{"name": "Basement TV", "addr": "192.0.2.10"},
                                                     {"name": "Den TV", "addr": "192.0.2.21"}]})
    return model, controller, flows


def test_without_the_admin_code_the_log_has_no_warning(caplog):
    caplog.set_level("INFO")
    refuse = lambda action, payload: {"ok": False, "error": "no"}             # noqa: E731
    _connected(refuse, needs_admin=True)[0].load()
    assert [r.levelname for r in caplog.records if "TVs:" in r.getMessage()] == ["INFO"]
    caplog.clear()
    _connected(refuse, needs_admin=False)[0].load()
    assert [r.levelname for r in caplog.records if "TVs:" in r.getMessage()] == ["WARNING"]


def test_without_the_admin_code_the_servers_tvs_show_and_add_asks_for_the_code():
    state = {"admin": False, "targets": [{"type": "cast", "name": "Basement TV", "addr": "192.0.2.10"}]}

    def server(action, payload):
        if not state["admin"]:
            return {"ok": False, "error": "This server needs its admin code"}
        if action == "setup_get":
            return {"ok": True, "targets": list(state["targets"]), "revision": 3, "tmdb_key": "",
                    "server_vlc": False, "server": {"id": "s", "instance_id": "i"}}
        state["targets"] = payload["targets"]
        return {"ok": True, "revision": payload["revision"] + 1}
    model, controller, flows = _connected(server, needs_admin=True)
    model.load()
    assert model.readOnly and model.needsAdmin
    assert [t["name"] for t in model.targets] == ["Basement TV"]      # read-only, from the status
    model._found = [{"name": n, "addr": a, "cast_port": "8009", "uuid": "", "added": x} for n, a, x in (
        ("Basement TV", "192.0.2.10", True), ("Den TV", "192.0.2.21", False))]    # (found while it was loaded)
    model.addFound(1)
    assert [c[0] for c in controller.calls] == ["setup_get"]          # nothing saved yet
    assert flows.started[-1][0] == "Manage 192.0.2.1"                  # the admin-code step
    assert model.found[1]["added"] is False                            # not hidden before it's saved
    state["admin"] = True                                              # the code was entered
    flows.finish()
    assert not model.readOnly and state["targets"][-1]["addr"] == "192.0.2.21"
    assert model.found[1]["added"] is True and model.status == "Added Den TV"
    assert flows.started[-1][0] == "Pair Den TV's remote keys"         # pairing offered


def test_a_failed_save_leaves_the_tv_offered():
    def server(action, payload):
        if action == "setup_get":
            return {"ok": True, "targets": [], "revision": 1, "tmdb_key": "", "server_vlc": False,
                    "server": {"id": "s", "instance_id": "i"}}
        return {"ok": False, "error": "Server configuration changed"}
    model, controller, flows = _connected(server)
    model.load()
    model.scan()
    model.addFound(1)
    assert model.found[1]["added"] is False and "didn't save" in model.status
    assert flows.started == []                                         # no pairing offered


def test_standalone_add_offers_pairing_after_it_saved(standalone):
    model, _, writes, cfg = standalone
    flows = StartedFlows()
    model._flows = flows
    model.scan()
    model.addFound(1)
    assert cfg["targets"][-1]["addr"] == "192.0.2.11" and model.found[1]["added"]
    assert flows.started[-1][0] == "Pair Living Room TV's remote keys"


# ── who can use a screen ───────────────────────────────────────────────────

PEOPLE = {"profiles": [{"id": "main", "name": "Ann"}, {"id": "b0b", "name": "Bob"}]}


def test_who_a_screen_is_for_is_picked_one_by_one(standalone):
    from vizgui import access
    model, backend, _, cfg = standalone
    cfg["targets"].append({"type": "vlc", "name": "VLC"})
    cfg["profiles"] = [dict(p) for p in PEOPLE["profiles"]]
    config.CFG = cfg
    model.load()

    def people():
        return [t["people"] for t in model.targets]
    assert people() == [[], []]                              # not said yet that there are several
    backend.statusChanged.emit(PEOPLE)
    assert people() == [[], ["main"]]                        # VLC here is the first person's
    model.setWho(1, "main")
    assert people()[1] == ["main"] and "Choose someone" in model.status
    model.setWho(1, "b0b")
    assert people()[1] == ["main", "b0b"]
    model.setWho(1, "main")
    model.setWho(0, "main")
    assert people() == [["main"], ["b0b"]] and not access.may_use(0, "b0b") and access.may_use(1, "b0b")
    model.setWho(0, "")
    model.setWho(1, "")
    assert people() == [[], []] and access.may_use(1, "main")
    model.setWho(7, "main")
    model.rename(0, "Den")                                   # and Setup keeps it
    assert config.CFG["targets"][0]["people"] == "everyone"


def test_connected_asks_the_server_whom_a_screen_is_for():
    state = {"people": "main", "ok": True}

    def server(action, payload):
        if action == "screen_people":
            state["asked"] = payload
            if state["ok"]:
                state["people"] = " ".join(payload["people"])
            return {"ok": state["ok"], "error": "Choose at least one person"}
        return {"ok": True, "targets": [{"type": "cast", "name": "Den TV", "people": state["people"]}],
                "revision": 3, "server": {"id": "s", "instance_id": "i"}}
    backend = Connected(Controller(server))
    model = SetupModel(backend, run=sync)
    model.load()
    backend.statusChanged.emit(PEOPLE)
    model.setWho(0, "b0b")
    assert state["asked"]["people"] == ["main", "b0b"] and model.targets[0]["people"] == ["main", "b0b"]
    assert state["asked"]["revision"] == 3
    state["ok"], state["people"] = False, "main b0b"
    model.setWho(0, "main")
    assert "Choose at least one person" in model.status and not model.busy
    assert model.targets[0]["people"] == ["main", "b0b"]


def test_without_the_admin_code_a_private_screen_stays_out_of_the_list():
    backend = Connected(Controller(lambda action, payload: {"ok": False, "error": "needs the code"}))
    backend.status = {"targets": [{"name": "Private screen", "type": "", "hidden": True},
                                  {"name": "Den TV (Cast)", "type": "cast"}]}
    model = SetupModel(backend, run=sync)
    model.load()
    assert [(t["name"], t["hidden"]) for t in model.targets] == [("Private screen", True), ("Den TV", False)]
    assert "remote keys" not in model.targets[1]["detail"]     # (its status doesn't say)
