"""Private screens and people while the settings, addresses and owners change."""
import json

import pytest


from vizgui import access, chromecast, config, devices, source_admin
from test_access import home, anns_vlc, VLC  # noqa: F401
from test_screens import BED, DEN, Server, Tv, episodes, place  # noqa: F401
from test_source_admin import admin  # noqa: F401
from test_profile_pickers import ANN, BOB, Backend, page
from test_qml_setup import _connected, standalone  # noqa: F401
from vizgui.qmlbridge.people import PeopleModel


def test_a_tablet_for_anyone_cant_open_private_screens_by_removing_bob(anns_vlc):  # noqa: F811
    home = anns_vlc
    assert home.ask("tablet", says="main")["targets"][2].get("hidden")
    home.ask("tablet", "profile_remove", says="main", id="b0b")
    assert home.ask("tablet", says="main")["targets"][2].get("hidden")


def test_a_failed_reload_doesnt_lose_whom_a_tv_is_for():
    full = {"type": "cast", "name": "Den TV", "addr": "192.0.2.1", "people": "main", "uuid": "ab12",
            "auth_token": "made-up"}
    answers = {"n": 0}

    def server(action, payload):
        if action == "setup_get":
            answers["n"] += 1
            if answers["n"] == 2:
                return {"ok": False, "error": "timed out"}
            return {"ok": True, "targets": [dict(full)], "tmdb_key": "", "server_vlc": True, "revision": 7,
                    "server": {"id": "s", "instance_id": "i"}}
        return {"ok": False, "error": "timed out"} if answers["n"] == 1 else {"ok": True, "revision": 8}
    model, controller, _ = _connected(server)
    model._backend.status = {"targets": [{"name": "Den TV (Cast)", "type": "cast", "addr": "192.0.2.1"}]}
    model.load()
    model.rename(0, "Den 2")            # the save and the reload fail: Wi-Fi is away
    model.rename(0, "Den 3")            # it's back
    saves = [p["targets"] for a, p in controller.calls if a == "setup_save"]
    assert len(saves) < 2 or saves[-1][0].get("people") == "main" and saves[-1][0].get("auth_token")


def test_adding_a_tv_doesnt_pause_a_private_vlc(anns_vlc):  # noqa: F811
    home = anns_vlc
    assert not home.ask("tablet", "target", says="main", index=0)["ok"]
    home.ask("tablet", "addcast", says="main", addr=DEN["addr"])
    assert home.s.server_vlc.says["state"] == "PLAYING"


def test_a_private_tv_at_a_new_address_stays_private(home, monkeypatch):  # noqa: F811
    config.CFG["targets"][1] = dict(BED, uuid="ab12", people="main")
    moved = {"name": "Bedroom TV", "addr": "192.0.2.77", "cast_port": "8009", "uuid": "ab12"}
    monkeypatch.setattr(chromecast, "discovered", lambda addr: moved if addr == moved["addr"] else None)
    home.ask("ann", "addcast", addr=moved["addr"])
    shown = [t for t in home.ask("bob")["targets"] if not t.get("hidden") and t["type"] == "cast"]
    assert [t["name"] for t in shown] == ["Den TV (Cast)"]


def test_what_was_taken_over_stays_hidden_when_the_list_changes(home, episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, dict(BED, name="Attic TV", people="main b0b"),
                             {"type": "vlc", "name": "VLC (server)", "people": "everyone"}]
    home.ask("ann", "target", index=1); home.ask("ann", "cast", path=episodes[0])
    home.s.tv(1).plays(episodes[0], 300); home.s.poll()
    home.ask("bob", "target", index=1)
    assert home.ask("bob", "cast", path=episodes[1], take_over=True)["ok"]
    assert "S01E01" not in json.dumps(home.ask("tablet", says="main"))
    before, config.CFG["targets"] = config.CFG["targets"], config.CFG["targets"][1:]
    home.s.screens.targets_updated(before, [0, 1])
    assert "S01E01" not in json.dumps(home.ask("tablet", says="main"))


