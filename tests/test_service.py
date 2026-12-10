"""In-app background-server install: systemd is faked; nothing touches the real user."""
import subprocess
import sys

import pytest

from vizgui import service


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(service, "supported", lambda: True)
    return tmp_path


class FakeSystemctl:
    def __init__(self, active="inactive", enabled="disabled", fail=()):
        self.calls, self.active, self.enabled, self.fail = [], active, enabled, set(fail)

    def __call__(self, argv, **_):
        assert argv[:2] == ["systemctl", "--user"]
        verb = argv[2]
        self.calls.append(argv[2:])
        if verb in self.fail:
            return subprocess.CompletedProcess(argv, 1, "", f"{verb} failed")
        if verb == "is-active":
            return subprocess.CompletedProcess(argv, 0 if self.active == "active" else 3,
                                               self.active + "\n", "")
        if verb == "is-enabled":
            return subprocess.CompletedProcess(argv, 0 if self.enabled == "enabled" else 1,
                                               self.enabled + "\n", "")
        if verb in ("start", "restart"):
            self.active = "active"
        if verb == "enable":
            self.enabled = "enabled"
        return subprocess.CompletedProcess(argv, 0, "", "")


def test_packaging_template_matches_the_app():
    from pathlib import Path
    template = Path(__file__).resolve().parents[1] / "packaging/vizgui-server.service"
    assert template.read_text() == service.TEMPLATE


def test_current_unit_runs_this_vizgui():
    unit = service.current_unit()
    assert unit.startswith(service.MARKER)
    assert f'ExecStart="{sys.executable}" -m vizgui.server --no-print-pin' in unit
    checkout = service.source_checkout()
    assert checkout is not None                           # tests run from a checkout
    assert f"WorkingDirectory={checkout}" in unit


def test_install_writes_enables_and_starts(home):
    ctl = FakeSystemctl()
    ok, msg = service.install(run=ctl)
    assert ok, msg
    path = service.unit_path()
    assert path.read_text() == service.current_unit()
    assert oct(path.stat().st_mode & 0o777) == "0o644"
    assert ctl.calls[-3:] == [["daemon-reload"], ["enable", service.UNIT_NAME],
                              ["start", service.UNIT_NAME]]
    st = service.status(run=ctl)
    assert st == {"supported": True, "installed": True, "managed": True, "current": True,
                  "active": "active", "enabled": True}
    service.install(run=ctl)                              # reinstall restarts it
    assert ctl.calls[-1] == ["restart", service.UNIT_NAME]


def test_custom_unit_is_never_replaced_or_deleted_silently(home):
    path = service.unit_path()
    path.parent.mkdir(parents=True)
    path.write_text("[Service]\nExecStart=/custom\n")
    ctl = FakeSystemctl(active="active", enabled="enabled")
    st = service.status(run=ctl)
    assert st["installed"] and not st["managed"] and not st["current"]
    ok, msg = service.install(run=ctl)
    assert not ok and "custom" in msg and path.read_text().endswith("/custom\n")
    ok, msg = service.uninstall(run=ctl)
    assert ok and "kept" in msg and path.exists()
    assert ["disable", "--now", service.UNIT_NAME] in ctl.calls
    assert service.install(replace=True, run=ctl)[0]
    assert path.read_text() == service.current_unit()


def test_uninstall_removes_our_unit(home):
    ctl = FakeSystemctl()
    service.install(run=ctl)
    ok, _ = service.uninstall(run=ctl)
    assert ok and not service.unit_path().exists()
    assert ctl.calls[-2:] == [["disable", "--now", service.UNIT_NAME], ["daemon-reload"]]


def test_failed_systemctl_is_reported(home):
    ok, msg = service.install(run=FakeSystemctl(fail={"start"}))
    assert not ok and "start failed" in msg
    with pytest.raises(ValueError):
        service.control("enable")


def test_unsupported_platform(monkeypatch):
    monkeypatch.setattr(service, "supported", lambda: False)
    assert service.status()["supported"] is False
    assert service.install()[0] is False


def test_ready_needs_phone_remote_and_a_tv():
    assert service.ready({"targets": [{"type": "cast"}]}) == (True, "")
    assert not service.ready({"targets": [{"type": "vlc"}]})[0]
    assert not service.ready({"targets": [{"type": "cast"}], "web": {"enabled": False}})[0]


# ── Flatpak: Background portal + flatpak-spawn, faked ──

REAL_SUPPORTED = service.supported      # conftest switches it off per test

