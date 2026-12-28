"""Local source administration with disposable configuration and fake controller."""
import copy
import json
import os
import socket
import stat
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from vizgui import config, server_identity, source_admin


@pytest.fixture
def admin(tmp_path, monkeypatch):
    if not hasattr(socket, "SO_PEERCRED"):
        pytest.skip("Linux peer credentials unavailable")
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    directory = tmp_path / "config"
    directory.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(config, "CONFIG_DIR", str(directory))
    monkeypatch.setattr(config, "CONFIG_PATH", str(directory / "config.json"))
    initial = {"sources": [{"name": "NAS", "kind": "smb", "smb": {
        "server": "test-nas", "share": "test-share", "password": "test-password"}}],
        "targets": [{"type": "cast", "auth_token": "test-cast-token"}],
        "web": {"token": "test-remote-token", "pin": "123456"}, "auto_next": True, "unknown": {"keep": True}}
    monkeypatch.setattr(config, "CFG", copy.deepcopy(initial))
    config.save_config(initial)
    identity = {"id": "test-server", "instance_id": "test-process", "ok": True}
    monkeypatch.setattr(server_identity, "server_info", lambda: identity)
    controller = SimpleNamespace(engine=SimpleNamespace(_sources_revision=0),
                                 call=lambda fn, *args, **kwargs: fn(*args))
    handle = source_admin.start(controller)
    try:
        yield identity, initial, runtime, controller
    finally:
        source_admin.close(handle)


def test_add_remove_preserves_other_config_and_never_returns_credentials(admin, tmp_path):
    identity, original, runtime, controller = admin
    listed = source_admin.request("127.0.0.1", identity, "list")
    serialized = json.dumps(listed)
    assert all(secret not in serialized for secret in ("test-password", "test-cast-token", "test-remote-token"))
    assert stat.S_IMODE(os.stat(runtime / source_admin.SOCKET_NAME).st_mode) == 0o600
    folder = tmp_path / "media"
    folder.mkdir()
    added = source_admin.request("127.0.0.1", identity, "add", revision=0,
                                 source={"kind": "local", "path": str(folder)})
    assert added["ok"] and added["revision"] == 1
    assert controller.engine._sources_revision == 1
    assert config.CFG["web"] == original["web"]
    assert config.CFG["targets"] == original["targets"]
    assert config.CFG["unknown"] == original["unknown"]
    assert config.CFG["sources"][0] == original["sources"][0]
    stale = source_admin.request("127.0.0.1", identity, "remove", revision=0, index=0)
    assert not stale["ok"]
    removed = source_admin.request("127.0.0.1", identity, "remove", revision=1, index=1)
    assert removed["ok"] and folder.exists()
    assert config.CFG == original
    assert stat.S_IMODE(os.stat(config.CONFIG_PATH).st_mode) == 0o600


def test_smb_add_never_returns_password_or_mounts(admin, monkeypatch):
    identity, _, _, _ = admin
    mount = Mock(side_effect=AssertionError("unexpected mount"))
    monkeypatch.setattr("vizgui.sources.mount_smb_entry", mount)
    monkeypatch.setattr("vizgui.platforms.mount_share", mount)
    result = source_admin.request("localhost", identity, "add", revision=0,
                                  source={"kind": "smb", "name": "New", "smb": {
                                      "server": "test", "share": "media", "password": "new-test-secret"}})
    assert result["ok"]
    assert "new-test-secret" not in json.dumps(result)
    assert config.CFG["sources"][-1]["smb"]["password"] == "new-test-secret"
    mount.assert_not_called()


def test_a_desktop_apps_own_change_neither_blocks_setup_nor_is_lost(admin, tmp_path):
    identity, _, _, _ = admin
    folder = tmp_path / "media"
    folder.mkdir()
    on_disk = json.loads(open(config.CONFIG_PATH).read())
    on_disk["auto_next"] = False                    # a standalone desktop app's switch
    with open(config.CONFIG_PATH, "w") as f:
        json.dump(on_disk, f)
    result = source_admin.request("localhost", identity, "add", revision=0,
                                  source={"path": str(folder)})
    assert result["ok"]
    saved = json.loads(open(config.CONFIG_PATH).read())
    assert saved["auto_next"] is False and len(saved["sources"]) == 2