def test_others_dont_see_how_far_someone_is_on_their_own_computer(home, episodes):  # noqa: F811
    home.ask("ann", "progress", path=episodes[0], pos=555, dur=1300, playing=True, player="annspc", title="x")
    assert home.ask("bob")["remote_playing"] == {"title": "", "pos": 0, "dur": 0}


def test_a_computer_given_to_bob_keeps_anns_film_out_of_his_history(home, episodes):  # noqa: F811
    p = dict(path=episodes[0], dur=1300, playing=True, player="thispc", session=1, title="x", who="main")
    home.ask("tablet", "progress", says="main", pos=300, seq=1, **p)
    device = next(d for d in devices.listing() if d["name"] == "Tablet")
    access.set_owner(device["id"], "b0b")
    home.ask("tablet", "progress", pos=312, seq=2, **p)
    assert place(episodes[0], "b0b") is None


def test_a_public_tv_can_be_picked_while_a_private_tv_plays(home, episodes):  # noqa: F811
    config.CFG["targets"][1] = dict(BED, people="main")
    home.ask("ann", "target", index=1); home.ask("ann", "cast", path=episodes[0])
    home.s.tv(1).plays(episodes[0], 300); home.s.poll()
    answer = home.ask("tablet", "target", says="main", index=0)
    assert answer["ok"], answer


def test_standalone_keeps_a_tv_added_by_phone(standalone):  # noqa: F811
    model, backend, _, cfg = standalone
    cfg["targets"].append({"type": "cast", "name": "Attic TV", "addr": "192.0.2.5"})     # the phone
    model.rename(0, "Den TV")                  # made from the list before
    assert "Try again" in model.status and [t["name"] for t in cfg["targets"]] == ["Basement TV", "Attic TV"]
    model.rename(0, "Den TV")
    assert [t["name"] for t in cfg["targets"]] == ["Den TV", "Attic TV"]
    cfg["targets"].append({"type": "vlc", "name": "VLC"})
    backend.statusChanged.emit({})             # it's told, and looks again
    assert [t["name"] for t in model.targets] == ["Den TV", "Attic TV", "VLC"]


def test_picking_a_person_in_the_window_here_doesnt_block_the_servers_settings(admin):  # noqa: F811
    identity, original, _, controller = admin
    controller.targets_updated = lambda before: None
    with open(config.CONFIG_PATH) as f:
        disk = json.load(f)
    with open(config.CONFIG_PATH, "w") as f:
        json.dump({**disk, "profile": "b0b"}, f)                      # the window's own save
    saved = source_admin.request("127.0.0.1", identity, "setup_save", revision=0,
                                 targets=original["targets"] + [{"type": "vlc", "name": "VLC"}], tmdb_key="")
    assert saved["ok"], saved


class Air(Tv):
    name, supports_compatibility_learning, live = "AirPlay", False, False

    def start_guarded(self, path, items, auto_next, resume=0, audio=None, sub=None, **_):
        if resume:
            return "AirPlay track selection, subtitles and resume are not yet supported."
        return super().start_guarded(path, items, auto_next, resume)

    def configure(self, target):
        self.device = target


def test_a_failed_airplay_start_doesnt_put_bobs_place_in_anns_film(episodes):  # noqa: F811
    config.CFG["targets"].append({"type": "airplay", "name": "Attic", "addr": "192.0.2.6", "identifier": "x"})
    s = Server()
    real = s.screens._new

    def new(screens):
        engine = real(screens)
        engine.targets["airplay"] = Air(s.said)
        return engine
    s.screens._new = new
    s.screens._indexes = [0, 1, 2, 3]
    s.play(3, episodes[0], who="b0b")
    e = s.screens.on(3); e.targets["airplay"].plays(episodes[0], 640); s.poll()
    s.do("target", index=3)
    s.do("cast", path=episodes[2], resume=100, take_over=True)
    s.poll(); e.remember()
    assert place(episodes[2]) != 640


