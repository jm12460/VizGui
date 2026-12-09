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
