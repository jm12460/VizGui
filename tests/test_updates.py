import json
import os
import sys
from unittest import mock

import pytest

from vizgui import updates

HUGE = "9" * 5000 + ".0.0"


def test_parse_version():
    assert updates.parse_version("v0.6.0") == (0, 6, 0)
    assert updates.parse_version("1.2") == (1, 2, 0)
    assert updates.parse_version("v0.6.0-rc1") is None
    assert updates.parse_version(None) is None


@pytest.mark.parametrize("current, release, offered", [
    # A pre-release install: the final of its own version, or anything newer.
    ("0.10.0.dev1", "0.10.0", True),
    ("0.10.0a1", "0.10.0", True),
    ("0.10.0b1", "0.10.0", True),
    ("0.10.0rc2", "0.10.0", True),
    ("0.10.0b1.dev3", "0.10.0", True),
    ("v0.10b1", "0.10.0", True),
    ("0.9.1.dev16", "0.9.1", True),
    ("0.9.1.dev16", "0.10.0", True),
    ("0.9.1.dev16", "0.9.0", False),
    ("0.10.0b1", "0.9.9", False),
    # A normal install: only a higher version.
    ("0.9.0", "0.10.0", True),
    ("0.10.0", "0.10.0", False),
    ("0.10.1", "0.10.0", False),
    # A pre-release is never offered, to anyone.
    ("0.9.0", "0.10.0b1", False),
    ("0.9.0", "0.10.0.dev1", False),
    ("0.10.0b1", "0.10.0b2", False),
    ("0.10.0b1", "0.10.0rc1", False),
    # Not understood: nothing offered, nothing raised.
    ("", "0.10.0", False),
    (None, "0.10.0", False),
    ("unknown", "0.10.0", False),
    ("b1", "0.10.0", False),
    ("0.9.0b", "0.10.0", False),
    ("0.9.0.post1.dev2", "0.10.0", False),
    ("0.9.0b1", "", False),
    ("0.9.0b1", None, False),
    ("0.9.0b1", "nightly", False),
    ("0.9.0 b1", "0.10.0", False),
    ("0.9.0 .dev1", "0.10.0", False),
    ("0.9.0\tb1", "0.10.0", False),
])
def test_which_installs_are_offered_a_release(tmp_path, current, release, offered):
    found = {"version": release, "url": "https://github.com/x/y/releases/tag/x"}
    result = updates.latest(fetch=lambda: found, now=1000, path=str(tmp_path / "state.json"),
                            current=current)
    assert result == (found if offered else None)


@pytest.mark.skipif(not hasattr(sys, "set_int_max_str_digits"),
                    reason="this Python converts numbers of any length")
@pytest.mark.parametrize("current, release", [
    (HUGE, "0.10.0"),
    (HUGE + "b1", "0.10.0"),
    ("0.9.0", HUGE),
    ("0.9.0b1", HUGE),
])
def test_numbers_too_long_to_convert_offer_nothing(tmp_path, current, release):
    before = sys.get_int_max_str_digits()
    # Python's normal limit, whatever PYTHONINTMAXSTRDIGITS says here.
    sys.set_int_max_str_digits(sys.int_info.default_max_str_digits)
    try:
        assert updates.latest(fetch=lambda: {"version": release}, now=1000,
                              path=str(tmp_path / "state.json"), current=current) is None
    finally:
        sys.set_int_max_str_digits(before)


def test_checks_once_a_day_and_reports_only_newer(tmp_path):
    path = str(tmp_path / "state.json")
    calls = []

    def fetch():
        calls.append(1)
        return {"version": "0.6.0", "url": "https://github.com/x/y/releases/tag/v0.6.0"}

    found = updates.latest(fetch=fetch, now=1000, path=path, current="0.5.0")
    assert found == {"version": "0.6.0", "url": "https://github.com/x/y/releases/tag/v0.6.0"}
    assert updates.latest(fetch=fetch, now=1000 + 3600, path=path, current="0.5.0") == found
    assert len(calls) == 1                                   # cached for a day
    updates.latest(fetch=fetch, now=1000 + updates.INTERVAL + 1, path=path, current="0.5.0")
    assert len(calls) == 2
    assert updates.latest(fetch=fetch, now=1000, path=path, current="0.6.0") is None
    assert updates.latest(fetch=fetch, now=1000, path=path, current="0.7.1") is None


