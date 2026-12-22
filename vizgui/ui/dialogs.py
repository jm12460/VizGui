"""Setup wizard and the Add-SMB-share dialog."""
import json
import os
import sys
from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QLabel, QPushButton, QVBoxLayout, QHBoxLayout,
                               QLineEdit, QCheckBox, QFormLayout, QListWidget,
                               QMessageBox, QDialogButtonBox, QTabWidget, QWidget, QComboBox, QInputDialog)

from ..qtpopups import (show_dialog, message, confirm, text_input, item_input,
                        directory_input, save_file_input, dismiss_dialogs)

from .. import config
from ..config import save_config
from ..sources import mount_smb_entry
from ..source_management import keep_smb_credentials
from .. import smb
from ..chromecast import discover as discover_cast_devices
from .. import airplay
from ..helpers import discovery_plan
from ..playback import TARGET_FACTORIES
from ..smartcast import sc_pair_start, sc_pair_finish
from ..net import local_ip, lan_cidr
from ..qtasync import run_async
from .. import platforms
from .. import devices, service, tvremote
from ..appearance import load as load_appearance, save as save_appearance


class FolderDialog(QDialog):
    """Name + folder path (with Browse…) for adding or editing a local source."""
    def __init__(self, parent=None, *, title="Add folder", name="", path="",
                 placeholder="/absolute/path"):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(560, 170)
        form = QFormLayout(self)
        self.name = QLineEdit(name); self.name.setPlaceholderText("(defaults to the folder name)")
        self.path = QLineEdit(path); self.path.setPlaceholderText(placeholder)
        form.addRow("Name:", self.name)
        row = QHBoxLayout(); row.addWidget(self.path, 1)
        browse = QPushButton("Browse…")
        browse.clicked.connect(lambda: directory_input(self, self.path.setText))
        row.addWidget(browse)
        form.addRow("Folder:", row)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        form.addRow(bb)

    def result_source(self):
        path = self.path.text().strip()
        if not path:
            return None
        name = self.name.text().strip() or os.path.basename(path.rstrip("/\\")) or path
        return {"kind": "local", "name": name, "path": path}


class SmbDialog(QDialog):
    """Collect SMB share details; result() returns a source config entry.
    With ``source`` (an existing entry or its public listing), pre-fills it for
    editing; a blank password then means "keep the saved one".

    ``allow_system``: offer "the login already saved on this computer"
    (default: where this OS supports it). The server's Sources dialog passes
    False: the share is mounted by the server, not by this computer."""
    _HINTS = {
        smb.AUTH_GUEST: "Connects without signing in. The server must allow guests.",
        smb.AUTH_SYSTEM: ("VizGui stores no password for this share. Windows signs in as "
                          "you, or with a login saved for this server in Credential "
                          "Manager."),
    }

    def __init__(self, parent=None, source=None, allow_system=None):
        super().__init__(parent)
        self.editing = source is not None
        self.setWindowTitle("Edit SMB share" if self.editing else "Add SMB share")
        form = QFormLayout(self)
        self.server = QLineEdit(); self.server.setPlaceholderText("nas.local or 192.168.1.50")
        self.share = QLineEdit(); self.share.setPlaceholderText("media")
        self.name = QLineEdit(); self.name.setPlaceholderText("(defaults to the share name)")
        self.auth = QComboBox()
        self.auth.addItem("User name and password", smb.AUTH_PASSWORD)
        self.auth.addItem("Guest (no sign-in)", smb.AUTH_GUEST)
        saved = {}
        if self.editing:
            saved = source.get("smb") if isinstance(source.get("smb"), dict) else source
        saved_system = (saved.get("auth") == smb.AUTH_SYSTEM
                        or source is not None and source.get("system_login") is True)
        if allow_system is None:
            allow_system = platforms.system_login_supported()
        if allow_system or saved_system:      # never hide how a share is set to sign in
            self.auth.addItem("The login already saved on this computer", smb.AUTH_SYSTEM)
        self.user = QLineEdit()
        self.domain = QLineEdit(); self.domain.setPlaceholderText("(usually blank)")
        self.password = QLineEdit(); self.password.setEchoMode(QLineEdit.Password)
        self.hint = QLabel(); self.hint.setObjectName("dim"); self.hint.setWordWrap(True)
        form.addRow("Server:", self.server)
        form.addRow("Share:", self.share)
        form.addRow("Name:", self.name)
        form.addRow("Sign in:", self.auth)
        form.addRow("Username:", self.user)
        form.addRow("Domain:", self.domain)
        form.addRow("Password:", self.password)
        form.addRow(self.hint)
        self.auth.currentIndexChanged.connect(lambda _: self._mode_changed())
        if self.editing:
            self.server.setText(saved.get("server", "")); self.share.setText(saved.get("share", ""))
            self.name.setText(source.get("name", ""))
            self.user.setText(saved.get("user", "")); self.domain.setText(saved.get("domain", ""))
            mode = (smb.AUTH_SYSTEM if saved_system
                    else smb.AUTH_GUEST if saved.get("guest") else smb.AUTH_PASSWORD)
            self.auth.setCurrentIndex(self.auth.findData(mode))
            # Saved credentials may be hidden (server listings never include
            # them): blank fields keep whatever is saved.
            for w in (self.user, self.domain, self.password):
                w.setPlaceholderText("(unchanged — type to replace)")
        self._mode_changed()
        self.error = QLabel(); self.error.setObjectName("error"); self.error.setWordWrap(True)
        self.error.setVisible(False)
        form.addRow(self.error)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept); bb.rejected.connect(self.reject)
        form.addRow(bb)

    def mode(self):
        return self.auth.currentData()

    def _mode_changed(self):
        login = self.mode() == smb.AUTH_PASSWORD
        for w in (self.user, self.domain, self.password):
            w.setEnabled(login)
        self.hint.setText(self._HINTS.get(self.mode(), ""))
        self.hint.setVisible(not login)

    def validation_error(self):
        """Why the entered share can't be used (names the field, never the
        value), or None. Blank server/share are left to the caller's
        "required" message; blank credentials while editing mean "keep"."""
        src = self.result_source()
        if not src:
            return None
        s = src["smb"]
        try:
            smb.validate_target(s["server"], s["share"])
            smb.validate_credentials(s["user"], s["domain"], s["password"])
        except smb.SmbInputError as exc:
            return str(exc)
        return None

    def accept(self):
        problem = self.validation_error()
        if problem:
            self.error.setText(problem)
            self.error.setVisible(True)
            return
        super().accept()

    def keeps_credentials(self):
        """Editing: blank username/domain/password fields keep the saved ones."""
        return self.editing and self.mode() == smb.AUTH_PASSWORD

    def result_source(self):
        server = self.server.text().strip().strip("/\\")
        share = self.share.text().strip().strip("/\\")
        # Normalize dashed IPs (e.g. from Synology QuickConnect URLs: 192-168-0-58 -> 192.168.0.58)
        import re
        m = re.search(r"(\d{1,3})-(\d{1,3})-(\d{1,3})-(\d{1,3})", server)
        if m:
            server = ".".join(m.groups())
        if not server or not share:
            return None
        try:                       # save the canonical form ([::1] -> ::1)
            server, share = smb.validate_target(server, share)
        except smb.SmbInputError:
            pass                   # accept() refuses it with the reason
        mode = self.mode()
        login = mode == smb.AUTH_PASSWORD
        entry = {"server": server, "share": share, "guest": mode == smb.AUTH_GUEST,
                 "user": self.user.text().strip() if login else "",
                 "domain": self.domain.text().strip() if login else "",
                 "password": self.password.text() if login else ""}
        if mode == smb.AUTH_SYSTEM:
            entry["auth"] = smb.AUTH_SYSTEM
        return {"name": self.name.text().strip() or share, "kind": "smb", "smb": entry}


