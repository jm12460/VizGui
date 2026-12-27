import json
import os
import tempfile
from unittest import mock

import pytest

from vizgui import config


def test_migrate_default_seeds_media_dirs_and_vlc():
    with mock.patch.object(config.platforms, "default_media_dirs",
                           return_value=[("Videos", "/home/u/Videos"),
                                         ("Music", "/home/u/Music")]):
        cfg = config._migrate_default()
    assert cfg["sources"] == [{"name": "Videos", "path": "/home/u/Videos"},
                              {"name": "Music", "path": "/home/u/Music"}]
    assert any(t["type"] == "vlc" for t in cfg["targets"])
    assert not any(t.get("type") == "cast" for t in cfg["targets"])
    assert cfg["web"]["enabled"] is True
    assert cfg["auto_next"] is True


def test_migrate_default_empty_when_no_media_dirs():
    with mock.patch.object(config.platforms, "default_media_dirs", return_value=[]):
        cfg = config._migrate_default()
    assert cfg["sources"] == []
    assert any(t["type"] == "vlc" for t in cfg["targets"])


def test_ensure_web_secrets_adds_and_is_idempotent():
    cfg = {}
    assert config.ensure_web_secrets(cfg) is True
    assert cfg["web"]["token"] and cfg["web"]["pin"]
    assert len(cfg["web"]["pin"]) == 6
    assert config.ensure_web_secrets(cfg) is False   # already present


def test_active_cast():
    cfg = {"targets": [{"type": "vlc"}, {"type": "cast", "name": "TV"}]}
    assert config.active_cast(cfg)["name"] == "TV"
    assert config.active_cast({"targets": []}) is None


def test_set_active_cast_updates_module_state():
    config.set_active_cast({"addr": "1.2.3.4", "cast_port": "8010",
                            "smartcast_host": "1.2.3.4:7345", "auth_token": "tok"})
    assert config.TV_IP == "1.2.3.4"
    assert config.CAST_PORT == "8010"
    assert config.HOST == "1.2.3.4:7345"
    assert config.TOK == "tok"


def test_set_active_cast_empty_defaults_port():
    config.set_active_cast({})
    assert config.TV_IP is None and config.CAST_PORT == "8009"


def test_save_load_roundtrip():
    with tempfile.TemporaryDirectory() as d:
        cfgpath = os.path.join(d, "config.json")
        with mock.patch.object(config, "CONFIG_DIR", d), \
             mock.patch.object(config, "CONFIG_PATH", cfgpath):
            config.save_config({"sources": [{"name": "A", "path": "/x"}],
                                "targets": [], "web": {"port": 9}, "auto_next": False})
            loaded = config.load_config()
            # chmod 600 applied
            assert oct(os.stat(cfgpath).st_mode)[-3:] == "600"
    assert loaded["sources"][0]["name"] == "A"
    assert loaded["web"]["port"] == 9
    assert loaded["auto_next"] is False
    assert loaded["web"]["token"]   # load_config backfills secrets


def test_load_config_missing_file_migrates():
    with tempfile.TemporaryDirectory() as d:
        cfgpath = os.path.join(d, "nope.json")
        with mock.patch.object(config, "CONFIG_DIR", d), \
             mock.patch.object(config, "CONFIG_PATH", cfgpath):
            loaded = config.load_config()
            assert config.FRESH_INSTALL is True   # genuine first run
    assert any(t["type"] == "vlc" for t in loaded["targets"])
    assert loaded["web"]["token"]


def test_load_config_existing_file_not_fresh():
    with tempfile.TemporaryDirectory() as d:
        cfgpath = os.path.join(d, "config.json")
        with mock.patch.object(config, "CONFIG_DIR", d), \
             mock.patch.object(config, "CONFIG_PATH", cfgpath):
            config.save_config({"sources": [], "targets": [], "web": {"port": 8950}})
            config.load_config()
            assert config.FRESH_INSTALL is False   # existing config -> no wizard


def test_load_config_corrupt_file_is_never_replaced():
    with tempfile.TemporaryDirectory() as d:
        cfgpath = os.path.join(d, "config.json")
        original = "{not valid json,,,"
        with open(cfgpath, "w") as f:
            f.write(original)

        with mock.patch.object(config, "CONFIG_DIR", d), \
             mock.patch.object(config, "CONFIG_PATH", cfgpath):
            import pytest
            with pytest.raises(RuntimeError, match="invalid JSON"):
                config.load_config()

            with open(cfgpath) as f:
                assert f.read() == original
            assert config.FRESH_INSTALL is False


def test_load_config_preserves_existing_and_unknown_fields():
    with tempfile.TemporaryDirectory() as d:
        cfgpath = os.path.join(d, "config.json")
        original = {
            "sources": [{"name": "NAS", "path": "/media/nas",
                         "password": "example-secret"}],
            "targets": [{"type": "cast", "name": "Living Room",
                         "auth_token": "existing-token"}],
            "web": {"enabled": False, "port": 8951,
                    "token": "existing-web-token", "pin": "123456"},
            "auto_next": False,
            "future_setting": {"keep": True},
        }
        with open(cfgpath, "w") as f:
            import json
            json.dump(original, f)

        with mock.patch.object(config, "CONFIG_DIR", d), \
             mock.patch.object(config, "CONFIG_PATH", cfgpath):
            loaded = config.load_config()
            assert loaded == original
            with open(cfgpath) as f:
                assert json.load(f) == original
            assert config.FRESH_INSTALL is False


