"""Connected Appearance must not construct or save server-owned settings."""
import os
import subprocess
import sys


def test_connected_appearance_is_local_only(tmp_path):
    script = '''
from unittest.mock import patch
from PySide6.QtWidgets import QApplication, QDialog, QSizeGrip, QTabWidget
from vizgui.ui.dialogs import SetupDialog

app = QApplication([])

with patch.object(SetupDialog, "_add_media_tabs",
                  side_effect=AssertionError("media UI created")), \\
     patch("vizgui.ui.dialogs.run_async",
           side_effect=AssertionError("scan started")), \\
     patch("vizgui.ui.dialogs.save_config",
           side_effect=AssertionError("shared config saved")), \\
     patch("vizgui.ui.dialogs.save_appearance") as save_appearance:

    dlg = SetupDialog(appearance_only=True)
    tabs = dlg.findChild(QTabWidget)

    assert tabs.count() == 1
    assert tabs.tabText(0) == "Appearance"
    assert not hasattr(dlg, "web_port")

    dlg.show()
    app.processEvents()

    assert not dlg.isSizeGripEnabled()
    assert not any(g.isVisible() for g in dlg.findChildren(QSizeGrip))

    dlg._save()

    save_appearance.assert_called_once()
    assert dlg.result() == QDialog.Accepted
'''

    env = os.environ.copy()
    env.update({
        "QT_QPA_PLATFORM": "offscreen",
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        "XDG_CACHE_HOME": str(tmp_path / "cache"),
    })

    result = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_connected_setup_edits_server_targets(tmp_path):
    script = '''
from unittest.mock import Mock, patch
from PySide6.QtWidgets import QApplication, QTabWidget
from vizgui.ui.dialogs import SetupDialog
from vizgui import service
service.supported = lambda: False

app = QApplication([])
calls = []
def manage(server, action, **payload):
    calls.append((action, payload))
    if action == "setup_get" and not away:
        return {"ok": True, "targets": [{"type": "cast", "name": "TV", "addr": "10.0.0.5", "uuid": "u1", "people": "main"}],
                "tmdb_key": "k", "server_vlc": True, "revision": 3, "server": {"id": "s"}}
    if action == "pairing_get":
        return {"ok": True, "pin": "123456", "token": "old-token", "host": "10.0.0.140", "port": 8950}
    if action == "pairing_new":
        return {"ok": True, "pin": "654321", "token": "new-token", "host": "10.0.0.140", "port": 8950}
    return {"ok": True}
remote = Mock(snapshot={"server": {"id": "s"}})
remote.client.manage_sources = manage
sync = lambda fn, done=None: done(fn()) if done else fn()
with patch("vizgui.ui.dialogs.run_async", side_effect=sync), \\
     patch("vizgui.ui.dialogs.discover_cast_devices", return_value={"devices": [], "error": None, "message": ""}), \\
     patch("vizgui.ui.dialogs.save_config", side_effect=AssertionError("local config saved")), \\
     patch("vizgui.ui.dialogs.save_appearance"):
    away = [1]                                   # its settings can't be read: nothing is searched
    dlg = SetupDialog(server=remote)
    adding = lambda: {b.isEnabled() for b in (dlg.b_scan, dlg.b_by_addr, dlg.b_airplay, dlg.b_airplay_legacy)}
    assert adding() == {False}
    away.clear(); dlg._load_server_setup()
    assert adding() == {True}
    assert dlg._add_device({"name": "TV", "addr": "10.0.0.9", "uuid": "u1"})       # the router moved it
    assert [(t["addr"], t["people"]) for t in dlg.targets] == [("10.0.0.9", "main")]
    tabs = dlg.findChild(QTabWidget)
    names = [tabs.tabText(i) for i in range(tabs.count())]
    assert names == ["Playback targets", "Phone Remote", "Library", "Server", "Appearance"], names
    assert dlg.tgt_list.count() == 1 and dlg.tmdb_key.text() == "k" and dlg.srv_vlc.isChecked()
    assert "http://10.0.0.140:8950" in dlg.srv_url.text()
    assert "123456" not in dlg.pin_lbl.text()
    dlg._refresh_server_pin(reveal=True)
    assert "123456" in dlg.pin_lbl.text()
    with patch("vizgui.ui.dialogs.confirm", side_effect=lambda *a: a[-1]()):
        dlg._new_server_pairing()
    assert remote.client.token == "new-token" and dlg._pairing["pin"] == "654321"
    dlg._add_vlc()
    dlg._save()
action, payload = calls[-1]
assert action == "setup_save" and payload["revision"] == 3 and payload["server_vlc"] is True
assert [t["type"] for t in payload["targets"]] == ["cast", "vlc"]
remote.refresh.assert_called_once()
'''
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=str(tmp_path))
    subprocess.run([sys.executable, "-c", script], check=True, env=env, timeout=60)


def test_connected_new_pairing_not_saved_switches_token_and_warns(tmp_path):
    """The server revoked live but couldn't save: this desktop must move to the
    token the server now accepts, and the user must be told it won't last."""
    script = '''
from unittest.mock import Mock, patch
from PySide6.QtWidgets import QApplication
from vizgui.ui.dialogs import SetupDialog
from vizgui import service
service.supported = lambda: False

app = QApplication([])
def manage(server, action, **payload):
    if action == "setup_get":
        return {"ok": True, "targets": [], "tmdb_key": "", "server_vlc": False,
                "revision": 1, "server": {"id": "s"}}
    if action == "pairing_get":
        return {"ok": True, "pin": "123456", "token": "old-token", "host": "10.0.0.140", "port": 8950}
    if action == "pairing_new":
        return {"ok": False, "error": "The new PIN and QR are active now, but couldn't be saved.",
                "pin": "654321", "token": "new-token", "host": "10.0.0.140", "port": 8950}
    return {"ok": True}
remote = Mock(snapshot={"server": {"id": "s"}})
remote.client.manage_sources = manage
remote.client.token = "old-token"
shown = []
sync = lambda fn, done=None: done(fn()) if done else fn()
with patch("vizgui.ui.dialogs.run_async", side_effect=sync), \\
     patch("vizgui.ui.dialogs.discover_cast_devices", return_value={"devices": [], "error": None, "message": ""}), \\
     patch("vizgui.ui.dialogs.save_config", side_effect=AssertionError("local config saved")), \\
     patch("vizgui.ui.dialogs.save_appearance"), \\
     patch("vizgui.ui.dialogs.message", side_effect=lambda *a, **k: shown.append(a[2])):
    dlg = SetupDialog(server=remote)
    with patch("vizgui.ui.dialogs.confirm", side_effect=lambda *a: a[-1]()):
        dlg._new_server_pairing()
assert remote.client.token == "new-token", remote.client.token
assert dlg._pairing["pin"] == "654321"
assert len(shown) == 1 and "couldn't be saved" in shown[0], shown
assert dlg.b_srv_new.isEnabled()
'''
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_CONFIG_HOME=str(tmp_path))
    subprocess.run([sys.executable, "-c", script], check=True, env=env, timeout=60)