# ── a TV that the router gave a new address ───────────────────────────────

def test_adding_a_known_tv_at_its_new_address_updates_it(standalone):  # noqa: F811
    model, _, _, cfg = standalone
    cfg["targets"][:] = [{"type": "cast", "name": "Den TV", "addr": "192.0.2.10", "uuid": "u-11", "people": "main",
                          "smartcast_host": "192.0.2.10:7345", "auth_token": "made-up"}]
    model.load()
    model.scan()
    assert [d["added"] for d in model.found] == [True, False]
    model.addFound(1)
    assert cfg["targets"] == [{"type": "cast", "name": "Den TV", "addr": "192.0.2.11", "uuid": "u-11", "people": "main",
                               "cast_port": "8009", "smartcast_host": "192.0.2.11:7345", "auth_token": "made-up"}]
    assert model.found[1]["added"] and "new address" in model.status


def test_pairing_an_airplay_tv_again_keeps_whom_its_for():
    from vizgui.setupflows import airplay
    before = [{"type": "airplay", "identifier": "x", "name": "Attic", "people": "main"}, dict(DEN)]
    now = airplay.with_target(before, {"type": "airplay", "identifier": "x", "name": "Attic", "credentials": "new"})
    assert now == [dict(DEN), {"people": "main", "type": "airplay", "identifier": "x", "name": "Attic",
                               "credentials": "new"}]


# ── the window's settings ─────────────────────────────────────────────────

def test_a_key_that_wasnt_saved_isnt_saved_later():
    away = []

    def server(action, payload):
        if away:
            return {"ok": False, "error": "timed out"}
        if action == "setup_get":
            return {"ok": True, "targets": [dict(DEN)], "tmdb_key": "old", "server_vlc": True, "revision": 7,
                    "server": {"id": "s", "instance_id": "i"}}
        return {"ok": True, "revision": 8}
    model, controller, _ = _connected(server)
    model.load()
    away.append(1)
    model.setTmdbKey("new")                    # it said that it couldn't
    away.clear()
    model.rename(0, "Den 2")
    assert [p["tmdb_key"] for a, p in controller.calls if a == "setup_save"] == ["new", "old"]


@pytest.mark.parametrize("look", [lambda m: m.scan(), lambda m: m.addByAddress("192.0.2.30"),
                                  lambda m: m.addAirplay("auto")], ids=["scan", "address", "airplay"])
def test_a_search_for_tvs_asks_for_the_servers_admin_code_first(look):
    """It shows every TV, and some of the server's are only for others."""
    model, controller, flows = _connected(lambda action, payload: {"ok": False, "error": "no"}, needs_admin=True)
    probed = []
    model._probe = lambda ip: probed.append(ip) or {"ok": False, "error": "no"}
    look(model)                          # (whether it needs one isn't known until they're read)
    assert model.found == [] and "admin code" in model.status and not flows.started
    look(model)
    assert model.found == [] and not probed
    assert [title for title, _ in flows.started] == ["Manage 192.0.2.1"]


def test_people_arent_removed_on_a_computer_for_anyone():
    backend = Backend()
    backend.who = "main"
    people = PeopleModel(backend)
    for device, may in (({"sure": False}, False), ({"sure": True}, True), ({"who": "main", "sure": True}, False), ({}, True)):
        backend._set_status({"profiles": [ANN, BOB], "device": device})
        assert people.canRemove is may, device


def test_nor_on_a_phone_for_anyone():
    page("""
h.server.status=Object.assign({},S,{profiles:[ANN,BOB],device:{who:'',sure:false}}); await h.advance(1500);
h.run('openSettings()'); await h.flush(); find(h.$('people'),'Bob').click();
assert.equal(find(h.$('people'),'Remove'),undefined); assert.ok(find(h.$('people'),'Save'));
assert.ok(h.$('people').textContent.includes('on the computer it runs on'));
""", who="main")