def test_external_config_change_and_save_failure_do_not_overwrite(admin, tmp_path, monkeypatch):
    identity, _, _, _ = admin
    folder = tmp_path / "media"
    folder.mkdir()
    external = copy.deepcopy(config.CFG)
    external["targets"][0]["name"] = "changed elsewhere"
    config.save_config(external)
    result = source_admin.request("localhost", identity, "add", revision=0,
                                  source={"path": str(folder)})
    assert not result["ok"]
    assert json.loads(open(config.CONFIG_PATH).read()) == external
    config.save_config(config.CFG)
    monkeypatch.setattr(config, "save_config", Mock(side_effect=OSError("test-password")))
    result = source_admin.request("localhost", identity, "add", revision=0,
                                  source={"path": str(folder)})
    assert not result["ok"] and "test-password" not in json.dumps(result)
    assert json.loads(open(config.CONFIG_PATH).read()) == config.CFG


def test_remote_host_old_instance_and_foreign_uid_are_rejected(admin):
    identity, _, _, _ = admin
    with pytest.raises(RuntimeError, match="server machine"):
        source_admin.request("192.0.2.1", identity, "list")
    stale = source_admin.request("localhost", {**identity, "instance_id": "old"}, "list")
    assert not stale["ok"]
    foreign = Mock()
    foreign.getsockopt.return_value = struct.pack("3i", 123, os.getuid() + 1, 123)
    assert not source_admin._same_user(foreign)


def test_existing_live_socket_is_not_replaced(admin):
    _, _, runtime, controller = admin
    before = os.lstat(runtime / source_admin.SOCKET_NAME).st_ino
    with pytest.raises((OSError, RuntimeError)):
        source_admin.start(controller)
    assert os.lstat(runtime / source_admin.SOCKET_NAME).st_ino == before


def test_backfilled_defaults_do_not_block_legacy_config(admin, tmp_path):
    identity, _, _, _ = admin
    old = copy.deepcopy(config.CFG)
    del old["auto_next"]
    config.save_config(old)
    folder = tmp_path / "media"
    folder.mkdir()
    result = source_admin.request("localhost", identity, "add", revision=0,
                                  source={"path": str(folder)})
    assert result["ok"]
    assert config.CFG["auto_next"] is True


def test_rejected_peer_cannot_read_or_write_sources(admin, monkeypatch):
    identity, original, _, _ = admin
    monkeypatch.setattr(source_admin, "_same_user", lambda _: False)
    with pytest.raises((OSError, RuntimeError)):
        source_admin.request("localhost", identity, "list")
    assert config.CFG == original


def test_invalid_runtime_directory_and_socket_are_not_replaced(admin, monkeypatch, tmp_path):
    _, _, _, controller = admin
    unsafe = tmp_path / "unsafe"
    unsafe.mkdir(mode=0o755)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(unsafe))
    with pytest.raises(RuntimeError, match="not private"):
        source_admin.socket_path()
    unsafe.chmod(0o700)
    path = unsafe / source_admin.SOCKET_NAME
    path.write_text("leave this alone")
    with pytest.raises(RuntimeError, match="Unsafe existing"):
        source_admin.start(controller)
    assert path.read_text() == "leave this alone"