class SetupDialog(QDialog):
    """Configure media sources and cast/playback targets, saved to config.json."""
    def __init__(self, parent=None, *, appearance_only=False, server=None):
        super().__init__(parent)
        self.finished.connect(lambda _: dismiss_dialogs(self))
        self.appearance_only = appearance_only
        # server: a RemoteController — targets/library live on the headless server
        # (sources have their own Sources dialog; phone pairing belongs to the server).
        self.server = server
        self._server_context = None
        self.win = parent
        self.setWindowTitle("VizGui Appearance" if appearance_only else "VizGui Setup")
        self.resize(560, 470)
        self.sources = deepcopy(config.CFG.get("sources", []))
        self.targets = [] if server else deepcopy(config.CFG.get("targets", []))
        self.web = dict(config.CFG.get("web", {"enabled": True, "port": 8950}))
        root = QVBoxLayout(self)
        self.setSizeGripEnabled(False)
        if self.appearance_only:
            # Leave room around the bottom-right XWayland window corner.
            root.setContentsMargins(12, 12, 30, 16)
        tabs = QTabWidget(); root.addWidget(tabs, 1)

        if not self.appearance_only:
            self._add_media_tabs(tabs)
        self._add_appearance_tab(tabs)

        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save); bb.rejected.connect(self.reject)
        self.b_save = bb.button(QDialogButtonBox.Save)
        if not appearance_only:
            b_diag = bb.addButton("Copy diagnostics…", QDialogButtonBox.HelpRole)
            b_diag.setToolTip("A troubleshooting report to paste into a bug report")
            b_diag.clicked.connect(self._show_diagnostics)
        if not appearance_only and server is None:
            self.b_test = bb.addButton("Test connection", QDialogButtonBox.HelpRole)
            self.b_test.setToolTip("Check that VizGui can reach each TV and open "
                                   "each media source (including unsaved changes)")
            self.b_test.clicked.connect(self._test_connection)
        root.addWidget(bb)
        # What Save would write, as first shown: closing without saving asks
        # first if anything changed (a found or paired TV included).
        self._baseline = None
        self._discard_confirmed = False
        self._unsaved_prompt = None
        if self.server is not None:
            self._load_server_setup()       # sets the baseline once loaded
        elif not self.appearance_only:
            self._refresh()
            self._baseline = self._edit_state()
            self._autoscan()
        else:
            self._baseline = self._edit_state()

    # ---- unsaved changes ----
    _STATE_WIDGETS = (("web_enabled", "isChecked"), ("web_port", "text"),
                      ("tmdb_key", "text"), ("srv_vlc", "isChecked"),
                      ("update_check", "isChecked"), ("new_interface", "isChecked"),
                      ("appearance_scale", "currentData"),
                      ("appearance_backend", "currentData"))

    def _edit_state(self):
        """Everything Save would write, as comparable text."""
        state = {"sources": self.sources, "targets": self.targets}
        for name, getter in self._STATE_WIDGETS:
            widget = getattr(self, name, None)
            if widget is not None:
                value = getattr(widget, getter)()
                state[name] = value.strip() if isinstance(value, str) else value
        return json.dumps(state, sort_keys=True, default=str)

    def select_tab(self, name):
        """Open on the tab with this label (e.g. "Sources"); no-op if absent."""
        if not name:
            return
        tabs = self.findChild(QTabWidget)
        for i in range(tabs.count() if tabs else 0):
            if tabs.tabText(i).replace("&", "") == name:
                tabs.setCurrentIndex(i)
                return

    def has_unsaved_changes(self):
        return self._baseline is not None and self._edit_state() != self._baseline

    def _unsaved_tvs(self):
        """Names of TVs found or paired since Setup opened, not yet saved."""
        before = json.loads(self._baseline)["targets"] if self._baseline else []
        return [t.get("name") or t.get("addr") or "TV" for t in self.targets
                if t.get("type") in ("cast", "airplay") and t not in before]

    def reject(self):
        """Cancel, Esc and the window's close button: ask before dropping
        unsaved changes (Save / Discard / keep editing)."""
        if self._discard_confirmed or not self.has_unsaved_changes():
            super().reject()
            return
        prompt = self._unsaved_prompt          # cleared when it's answered
        if prompt is not None:
            try:
                prompt.raise_()
                prompt.activateWindow()
                return
            except RuntimeError:                # already deleted: ask anew
                self._unsaved_prompt = None
        text = "Save your Setup changes before closing?"
        tvs = self._unsaved_tvs()
        if tvs:
            text += ("\n\nNot saved yet: " + ", ".join(tvs) + ". If you don't save, "
                     f"you'll have to scan for or pair {'it' if len(tvs) == 1 else 'them'} "
                     "again.")
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved changes")
        box.setIcon(QMessageBox.Warning)
        box.setTextFormat(Qt.PlainText)
        box.setText(text)
        box.setStandardButtons(QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        box.setDefaultButton(QMessageBox.Save)
        box.setEscapeButton(QMessageBox.Cancel)
        self._unsaved_prompt = box

        def chosen(_):
            self._unsaved_prompt = None
            clicked = box.clickedButton()
            button = box.standardButton(clicked) if clicked else QMessageBox.Cancel
            if button == QMessageBox.Save:
                self._save()                 # closes only if saving works
            elif button == QMessageBox.Discard:
                self._discard_confirmed = True
                QDialog.reject(self)

        show_dialog(box, chosen)

    def _test_connection(self):
        """Check the sources and targets as edited (saved or not), off the UI thread."""
        from .. import setupcheck
        sources, targets = deepcopy(self.sources), deepcopy(self.targets)
        self.b_test.setEnabled(False)
        self.b_test.setText("Testing…")

        def done(results):
            if getattr(self, "_popup_closed", False):
                return
            self.b_test.setEnabled(True)
            self.b_test.setText("Test connection")
            if not isinstance(results, list):
                message(self, "Test connection",
                        "The test couldn't run: " + str((results or {}).get("error", results)),
                        QMessageBox.Warning)
                return
            failed = any(r[0] == setupcheck.FAIL for r in results)
            message(self, "Test connection", setupcheck.summary(results),
                    QMessageBox.Warning if failed else QMessageBox.Information)

        run_async(lambda: setupcheck.run(sources, targets), done)

    def _show_diagnostics(self):
        """Collect the report off the UI thread (and the server's, when
        connected), show it for review, then copy."""
        connected = self.server is not None
        server = (self.server.snapshot or {}).get("server") if connected else None

        def work():
            from .. import diagnostics
            text = diagnostics.collect("connected desktop" if connected else "standalone")
            if connected:
                try:
                    result = self.server.client.manage_sources(server or {}, "diagnostics")
                except Exception as exc:
                    result = {"ok": False, "error": str(exc)}
                if result.get("ok") is True and isinstance(result.get("report"), str):
                    text += "\n\n# Server\n\n" + result["report"]
                else:
                    text += ("\n\n# Server\n\nServer report unavailable: "
                             + str(result.get("error", "unknown error")))
            return text

        def done(text):
            if getattr(self, "_popup_closed", False):
                return
            show_diagnostics_dialog(self, text if isinstance(text, str) else
                                    "Could not collect diagnostics.")

        run_async(work, done)

    def _add_media_tabs(self, tabs):
        """Build full Setup controls, never appearance-only controls."""
        if self.server is None:
            self._add_sources_tab(tabs)
        self._add_targets_tab(tabs)
        if self.server is None:
            self._add_web_tab(tabs)
        else:
            self._add_server_web_tab(tabs)
        self._add_library_tab(tabs)
        self._add_service_tab(tabs)

    def _add_sources_tab(self, tabs):
        # ---- Sources tab ----
        srcw = QWidget(); sv = QVBoxLayout(srcw)
        sv.addWidget(QLabel("Media sources (folders / NAS mounts)"))
        self.src_list = QListWidget(); sv.addWidget(self.src_list, 1)
        sb = QHBoxLayout()
        b_add = QPushButton("Add folder…"); b_add.clicked.connect(self._add_source)
        b_smb = QPushButton("Add NAS/SMB share…"); b_smb.clicked.connect(self._add_smb)
        b_eds = QPushButton("Edit…"); b_eds.clicked.connect(self._edit_source)
        b_rms = QPushButton("Remove"); b_rms.clicked.connect(self._rm_source)
        sb.addWidget(b_add); sb.addWidget(b_smb); sb.addWidget(b_eds); sb.addWidget(b_rms)
        sb.addStretch(1)
        sv.addLayout(sb)
        hint = QLabel("A folder is any local path or already-mounted drive. "
                      "Add NAS/SMB share connects to a NAS over the network (no mounting needed).")
        hint.setObjectName("status"); hint.setWordWrap(True); sv.addWidget(hint)
        tabs.addTab(srcw, "Sources")

    def _add_targets_tab(self, tabs):
        # ---- Cast & VLC tab ----
        tgtw = QWidget(); tv = QVBoxLayout(tgtw)
        tv.addWidget(QLabel("Cast / playback targets"))
        self.tgt_list = QListWidget(); tv.addWidget(self.tgt_list, 1)
        tb = QHBoxLayout()
        self.b_scan = QPushButton("Scan for Cast devices"); self.b_scan.clicked.connect(self._scan)
        self.b_airplay = QPushButton("Add AirPlay…"); self.b_airplay.clicked.connect(lambda: self._scan_airplay('auto'))
        b_pair = QPushButton("Pair TV remote…"); b_pair.clicked.connect(self._pair)
        b_pair.setToolTip("Lets the remote's power, input, arrow and volume keys control the "
                          "TV (Vizio, Google TV / Android TV, Samsung, LG)")
        b_vlc = QPushButton("Add local VLC"); b_vlc.clicked.connect(self._add_vlc)
        b_rmt = QPushButton("Remove"); b_rmt.clicked.connect(self._rm_target)
        for b in (self.b_scan, self.b_airplay, b_pair, b_vlc, b_rmt):
            tb.addWidget(b)
        tv.addLayout(tb)
        self.b_airplay_legacy = QPushButton("Add AirPlay 1 (compatibility)…")
        self.b_airplay_legacy.clicked.connect(lambda: self._scan_airplay('1'))
        tv.addWidget(self.b_airplay_legacy)
        self.tgt_status = QLabel(); self.tgt_status.setObjectName("status")
        self.tgt_status.setWordWrap(True); tv.addWidget(self.tgt_status)
        tabs.addTab(tgtw, "Playback targets")

    def _add_web_tab(self, tabs):
        # ---- Phone Remote tab ----
        webw = QWidget(); wv = QVBoxLayout(webw)
        self.web_enabled = QCheckBox("Enable — serves a remote page any phone on your Wi-Fi can open")
        self.web_enabled.setChecked(bool(self.web.get("enabled", True)))
        wv.addWidget(self.web_enabled)
        pr = QHBoxLayout()
        pr.addWidget(QLabel("Port:"))
        self.web_port = QLineEdit(str(self.web.get("port", 8950))); self.web_port.setMaximumWidth(90)
        pr.addWidget(self.web_port)
        self.web_url = QLabel(); self.web_url.setObjectName("dim")
        pr.addWidget(self.web_url, 1)
        wv.addLayout(pr)
        self.fwhint = QLabel()
        self.fwhint.setObjectName("status"); self.fwhint.setWordWrap(True); wv.addWidget(self.fwhint)
        self.web_cmd = QLineEdit(); self.web_cmd.setReadOnly(True); wv.addWidget(self.web_cmd)
        self.web_port.textChanged.connect(self._upd_web)
        self._upd_web()

        # pairing controls (operate on live config immediately)
        pairrow = QHBoxLayout()
        self.pin_lbl = QLabel()
        # fix the width (to the revealed text) so the eye button doesn't shift
        # when the PIN is shown/hidden mid-hold
        self.pin_lbl.setFixedWidth(self.pin_lbl.fontMetrics().horizontalAdvance("Pairing PIN:  000000") + 12)
        self.b_eye = QPushButton("👁"); self.b_eye.setFixedWidth(40)
        self.b_eye.setToolTip("Hold to reveal the PIN")
        self.b_eye.pressed.connect(lambda: self._refresh_pin(reveal=True))
        self.b_eye.released.connect(lambda: self._refresh_pin(reveal=False))
        b_qr = QPushButton("Pair phone (QR)…"); b_qr.clicked.connect(self._pair_qr)
        b_new = QPushButton("New PIN && QR"); b_new.clicked.connect(self._new_pairing)
        b_new.setToolTip("Fresh PIN and QR — un-pairs all currently paired phones")
        pairrow.addWidget(self.pin_lbl); pairrow.addWidget(self.b_eye); pairrow.addStretch(1)
        pairrow.addWidget(b_qr); pairrow.addWidget(b_new)
        wv.addLayout(pairrow)
        self._refresh_pin()
        self._add_devices_section(wv, remote=False)
        tabs.addTab(webw, "Phone Remote")

    def _add_server_web_tab(self, tabs):
        """Connected: the server owns phone pairing; show its PIN and QR."""
        self._pairing = None
        webw = QWidget(); wv = QVBoxLayout(webw)
        wv.addWidget(QLabel("Pair a phone with the VizGui server"))
        self.srv_url = QLabel("Loading…"); self.srv_url.setObjectName("dim")
        self.srv_url.setTextInteractionFlags(Qt.TextSelectableByMouse)
        wv.addWidget(self.srv_url)
        pairrow = QHBoxLayout()
        self.pin_lbl = QLabel()
        self.pin_lbl.setFixedWidth(self.pin_lbl.fontMetrics().horizontalAdvance("Pairing PIN:  000000") + 12)
        self.b_eye = QPushButton("👁"); self.b_eye.setFixedWidth(40)
        self.b_eye.setToolTip("Hold to reveal the PIN")
        # The PIN changes after each phone pairs: fetch it fresh while held.
        self.b_eye.pressed.connect(lambda: (self._refresh_server_pin(reveal=True),
                                            self._reload_server_pairing()))
        self.b_eye.released.connect(lambda: self._refresh_server_pin(reveal=False))
        self.b_srv_qr = QPushButton("Pair phone (QR)…")
        self.b_srv_qr.clicked.connect(lambda: self.win and self._pairing
                                      and self.win.show_pair_qr(self._pairing,
                                                                self._reload_server_pairing))
        self.b_srv_new = QPushButton("New PIN && QR")
        self.b_srv_new.setToolTip("Fresh PIN and QR — un-pairs all currently paired phones")
        self.b_srv_new.clicked.connect(self._new_server_pairing)
        pairrow.addWidget(self.pin_lbl); pairrow.addWidget(self.b_eye); pairrow.addStretch(1)
        pairrow.addWidget(self.b_srv_qr); pairrow.addWidget(self.b_srv_new)
        wv.addLayout(pairrow)
        hint = QLabel("The phone must be on the same network as the server. The port "
                      "and enable switch are server settings in config.json.")
        hint.setObjectName("status"); hint.setWordWrap(True); wv.addWidget(hint)
        self._add_devices_section(wv, remote=True)
        self._set_pairing(None)
        tabs.addTab(webw, "Phone Remote")

    def _add_devices_section(self, wv, remote):
        """Paired phones and computers, each with its own key; Remove signs
        one out without touching the others."""
        self._devices_remote = remote
        self._device_entries = []
        wv.addWidget(QLabel("Paired devices"))
        self.dev_list = QListWidget()
        self.dev_list.setMaximumHeight(130)
        self.dev_list.currentRowChanged.connect(self._device_buttons)
        wv.addWidget(self.dev_list)
        row = QHBoxLayout()
        note = QLabel("Phones paired before this list existed share one key; "
                      "New PIN & QR signs those out.")
        note.setObjectName("status"); note.setWordWrap(True)
        row.addWidget(note, 1)
        self.b_dev_remove = QPushButton("Remove")
        self.b_dev_remove.clicked.connect(self._remove_device)
        b_refresh = QPushButton("Refresh")
        b_refresh.clicked.connect(self._load_devices)
        row.addWidget(self.b_dev_remove); row.addWidget(b_refresh)
        wv.addLayout(row)
        if not remote:
            self._load_devices()        # connected: loaded once admin is confirmed
        else:
            self._show_devices({"ok": True, "devices": [], "loading": True})

    def _load_devices(self):
        if not hasattr(self, "dev_list"):
            return
        if self._devices_remote:
            self._server_call("devices_list", self._show_devices)
        else:
            self._show_devices({"ok": True, "devices": devices.listing()})

    def _show_devices(self, result):
        self.dev_list.clear()
        entries = result.get("devices") if result.get("ok") is True else None
        self._device_entries = entries if isinstance(entries, list) else []
        if entries is None:
            self.dev_list.addItem("Could not load paired devices: "
                                  + str(result.get("error", "invalid response")))
        elif result.get("loading"):
            self.dev_list.addItem("Loading…")
        elif not entries:
            self.dev_list.addItem("No devices paired yet")
        for entry in self._device_entries:
            icon = "💻" if entry.get("kind") == "desktop" else "📱"
            text = f"{icon}  {entry.get('name', 'Device')}"
            added = devices.ago(entry.get("added"))
            if added:
                text += f"  ·  added {added}"
            if entry.get("last_seen"):
                text += f"  ·  used {devices.ago(entry['last_seen'])}"
            self.dev_list.addItem(text)
        self._device_buttons()

    def _device_buttons(self, *_):
        row = self.dev_list.currentRow()
        self.b_dev_remove.setEnabled(0 <= row < len(self._device_entries))

    def _remove_device(self):
        row = self.dev_list.currentRow()
        if not 0 <= row < len(self._device_entries):
            return
        entry = self._device_entries[row]

        def remove():
            if self._devices_remote:
                self._server_call("device_remove", self._show_devices, id=entry.get("id"))
                return
            try:
                devices.remove(entry.get("id"))
            except OSError as exc:
                message(self, "Remove device", f"Could not save: {exc}", QMessageBox.Warning)
            self._load_devices()

        confirm(self, "Remove device",
                f"Sign out {entry.get('name', 'this device')}? It will need the PIN or "
                "QR code to pair again. Other devices stay paired.", remove)

    def _set_pairing(self, pairing):
        self._pairing = pairing
        for b in (self.b_eye, self.b_srv_qr, self.b_srv_new):
            b.setEnabled(pairing is not None)
        if pairing:
            self.srv_url.setText(f"Open  http://{pairing['host']}:{pairing['port']}  on the phone, "
                                 "or scan the QR.")
        self._refresh_server_pin()

    def _reload_server_pairing(self, callback=None):
        """Fetch the server's current PIN (it changes after each phone pairs)."""
        def loaded(result):
            if result.get("ok") is True and result.get("pin") and result.get("token"):
                self._set_pairing(result)
                if self.b_eye.isDown():
                    self._refresh_server_pin(reveal=True)
                if callback is not None:
                    callback(result)
        self._server_call("pairing_get", loaded)

    def _refresh_server_pin(self, reveal=False):
        pin = (self._pairing or {}).get("pin", "------") if reveal else "••••••"
        self.pin_lbl.setText(f"Pairing PIN:  {pin}")

    def _load_server_pairing(self):
        def loaded(result):
            if result.get("ok") is True and result.get("pin") and result.get("token"):
                self._set_pairing(result)
            else:
                self.srv_url.setText("Could not load pairing from the server: "
                                     + str(result.get("error", "invalid response")))
        self._server_call("pairing_get", loaded)

    def _new_server_pairing(self):
        def rotate():
            self.b_srv_new.setEnabled(False)

            def done(result):
                if not result.get("token") or not result.get("pin"):
                    self.b_srv_new.setEnabled(True)
                    message(self, "New PIN & QR", "The server did not create a new pairing:\n"
                            + str(result.get("error", "unknown error")), QMessageBox.Warning)
                    return
                if result.get("ok") is not True:
                    # Active on the server but not saved there: switch anyway
                    # (the old token no longer works), and say it won't last.
                    self.b_srv_new.setEnabled(True)
                    message(self, "New PIN & QR", str(result.get("error", "Not saved")),
                            QMessageBox.Warning)
                # This desktop authenticates with the same token: switch to it.
                self.server.client.token = result["token"]
                if self.win is not None:
                    dialog = getattr(self.win, "_pair_dialog", None)
                    if dialog is not None:
                        dialog.reject()
                self._set_pairing(result)
                self._load_devices()

            self._server_call("pairing_new", done)

        confirm(self, "New PIN & QR",
                "Generate a fresh PIN and QR?\n\nThis un-pairs every phone that's "
                "currently connected — they'll each need to scan or enter the new code "
                "again.", rotate)

    def _add_service_tab(self, tabs):
        """Install and control the background server (systemd user service)."""
        w = QWidget(); v = QVBoxLayout(w)
        v.addWidget(QLabel("Background server"))
        intro = QLabel(
            "Keeps casting with this window closed, starts when you log in, and "
            "serves the phone remote. After installing, reopen VizGui and choose "
            "Connect to Server to control it.")
        intro.setObjectName("dim"); intro.setWordWrap(True); v.addWidget(intro)
        self.svc_status = QLabel("Checking…"); self.svc_status.setWordWrap(True)
        v.addWidget(self.svc_status)
        row = QHBoxLayout()
        self.b_svc_install = QPushButton("Install and start")
        self.b_svc_install.clicked.connect(self._service_install)
        self.b_svc_restart = QPushButton("Restart")
        self.b_svc_restart.clicked.connect(lambda: self._service_control("restart"))
        self.b_svc_startstop = QPushButton("Stop")
        self.b_svc_startstop.clicked.connect(self._service_start_stop)
        self.b_svc_remove = QPushButton("Remove")
        self.b_svc_remove.clicked.connect(self._service_remove)
        for b in (self.b_svc_install, self.b_svc_restart, self.b_svc_startstop,
                  self.b_svc_remove):
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        self.srv_vlc = QCheckBox("Play VLC on the server machine")
        self.srv_vlc.setToolTip("Adds a VLC target that opens on the computer running the "
                                "server. Takes effect when the server restarts.")
        self.srv_vlc.setChecked((config.CFG.get("server") or {}).get("vlc") is True
                                if self.server is None else False)
        v.addWidget(self.srv_vlc)
        hint = QLabel("Restarting or stopping the server interrupts anything it is playing. "
                      "To keep it running without logging in, run "
                      "'loginctl enable-linger' once.")
        hint.setObjectName("status"); hint.setWordWrap(True); v.addWidget(hint)

        v.addWidget(QLabel("Other computers"))
        coderow = QHBoxLayout()
        self.admin_code_lbl = QLabel("Admin code:  checking…")
        self.b_admin_eye = QPushButton("👁"); self.b_admin_eye.setFixedWidth(40)
        self.b_admin_eye.setToolTip("Hold to reveal the admin code")
        self.b_admin_eye.pressed.connect(lambda: self._show_admin_code(True))
        self.b_admin_eye.released.connect(lambda: self._show_admin_code(False))
        self.b_admin_new = QPushButton("New code")
        self.b_admin_new.setToolTip("New admin code — other computers must enter it again")
        self.b_admin_new.clicked.connect(self._new_admin_code)
        coderow.addWidget(self.admin_code_lbl); coderow.addWidget(self.b_admin_eye)
        coderow.addStretch(1); coderow.addWidget(self.b_admin_new)
        v.addLayout(coderow)
        remoterow = QHBoxLayout()
        self.remote_lbl = QLabel(); self.remote_lbl.setObjectName("dim")
        self.b_remote_add = QPushButton("Connect to a server on another computer…")
        self.b_remote_add.clicked.connect(self._add_remote_server)
        self.b_remote_forget = QPushButton("Forget")
        self.b_remote_forget.clicked.connect(self._forget_remote_server)
        remoterow.addWidget(self.remote_lbl, 1); remoterow.addWidget(self.b_remote_add)
        remoterow.addWidget(self.b_remote_forget)
        v.addLayout(remoterow)
        other = QLabel("A desktop on another computer connects with the phone PIN, and "
                       "enters the admin code once to manage sources, TVs and pairing. "
                       "Phones can only control playback.")
        other.setObjectName("status"); other.setWordWrap(True); v.addWidget(other)
        v.addStretch(1)
        self._svc = None
        self._admin_code = None
        tabs.addTab(w, "Server")
        self._refresh_remote_row()
        remote = self.server is not None and not self.server.client.local
        if remote:
            self.svc_status.setText(f"This server runs on {self.server.client.host}; its "
                                    "background service is managed on that computer.")
            self._service_buttons(None)
            self.b_svc_install.setEnabled(False)
        elif service.supported():
            self._service_refresh()
        else:
            self.svc_status.setText("The background server needs Linux with systemd.")
            self._service_buttons(None)
        self._load_admin_code(remote)

    # ---- admin code (server machine only) and remote servers ----
    def _local_admin_call(self, action, callback):
        """Ask the server on this machine (connected or not) over its local socket."""
        if self.server is not None:
            self._server_call(action, callback)
            return

        def work():
            from ..server_client import ServerClient
            try:
                client = ServerClient()
                info = client.connection_status().get("server") or {}
                return client.manage_sources(info, action)
            except Exception as exc:
                return {"ok": False, "error": str(exc)}

        def done(result):
            if not getattr(self, "_popup_closed", False):
                callback(result if isinstance(result, dict) else {"ok": False})
        run_async(work, done)

    def _load_admin_code(self, remote=False):
        for b in (self.b_admin_eye, self.b_admin_new):
            b.setEnabled(False)
        if remote:
            self.admin_code_lbl.setText("Admin code: shown on the server machine")
            return

        def loaded(result):
            if result.get("ok") is True and result.get("code"):
                self._admin_code = result["code"]
                self._show_admin_code(False)
                for b in (self.b_admin_eye, self.b_admin_new):
                    b.setEnabled(True)
            else:
                self.admin_code_lbl.setText("Admin code: start the background server to see it")
        self._local_admin_call("admin_code_get", loaded)

    def _show_admin_code(self, reveal):
        code = self._admin_code if reveal and self._admin_code else "••••-••••"
        self.admin_code_lbl.setText(f"Admin code:  {code}")

    def _new_admin_code(self):
        def rotate():
            def done(result):
                if result.get("ok") is True and result.get("code"):
                    self._admin_code = result["code"]
                    self._show_admin_code(False)
                else:
                    message(self, "New admin code", "The server did not make a new code:\n"
                            + str(result.get("error", "unknown error")), QMessageBox.Warning)
            self._local_admin_call("admin_code_new", done)
        confirm(self, "New admin code",
                "Make a new admin code? Other computers that manage this server will "
                "need to enter the new code.", rotate)

    def _refresh_remote_row(self):
        saved = config.CFG.get("remote_server")
        host = saved.get("host") if isinstance(saved, dict) else None
        self.remote_lbl.setText(f"Saved server: {host}" if host else "")
        self.b_remote_forget.setVisible(bool(host))

    def _add_remote_server(self):
        from ..server_client import parse_address

        def got_address(text):
            try:
                host, port = parse_address(text)
            except ValueError as exc:
                message(self, "Connect to a server", str(exc), QMessageBox.Warning)
                return
            text_input(self, "Connect to a server",
                       f"Phone PIN for {host} (on the server machine: Setup → Phone Remote):",
                       lambda pin: self._pair_remote(host, port, pin))
        text_input(self, "Connect to a server",
                   "Address of the computer running the VizGui server (e.g. 192.168.1.20):",
                   got_address)

    def _pair_remote(self, host, port, pin):
        def work():
            from ..server_client import ServerClient, remember_remote
            client = ServerClient(host=host, port=port, token="")
            try:
                result = client.secure_pair("pin", pin)
                if result.get("ok") is not True:
                    from ..attempts import wait_text
                    return {"ok": False, "error": (
                        f"Too many wrong PINs. Try again in {wait_text(result.get('retry_after'))}, "
                        "or make a new PIN on the server." if result.get("locked")
                        else result.get("error") or "That PIN is not right.")}
                if client.status().get("ok") is not True:
                    return {"ok": False, "error": "The server did not accept the pairing."}
                remember_remote(client)
                return {"ok": True}
            except Exception as exc:
                return {"ok": False, "error": str(exc) or "Could not reach the server"}

        def done(result):
            if getattr(self, "_popup_closed", False):
                return
            if result.get("ok") is True:
                self._refresh_remote_row()
                message(self, "Connect to a server",
                        f"Paired with {host}. Reopen VizGui and choose Connect to Server. "
                        "Enter the admin code when you first change its settings.")
            else:
                message(self, "Connect to a server", result.get("error", "Could not pair."),
                        QMessageBox.Warning)
        run_async(work, done)

    def _forget_remote_server(self):
        def forget():
            from ..server_client import forget_remote
            try:
                forget_remote()
            except Exception as exc:
                message(self, "Forget server", str(exc), QMessageBox.Warning)
            self._refresh_remote_row()
        confirm(self, "Forget server", "Forget the saved server on another computer?", forget)

    def _service_buttons(self, st):
        installed = bool(st and st["installed"])
        self.b_svc_install.setEnabled(bool(st and st["supported"]))
        self.b_svc_install.setText(
            "Install and start" if not installed else
            "Reinstall" if st["managed"] else "Replace custom service…")
        for b in (self.b_svc_restart, self.b_svc_startstop, self.b_svc_remove):
            b.setEnabled(installed)
        self.b_svc_startstop.setText("Stop" if st and st["active"] == "active" else "Start")

    def _service_refresh(self, note=""):
        def shown(st):
            if getattr(self, "_popup_closed", False) or not isinstance(st, dict):
                return
            self._svc = st
            if not st["installed"]:
                text = "Not installed."
            else:
                state = {"active": "Running", "activating": "Starting…",
                         "failed": "Failed — check the server log"}.get(
                             st["active"], "Stopped")
                parts = [state]
                if st["enabled"]:
                    parts.append("starts when you log in")
                if not st["managed"]:
                    parts.append("custom service file")
                elif not st["current"]:
                    parts.append("this VizGui changed location or version — Reinstall")
                text = " · ".join(parts)
            self.svc_status.setText(text + (f"\n{note}" if note else ""))
            self._service_buttons(st)
        run_async(service.status, shown)

    def _service_run(self, fn, label):
        for b in (self.b_svc_install, self.b_svc_restart, self.b_svc_startstop,
                  self.b_svc_remove):
            b.setEnabled(False)
        self.svc_status.setText(label)

        def done(result):
            if getattr(self, "_popup_closed", False):
                return
            ok, msg = result if isinstance(result, tuple) else (False, str(result))
            self._service_refresh(msg if ok else f"⚠ {msg}")
        run_async(fn, done)

    def _service_install(self):
        if self.server is None:
            ok, reason = service.ready(config.CFG)
            if not ok:
                unsaved, _ = service.ready({"targets": self.targets,
                                            "web": {"enabled": self.web_enabled.isChecked()}})
                message(self, "Background server",
                        "Save your changes first, then install." if unsaved else reason)
                return
        st = self._svc or {}
        replace = st.get("installed") and not st.get("managed")

        def go():
            self._service_run(lambda: service.install(replace=bool(replace)),
                              "Installing the background server…")
        if replace:
            confirm(self, "Background server",
                    "Replace the existing custom service file with VizGui's own? "
                    "Drop-in overrides you added are kept.", go)
        elif st.get("active") == "active":
            confirm(self, "Background server",
                    "Reinstalling restarts the server and interrupts anything it is "
                    "playing. Continue?", go)
        else:
            go()

    def _service_control(self, action):
        def go():
            self._service_run(lambda: service.control(action),
                              "Restarting…" if action == "restart" else
                              "Stopping…" if action == "stop" else "Starting…")
        if action == "start":
            go()
        else:
            confirm(self, "Background server",
                    f"{action.capitalize()} the server? Anything it is playing will stop.", go)

    def _service_start_stop(self):
        active = (self._svc or {}).get("active") == "active"
        self._service_control("stop" if active else "start")

    def _service_remove(self):
        confirm(self, "Background server",
                "Stop the background server and remove it from your login? Your "
                "settings, library and history are kept.",
                lambda: self._service_run(service.uninstall, "Removing…"))

    def _add_library_tab(self, tabs):
        # ---- Library tab ----
        libw = QWidget(); lv = QVBoxLayout(libw)
        lv.addWidget(QLabel("Poster artwork"))
        self.tmdb_key = QLineEdit(str(config.CFG.get("library", {}).get("tmdb_key", "")))
        self.tmdb_key.setEchoMode(QLineEdit.Password)
        self.tmdb_key.setPlaceholderText("TMDB API key or read access token (optional)")
        lv.addWidget(self.tmdb_key)
        tmdb_hint = QLabel(
            "With a free key from themoviedb.org (Settings → API), the library shows "
            "official posters and names. Only show and movie titles are sent to TMDB. "
            "Without a key, images in each folder (poster.jpg, folder.jpg, cover.jpg) "
            "or a frame from the video are used.")
        tmdb_hint.setObjectName("status"); tmdb_hint.setWordWrap(True); lv.addWidget(tmdb_hint)
        lv.addStretch(1)
        tabs.addTab(libw, "Library")


    def _add_appearance_tab(self, tabs):
        """Build desktop-only appearance controls."""
        # ---- Appearance tab: desktop-only preferences ----
        appearance_widget = QWidget()
        appearance_form = QFormLayout(appearance_widget)

        scale, backend = load_appearance()
        self._initial_appearance = (scale, backend)

        self.appearance_scale = QComboBox()
        for label, value in (
            ("System default", "system"),
            ("100% — Normal", "1"),
            ("125% — Comfortable", "1.25"),
            ("150% — Large", "1.5"),
            ("175% — Extra large", "1.75"),
            ("200% — Maximum", "2"),
        ):
            self.appearance_scale.addItem(label, value)
        self.appearance_scale.setCurrentIndex(
            self.appearance_scale.findData(scale)
        )

        self.appearance_backend = QComboBox()
        for label, value in (
            ("Automatic", "auto"),
            ("Native Wayland", "wayland"),
            ("X11 / XWayland — compatibility", "xcb"),
        ):
            self.appearance_backend.addItem(label, value)
        self.appearance_backend.setCurrentIndex(
            self.appearance_backend.findData(backend)
        )

        appearance_form.addRow("Interface size:", self.appearance_scale)
        appearance_form.addRow("Display backend:", self.appearance_backend)
        from ..appearance import update_check_enabled
        self.update_check = QCheckBox("Tell me when a new version is out")
        self.update_check.setToolTip("Asks GitHub for the latest release once a day. "
                                     "Nothing about you or your setup is sent.")
        self.update_check.setChecked(update_check_enabled())
        appearance_form.addRow("Updates:", self.update_check)
        from ..appearance import interface
        self.new_interface = QCheckBox("Use the new interface (from the next start)")
        self.new_interface.setToolTip("The redesigned VizGui window. You can switch back in its "
                                      "Settings → Appearance.")
        self.new_interface.setChecked(interface() == "new")
        appearance_form.addRow("Interface:", self.new_interface)

        note = QLabel(
            "Changes take effect the next time you open the desktop GUI. "
            "On some Wayland systems, scaled popup menus may be misplaced. "
            "Try X11 / XWayland if that happens. "
            "Your headless server does not need to restart."
        )
        note.setWordWrap(True)
        appearance_form.addRow(note)

        self.appearance_restart_warning = QLabel(
            "⚠  Restart required — save your changes, then close and "
            "reopen the desktop GUI. Your headless server can stay running."
        )
        self.appearance_restart_warning.setWordWrap(True)
        self.appearance_restart_warning.setStyleSheet(
            "color: #e8bd65; font-weight: 600;"
        )
        appearance_form.addRow(self.appearance_restart_warning)

        self.appearance_scale.currentIndexChanged.connect(
            self._update_appearance_restart_warning
        )
        self.appearance_backend.currentIndexChanged.connect(
            self._update_appearance_restart_warning
        )
        self._update_appearance_restart_warning()

        tabs.addTab(appearance_widget, "Appearance")

    def showEvent(self, event):
        super().showEvent(event)

        # Some Qt styles enable a resize grip when the dialog is shown.
        # Setup and Appearance don't need this corner widget.
        self.setSizeGripEnabled(False)

    def _upd_web(self):
        port = (self.web_port.text().strip() or "8950")
        self.web_url.setText(f"→  http://{local_ip()}:{port}")
        try:
            secure = int(port) + 1          # the server's encrypted port for desktops
        except ValueError:
            secure = None
        cmd = platforms.firewall_allow_cmd(lan_cidr(), port, secure)
        if cmd:
            where = ("an Administrator terminal (right-click Terminal or Command "
                     "Prompt → Run as administrator)" if sys.platform == "win32"
                     else "a terminal")
            self.fwhint.setText("Your firewall blocks this by default. Run this once in "
                                f"{where} to allow only your home network (it also opens "
                                f"port {secure}, which other computers use to reach a "
                                "VizGui server; changes apply when you restart VizGui):")
            self.web_cmd.setText(cmd); self.web_cmd.show()
        else:
            self.fwhint.setText("No active firewall detected — your phone should reach this "
                                f"already. If you set one up later, allow TCP port {port} "
                                "from your home network.")
            self.web_cmd.clear(); self.web_cmd.hide()

    def _refresh_pin(self, reveal=False):
        pin = config.CFG.get("web", {}).get("pin", "------") if reveal else "••••••"
        self.pin_lbl.setText(f"Pairing PIN:  {pin}")

    def _new_pairing(self):
        if not self.win:
            return
        def regenerate():
            try:
                self.win.new_pairing()
            except (OSError, ValueError, TypeError):
                from ..engine import Engine
                message(self, "New PIN & QR", Engine.NEW_PAIRING_NOT_SAVED,
                        QMessageBox.Warning)
            self._refresh_pin()
            self._load_devices()

        confirm(self, "New PIN & QR",
                "Generate a fresh PIN and QR?\n\nThis un-pairs every phone that's "
                "currently connected — they'll each need to scan or enter the new code "
                "again.", regenerate)

    def _pair_qr(self):
        if self.win:
            self.win.show_pair_qr()

    def _refresh(self):
        if self.server is not None:
            self._refresh_targets()
            return
        self.src_list.clear()
        for s in self.sources:
            if s.get("kind") == "smb":
                sm = s.get("smb", {})
                self.src_list.addItem(f"{s.get('name','?')}   —   smb://{sm.get('server','')}/{sm.get('share','')}")
            else:
                self.src_list.addItem(f"{s.get('name','?')}   —   {s.get('path','')}")
        self._refresh_targets()

    def _refresh_targets(self):
        self.tgt_list.clear()
        for t in self.targets:
            kind = t.get("type", "?")
            if kind == "cast":
                paired = tvremote.paired_label(t)
                extra = f"   [TV remote: {paired}]" if paired else ""
                self.tgt_list.addItem(f"Cast:  {t.get('name','?')}  ({t.get('addr','')}){extra}")
            elif kind == "airplay":
                version = "AirPlay 1" if t.get('airplay_protocol') == '1' else 'AirPlay'
                self.tgt_list.addItem(f"{version}:  {t.get('name','?')}  ({t.get('addr','')})")
            elif kind == "vlc":
                self.tgt_list.addItem(f"VLC:  {t.get('name','this PC')}")
            else:
                label = {"dlna": "DLNA/UPnP"}.get(kind, kind.upper())
                availability = "" if kind in TARGET_FACTORIES else " (unavailable)"
                self.tgt_list.addItem(
                    f"{label}{availability}:  {t.get('name','?')}")

    def _add_source(self):
        def folder_selected(folder):
            default = os.path.basename(folder) or folder

            def named(name):
                self.sources.append({"name": name or default, "path": folder})
                self._refresh()

            text_input(self, "Source name", "Name:", named, text=default)

        directory_input(self, folder_selected)

    def _add_smb(self):
        dlg = SmbDialog(self)

        def accepted(result):
            if result != QDialog.Accepted:
                return
            src = dlg.result_source()
            if not src:
                message(self, "SMB", "Server and share are required.")
                return

            def save_share():
                self.sources.append(src)
                self._refresh()

            try:
                mount_smb_entry(src["smb"])
            except Exception as e:
                confirm(self, "SMB", f"Couldn't connect now:\n{e}\n\nSave the share anyway?",
                        save_share)
                return
            save_share()

        show_dialog(dlg, accepted)

    def _edit_source(self):
        i = self.src_list.currentRow()
        if not 0 <= i < len(self.sources):
            message(self, "Edit source", "Select a source first.")
            return
        old = self.sources[i]

        def replace(src):
            if 0 <= i < len(self.sources) and self.sources[i] is old:
                self.sources[i] = src
                self._refresh()
                self.src_list.setCurrentRow(i)

        if old.get("kind") == "smb":
            dlg = SmbDialog(self, source=old)

            def done(result):
                if result != QDialog.Accepted:
                    return
                src = dlg.result_source()
                if not src:
                    message(self, "SMB", "Server and share are required.")
                    return
                replace(keep_smb_credentials(src, old, dlg.keeps_credentials()))
        else:
            dlg = FolderDialog(self, title="Edit folder", name=old.get("name", ""),
                               path=old.get("path", ""))

            def done(result):
                if result != QDialog.Accepted:
                    return
                src = dlg.result_source()
                if not src or not os.path.isdir(os.path.expanduser(src["path"])):
                    message(self, "Edit folder", "Choose an existing folder.")
                    return
                replace({"name": src["name"], "path": os.path.expanduser(src["path"])})

        show_dialog(dlg, done)

    def _rm_source(self):
        i = self.src_list.currentRow()
        if 0 <= i < len(self.sources):
            del self.sources[i]; self._refresh()

    def _add_device(self, d):
        """Add a discovered Cast device if not already a target. -> added?"""
        if any(t.get("type") == "cast" and t.get("addr") == d["addr"] for t in self.targets):
            return False
        target = {"type": "cast", "name": d["name"], "addr": d["addr"],
                  "cast_port": d.get("cast_port", "8009")}
        if isinstance(d.get("uuid"), str) and d["uuid"]:
            target["uuid"] = d["uuid"]
        self.targets.append(target)
        return True

    def _autoscan(self):
        """Background discovery on open, so a first-run user sees their TV with no clicks."""
        self.tgt_status.setText("🔍 Looking for Cast devices on your network…")
        run_async(discover_cast_devices, self._autoscan_done)

    def _autoscan_done(self, devs):
        if getattr(self, "_popup_closed", False):
            return
        try:
            to_add, msg = discovery_plan(devs, self.targets)
            for d in to_add:
                self._add_device(d)
            if to_add:
                self._refresh()
            self.tgt_status.setText(msg)
        except RuntimeError:
            pass   # dialog closed mid-scan

    def _scan(self):
        self.b_scan.setEnabled(False)
        self.tgt_status.setText("🔍 Scanning…")
        run_async(discover_cast_devices, self._scan_done)

    def _set_airplay_enabled(self, enabled):
        self.b_airplay.setEnabled(enabled)
        if hasattr(self, 'b_airplay_legacy'):
            self.b_airplay_legacy.setEnabled(enabled)

    def _scan_airplay(self, mode='auto'):
        self._set_airplay_enabled(False)
        self.tgt_status.setText("Looking for AirPlay TVs…")
        run_async(airplay.discover, lambda result: self._airplay_scan_done(result, mode))

    def _airplay_scan_done(self, result, mode='auto'):
        if getattr(self, "_popup_closed", False):
            return
        self._set_airplay_enabled(True)
        if not isinstance(result, dict) or result.get("error"):
            self.tgt_status.setText((result or {}).get("error", "AirPlay scan failed."))
            return
        devices = result.get("devices", [])
        if not devices:
            self.tgt_status.setText("No AirPlay TVs found. Check the TV and network.")
            return
        names = [f"{d['name']}  ({d['address']})" for d in devices]
        item_input(self, "AirPlay TVs", "Pair with which TV?", names,
                   lambda choice: self._pair_airplay(devices[names.index(choice)], mode))

    def _pair_airplay(self, device, mode='auto'):
        if mode == '1' and device.get('video_v1') is False:
            self.tgt_status.setText("This TV does not advertise AirPlay 1 video. Use Add AirPlay instead.")
            return
        self._set_airplay_enabled(False)
        self.tgt_status.setText("Starting AirPlay pairing…")
        def begin():
            runner = airplay.LoopThread()
            async def setup():
                found = await airplay.find_device(device["address"], device["identifier"])
                session = await airplay.PairingSession.create(found, mode)
                try:
                    provides_pin = await session.begin()
                except BaseException:
                    await session.close()
                    raise
                return session, provides_pin
            try:
                try:
                    session, provides_pin = runner.call(setup())
                except Exception as first:
                    if not airplay.is_timeout(first) or getattr(self, "_popup_closed", False):
                        raise
                    # Some TVs wake during the first pairing request but only
                    # respond once awake. Retry once with a new pairing session.
                    session, provides_pin = runner.call(setup())
                return {"runner": runner, "session": session, "provides_pin": provides_pin}
            except Exception as exc:
                runner.close()
                return {"error": airplay.pairing_error(exc, "starting")}
        def started(result):
            if not isinstance(result, dict) or "runner" not in result:
                if not getattr(self, "_popup_closed", False):
                    self._set_airplay_enabled(True)
                    self.tgt_status.setText((result or {}).get("error", "Pairing failed."))
                return
            runner, session = result["runner"], result["session"]
            def cleanup():
                try:
                    runner.call(session.close(), timeout=5)
                finally:
                    runner.close()
            if getattr(self, "_popup_closed", False) or not result["provides_pin"]:
                run_async(cleanup)
                if not getattr(self, "_popup_closed", False):
                    self._set_airplay_enabled(True)
                    self.tgt_status.setText("This TV's pairing method is not supported yet.")
                return
            dialog = QInputDialog(self)
            dialog.setWindowTitle("AirPlay pairing")
            dialog.setLabelText("Enter the code shown on the TV:")
            def finished(result_code):
                if result_code != QDialog.Accepted:
                    run_async(cleanup)
                    if not getattr(self, "_popup_closed", False):
                        self._set_airplay_enabled(True)
                    return
                code = dialog.textValue()
                def finish():
                    try:
                        try:
                            return {"credentials": runner.call(session.finish(code))}
                        except Exception as exc:
                            return {"error": airplay.pairing_error(exc, "finishing")}
                    finally:
                        cleanup()
                def completed(reply):
                    if getattr(self, "_popup_closed", False):
                        return
                    self._set_airplay_enabled(True)
                    if not isinstance(reply, dict) or not reply.get("credentials"):
                        self.tgt_status.setText((reply or {}).get("error", "AirPlay pairing failed."))
                        return
                    self.targets = [t for t in self.targets if not (t.get("type") == "airplay" and t.get("identifier") == device["identifier"])]
                    target = {"type": "airplay", "name": device["name"],
                              "addr": device["address"], "identifier": device["identifier"],
                              "airplay_credentials": reply["credentials"]}
                    if mode != 'auto':
                        target["airplay_protocol"] = mode
                    self.targets.append(target)
                    self._refresh()
                    self.tgt_status.setText("Paired. Save Setup to keep this TV.")
                run_async(finish, completed)
            dialog.finished.connect(finished)
            show_dialog(dialog)
        run_async(begin, started)

    def _scan_done(self, scan):
        if getattr(self, "_popup_closed", False):
            return
        try:
            self.b_scan.setEnabled(True)
            devs = scan.get("devices") if isinstance(scan, dict) else scan
            devs = devs if isinstance(devs, list) else []
            if not devs:
                # Says why: not installed, timed out, failed, or nothing found.
                self.tgt_status.setText(discovery_plan(scan, [])[1])
                return
            names = [f"{d['name']}  ({d['addr']})" for d in devs]
            def selected(choice):
                d = devs[names.index(choice)]
                added = self._add_device(d)
                self._refresh()
                self.tgt_status.setText(f"Added {d['name']}." if added
                                       else f"{d['name']} is already in your targets.")

            item_input(self, "Cast devices", "Add which device?", names, selected)
        except RuntimeError:
            pass   # dialog closed mid-scan

    PAIR_VIZIO = "Vizio SmartCast"
    PAIR_FORGET = "Remove the paired TV remote"

    def _pair(self):
        """Pair the selected Cast target's TV so the remote keys control it."""
        i = self.tgt_list.currentRow()
        if not (0 <= i < len(self.targets)) or self.targets[i].get("type") != "cast":
            message(self, "Pair TV remote",
                    "Select the Cast target you play to on this TV first.")
            return
        target = self.targets[i]
        choices = [self.PAIR_VIZIO] + list(tvremote.BRANDS.values())
        if tvremote.paired_label(target):
            choices.append(self.PAIR_FORGET)

        def chosen(choice):
            if not any(t is target for t in self.targets):
                return
            if choice == self.PAIR_FORGET:
                self.targets[self.targets.index(target)] = tvremote.without_tv(target)
                self._refresh()
                return
            if choice == self.PAIR_VIZIO:
                self._pair_vizio(target)
                return
            brand = next(k for k, v in tvremote.BRANDS.items() if v == choice)
            self._pair_brand(target, brand)

        item_input(self, "Pair TV remote", "What kind of TV is it?", choices, chosen)

    def _pair_brand(self, target, brand):
        """Google TV / Samsung / LG: ask the TV's address, then pair."""
        if brand == "androidtv":
            from ..tvremote import androidtv
            if not androidtv.available():
                message(self, "Pair TV remote", androidtv.INSTALL_HINT, QMessageBox.Warning)
                return
            hint = ("Address of the Google TV / Android TV. For a TV with Google TV built "
                    "in, that's the Cast address below.")
        else:
            hint = (f"Address of the {tvremote.BRANDS[brand]} TV itself. If you cast to a "
                    "Chromecast plugged into it, this is the TV's address, not the "
                    "Chromecast's (see the TV's network settings).")
        text_input(self, "Pair TV remote", hint,
                   lambda host: host.strip() and self._pair_brand_at(target, brand, host.strip()),
                   text=target.get("tv_host") or target.get("addr", ""))

    def _pair_brand_at(self, target, brand, host):
        def save(fields):
            if not any(t is target for t in self.targets):
                return
            clean = tvremote.without_tv(target)
            clean.update(fields)
            self.targets[self.targets.index(target)] = clean
            self.tgt_status.setText(f"Paired — the remote keys now control the "
                                    f"{tvremote.BRANDS[brand]} TV. Save to keep it.")
            self._refresh()

        def failed(error):
            self.tgt_status.setText("")
            message(self, "Pair TV remote", f"Pairing didn't work: {error}", QMessageBox.Warning)

        if brand == "androidtv":
            from ..tvremote import androidtv
            self.tgt_status.setText("Connecting to the TV…")

            def begin():
                session = androidtv.PairingSession(host)
                session.start()
                return session

            def started(result):
                if isinstance(result, Exception):
                    failed(result)
                    return
                self.tgt_status.setText("Enter the code shown on the TV.")

                def code_entered(code):
                    run_async(lambda: _attempt(lambda: result.finish(code)),
                              lambda r: failed(r) if isinstance(r, Exception) else save(r))
                text_input(self, "Pair TV remote", "Enter the code shown on the TV:",
                           code_entered)
            run_async(lambda: _attempt(begin), started)
            return

        from ..tvremote import lg, samsung
        module = samsung if brand == "samsung" else lg

        def start():
            self.tgt_status.setText("Waiting for you to allow VizGui on the TV…")
            run_async(lambda: _attempt(lambda: module.pair(host)),
                      lambda r: failed(r) if isinstance(r, Exception) else save(r))

        confirm(self, "Pair TV remote",
                "Make sure the TV is on. After you click OK, the TV asks whether to allow "
                "VizGui — choose Allow with the TV's own remote.", start)

    def _pair_vizio(self, target):
        def port_selected(port):
            if not any(t is target for t in self.targets):
                return
            try:
                req_token, challenge = sc_pair_start(target["addr"], port)
            except Exception as e:
                message(self, "Pair", "Could not start pairing (is it a SmartCast TV?):\n"
                        + str(e), QMessageBox.Warning)
                return

            def code_selected(code):
                if not code or not any(t is target for t in self.targets):
                    return
                try:
                    token = sc_pair_finish(target["addr"], port, req_token, code, challenge)
                except Exception as e:
                    message(self, "Pair", "Pairing failed:\n" + str(e), QMessageBox.Warning)
                    return
                for key in tvremote.TV_FIELDS:
                    target.pop(key, None)        # replaces another brand's pairing
                target["smartcast_host"] = f"{target['addr']}:{port}"
                target["auth_token"] = token
                message(self, "Pair", "Paired — remote control enabled for this TV.")
                self._refresh()

            text_input(self, "Pairing code", "Enter the code shown on the TV:", code_selected)

        text_input(self, "SmartCast port", "SmartCast API port:", port_selected, text="7345")

    def _add_vlc(self):
        if not any(x.get("type") == "vlc" for x in self.targets):
            self.targets.append({"type": "vlc", "name": "VLC (this PC)"})
        self._refresh()

    def _rm_target(self):
        i = self.tgt_list.currentRow()
        if 0 <= i < len(self.targets):
            del self.targets[i]; self._refresh()

    def _save(self):
        if self.appearance_only:
            self._save_appearance()
            return
        if self.server is not None:
            self._save_server_setup()
            return

        try:
            port = int(self.web_port.text())
        except ValueError:
            port = 8950
        # Mutate the live config so the web token/PIN, auto_next and anything else
        # survive — this dialog only owns sources, targets, and web enable/port.
        config.CFG["sources"] = self.sources
        config.CFG["targets"] = self.targets
        web = config.CFG.setdefault("web", {"enabled": True, "port": 8950})
        web["enabled"] = self.web_enabled.isChecked()
        web["port"] = port
        lib = config.CFG.setdefault("library", {})
        new_key = self.tmdb_key.text().strip()
        key_changed = new_key != lib.get("tmdb_key", "")
        lib["tmdb_key"] = new_key
        if self.srv_vlc.isChecked() or "server" in config.CFG:
            server_cfg = config.CFG.setdefault("server", {})
            server_cfg["vlc"] = self.srv_vlc.isChecked()
        try:
            save_config(config.CFG)
            if key_changed:
                from .. import artwork
                artwork.forget_misses()
        except Exception as e:
            message(self, "Save", "Could not save config:\n" + str(e), QMessageBox.Warning)
            return
        self._save_appearance()

    # ---- connected mode: targets + library live on the server ----
    def _server_call(self, action, callback, server=None, **payload):
        server = server or (self.server.snapshot or {}).get("server") or {}

        def work():
            try:
                return self.server.client.manage_sources(server, action, **payload)
            except Exception as exc:
                return {"ok": False, "error": str(exc) or "Server setup is unavailable"}

        def done(result):
            if not getattr(self, "_popup_closed", False):
                callback(result if isinstance(result, dict) else {"ok": False})

        run_async(work, done)

    def _load_server_setup(self):
        self.b_save.setEnabled(False)
        from .admin_pairing import ensure_admin
        ensure_admin(self, self.server.client, self._load_server_setup_now,
                     lambda: self.tgt_status.setText(
                         "Enter the server's admin code to change its settings."))

    def _load_server_setup_now(self):
        self.tgt_status.setText("Loading the server's playback targets…")

        def loaded(result):
            if result.get("ok") is not True or not isinstance(result.get("targets"), list):
                self.tgt_status.setText(
                    "Could not load the server's settings: "
                    + str(result.get("error", "invalid response")))
                return
            self._server_context = (result.get("server"), result.get("revision"))
            self.targets = result["targets"]
            self.tmdb_key.setText(str(result.get("tmdb_key", "")))
            self.srv_vlc.setChecked(result.get("server_vlc") is True)
            self.b_save.setEnabled(True)
            self._refresh()
            self._baseline = self._edit_state()
            self._autoscan()

        self._server_call("setup_get", loaded)
        self._load_server_pairing()
        self._load_devices()

    def _save_server_setup(self):
        if self._server_context is None:
            return
        server, revision = self._server_context
        self.b_save.setEnabled(False)
        self.tgt_status.setText("Saving to the server…")

        def saved(result):
            self.b_save.setEnabled(True)
            if result.get("ok") is not True:
                message(self, "Save", "The server did not save the changes:\n"
                        + str(result.get("error", "unknown error")), QMessageBox.Warning)
                return
            self.server.refresh()
            self._save_appearance()

        self._server_call("setup_save", saved, server=server, revision=revision,
                          targets=self.targets, tmdb_key=self.tmdb_key.text().strip(),
                          server_vlc=self.srv_vlc.isChecked())

    def _update_appearance_restart_warning(self, *_):
        current = (
            self.appearance_scale.currentData(),
            self.appearance_backend.currentData(),
        )
        self.appearance_restart_warning.setVisible(
            current != self._initial_appearance
        )

    def _save_appearance(self):
        new_appearance = (
            self.appearance_scale.currentData(),
            self.appearance_backend.currentData(),
        )
        try:
            save_appearance(*new_appearance)
            from ..appearance import set_interface, set_update_check
            set_update_check(self.update_check.isChecked())
            set_interface("new" if self.new_interface.isChecked() else "classic")
        except Exception as e:
            message(
                self, "Appearance",
                "Could not save appearance settings:\n" + str(e), QMessageBox.Warning
            )
            return

        self.accept()


def show_diagnostics_dialog(parent, text):
    """Show the report for review, with Copy."""
    from PySide6.QtGui import QFontDatabase, QGuiApplication
    from PySide6.QtWidgets import QPlainTextEdit
    dlg = QDialog(parent)
    dlg.setWindowTitle("Diagnostics")
    dlg.resize(720, 560)
    lay = QVBoxLayout(dlg)
    note = QLabel("Passwords, keys, PINs, your user and computer names and public IP "
                  "addresses are removed. File names from the log are included — "
                  "review before sharing.")
    note.setWordWrap(True)
    lay.addWidget(note)
    view = QPlainTextEdit(text)
    view.setReadOnly(True)
    view.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
    lay.addWidget(view)
    bb = QDialogButtonBox(QDialogButtonBox.Close)
    b_copy = bb.addButton("Copy", QDialogButtonBox.ActionRole)
    b_save = bb.addButton("Save…", QDialogButtonBox.ActionRole)
    b_save.setToolTip("Save the report as a text file, to attach or move to another computer")
    b_logs = bb.addButton("Open logs folder", QDialogButtonBox.ActionRole)
    b_logs.setToolTip("The full logs on this computer")

    def copy():
        QGuiApplication.clipboard().setText(view.toPlainText())
        b_copy.setText("Copied ✓")

    def save():
        from .. import diagnostics

        def write(path):
            try:
                diagnostics.save_report(view.toPlainText(), path)
            except OSError as exc:
                message(dlg, "Diagnostics", f"Could not save the report: {exc}",
                        QMessageBox.Warning)
                return
            b_save.setText("Saved ✓")
        save_file_input(dlg, "Save diagnostics", diagnostics.default_report_name(), write)

    b_copy.clicked.connect(copy)
    b_save.clicked.connect(save)
    b_logs.clicked.connect(lambda: open_logs_folder(dlg))
    bb.rejected.connect(dlg.reject)
    lay.addWidget(bb)
    show_dialog(dlg)
    return dlg


def open_logs_folder(parent=None):
    """Open the log folder in the file manager; say where it is if that fails."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices
    from ..paths import LOG_DIR
    os.makedirs(LOG_DIR, exist_ok=True)
    if not QDesktopServices.openUrl(QUrl.fromLocalFile(LOG_DIR)):
        message(parent, "Logs", f"The logs are in:\n{LOG_DIR}")
        return False
    return True


def _attempt(fn):
    """Run ``fn`` for run_async, handing back an exception instead of raising."""
    try:
        return fn()
    except Exception as exc:          # shown to the user as the reason
        return exc