def test_offline_retries_within_the_hour(tmp_path):
    path = str(tmp_path / "state.json")
    calls = []

    def offline():
        calls.append(1)
        raise OSError("offline")

    assert updates.latest(fetch=offline, now=5000, path=path, current="0.5.0") is None
    assert updates.latest(fetch=offline, now=5000 + 1800, path=path, current="0.5.0") is None
    assert len(calls) == 1
    updates.latest(fetch=offline, now=5000 + 3601, path=path, current="0.5.0")
    assert len(calls) == 2


def test_how_to_update(tmp_path, monkeypatch):
    checkout = tmp_path / "vizgui-src"
    (checkout / ".git").mkdir(parents=True)
    (checkout / "vizgui").mkdir()
    assert "git pull" in updates.how_to_update(str(checkout / "vizgui" / "updates.py"))
    monkeypatch.setattr(updates.sys, "prefix", "/home/a/.local/share/pipx/venvs/vizgui")
    assert "pipx upgrade" in updates.how_to_update("/home/a/.local/share/pipx/venvs/vizgui/"
                                                   "lib/python3/site-packages/vizgui/updates.py")
    monkeypatch.setattr(updates.sys, "prefix", "/usr")
    assert "package manager" in updates.how_to_update(
        "/usr/lib/python3.14/site-packages/vizgui/updates.py")


def test_tests_cannot_reach_github():
    with pytest.raises(OSError):
        updates._fetch()
    assert not updates.STATE_PATH.startswith(os.path.expanduser("~/.cache/"))


def test_main_window_notice_and_skip(monkeypatch):
    from types import SimpleNamespace
    from PySide6.QtWidgets import QApplication, QPushButton, QMessageBox
    from vizgui import appearance
    from vizgui.ui import mainwindow
    QApplication.instance() or QApplication([])
    prefs = {"check": True, "dismissed": ""}
    monkeypatch.setattr(appearance, "update_check_enabled", lambda: prefs["check"])
    monkeypatch.setattr(appearance, "dismissed_update", lambda: prefs["dismissed"])
    monkeypatch.setattr(appearance, "dismiss_update",
                        lambda v: prefs.__setitem__("dismissed", v))
    found = {"version": "9.9.0", "url": "https://github.com/jm12460/VizGui/releases"}
    monkeypatch.setattr(updates, "latest", lambda: found)
    monkeypatch.setattr(mainwindow, "run_async", lambda fn, done: done(fn()))
    win = SimpleNamespace(b_update=QPushButton(), _update_info=None)
    win.b_update.setVisible(False)
    mainwindow.MainWindow._check_updates(win)
    assert win.b_update.text() == "⬆ VizGui 9.9.0" and not win.b_update.isHidden()

    shown = {}

    def show(box, finished):
        shown["box"] = box
        skip = [b for b in box.buttons() if b.text() == "Skip this version"][0]
        skip.click()
        finished(0)
    monkeypatch.setattr(mainwindow, "show_dialog", show)
    monkeypatch.setattr(mainwindow, "QMessageBox", QMessageBox)
    real = QMessageBox.__init__
    monkeypatch.setattr(QMessageBox, "__init__",
                        lambda self, icon, title, text, buttons, parent: real(
                            self, icon, title, text, buttons, None))
    mainwindow.MainWindow._show_update(win)
    assert "9.9.0" in shown["box"].text() and prefs["dismissed"] == "9.9.0"
    assert win.b_update.isHidden()
    # Dismissed: not shown again; and off means no check at all.
    win.b_update.setVisible(False)
    mainwindow.MainWindow._check_updates(win)
    assert win.b_update.isHidden()
    prefs["check"] = False
    monkeypatch.setattr(updates, "latest", lambda: 1 / 0)
    mainwindow.MainWindow._check_updates(win)