def test_opt_in_socket_suffix_is_separate_and_production_default_is_unchanged(admin, monkeypatch):
    _, _, runtime, _ = admin
    production_path = source_admin.socket_path()
    assert production_path == str(runtime / source_admin.SOCKET_NAME)
    assert os.path.exists(production_path)

    monkeypatch.setenv(source_admin.SOCKET_SUFFIX_ENV, "lab")
    dev_path = source_admin.socket_path()
    assert dev_path == str(runtime / "vizgui-source-admin-lab.sock")
    controller = SimpleNamespace(engine=SimpleNamespace(_sources_revision=0),
                                 call=lambda fn, *args, **kwargs: fn(*args))
    handle = source_admin.start(controller)
    try:
        assert os.path.exists(production_path)
        assert os.path.exists(dev_path)
        assert os.path.exists(dev_path + ".lock")
    finally:
        source_admin.close(handle)
    assert os.path.exists(production_path)


def test_invalid_socket_suffix_is_rejected(admin, monkeypatch):
    runtime = source_admin.socket_path()
    monkeypatch.setenv(source_admin.SOCKET_SUFFIX_ENV, "../production")
    with pytest.raises(RuntimeError, match="Invalid source administration"):
        source_admin.socket_path()
    assert os.path.exists(runtime)


def test_stale_socket_is_recovered_without_touching_other_files(tmp_path, monkeypatch):
    if not hasattr(socket, "SO_PEERCRED"):
        pytest.skip("Linux peer credentials unavailable")
    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    path = runtime / source_admin.SOCKET_NAME
    stale = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    stale.bind(str(path))
    stale.close()
    marker = runtime / "unrelated"
    marker.write_text("preserve")
    controller = SimpleNamespace(engine=SimpleNamespace(_sources_revision=0),
                                 call=lambda fn, *args, **kwargs: fn(*args))
    handle = source_admin.start(controller)
    try:
        assert stat.S_ISSOCK(os.lstat(path).st_mode)
        assert marker.read_text() == "preserve"
    finally:
        source_admin.close(handle)


def test_expired_queued_request_cannot_change_configuration(admin, tmp_path):
    import time
    identity, original, _, _ = admin
    folder = tmp_path / "media"
    folder.mkdir()
    manager = source_admin.SourceManager()
    request = {"server_id": identity["id"], "instance_id": identity["instance_id"],
               "action": "add", "revision": 0}
    result = manager.handle(request, {"name": "media", "path": str(folder)},
                            deadline=time.monotonic() - 1)
    assert not result["ok"]
    assert config.CFG == original


def test_setup_get_and_save_targets_and_tmdb_key(admin, monkeypatch):
    identity, original, _, controller = admin
    controller.targets_updated = Mock()
    forget = Mock()
    monkeypatch.setattr("vizgui.artwork.forget_misses", forget)
    got = source_admin.request("127.0.0.1", identity, "setup_get")
    assert got["ok"] and got["targets"] == original["targets"] and got["tmdb_key"] == ""
    targets = got["targets"] + [{"type": "vlc", "name": "VLC (this PC)"}]
    saved = source_admin.request("127.0.0.1", identity, "setup_save", revision=got["revision"],
                                 targets=targets, tmdb_key=" test-key ")
    assert saved["ok"]
    assert config.CFG["targets"] == targets
    assert config.CFG["library"]["tmdb_key"] == "test-key"
    assert config.CFG["sources"] == original["sources"] and config.CFG["web"] == original["web"]
    controller.targets_updated.assert_called_once_with(original["targets"])
    forget.assert_called_once()
    with open(config.CONFIG_PATH, encoding="utf-8") as f:
        assert json.load(f)["targets"] == targets
    stale = source_admin.request("127.0.0.1", identity, "setup_save", revision=got["revision"],
                                 targets=[], tmdb_key="")
    assert not stale["ok"] and config.CFG["targets"] == targets


@pytest.mark.parametrize("targets", [None, [1], [{"name": "x"}], [{"type": "cast", "addr": {"x": 1}}],
                                     [{"type": "cast", "name": "bad\nname"}]])
def test_setup_save_rejects_invalid_targets(admin, targets):
    identity, original, _, controller = admin
    controller.targets_updated = Mock()
    result = source_admin.request("127.0.0.1", identity, "setup_save", revision=0,
                                  targets=targets, tmdb_key="")
    assert not result["ok"]
    assert config.CFG["targets"] == original["targets"]
    controller.targets_updated.assert_not_called()