@pytest.fixture
def flatpak(tmp_path, monkeypatch):
    from vizgui import sandbox, source_admin
    monkeypatch.setattr(sandbox, "in_flatpak", lambda: True)
    monkeypatch.setattr(service, "supported", REAL_SUPPORTED)
    monkeypatch.setattr(sandbox, "app_id", lambda: "io.example.VizGui")
    monkeypatch.setattr(service.Path, "home", lambda: tmp_path)
    monkeypatch.setattr(service.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(service.time, "sleep", lambda s: None)
    monkeypatch.setattr(service, "PORTAL_WAIT", 0.2)
    state = {"running": False, "spawned": [], "portal": [], "allow": True}
    monkeypatch.setattr(source_admin, "server_running", lambda: state["running"])

    def stop_server(wait=10.0):
        state["running"] = False
        return True
    monkeypatch.setattr(source_admin, "stop_server", stop_server)
    autostart = tmp_path / ".config" / "autostart" / "io.example.VizGui.desktop"

    def portal(argv, **_):
        assert argv[0] == "gdbus" and "org.freedesktop.portal.Background.RequestBackground" in argv
        state["portal"].append(argv[-1])
        if state["allow"]:
            if "'autostart': <true>" in argv[-1]:
                autostart.parent.mkdir(parents=True, exist_ok=True)
                autostart.write_text("[Desktop Entry]\nExec=flatpak run --command=vizgui-server "
                                     "io.example.VizGui --no-print-pin\n")
            else:
                autostart.unlink(missing_ok=True)
        return subprocess.CompletedProcess(argv, 0, "(objectpath '/x',)\n", "")

    class Helper:
        killed = False

        def kill(self):
            self.killed = True

        def wait(self):
            return -9

        def poll(self):
            return -9 if self.killed else None

    def popen(argv, **kw):
        assert kw.get("start_new_session")
        state["spawned"].append(argv)
        state["running"] = True
        state["helper"] = Helper()
        return state["helper"]
    monkeypatch.setattr(service.subprocess, "Popen", popen)
    state["run"] = portal
    return state


def test_flatpak_install_asks_the_portal_and_spawns_the_server(flatpak):
    assert service.supported()
    assert service.status()["active"] == "inactive" and not service.status()["installed"]
    ok, msg = service.install(run=flatpak["run"])
    assert ok, msg
    assert "'commandline': <['vizgui-server', '--no-print-pin']>" in flatpak["portal"][0]
    assert flatpak["spawned"] == [["flatpak-spawn", "vizgui-server", "--no-print-pin"]]
    assert flatpak["helper"].killed          # so the app's own sandbox can close
    st = service.status()
    assert st["active"] == "active" and st["enabled"] and st["managed"] and st["current"]
    assert service.control("restart") == (True, "")
    assert len(flatpak["spawned"]) == 2
    ok, _ = service.uninstall(run=flatpak["run"])
    assert ok and not flatpak["running"] and not service.status()["enabled"]


def test_flatpak_install_reports_a_refused_portal(flatpak):
    flatpak["allow"] = False
    ok, msg = service.install(run=flatpak["run"])
    assert not ok and "background" in msg.lower()
    assert flatpak["spawned"] == []


def test_runtime_dir_is_the_shared_app_dir_in_a_flatpak(monkeypatch):
    from vizgui import sandbox
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/user/1000")
    monkeypatch.setenv("FLATPAK_ID", "io.example.VizGui")
    monkeypatch.setattr(sandbox.os.path, "exists", lambda p: p == sandbox.INFO_FILE)
    assert sandbox.runtime_dir() == "/run/user/1000/app/io.example.VizGui"
    monkeypatch.setattr(sandbox.os.path, "exists", lambda p: False)
    assert sandbox.runtime_dir() == "/run/user/1000" and sandbox.app_id() == ""


def test_server_stop_is_local_only():
    from vizgui import source_admin

    class Controller:
        stopped = False

        def stop(self):
            self.stopped = True
    c = Controller()
    assert source_admin.dispatch(c, None, {"action": "server_stop"}, local=False)["ok"] is False
    assert not c.stopped
    assert source_admin.dispatch(c, None, {"action": "server_stop"}, local=True) == {"ok": True}
    assert c.stopped


def test_flatpak_without_a_background_portal_still_starts_the_server(flatpak):
    def no_portal(argv, **_):
        return subprocess.CompletedProcess(argv, 1, "", "GDBus.Error:org.freedesktop.DBus."
                                           "Error.UnknownMethod: No such interface")
    ok, msg = service.install(run=no_portal)
    assert ok and "autostart" in msg and service.manual_autostart_command() in msg
    assert flatpak["running"] and len(flatpak["spawned"]) == 1
    ok, _ = service.uninstall(run=no_portal)
    assert ok and not flatpak["running"]