# ── updating a git clone (real git, local repositories only) ──────────────

import subprocess


def _git(cwd, *args):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                    "init.defaultBranch=main", *args], cwd=cwd, check=True,
                   capture_output=True, text=True)


@pytest.fixture
def clone(tmp_path):
    """A published repo and a user's clone of it; returns (clone, publish)."""
    origin = tmp_path / "origin.git"
    _git(tmp_path, "init", "--bare", str(origin))
    work = tmp_path / "work"
    _git(tmp_path, "clone", str(origin), str(work))
    (work / "vizgui").mkdir()
    (work / "vizgui" / "updates.py").write_text("v1\n")
    _git(work, "add", "-A"); _git(work, "commit", "-m", "v1"); _git(work, "push", "-q", "origin", "HEAD")
    user = tmp_path / "user"
    _git(tmp_path, "clone", "-q", str(origin), str(user))

    def publish(text="v2\n"):
        (work / "vizgui" / "updates.py").write_text(text)
        _git(work, "commit", "-qam", text.strip()); _git(work, "push", "-q", "origin", "HEAD")
    return user, publish


def _head(repo):
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()


def test_git_clone_updates_when_clean(clone, monkeypatch):
    user, publish = clone
    module = str(user / "vizgui" / "updates.py")
    monkeypatch.setattr(updates, "_starts", lambda here, run=None: None)
    assert updates.install_kind(module) == "git" and updates.can_update_itself(module)
    assert updates.apply_update(module) == {"ok": True, "changed": False,
                                            "message": "Already up to date."}
    publish()
    result = updates.apply_update(module)
    assert result["ok"] and result["changed"]
    assert (user / "vizgui" / "updates.py").read_text() == "v2\n"


def test_git_clone_moves_to_the_release_not_to_newer_work(clone, monkeypatch):
    """Clones follow main (every copy installed before 0.10.3 does), but the
    Update button stops at the newest release."""
    user, publish = clone
    work = user.parent / "work"
    module = str(user / "vizgui" / "updates.py")
    text = user / "vizgui" / "updates.py"
    monkeypatch.setattr(updates, "_starts", lambda here, run=None: None)
    _git(work, "push", "-q", "origin", "HEAD:refs/heads/stable")
    publish("unfinished\n")
    assert updates.apply_update(module)["message"] == "Already up to date."
    assert text.read_text() == "v1\n"
    publish("v2\n")
    _git(work, "push", "-q", "origin", "HEAD:refs/heads/stable")
    publish("unfinished again\n")
    assert updates.apply_update(module) == {"ok": True, "changed": True, "message": "Updated."}
    assert text.read_text() == "v2\n"


def test_git_clone_with_local_changes_is_left_alone(clone, monkeypatch):
    user, publish = clone
    module = str(user / "vizgui" / "updates.py")
    monkeypatch.setattr(updates, "_starts", lambda here, run=None: None)
    publish()
    (user / "vizgui" / "updates.py").write_text("my edit\n")
    before = _head(user)
    result = updates.apply_update(module)
    assert not result["ok"] and "changes of its own" in result["message"]
    assert _head(user) == before and (user / "vizgui" / "updates.py").read_text() == "my edit\n"


def test_git_update_that_would_not_start_is_rolled_back(clone, monkeypatch):
    user, publish = clone
    module = str(user / "vizgui" / "updates.py")
    monkeypatch.setattr(updates, "_starts",
                        lambda here, run=None: "ModuleNotFoundError: No module named 'newdep'")
    before = _head(user)
    publish()
    result = updates.apply_update(module)
    assert not result["ok"] and "newdep" in result["message"] and "put back" in result["message"]
    assert _head(user) == before and (user / "vizgui" / "updates.py").read_text() == "v1\n"


def test_git_clone_without_upstream_is_left_alone(clone, monkeypatch):
    user, _ = clone
    _git(user, "checkout", "-q", "--detach")
    result = updates.apply_update(str(user / "vizgui" / "updates.py"))
    assert not result["ok"] and "follows GitHub" in result["message"]