def test_library_rename_saves_override_without_revision(admin, monkeypatch):
    identity, original, _, _ = admin
    from vizgui import library
    keys = Mock(return_value=["0123456789abcdef"])
    forget = Mock()
    monkeypatch.setattr(library.LIBRARY, "keys_for", keys)
    monkeypatch.setattr("vizgui.artwork.forget", forget)
    result = source_admin.request("127.0.0.1", identity, "library_rename",
                                  oids=["/media/TV/1p"], title="One Pace", year=None)
    assert result["ok"], result
    assert config.CFG["library"]["overrides"] == {"/media/TV/1p": {"title": "One Pace", "year": None}}
    assert config.CFG["sources"] == original["sources"] and config.CFG["targets"] == original["targets"]
    forget.assert_called_once_with("0123456789abcdef")
    with open(config.CONFIG_PATH, encoding="utf-8") as f:
        assert json.load(f)["library"]["overrides"]["/media/TV/1p"]["title"] == "One Pace"
    cleared = source_admin.request("127.0.0.1", identity, "library_rename",
                                   oids=["/media/TV/1p"], title=None)
    assert cleared["ok"] and config.CFG["library"]["overrides"] == {}
    bad = source_admin.request("127.0.0.1", identity, "library_rename", oids=["rel"], title="x")
    assert not bad["ok"]


def test_edit_source_local_and_smb_keeps_saved_credentials(admin, tmp_path):
    identity, original, _, controller = admin
    folder = tmp_path / "shows"
    folder.mkdir()
    # Index 0 is the SMB source with a saved password.
    edited = source_admin.request("127.0.0.1", identity, "edit", revision=0, index=0,
                                  keep_credentials=True,
                                  source={"kind": "smb", "name": "NAS2", "smb": {
                                      "server": "test-nas", "share": "other"}})
    assert edited["ok"], edited
    assert "test-password" not in json.dumps(edited)
    smb = config.CFG["sources"][0]["smb"]
    assert smb["share"] == "other" and smb["password"] == "test-password"
    assert config.CFG["sources"][0]["name"] == "NAS2"
    stale = source_admin.request("127.0.0.1", identity, "edit", revision=0, index=0,
                                 source={"kind": "local", "path": str(folder)})
    assert not stale["ok"]
    local = source_admin.request("127.0.0.1", identity, "edit", revision=1, index=0,
                                 source={"kind": "local", "name": "Shows", "path": str(folder)})
    assert local["ok"] and config.CFG["sources"][0] == {"name": "Shows", "path": str(folder)}
    missing = source_admin.request("127.0.0.1", identity, "edit", revision=2, index=0,
                                   source={"kind": "local", "path": str(tmp_path / "nope")})
    assert not missing["ok"]
    bad_index = source_admin.request("127.0.0.1", identity, "edit", revision=2, index=5,
                                     source={"kind": "local", "path": str(folder)})
    assert not bad_index["ok"]


def test_pairing_get_and_new(admin, monkeypatch):
    identity, original, _, controller = admin
    monkeypatch.setattr("vizgui.net.local_ip", lambda: "10.0.0.140")

    def rotate():
        config.CFG["web"]["token"] = "test-new-token"
        config.CFG["web"]["pin"] = "654321"
    controller.engine.new_pairing = rotate
    controller.engine.pairing_for = lambda: ""
    got = source_admin.request("127.0.0.1", identity, "pairing_get")
    assert got["ok"] and got["pin"] == "123456" and got["token"] == "test-remote-token"
    assert got["host"] == "10.0.0.140" and got["port"] == 8950
    new = source_admin.request("127.0.0.1", identity, "pairing_new")
    assert new["pin"] == "654321" and new["token"] == "test-new-token"


