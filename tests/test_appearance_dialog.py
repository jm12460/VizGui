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
    if action == "setup_get":
        return {"ok": True, "targets": [{"type": "cast", "name": "TV", "addr": "10.0.0.5"}],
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
     patch("vizgui.ui.dialogs.scan_cast_devices", return_value=[]), \\
     patch("vizgui.ui.dialogs.save_config", side_effect=AssertionError("local config saved")), \\
     patch("vizgui.ui.dialogs.save_appearance"):
    dlg = SetupDialog(server=remote)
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
