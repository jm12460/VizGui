"""Verify corrupt configuration produces a GUI error without data loss."""

import os
import subprocess
import sys


def test_corrupt_config_shows_dialog_and_preserves_file(tmp_path):
    config_path = tmp_path / "config.json"
    original = "{deliberately invalid JSON"
    config_path.write_text(original)

    script = """
from unittest.mock import patch
from vizgui import paths

with patch.object(paths, "CONFIG_PATH", CONFIG_FILE):
    from vizgui import app as app_module
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    # The error is now a dialog with a way forward (P2-10: open the folder,
    # or set the file aside and start fresh); the checks below are the same:
    # it explains the problem, is not modal, and leaving it keeps the file.
    original_dialog = app_module.config_error_dialog

    def show_error(exc, path):
        dialog = original_dialog(exc, path)
        text = dialog.informativeText()
        assert "invalid JSON" in text
        assert "left untouched" in text
        assert chr(10) * 2 in text
        assert chr(92) + "n" not in text
        assert dialog.icon() == QMessageBox.Critical

        def leave():
            assert not dialog.isModal()          # as shown by show_dialog
            dialog.escapeButton().click()        # Quit
        QTimer.singleShot(0, leave)
        return dialog

    with patch.object(app_module, "config_error_dialog", show_error):
        assert app_module.main() == 1
"""

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "CONFIG_FILE = " + repr(str(config_path)) + "\n" + script,
        ],
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen",
             "XDG_CONFIG_HOME": str(tmp_path / "config"),
             "XDG_CACHE_HOME": str(tmp_path / "cache")},
        capture_output=True,
        text=True,
        timeout=15,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert config_path.read_text() == original