def test_whose_devices_and_screens_are(admin):
    from vizgui import devices, profiles
    identity, _, _, controller = admin

    def ask(action, **more):
        return source_admin.request("127.0.0.1", identity, action, **more)
    bob = profiles.add("Bob", first="Ann")
    devices.issue("A phone")
    phone = ask("devices_list")["devices"][0]
    assert phone["who"] == ""
    assert ask("device_owner", id=phone["id"], who=bob)["devices"][0]["who"] == bob
    assert not ask("device_owner", id=phone["id"], who="nobody")["ok"]
    assert not ask("device_owner", id="gone", who=bob)["ok"]
    index = next(i for i, t in enumerate(ask("setup_get")["targets"]))

    def let(people, index=index):
        return ask("screen_people", revision=ask("setup_get")["revision"], index=index, people=people)
    assert let(["main", bob])["targets"][index]["people"] == f"main {bob}"
    assert not let([])["ok"] and not let("everyone", index=99)["ok"]
    said = []
    controller.engine.pair_for, controller.engine.pairing_for = said.append, lambda: bob
    assert ask("pairing_for", who=bob)["whose"] == bob and said == [bob]
    assert ask("pairing_get")["whose"] == bob
    controller.targets_updated = Mock()
    before = ask("setup_get")                                # Setup can still be saved after these
    saved = ask("setup_save", revision=before["revision"], targets=before["targets"], tmdb_key="")
    assert saved["ok"], saved
    assert config.CFG["targets"][index]["people"] == f"main {bob}"


def test_an_older_list_of_screens_isnt_saved_over_a_newer_one(admin):
    """Settings was open on one computer while something else changed the list."""
    from vizgui import access, profiles
    identity, _, _, controller = admin
    controller.targets_updated = lambda before: None
    bob = profiles.add("Bob", first="Ann")

    def ask(action, **more):
        return source_admin.request("127.0.0.1", identity, action, **more)
    config.CFG["targets"] = [{"type": "cast", "name": "Den TV", "addr": "192.0.2.1"}]
    config.save_config(config.CFG)
    open_page = ask("setup_get")

    def save(page):
        return ask("setup_save", revision=page["revision"], tmdb_key="",
                   targets=[dict(t, name="Renamed") for t in page["targets"]])
    assert ask("screen_people", revision=open_page["revision"], index=0, people=["main"])["ok"]
    assert "changed" in save(open_page)["error"] and not access.may_use(0, bob)
    assert "changed" in ask("screen_people", revision=open_page["revision"], index=0,
                            people="everyone")["error"] and not access.may_use(0, bob)
    open_page = ask("setup_get")
    config.CFG["targets"].append({"type": "cast", "name": "Bedroom TV", "addr": "192.0.2.2"})
    config.save_config(config.CFG)                           # a phone adds one
    assert "changed" in save(open_page)["error"] and len(config.CFG["targets"]) == 2
    newest = ask("setup_get")
    assert controller.engine._sources_revision == newest["revision"]
    saved = save(newest)
    assert saved["ok"] and [t["name"] for t in config.CFG["targets"]] == ["Renamed"] * 2
    assert not access.may_use(0, bob)
    assert save({**newest, "revision": saved["revision"]})["ok"]     # its own save isn't a change


def test_setup_server_vlc_option(admin):
    identity, _, _, controller = admin
    controller.targets_updated = Mock()
    got = source_admin.request("127.0.0.1", identity, "setup_get")
    assert got["ok"] and got["server_vlc"] is False
    bad = source_admin.request("127.0.0.1", identity, "setup_save", revision=got["revision"],
                               targets=got["targets"], tmdb_key="", server_vlc="yes")
    assert not bad["ok"] and "server" not in config.CFG
    saved = source_admin.request("127.0.0.1", identity, "setup_save", revision=got["revision"],
                                 targets=got["targets"], tmdb_key="", server_vlc=True)
    assert saved["ok"] and config.CFG["server"] == {"vlc": True}
    assert source_admin.request("127.0.0.1", identity, "setup_get")["server_vlc"] is True