def test_load_config_rejects_invalid_structure_without_overwriting():
    with tempfile.TemporaryDirectory() as d:
        cfgpath = os.path.join(d, "config.json")
        with open(cfgpath, "w") as f:
            f.write('{"sources": "not a list", "targets": []}')

        with mock.patch.object(config, "CONFIG_DIR", d), \
             mock.patch.object(config, "CONFIG_PATH", cfgpath):
            import pytest
            with pytest.raises(RuntimeError, match="sources"):
                config.load_config()

        with open(cfgpath) as f:
            assert f.read() == '{"sources": "not a list", "targets": []}'


def test_save_config_failure_preserves_old_file_and_removes_private_temp(tmp_path):
    cfgpath = tmp_path / "config.json"
    with mock.patch.object(config, "CONFIG_DIR", str(tmp_path)), \
         mock.patch.object(config, "CONFIG_PATH", str(cfgpath)):
        config.save_config({"secret": "old-test-value"})
        before = cfgpath.read_bytes()
        with mock.patch.object(config.os, "replace", side_effect=PermissionError("test")):
            import pytest
            with pytest.raises(PermissionError):
                config.save_config({"secret": "new-test-value"})
        assert cfgpath.read_bytes() == before
        assert list(tmp_path.iterdir()) == [cfgpath]


def test_save_config_temporary_file_is_private_before_writing(tmp_path):
    import json
    import stat
    original = json.dump
    modes = []

    def inspect(data, stream, **kwargs):
        modes.append(stat.S_IMODE(os.fstat(stream.fileno()).st_mode))
        return original(data, stream, **kwargs)

    with mock.patch.object(config, "CONFIG_DIR", str(tmp_path)), \
         mock.patch.object(config, "CONFIG_PATH", str(tmp_path / "config.json")), \
         mock.patch.object(config.json, "dump", side_effect=inspect):
        config.save_config({"secret": "test-value"})
    assert modes == [0o600]


def test_save_config_reaches_the_disk_before_replacing_the_file(tmp_path):
    """fsync before the rename: after a power cut the config holds either the
    old or the new credentials, never an empty file."""
    order = []
    real_fsync, real_replace = os.fsync, os.replace

    with mock.patch.object(config, "CONFIG_DIR", str(tmp_path)), \
         mock.patch.object(config, "CONFIG_PATH", str(tmp_path / "config.json")), \
         mock.patch.object(config.os, "fsync",
                           side_effect=lambda fd: (order.append("fsync"), real_fsync(fd))), \
         mock.patch.object(config.os, "replace",
                           side_effect=lambda a, b: (order.append("replace"), real_replace(a, b))):
        config.save_config({"secret": "test-value"})
    assert order == ["fsync", "replace"]
    assert "test-value" in (tmp_path / "config.json").read_text()


# ---- the server and a desktop app share one file ----------------------------

@pytest.fixture
def shared(tmp_path, monkeypatch):
    """This process has read the file; ``other(change)`` is another process."""
    path = tmp_path / "config.json"
    monkeypatch.setattr(config, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(config, "CONFIG_PATH", str(path))
    path.write_text(json.dumps({
        "sources": [], "targets": [], "auto_next": True, "remote_server": {"host": "192.0.2.4"},
        "web": {"token": "t", "pin": "111111", "devices": [{"id": "a", "name": "Old phone"}]}}))
    cfg = config.load_config()

    def other(change):
        disk = json.loads(path.read_text())
        change(disk)
        path.write_text(json.dumps(disk))
    return cfg, other, lambda: json.loads(path.read_text())


def test_a_save_keeps_what_another_process_paired_meanwhile(shared):
    """2026-12-27: switching auto-next in the desktop app un-paired the phone
    the server had just paired and brought its used PIN back."""
    cfg, other, disk = shared
    other(lambda d: d["web"].update(pin="222222", devices=[{"id": "b", "name": "New phone"}]))
    cfg["auto_next"] = False
    config.save_config(cfg)
    config.save_config(cfg)                          # and the next save too
    assert disk()["auto_next"] is False and disk()["web"]["pin"] == "222222"
    assert [d["name"] for d in disk()["web"]["devices"]] == ["New phone"]


def test_a_save_never_brings_back_a_device_removed_meanwhile(shared):
    cfg, other, disk = shared
    other(lambda d: d["web"].update(devices=[], token="new"))
    cfg["auto_next"] = False
    config.save_config(cfg)
    assert disk()["web"]["devices"] == [] and disk()["web"]["token"] == "new"


def test_what_this_process_changed_is_saved_even_if_another_changed_it_too(shared):
    cfg, other, disk = shared
    other(lambda d: (d["web"].update(pin="222222"), d.update(new_setting=1)))
    cfg["web"]["pin"] = "333333"
    del cfg["remote_server"]
    config.save_config(cfg)
    assert disk()["web"]["pin"] == "333333" and disk()["web"]["token"] == "t"
    assert "remote_server" not in disk() and disk()["new_setting"] == 1
    other(lambda d: d.pop("new_setting"))
    config.save_config(cfg)
    assert "new_setting" not in disk()


@pytest.mark.parametrize("damage", ["", "{", "[1]", None])
def test_a_save_over_a_damaged_or_missing_file_writes_everything(shared, tmp_path, damage):
    cfg, _, disk = shared
    path = tmp_path / "config.json"
    path.unlink() if damage is None else path.write_text(damage)
    config.save_config(cfg)
    assert disk() == cfg


def test_a_failed_save_is_still_a_change_at_the_next_one(shared):
    cfg, _, disk = shared
    cfg["web"]["devices"] = []
    with mock.patch.object(config.os, "replace", side_effect=PermissionError("test")):
        with pytest.raises(PermissionError):
            config.save_config(cfg)
    assert disk()["web"]["devices"]
    config.save_config(cfg)
    assert disk()["web"]["devices"] == []