def test_pipx_and_package_installs(monkeypatch):
    monkeypatch.setattr(updates.sys, "prefix", "/home/a/.local/share/pipx/venvs/vizgui")
    module = "/home/a/.local/share/pipx/venvs/vizgui/lib/site-packages/vizgui/updates.py"
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "upgraded package vizgui from 0.5.0 to 0.6.0", "")
    assert updates.apply_update(module, run=run)["changed"] is True
    assert calls == [["pipx", "upgrade", "vizgui"]]
    monkeypatch.setattr(updates.sys, "prefix", "/usr")
    result = updates.apply_update("/usr/lib/python3/site-packages/vizgui/updates.py", run=run)
    assert not result["ok"] and "package manager" in result["message"]
    assert not updates.can_update_itself("/usr/lib/python3/site-packages/vizgui/updates.py")


@pytest.mark.parametrize("source, command", [
    ("git+https://github.com/jm12460/VizGui.git",
     ["pipx", "install", "--force", "git+https://github.com/jm12460/VizGui.git@stable"]),
    ("git+https://github.com/jm12460/VizGui.git@stable", ["pipx", "upgrade", "vizgui"]),
    ("git+https://github.com/jm12460/VizGui.git@main", ["pipx", "upgrade", "vizgui"]),
    ("git+https://example.com/fork/VizGui.git", ["pipx", "upgrade", "vizgui"]),
    (None, ["pipx", "upgrade", "vizgui"]),
])
def test_pipx_copies_move_to_the_releases(tmp_path, monkeypatch, source, command):
    """One installed without naming a branch gets main's newest commit; one
    whose branch was chosen, or a fork, keeps its source."""
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path / "pipx/venvs/vizgui"))
    if source:
        (tmp_path / "pipx/venvs/vizgui").mkdir(parents=True)
        (tmp_path / "pipx/venvs/vizgui/pipx_metadata.json").write_text(
            json.dumps({"main_package": {"package_or_url": source}}))
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "installed package vizgui 0.10.3", "")
    module = str(tmp_path / "pipx/venvs/vizgui/lib/site-packages/vizgui/updates.py")
    assert updates.apply_update(module, run=run)["ok"]
    assert calls == [command]
    assert " ".join(command) in updates.how_to_update(module)


def test_start_check_on_this_checkout():
    assert updates._starts(updates._package_root()) is None


@pytest.mark.parametrize("state, restarted", [("PLAYING", False), ("IDLE", True), ("", True)])
def test_background_server_restarts_only_when_idle(monkeypatch, state, restarted):
    from vizgui import service, server_client
    monkeypatch.setattr(service, "supported", lambda: True)
    monkeypatch.setattr(service, "status", lambda: {"active": "active"})
    calls = []
    monkeypatch.setattr(service, "control", lambda action: calls.append(action) or (True, ""))

    class Client:
        def __init__(self, timeout):
            pass

        def connection_status(self):
            return {"ok": True, "now": {"state": state}}
    monkeypatch.setattr(server_client, "ServerClient", Client)
    note = updates.restart_server_if_idle()
    assert (calls == ["restart"]) is restarted
    assert ("keeps the old version" in note) is (not restarted)


def test_background_server_isnt_restarted_while_another_screen_plays(monkeypatch):
    from vizgui import service
    monkeypatch.setattr(service, "supported", lambda: True)
    monkeypatch.setattr(service, "status", lambda: {"active": "active"})
    monkeypatch.setattr(service, "control", lambda action: pytest.fail("restarted"))
    status = {"ok": True, "now": {"state": ""}, "screens": [{"i": 1, "state": "PLAYING"}]}
    note = updates.restart_server_if_idle(lambda: mock.Mock(connection_status=lambda: status))
    assert "keeps the old version" in note


def test_windows_installer_build_points_to_the_release_page(monkeypatch):
    monkeypatch.setattr(updates.sys, "frozen", True, raising=False)
    assert updates.install_kind() == "installer"
    assert not updates.can_update_itself()
    assert "installer" in updates.how_to_update()
