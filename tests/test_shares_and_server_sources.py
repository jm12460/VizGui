"""Network shares (vizgui.setupflows.shares) and a connected server's
sources (vizgui.qmlbridge.server_sources), with fake mounts and a fake
server; no network, no real settings."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication

from vizgui import config, smb
from vizgui.qmlbridge.flows import FlowModel
from vizgui.setupflows import Done, Form, run_sync, shares

MODES = (smb.AUTH_PASSWORD, smb.AUTH_GUEST)


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def sync(fn, done):
    done(fn())


def form_values(**over):
    base = {"server": "nas.local", "share": "media", "name": "", "auth": 0,
            "user": "me", "password": "pw", "domain": ""}
    base.update(over)
    return base


def test_answers_become_the_same_source_the_classic_dialog_saved():
    src = shares.source_from(form_values(server=" 192-168-0-58 ", name=" TV "), MODES)
    assert src == {"name": "TV", "kind": "smb", "smb": {
        "server": "192.168.0.58", "share": "media", "guest": False, "user": "me", "domain": "", "password": "pw"}}
    guest = shares.source_from(form_values(auth=1), MODES)
    assert guest["smb"]["guest"] and guest["smb"]["user"] == "" and guest["name"] == "media"
    system = shares.source_from(form_values(auth=2), MODES + (smb.AUTH_SYSTEM,))
    assert system["smb"]["auth"] == smb.AUTH_SYSTEM
    assert shares.source_from(form_values(share=""), MODES) is None


def test_the_computers_saved_login_is_offered_only_where_it_works():
    assert smb.AUTH_SYSTEM not in shares.sign_in_modes(None, allow_system=False)
    saved = {"kind": "smb", "smb": {"server": "s", "share": "x", "auth": smb.AUTH_SYSTEM}}
    assert smb.AUTH_SYSTEM in shares.sign_in_modes(saved, allow_system=False)   # never hidden


def test_share_flow_rechecks_bad_input_and_offers_saving_when_it_cant_connect():
    tried = []

    def test(entry):
        tried.append(entry["server"])
        raise OSError("host down")
    flow = shares.share_flow(allow_system=False, test=test)
    end, asked = run_sync(flow, [form_values(server=""), form_values(server="bad host!"),
                                 form_values(), 1, form_values(server="nas2"), 0])
    assert [type(a) for a in asked[:3]] == [Form, Form, Form]
    assert "server and the share" in asked[1].error and asked[2].error
    assert "host down" in asked[3].text and asked[3].choices[0] == "Save it anyway"
    assert tried == ["nas.local", "nas2"]
    assert isinstance(end, Done) and end.result["source"]["smb"]["server"] == "nas2"
    assert asked[4].fields[0].default == "nas.local"        # "change the details" keeps them


def test_editing_shows_no_saved_password_and_keeps_it_when_left_blank():
    old = {"name": "NAS", "kind": "smb", "smb": {"server": "nas", "share": "tv", "guest": False,
                                                  "user": "me", "domain": "", "password": "secret"}}
    end, asked = run_sync(shares.share_flow(old, allow_system=False),
                          [{"user": "", "password": "", "domain": ""}])
    first = asked[0]
    by_key = {f.key: f for f in first.fields}
    assert by_key["server"].default == "nas" and by_key["password"].default == ""
    assert by_key["user"].placeholder == shares.UNCHANGED and by_key["user"].optional
    assert end.result["keep_credentials"] is True


@pytest.fixture
def standalone(monkeypatch, tmp_path):
    from vizgui.qmlbridge.setup import SetupModel
    cfg = {"targets": [], "sources": [{"name": "NAS", "kind": "smb", "smb": {
        "server": "nas", "share": "tv", "guest": False, "user": "me", "domain": "", "password": "secret"}}]}
    monkeypatch.setattr(config, "CFG", cfg)

    class Backend(QObject):
        message = Signal(str, str)
        statusChanged = Signal(dict)
        mode = "standalone"
        engine = None
        def refresh(self): pass
    mounted = []
    model = SetupModel(Backend(), run=sync, save_config=lambda c: None, flows=FlowModel(run=sync),
                       test_share=lambda entry: mounted.append(dict(entry)))
    model.load()
    return model, cfg, mounted


def test_this_pcs_shares_are_added_and_edited_in_the_flow_window(standalone):
    model, cfg, mounted = standalone
    flow = model._flows
    assert model.sources[0]["detail"] == "network share · nas/tv" and model.sources[0]["editable"]
    model.addShare()
    assert flow.kind == "form"
    flow.submitForm({"server": "box", "share": "films", "auth": 0, "user": "u", "password": "p"})
    assert cfg["sources"][-1]["smb"]["server"] == "box" and mounted[-1]["password"] == "p"
    model.editShare(0)
    flow.submitForm({"server": "nas", "share": "tv", "name": "Living room NAS", "auth": 0})
    edited = cfg["sources"][0]
    assert edited["name"] == "Living room NAS" and edited["smb"]["password"] == "secret"
    assert mounted[-1]["password"] == "secret"                # tested with the kept login


def test_a_required_field_left_blank_asks_again_and_keeps_the_rest(standalone):
    model, cfg, _ = standalone
    flow = model._flows
    model.addShare()
    flow.submitForm({"server": "box", "share": "", "auth": 0, "user": "u"})
    assert flow.kind == "form" and "Share" in flow.error and len(cfg["sources"]) == 1


# ── a connected server's sources ──────────────────────────────────────────

class FakeServer:
    def __init__(self):
        self.sources = [{"index": 0, "name": "TV", "kind": "local", "path": "/srv/tv"},
                        {"index": 1, "name": "NAS", "kind": "smb", "server": "nas", "share": "media"}]
        self.revision = 3
        self.calls = []

    def manage_sources(self, server, action, **payload):
        self.calls.append((action, payload))
        if action == "list":
            return {"ok": True, "sources": self.sources, "revision": self.revision,
                    "server": {"instance_id": "srv-1"}}
        if payload.get("revision") != self.revision:
            return {"ok": False, "error": "Sources changed; refresh first"}
        self.revision += 1
        return {"ok": True}


class Connected(QObject):
    statusChanged = Signal(dict)
    message = Signal(str, str)
    mode = "connected"
    connected = True

    def __init__(self, client):
        super().__init__()
        self.controller = type("C", (), {"client": client, "snapshot": {"server": {"instance_id": "srv-1"}}})()
        self.refreshed = 0

    def refresh(self):
        self.refreshed += 1


@pytest.fixture
def server():
    from vizgui.qmlbridge.server_sources import ServerSourcesModel
    fake = FakeServer()
    backend = Connected(fake)
    model = ServerSourcesModel(backend, FlowModel(run=sync), run=sync)
    model.load()
    return model, fake, backend


def test_server_sources_list_and_change_with_their_revision(server):
    model, fake, backend = server
    assert [r["detail"] for r in model.sources] == ["/srv/tv", "network share · nas/media"]
    model.chooseFolder()
    model._flows.submitForm({"path": "relative/path", "name": ""})
    assert "full path" in model._flows.error
    model._flows.submitForm({"path": "/srv/films", "name": "Films"})
    action, payload = fake.calls[-2]
    assert action == "add" and payload == {"revision": 3, "source": {"kind": "local", "name": "Films", "path": "/srv/films"}}
    assert fake.calls[-1][0] == "list" and backend.refreshed == 1 and model.status == "Added the folder"
    model.editShare(1)
    model._flows.submitForm({"server": "nas", "share": "media", "name": "Big NAS", "auth": 0})
    action, payload = fake.calls[-2]
    assert action == "edit" and payload["index"] == 1 and payload["keep_credentials"] is True
    assert payload["source"]["name"] == "Big NAS" and payload["revision"] == 4
    model.removeFolder(0)
    assert fake.calls[-2] == ("remove", {"revision": 5, "index": 0})


def test_a_stale_change_is_refused_and_the_list_reloaded(server):
    model, fake, _ = server
    fake.revision = 9                               # changed from another window
    model.removeFolder(0)
    assert "didn't change it" in model.status and "refresh first" in model.status
    assert model._revision == 9


def test_server_shares_never_offer_this_computers_login_or_a_local_test(server):
    model, _, _ = server
    model.addShare()
    auth = next(f for f in model._flows.fields if f["key"] == "auth")
    assert [o["label"] for o in auth["options"]] == ["User name and password", "Guest (no sign-in)"]
    model._flows.submitForm({"server": "nas", "share": "music", "auth": 1})
    assert model._flows.kind == "done"              # straight to saving: no connection test here


def test_without_the_admin_code_it_says_so_and_loads_once_its_entered(server):
    """Not that the server can't be reached: it can."""
    from vizgui.server_client import AdminPairingRequired
    model, fake, _ = server
    answer = fake.manage_sources
    fake.manage_sources = Mock(side_effect=AdminPairingRequired("Enter this server's admin code"))
    model.load()
    assert "enter its admin code" in model.status and not model.loaded and not model.busy
    fake.manage_sources = Mock(side_effect=OSError("no route"))
    model.load()
    assert model.status == "Couldn't reach the server"
    fake.manage_sources = answer
    model.load()
    assert model.loaded and model.status == ""


def test_someone_elses_change_reloads_the_list(server):
    model, fake, backend = server
    fake.sources = fake.sources[:1]
    fake.revision = 4
    backend.statusChanged.emit({"server": {"instance_id": "srv-1"}, "sources_revision": 4})
    assert len(model.sources) == 1
