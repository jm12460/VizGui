"""The main window: ties media browsing, casting, transport, polling, the phone
remote, and status together."""
import os
from PySide6.QtCore import Qt, QTimer, QDir, QModelIndex, QObject, QSize, Signal
from PySide6.QtGui import QPixmap, QImage, QPainter, QColor
from PySide6.QtWidgets import (
    QWidget, QMainWindow, QLabel, QPushButton, QVBoxLayout, QHBoxLayout, QFrame, QTreeView, QSplitter, QFileSystemModel, QProgressBar, QComboBox,
    QDialog, QDialogButtonBox, QMessageBox, QCheckBox, QListWidget, QListWidgetItem, QMenu,
    QLineEdit, QStackedWidget, QApplication,
)

from .. import config
from .. import platforms
from .. import health
from .. import history
from .. import profiles
from .. import server_handoff
from ..config import load_config
from ..paths import VIDEO_GLOBS, log
from ..sources import source_path
from ..net import local_ip
from ..helpers import fmt_time
from ..qtasync import run_async
from ..webremote import start_web_server, web_search
from ..qtpopups import show_dialog, message, confirm, popup_menu, dismiss_dialogs
from .webbridge import WebBridge
from ..engine import Engine
from .remote import RemotePanel
from .remote_tree import RemoteMediaTree
from .library import LibraryView, LocalProvider, ServerProvider
from .icons import ThemedIconProvider
from .dialogs import SetupDialog


def qr_pixmap(data, box=8, border=3):
    """Render ``data`` as a QR QPixmap via the pure-Python ``qrcode`` lib (no
    external binary, no PIL — the module matrix is painted with QPainter).
    Returns None if qrcode isn't importable, so the UI can fall back to the PIN."""
    try:
        import qrcode
    except Exception:
        return None
    qr = qrcode.QRCode(border=border, box_size=1,
                       error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(data)
    qr.make(fit=True)
    matrix = qr.get_matrix()                 # list[list[bool]], includes the border
    size = len(matrix) * box
    img = QImage(size, size, QImage.Format_RGB32)
    img.fill(QColor("white"))
    painter = QPainter(img)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("black"))
    for y, row in enumerate(matrix):
        for x, on in enumerate(row):
            if on:
                painter.drawRect(x * box, y * box, box, box)
    painter.end()
    return QPixmap.fromImage(img)


UPDATE_CHECK_DELAY_MS = 8000     # after startup settles
HANDOFF_POLL_MS = 3000   # check for a VizGui server waiting for our port

class _HistoryNotice(QObject):
    """Carries 'history was set aside' from whichever thread found it to the
    window (a queued signal), so the user hears about it, not just the log."""
    damaged = Signal(str)


class _HideWhenEmpty(QLabel):
    """A status line that takes no space while it has nothing to say."""

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self.setVisible(bool(text))

    def setText(self, text):
        super().setText(text)
        self.setVisible(bool(text))


class MainWindow(QMainWindow):
    def __init__(self, remote_controller=None, playback_role="owner",
                 observer_client=None):
        super().__init__()
        self.remote_controller = remote_controller
        self.connected_mode = remote_controller is not None
        self.observer_controller = None
        self._observer_snapshot = None
        self._observer_online = False
        self.setWindowTitle("VizGui")
        self.resize(980, 640)
        # All playback control + state lives in the Qt-free Engine; this window is a
        # view that drives it (timers, button clicks) and renders its state via the
        # on_change hook, so a headless server can reuse the same engine.
        self.engine = None if self.connected_mode else Engine(
            run_async=run_async, on_change=self._render,
            on_status=self._status, playback_role=playback_role)

        root = QWidget(); self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(14)

        # ---- left: remote + TV status ----
        left = QVBoxLayout()
        left.setSpacing(12)
        self.remote = RemotePanel(self)
        rrow = QHBoxLayout(); rrow.addStretch(1); rrow.addWidget(self.remote); rrow.addStretch(1)
        left.addLayout(rrow)
        tvrow = QHBoxLayout()
        self.tv_status = QLabel("TV: …"); self.tv_status.setObjectName("tvpill")
        self.tv_status.setAlignment(Qt.AlignCenter)
        tvrow.addStretch(1); tvrow.addWidget(self.tv_status); tvrow.addStretch(1)
        left.addLayout(tvrow)
        left.addStretch(1)
        lw = QWidget(); lw.setLayout(left); lw.setFixedWidth(252)
        outer.addWidget(lw)

        # ---- right: media browser (top) + now playing (bottom) ----
        split = QSplitter(Qt.Vertical)

        browser = QFrame(); browser.setObjectName("card")
        bl = QVBoxLayout(browser)
        hdr = QHBoxLayout()
        t = QLabel("Media"); t.setObjectName("title")
        self.source_box = QComboBox()
        for s in config.CFG.get("sources", []):
            tag = "  (SMB)" if s.get("kind") == "smb" else ""
            self.source_box.addItem((s.get("name") or s.get("path", "?")) + tag, s)
        self.source_box.currentIndexChanged.connect(self._source_changed)
        # long source names elide instead of widening the window
        self.source_box.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.source_box.setMinimumContentsLength(6)
        self.source_box.setToolTip("Media source to browse")
        self.b_continue = QPushButton("▶ Recent")   # short: the header must fit 960 px
        self.b_continue.setToolTip("Recent watching: resume something you were watching")
        self.b_continue.setAccessibleName("Recent watching")
        self.b_continue.clicked.connect(self.show_continue)
        self.b_setup = QPushButton("⚙ Setup"); self.b_setup.clicked.connect(self.open_setup)
        self.b_sources = QPushButton("Sources", browser)
        self.b_sources.setVisible(self.connected_mode)
        self.b_sources.clicked.connect(self.open_server_sources)
        self.b_view_library = QPushButton("▦ Library"); self.b_view_library.setCheckable(True)
        self.b_view_files = QPushButton("≣ Files"); self.b_view_files.setCheckable(True)
        self.b_view_library.clicked.connect(lambda: self._set_media_view("library"))
        self.b_view_files.clicked.connect(lambda: self._set_media_view("files"))
        self.source_label = QLabel("Source:")
        hdr.addWidget(t); hdr.addWidget(self.b_view_library); hdr.addWidget(self.b_view_files)
        hdr.addStretch(1)
        hdr.addWidget(self.source_label); hdr.addWidget(self.source_box)
        hdr.addWidget(self.b_continue)
        hdr.addWidget(self.b_sources)
        self.b_update = QPushButton()
        self.b_update.setVisible(False)
        self.b_update.clicked.connect(self._show_update)
        self._update_info = None
        hdr.addWidget(self.b_update)
        hdr.addWidget(self.b_setup)
        bl.addLayout(hdr)
        files_page = QWidget(); fl = QVBoxLayout(files_page); fl.setContentsMargins(0, 0, 0, 0)
        # search bar: recursive video-name search within the current source
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText("Search videos in this source…")
        self.search_box.setClearButtonEnabled(True)
        self.search_box.textChanged.connect(self._on_search_text)
        self.search_box.returnPressed.connect(self._run_search)
        fl.addWidget(self.search_box)
        self._search_timer = QTimer(self)      # debounce typing
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(300)
        self._search_timer.timeout.connect(self._run_search)
        self._search_seq = 0                   # drop out-of-order async results

        # Parented so Qt deletes it (and its inotify watcher) on the GUI thread
        # with the window; left to Python, garbage collection could free it on
        # a worker thread and leave the event loop with a dangling notifier.
        self.model = QFileSystemModel(self)
        self.model.setNameFilters(VIDEO_GLOBS)
        self.model.setNameFilterDisables(False)
        self.model.setFilter(QDir.AllDirs | QDir.Files | QDir.NoDotAndDotDot)
        self._icon_provider = ThemedIconProvider()   # flat folder/video glyphs
        self.model.setIconProvider(self._icon_provider)
        self.tree = QTreeView()
        self.tree.setModel(self.model)
        for col in (1, 2, 3):
            self.tree.hideColumn(col)
        self.tree.setHeaderHidden(True)
        self.tree.setIconSize(QSize(18, 18))
        self.tree.setIndentation(16)
        self.tree.setAnimated(True)              # smooth expand/collapse
        self.tree.setUniformRowHeights(True)     # consistent rows + faster
        self.tree.setExpandsOnDoubleClick(False)  # folders toggle on a single click
        self.tree.clicked.connect(self._on_tree_click)
        self.tree.doubleClicked.connect(self.on_double)
        # flat search-results list, shown in place of the tree while searching
        self.results = QListWidget()
        self.results.setIconSize(QSize(18, 18))
        self.results.setSpacing(1)
        self.results.itemActivated.connect(self._result_activated)
        self.results.itemDoubleClicked.connect(self._result_activated)
        self.browse_stack = QStackedWidget()
        self.browse_stack.addWidget(self.tree)        # index 0: folder tree
        self.browse_stack.addWidget(self.results)     # index 1: search results
        self.remote_tree = None
        if self.connected_mode:
            self.remote_tree = RemoteMediaTree(
                self.remote_controller.client, self)
            self.remote_tree.play_requested.connect(self._play)
            self.remote_tree.error_occurred.connect(self._status)
            self.browse_stack.addWidget(self.remote_tree)
        fl.addWidget(self.browse_stack)
        self.library = LibraryView(
            ServerProvider(self.remote_controller.client,
                           lambda: (self.remote_controller.snapshot or {}).get("server"))
            if self.connected_mode
            else LocalProvider(), self,
            add_label="Manage server sources…" if self.connected_mode
            else "Add a media folder…")
        self.library.play_requested.connect(self._library_play)
        self.library.add_media.connect(
            self.open_server_sources if self.connected_mode
            else lambda: self.open_setup(tab="Sources"))
        self.media_stack = QStackedWidget()
        self.media_stack.addWidget(self.library)
        self.media_stack.addWidget(files_page)
        bl.addWidget(self.media_stack)
        self._library_timer = QTimer(self)        # keep progress fresh while visible
        self._library_timer.setInterval(60000)
        self._library_timer.timeout.connect(self._refresh_library_progress)
        self._library_timer.start()
        self._set_media_view(config.CFG.get("library", {}).get("view", "library"), save=False)
        if not self.connected_mode:
            self._source_changed(self.source_box.currentIndex())
        row = QHBoxLayout()
        self.b_cast = QPushButton("Cast selected"); self.b_cast.setProperty("class", "accent")
        self.b_cast.clicked.connect(self.cast_selected)
        self.target_box = QComboBox()
        # Size to the names it holds, not to the list it had when first shown:
        # in connected mode the targets arrive later from the server, and the
        # default policy left "VLC (this PC)" cut off. Capped so a long TV name
        # can't push the window past a small screen; Qt elides past the cap.
        self.target_box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.target_box.setMaximumWidth(self.target_box.fontMetrics().averageCharWidth() * 34)
        if not self.connected_mode:
            self._reload_targets()
        # Point the engine at the configured selection (so a VLC-only setup doesn't
        # leave 'cast' active and poll go-chromecast with no device), then mirror it.
        if not self.connected_mode:
            self.engine.init_target()
            self.target_box.setCurrentIndex(self.engine.target_index)
        self.target_box.currentIndexChanged.connect(self._target_changed)
        self.target_box.setAccessibleName("Play on")
        self.source_box.setAccessibleName("Media source")
        row.addWidget(self.b_cast)
        arrow = QLabel("→"); arrow.setAccessibleName("plays on")
        row.addWidget(arrow)
        row.addWidget(self.target_box)
        row.addStretch(1)
        bl.addLayout(row)
        split.addWidget(browser)

        now = QFrame(); now.setObjectName("card")
        nl = QVBoxLayout(now); nl.setSpacing(10)
        nhdr = QHBoxLayout()
        nt = QLabel("NOW PLAYING"); nt.setObjectName("title")
        self.np_badge = QLabel("● LIVE"); self.np_badge.setObjectName("badge"); self.np_badge.hide()
        self.b_subs = QPushButton("Subtitles ▾"); self.b_subs.hide()
        self.b_subs.clicked.connect(self._subs_menu)
        self.b_audio = QPushButton("Audio ▾"); self.b_audio.hide()
        self.b_audio.clicked.connect(self._audio_menu)
        self.b_chapters = QPushButton("Chapters ▾"); self.b_chapters.hide()
        self.b_chapters.clicked.connect(self._chapters_menu)
        self.autonext_cb = QCheckBox("Auto-play next")
        self.autonext_cb.setChecked(
            False if self.connected_mode else self.engine.auto_next)
        self.autonext_cb.toggled.connect(self._set_autonext)
        nhdr.addWidget(nt); nhdr.addStretch(1); nhdr.addWidget(self.np_badge)
        nhdr.addWidget(self.b_subs)
        nhdr.addWidget(self.b_audio)
        nhdr.addWidget(self.b_chapters)
        nhdr.addWidget(self.autonext_cb)
        nl.addLayout(nhdr)
        self.np_title = QLabel("Nothing casting."); self.np_title.setObjectName("now")
        self.np_title.setWordWrap(True)
        nl.addWidget(self.np_title)
        prow = QHBoxLayout()
        self.np_bar = QProgressBar(); self.np_bar.setTextVisible(False)
        self.np_bar.setFixedHeight(8); self.np_bar.setRange(0, 1000); self.np_bar.setValue(0)
        self.np_time = QLabel(""); self.np_time.setObjectName("dim")
        self.np_time.setWordWrap(True)
        prow.addWidget(self.np_bar, 1); prow.addWidget(self.np_time)
        nl.addLayout(prow)
        self.b_compatibility_reset = QPushButton("Try original resolution next time")
        self.b_compatibility_reset.setToolTip(
            "Clear this TV's saved 1080p choice for this file. Current playback continues.")
        self.b_compatibility_reset.hide()
        self._compatibility_reset_request_id = None
        self.b_compatibility_reset.clicked.connect(self._reset_compatibility)
        nl.addWidget(self.b_compatibility_reset, 0, Qt.AlignLeft)
        self.b_compatibility_retry = QPushButton("Retry at 1080p from earlier")
        self.b_compatibility_retry.setToolTip(
            "Restart at 1080p from where this cast request began, replaying any video missed on a black screen.")
        self.b_compatibility_retry.hide()
        self._compatibility_retry_request_id = None
        self.b_compatibility_retry.clicked.connect(self._retry_compatibility)
        nl.addWidget(self.b_compatibility_retry, 0, Qt.AlignLeft)
        hint = QLabel("Playback controls are on the remote ◀")
        hint.setObjectName("dim")
        nl.addWidget(hint)
        self.web_label = _HideWhenEmpty(""); self.web_label.setObjectName("dim")
        self.web_label.setAlignment(Qt.AlignCenter)
        self.web_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        bl.addWidget(self.web_label)

        split.addWidget(now)
        split.setSizes([460, 150])
        split.setStretchFactor(0, 1)          # extra height goes to the library,
        split.setStretchFactor(1, 0)          # Now Playing keeps its natural size
        split.setChildrenCollapsible(False)   # Now Playing can't be dragged away
        outer.addWidget(split, 1)
        self._fit_to_screen()

        # ---- phone remote (LAN web server) ----
        self.web_bridge = WebBridge()
        self.web_bridge.do.connect(self._on_web_do)   # marshals the action to the GUI thread
        self.httpd = None
        web = config.CFG.get("web", {})
        if not self.connected_mode and web.get("enabled", True):
            try:
                self.httpd = start_web_server(self, int(web.get("port", 8950)))
                self._update_web_label()
            except Exception as e:
                self.web_label.setText(f"phone remote off ({e})")

        # Missing external tools: a permanent status-bar button (filled in by
        # _health_check), so later status messages can't hide it.
        self._missing_tools = []
        self.b_missing = QPushButton()
        self.b_missing.setObjectName("missing")
        self.b_missing.clicked.connect(self._show_missing_tools)
        self.b_missing.hide()
        self.statusBar().addPermanentWidget(self.b_missing)

        # Watch history is local: tell the user if it had to be set aside.
        if not self.connected_mode:
            self._history_notice = _HistoryNotice(self)
            self._history_notice.damaged.connect(self._history_damaged)
            history.on_damaged = self._history_notice.damaged.emit
            for kept in history.take_damaged():     # found before this window
                QTimer.singleShot(0, lambda kept=kept: self._history_damaged(kept))

        # ---- playback updates ----
        if self.connected_mode:
            self.setWindowTitle("VizGui — Connected")
            self.remote_controller.status_changed.connect(
                self._render_remote)
            self.remote_controller.status_changed.connect(
                self._offer_interrupted_playback)
            self.remote_controller.connection_changed.connect(
                self._remote_connection_changed)
            self.remote_controller.error.connect(self._status)
            self.remote_controller.refused.connect(
                lambda result: self._status(str(result.get("error") or "Command failed")))
            self.remote_controller.server_restarted.connect(
                lambda: self._status("VizGui server restarted — playback state refreshed"))

            # Local filesystem paths are not necessarily server paths.
            # Remote browsing will replace these controls in the next step.
            self._remote_browse_seq = 0
            self._remote_sources = []
            self.browse_stack.setCurrentWidget(self.remote_tree)
            self.b_continue.setEnabled(True)
            self.web_label.setText("Browsing media on the connected server")
            self.remote_controller.start()
        else:
            self._tv_timer = QTimer(self)
            self._tv_timer.timeout.connect(self.engine.poll_tv)
            self._tv_timer.start(5000)
            self._cast_timer = QTimer(self)
            self._cast_timer.timeout.connect(lambda: self.engine.poll_cast(routine=True))
            self._cast_timer.start(3000)
            self._np_timer = QTimer(self)
            self._np_timer.timeout.connect(self.engine.tick)
            self._np_timer.start(1000)
            self._render()
            self._health_check()
            self.engine.poll_tv()
            self.engine.poll_cast()
            if observer_client is not None:
                self._start_observer(observer_client)
            elif self.httpd is not None:
                # We own playback and hold the remote port; a VizGui server
                # started meanwhile waits for us to hand over.
                self._handoff_noted = False
                self._handoff_timer = QTimer(self)
                self._handoff_timer.timeout.connect(self._check_server_handoff)
                self._handoff_timer.start(HANDOFF_POLL_MS)
        self.statusBar().showMessage("Ready", 3000)
        QTimer.singleShot(UPDATE_CHECK_DELAY_MS, self._check_updates)

    def _start_observer(self, client):
        from ..remote_controller import RemoteController
        self.engine.server_name = "" if getattr(client, "local", True) else str(client.host)
        self.observer_controller = RemoteController(client, self)
        self.observer_controller.status_changed.connect(self._observer_status)
        self.observer_controller.connection_changed.connect(
            self._observer_connection_changed)
        self.observer_controller.start()

    def _check_server_handoff(self):
        """Hand playback to a VizGui server waiting for our port: at once when
        idle, otherwise once Cast/network playback here ends. VLC on this PC
        stays independent and keeps working."""
        if self.httpd is None or self.engine.playback_role != "owner":
            self._handoff_timer.stop()
            return
        port = self.httpd.server_address[1]
        if not server_handoff.waiting(port):
            return
        e = self.engine
        if e.target != "vlc" and (e._now_path or e._casting):
            if not self._handoff_noted:
                self._handoff_noted = True
                self._status("A VizGui server is waiting to start. It takes over the TV "
                             "when playback here ends.")
            return
        self._handoff_timer.stop()
        httpd, self.httpd = self.httpd, None

        def release():
            httpd.shutdown()
            httpd.server_close()
        run_async(release)
        e.playback_role = "observer"
        from ..server_client import ServerClient
        self._start_observer(ServerClient(port=port))
        log.info("handed playback to the VizGui server waiting for port %s", port)
        self.web_label.setText("📱 Phone remote: served by the VizGui server")
        self._status("The VizGui server started and now controls the TV. Reopen VizGui "
                     "and choose Connect to Server for full control.")
        self._render()

    def _remote_connection_changed(self, connected):
        if connected:
            self._status("Connected to VizGui server")
        else:
            self._status("Server connection lost — retrying automatically")
            self.remote.set_tv_enabled(False)
            dialog = getattr(self, "_interrupted_dialog", None)
            if dialog is not None:
                self._interrupted_context = None
                dialog.reject()

    def _offer_interrupted_playback(self, status):
        """Offer a server-confirmed checkpoint once, without starting playback."""
        entry = status.get("interrupted")
        server = status.get("server") or {}
        context = (server.get("id"), server.get("instance_id"),
                   entry.get("id") if isinstance(entry, dict) else None,
                   status.get("target_index"))
        existing = getattr(self, "_interrupted_dialog", None)
        if existing is not None:
            if context == getattr(self, "_interrupted_context", None):
                return
            self._interrupted_context = None
            existing.reject()
        if (getattr(self, "_popup_closed", False) or not isinstance(entry, dict)
                or not isinstance(entry.get("id"), str)
                or type(entry.get("pos")) is not int or entry["pos"] <= 0):
            return
        # A dismissed checkpoint should not repeatedly prompt on each poll or
        # restart. It remains available through the normal Continue Watching list.
        key = (server.get("id"), entry["id"])
        if key == getattr(self, "_interrupted_seen", None):
            return
        self._interrupted_context = context
        dialog = QMessageBox(self)
        dialog.setAttribute(Qt.WA_ShowWithoutActivating)
        dialog.setWindowTitle("Resume interrupted playback")
        dialog.setTextFormat(Qt.PlainText)
        title = entry.get("title") or "the interrupted episode"
        dialog.setText(f"Playback was interrupted. Resume {title} from "
                       f"{fmt_time(entry['pos'])} on the current Cast target?")
        resume = dialog.addButton("Resume", QMessageBox.AcceptRole)
        not_now = dialog.addButton("Not now", QMessageBox.RejectRole)
        dialog.setDefaultButton(not_now)
        self._interrupted_dialog = dialog

        def selected(_):
            self._interrupted_dialog = None
            if self._interrupted_context != context:
                return
            self._interrupted_seen = key
            if dialog.clickedButton() is resume:
                self.remote_controller.resume_interrupted(entry["id"], status.get("target_index"))
            else:
                self.remote_controller.dismiss_interrupted(entry["id"], status.get("target_index"))

        show_dialog(dialog, selected)

    def _render_remote(self, status):
        """Render server state using the original MainWindow widgets."""
        now = status.get("now") or {}
        title = now.get("title") or ""
        pos = int(now.get("pos") or 0)
        dur = int(now.get("dur") or 0)
        state = now.get("state") or ""
        live = bool(now.get("live"))

        self.np_title.setText(title or "Nothing playing.")
        self.np_badge.setVisible(live)

        if live:
            self.np_bar.setRange(0, 0)
            self.np_time.setText(f"{fmt_time(pos)} · live")
        elif dur > 0:
            self.np_bar.setRange(0, dur)
            self.np_bar.setValue(min(pos, dur))
            tail = f" · {state.lower()}" if state and state != "PLAYING" else ""
            self.np_time.setText(
                f"{fmt_time(pos)} / {fmt_time(dur)}{tail}")
        else:
            self.np_bar.setRange(0, 1000)
            self.np_bar.setValue(0)
            self.np_time.setText(state.lower())

        sources = status.get("sources") or []
        revision = status.get("sources_revision")
        if sources != self._remote_sources or revision != getattr(self, "_remote_sources_revision", None):
            self._remote_sources = sources
            self._remote_sources_revision = revision
            self.source_box.blockSignals(True)
            self.source_box.clear()
            for source in sources:
                self.source_box.addItem(
                    source.get("name", "?"), source)
            self.source_box.blockSignals(False)
            # Server-side source changes must invalidate both browsing and
            # search callbacks, including when the last source is removed.
            self._source_changed(self.source_box.currentIndex())

        targets = status.get("targets") or []
        names = [t.get("name", "?") for t in targets]
        current_names = [
            self.target_box.itemText(i)
            for i in range(self.target_box.count())
        ]
        if names != current_names:
            self.target_box.blockSignals(True)
            self.target_box.clear()
            for t in targets:
                self.target_box.addItem(t.get("name", "?"), t)
                item = self.target_box.model().item(self.target_box.count() - 1)
                if item is not None:
                    item.setEnabled(t.get("selectable", True))
            self.target_box.blockSignals(False)

        index = int(status.get("target_index", -1))
        if self.target_box.currentIndex() != index:
            self.target_box.blockSignals(True)
            self.target_box.setCurrentIndex(index)
            self.target_box.blockSignals(False)

        name = names[index] if 0 <= index < len(names) else "No target"
        self.remote.set_target_label(name)

        checked = bool(status.get("auto_next"))
        if self.autonext_cb.isChecked() != checked:
            self.autonext_cb.blockSignals(True)
            self.autonext_cb.setChecked(checked)
            self.autonext_cb.blockSignals(False)

        self.tv_status.setText(status.get("tv") or "TV status unavailable")
        self.remote.set_tv_enabled(bool(status.get("tv")),
                                   status.get("volume", bool(status.get("tv"))) is True)

        capabilities = status.get("capabilities") or {}
        self.remote.set_playback_capabilities(capabilities)
        audio = (status.get("audio") or {}).get("tracks") or []
        subs = (status.get("subs") or {}).get("tracks") or []
        chapters = status.get("chapters") or []
        self.b_audio.setVisible(capabilities.get("audio_selection", True) and len(audio) > 1)
        self.b_subs.setVisible(capabilities.get("subtitle_selection", True) and bool(subs))
        self.b_chapters.setVisible(capabilities.get("chapters", True) and bool(chapters))
        request = status.get("playback_request") or {}
        self._sync_compatibility_reset(request)
        self._sync_compatibility_retry(request)
        if request.get("state") in ("accepted", "starting"):
            self.np_title.setText(f"Starting: {request.get('title') or 'playback'}…")
            self.np_badge.hide()
            self.np_bar.setRange(0, 0)
            self.np_time.setText("The TV got stuck. Trying once more…" if request.get("restarted")
                                 else "Trying 1080p compatibility…" if request.get("compatibility_mode")
                                 else "Waiting for playback confirmation")
        elif request.get("state") == "failed":
            self.np_title.setText(f"Playback failed: {request.get('title') or 'media'}")
            self.np_badge.hide()
            self.np_bar.setRange(0, 1000)
            self.np_bar.setValue(0)
            self.np_time.setText(request.get("error") or "Could not start playback")
        elif request.get("state") == "interrupted" and not now.get("title"):
            self.np_title.setText(f"Stopped early: {request.get('title') or 'media'}")
            self.np_badge.hide()
            self.np_bar.setRange(0, 1000)
            self.np_bar.setValue(0)
            self.np_time.setText(request.get("error") or "")
        elif status.get("receiver_unreachable"):
            self.np_time.setText("Cast receiver unreachable · last known position " + fmt_time(pos))

    # ---- connected-mode playback history and track selection ----
    def _remote_play(self, path):
        """Offer the server's saved position before casting a remote file."""
        def done(result):
            if getattr(self, "_popup_closed", False):
                return
            if not isinstance(result, dict) or not result.get("ok"):
                self._status("Could not load server history")
                return

            resume = next(
                (int(item.get("pos", 0))
                 for item in result.get("items", [])
                 if item.get("path") == path),
                0,
            )

            if resume > 0:
                self._offer_resume(path, resume, lambda path, at: self.remote_controller.cast(
                    path, at, saved=at > 0))
            else:
                self.remote_controller.cast(path, 0)

        run_async(self.remote_controller.client.history, done)

    def _remote_continue(self):
        """Show Continue Watching from the server's playback history."""
        if getattr(self, "_continue_loading", False):
            return
        self._continue_loading = True

        def done(result):
            self._continue_loading = False
            if getattr(self, "_popup_closed", False):
                return
            if not isinstance(result, dict) or not result.get("ok"):
                self._status("Could not load server history")
                return

            items = result.get("items", [])
            dlg = QDialog(self)
            dlg.setWindowTitle("Recent watching — Server")
            dlg.resize(480, 420)
            layout = QVBoxLayout(dlg)
            lst = QListWidget()

            for entry in items:
                pos = int(entry.get("pos", 0))
                dur = int(entry.get("dur", 0))
                label = entry.get("title") or os.path.basename(
                    entry.get("path", ""))
                if dur:
                    label += f"     {fmt_time(pos)} / {fmt_time(dur)}"
                if entry.get("finished"):
                    label += "  ·  Watched"
                item = QListWidgetItem(label)
                item.setData(Qt.UserRole, entry)
                lst.addItem(item)

            if items:
                layout.addWidget(lst, 1)
            else:
                layout.addWidget(QLabel(
                    "Nothing to continue yet on this server."))

            def selected():
                item = lst.currentItem()
                return item.data(Qt.UserRole) if item else None

            def resume():
                entry = selected()
                if entry:
                    dlg.accept()
                    self.remote_controller.cast(
                        entry["path"], 0 if entry.get("finished") else int(entry.get("pos", 0)),
                        saved=not entry.get("finished"))

            def forget():
                entry = selected()
                if entry:
                    self.remote_controller.forget(entry["path"])
                    lst.takeItem(lst.row(lst.currentItem()))

            def clear():
                def confirmed():
                    self.remote_controller.clear_history()
                    dlg.accept()

                confirm(dlg, "Clear server history",
                        "Forget all recent watching entries on the server?", confirmed)

            lst.itemDoubleClicked.connect(lambda _: resume())
            buttons = QHBoxLayout()

            if items:
                play_button = QPushButton("Play / Resume")
                play_button.setProperty("class", "accent")
                play_button.clicked.connect(resume)
                forget_button = QPushButton("Forget")
                forget_button.clicked.connect(forget)
                buttons.addWidget(play_button)
                buttons.addWidget(forget_button)

            clear_button = QPushButton("Clear all")
            clear_button.clicked.connect(clear)
            buttons.addStretch(1)
            buttons.addWidget(clear_button)
            layout.addLayout(buttons)

            close = QDialogButtonBox(QDialogButtonBox.Close)
            close.rejected.connect(dlg.reject)
            layout.addWidget(close)
            self._show_continue_dialog(dlg)

        run_async(self.remote_controller.client.history, done)

    def _remote_audio_menu(self):
        audio = self.remote_controller.snapshot.get("audio") or {}
        tracks = audio.get("tracks") or []
        current = audio.get("current")
        menu = QMenu(self)

        for track in tracks:
            index = track.get("i")
            mark = "●  " if index == current else "     "
            action = menu.addAction(
                mark + track.get("label", f"Track {index}"))
            action.triggered.connect(
                lambda _=False, i=index:
                self.remote_controller.select_audio(i))

        if not menu.isEmpty():
            popup_menu(menu, self.b_audio.mapToGlobal(
                self.b_audio.rect().bottomLeft()))

    def _remote_subs_menu(self):
        subs = self.remote_controller.snapshot.get("subs") or {}
        tracks = subs.get("tracks") or []
        current = subs.get("current")
        menu = QMenu(self)

        off = menu.addAction(
            ("●  " if current is None else "     ") + "Off")
        off.triggered.connect(
            lambda: self.remote_controller.select_subtitle(None))
        menu.addSeparator()

        for track in tracks:
            index = track.get("i")
            mark = "●  " if index == current else "     "
            action = menu.addAction(
                mark + track.get("label", f"Subtitle {index}"))
            action.triggered.connect(
                lambda _=False, i=index:
                self.remote_controller.select_subtitle(i))

        popup_menu(menu, self.b_subs.mapToGlobal(
            self.b_subs.rect().bottomLeft()))

    def _remote_chapters_menu(self):
        chapters = self.remote_controller.snapshot.get("chapters") or []
        menu = QMenu(self)

        for chapter in chapters:
            start = int(chapter.get("start", 0))
            title = chapter.get("title", "Chapter")
            action = menu.addAction(
                f"{fmt_time(start)}    {title}")
            action.triggered.connect(
                lambda _=False, seconds=start:
                self.remote_controller.jump_to(seconds))

        if not menu.isEmpty():
            popup_menu(menu, self.b_chapters.mapToGlobal(
                self.b_chapters.rect().bottomLeft()))

    def _remote_reveal_folder(self, rel):
        """Reveal a search-result folder in the expandable tree."""
        self._remote_browse_seq += 1
        self._search_timer.stop()
        self.search_box.blockSignals(True)
        self.search_box.clear()
        self.search_box.blockSignals(False)
        self.browse_stack.setCurrentWidget(self.remote_tree)
        self.remote_tree.reveal_folder(rel)

    def _remote_search(self):
        query = self.search_box.text().strip()
        if not query:
            self.browse_stack.setCurrentWidget(self.remote_tree)
            return
        src = self.source_box.currentIndex()
        if src < 0:
            return
        self._remote_browse_seq += 1
        seq = self._remote_browse_seq
        self.browse_stack.setCurrentWidget(self.results)
        self.results.clear()
        self.results.addItem("Searching server…")

        def done(result):
            if seq != self._remote_browse_seq:
                return
            self._remote_fill(result, None)

        run_async(
            lambda: self.remote_controller.client.search(src, query),
            done,
        )

    def _remote_fill(self, result, sub=None):
        """Render server search results in the separate results list."""
        self.results.clear()

        if not isinstance(result, dict) or not result.get("ok"):
            message = (
                result.get("error", "Server unavailable")
                if isinstance(result, dict)
                else "Server unavailable"
            )
            self.results.addItem(f"⚠ {message}")
            return

        entries = result.get("entries") or []

        for entry in entries:
            icon = "📁" if entry.get("dir") else "🎬"
            folder = entry.get("folder") or ""
            label = f"{icon}  {entry.get('name', '?')}"
            if folder:
                label += f"\n      {folder}"

            item = QListWidgetItem(label)
            item.setData(Qt.UserRole, entry)
            self.results.addItem(item)

        if not entries:
            self.results.addItem("No matching media found.")

        if result.get("truncated"):
            self.results.addItem(
                "More matches exist — narrow your search."
            )

    # ---- status surface + startup health ----
    def _status(self, msg, timeout=6000):
        self.statusBar().showMessage(msg, timeout)

    def _check_updates(self):
        """Once a day (see updates.py): show a small notice for a newer release."""
        from ..appearance import update_check_enabled, dismissed_update
        if not update_check_enabled():
            return
        from .. import updates

        def done(found):
            if (not isinstance(found, dict) or found.get("version") == dismissed_update()
                    or getattr(self, "_popup_closed", False)):
                return
            self._update_info = found
            self.b_update.setText(f"⬆ VizGui {found['version']}")
            self.b_update.setToolTip("A new version is available")
            self.b_update.setVisible(True)

        run_async(updates.latest, done)

    def _show_update(self):
        info = self._update_info
        if not info:
            return
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from .. import __version__, updates
        from ..appearance import dismiss_update
        box = QMessageBox(QMessageBox.Information, "Update available",
                          f"VizGui {info['version']} is available (you have {__version__}).",
                          QMessageBox.NoButton, self)
        b_update = None
        if updates.can_update_itself():
            box.setInformativeText("Update now? VizGui restarts when it's done.")
            b_update = box.addButton("Update and restart", QMessageBox.AcceptRole)
        else:
            box.setInformativeText(updates.how_to_update())
        b_notes = box.addButton("What's new", QMessageBox.HelpRole)
        b_skip = box.addButton("Skip this version", QMessageBox.DestructiveRole)
        box.addButton(QMessageBox.Close)

        def finished(_):
            clicked = box.clickedButton()
            if b_update is not None and clicked is b_update:
                self._start_update()
            elif clicked is b_notes:
                QDesktopServices.openUrl(QUrl(info["url"]))
            elif clicked is b_skip:
                dismiss_update(info["version"])
                self.b_update.setVisible(False)

        show_dialog(box, finished)

    def _playing_here(self):
        """Standalone and playing: restarting this app would stop it."""
        return (not self.connected_mode and self.observer_controller is None
                and bool(getattr(self.engine, "_now_path", None)))

    def _start_update(self):
        if self._playing_here():
            confirm(self, "Update and restart",
                    "Restarting VizGui stops what's playing. Update now?",
                    self._run_update)
        else:
            self._run_update()

    def _run_update(self):
        from .. import updates
        self.b_update.setEnabled(False)
        self.b_update.setText("Updating…")

        def work():
            result = updates.apply_update()
            if result.get("ok") and result.get("changed"):
                result["server"] = updates.restart_server_if_idle()
            return result

        def done(result):
            if getattr(self, "_popup_closed", False):
                return
            if not isinstance(result, dict) or not result.get("ok"):
                self.b_update.setEnabled(True)
                self.b_update.setText(f"⬆ VizGui {self._update_info['version']}")
                message(self, "Update", (result or {}).get("message", "The update failed."),
                        QMessageBox.Warning)
                return
            if not result.get("changed"):
                self.b_update.setVisible(False)
                message(self, "Update", result.get("message", "Already up to date."))
                return
            note = result.get("server") or ""
            if note:
                log.info("update: %s", note)
            self._ask_restart(note)

        run_async(work, done)

    def _ask_restart(self, note=""):
        """After an update: restart now, or keep going and restart later."""
        version = (self._update_info or {}).get("version", "")
        self.b_update.setEnabled(True)
        self.b_update.setText("⟳ Restart to update")
        self.b_update.setToolTip(f"VizGui {version} is installed; restart to use it")
        try:
            self.b_update.clicked.disconnect()
        except (RuntimeError, TypeError):
            pass
        self.b_update.clicked.connect(lambda: self._ask_restart(note))
        box = QMessageBox(QMessageBox.Information, "Update installed",
                          f"VizGui {version} is installed. Restart VizGui to use it."
                          + (" Restarting stops what's playing here." if self._playing_here() else ""),
                          QMessageBox.NoButton, self)
        if note:
            box.setInformativeText(note)
        b_now = box.addButton("Restart now", QMessageBox.AcceptRole)
        box.addButton("Later", QMessageBox.RejectRole)
        show_dialog(box, lambda _: box.clickedButton() is b_now and self._restart_app())

    def _restart_app(self):
        """Start a fresh copy once this one has fully exited (so the phone
        remote's port is free), then close."""
        import atexit
        import subprocess
        from PySide6.QtWidgets import QApplication
        from .. import updates
        argv, cwd = updates.relaunch_command()
        atexit.register(lambda: subprocess.Popen(argv, cwd=cwd, start_new_session=True,
                                                 **platforms.no_window()))
        self.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _health_check(self):
        """Show missing tools as a permanent status-bar button: status
        messages ("Ready", playback notes) replace each other, this doesn't."""
        miss = health.missing(config.CFG)
        self._missing_tools = miss
        if miss:
            names = ", ".join(m[0] for m in miss)
            self.b_missing.setText(f"⚠ Missing: {names} — how to fix…")
            self.b_missing.setToolTip("; ".join(f"{t}: {why}" for t, why in miss))
            self.b_missing.setAccessibleName(f"Missing tools: {names}. Show how to fix")
            log.warning("health: missing tools: %s", miss)
        self.b_missing.setVisible(bool(miss))

    def _history_damaged(self, kept):
        self._status("Watch history was damaged; VizGui started a new one", 15000)
        message(self, "Watch history was reset",
                "VizGui's watch history file was damaged, so VizGui started a new "
                "one. Resume points saved before now are in the old file, kept "
                f"here:\n\n{kept}\n\nNothing else is affected.", QMessageBox.Warning)

    def _show_missing_tools(self):
        if self._missing_tools:
            message(self, "Missing tools", health.report(self._missing_tools),
                    QMessageBox.Warning)

    # ---- media actions ----
    def _sel_path(self):
        idx = self.tree.currentIndex()
        if not idx.isValid():
            return None
        p = self.model.filePath(idx)
        return p if os.path.isfile(p) else None

    def _on_tree_click(self, idx):
        """Single click toggles a folder open/closed (files just select)."""
        if idx.isValid() and self.model.isDir(idx):
            self.tree.setExpanded(idx, not self.tree.isExpanded(idx))

    def on_double(self, idx):
        p = self.model.filePath(idx)
        if os.path.isfile(p):
            self._play(p)

    def _set_media_view(self, view, save=True):
        """Switch the media card between the poster Library and the file tree."""
        lib = view != "files"
        self.media_stack.setCurrentIndex(0 if lib else 1)
        self.b_view_library.setChecked(lib); self.b_view_files.setChecked(not lib)
        self.source_label.setVisible(not lib); self.source_box.setVisible(not lib)
        if lib:
            self.library.load()
        if save and not self.connected_mode:     # the server owns a shared config
            prefs = config.CFG.setdefault("library", {})
            if prefs.get("view") != view:
                prefs["view"] = view
                try:
                    config.save_config(config.CFG)
                except Exception as e:
                    log.warning("could not save library view: %s", e)

    def _refresh_library_progress(self):
        if self.isVisible() and self.media_stack.currentIndex() == 0:
            self.library.refresh_progress()

    def _library_play(self, path, resume):
        """Library already shows progress, so play without a resume prompt:
        from where they are with it by now (``resume`` is what the page said),
        unless it's to start over (-1)."""
        if self.connected_mode:
            self.remote_controller.cast(path, max(resume, 0), saved=resume >= 0)
        else:
            who = profiles.mine()
            self.engine.cast(path, self.engine.saved_place(path, who) if resume >= 0 else 0, who=who)
        QTimer.singleShot(4000, self._refresh_library_progress)

    def _play(self, path):
        """Play a browsed file, offering to resume if we remember a position."""
        if self.connected_mode:
            self._remote_play(path)
            return
        resume = history.resume_pos(path, profiles.mine())
        if resume > 0:
            self._offer_resume(path, resume, lambda path, at: self.engine.cast(
                path, at and self.engine.saved_place(path, profiles.mine()), who=profiles.mine()))
        else:
            self.engine.cast(path, 0, who=profiles.mine())

    def _offer_resume(self, path, position, cast):
        box = QMessageBox(self)
        box.setWindowTitle("Resume")
        box.setText(f"Resume “{os.path.basename(path)}” from {fmt_time(position)}?")
        resume = box.addButton("Resume", QMessageBox.AcceptRole)
        start = box.addButton("Start over", QMessageBox.ActionRole)
        box.addButton(QMessageBox.Cancel)

        def selected(_):
            if box.clickedButton() is resume:
                cast(path, position)
            elif box.clickedButton() is start:
                cast(path, 0)

        show_dialog(box, selected)

    def cast_selected(self):
        if self.media_stack.currentWidget() is self.library:
            if not self.library.play_current():
                self._status("Open a show or movie and pick an episode first")
            return
        if self.connected_mode:
            if self.browse_stack.currentWidget() is self.remote_tree:
                path = self.remote_tree.selected_video()
            else:
                item = self.results.currentItem()
                entry = item.data(Qt.UserRole) if item else None
                path = (
                    entry.get("path")
                    if isinstance(entry, dict) and not entry.get("dir")
                    else None
                )
            if path:
                self._play(path)
            else:
                self._status("Select a video file first")
            return
        p = self._sel_path()
        if p:
            self._play(p)
        else:
            self.np_title.setText("Select a video file first.")

    def _reload_targets(self):
        self.target_box.blockSignals(True)
        self.target_box.clear()
        for t in config.CFG.get("targets", []):
            label = t.get("name") or t.get("type", "?")
            kind = t.get("type", "?")
            type_label = {"cast": "Cast", "vlc": "VLC", "dlna": "DLNA/UPnP"}.get(
                kind, kind.upper() if kind != "?" else "Unknown")
            if type_label.lower() not in label.lower():
                label += f" ({type_label})"
            if kind not in self.engine.targets:
                label += " (unavailable)"
            self.target_box.addItem(label, t)
            item = self.target_box.model().item(self.target_box.count() - 1)
            if item is not None and kind not in self.engine.targets:
                item.setEnabled(False)
        self.target_box.blockSignals(False)
        if not self.connected_mode:
            # A TV paired (or unpaired) in Setup works right away; only the
            # cast/remote details change, so playback state is left alone.
            targets = config.CFG.get("targets", [])
            index = self.engine.target_index
            if (0 <= index < len(targets) and targets[index].get("type") == "cast"
                    and self.engine.target == "cast"):
                self.engine.use_tv(targets[index])

    def _target_changed(self, idx):
        if self.connected_mode:
            if idx >= 0:
                self.remote_controller.select_target(idx)
        else:
            self.engine.set_target_index(idx)

    def _root_at(self, path):
        if path and os.path.isdir(path):
            self.model.setRootPath(path)
            self.tree.setRootIndex(self.model.index(path))
            return True
        return False

    def _source_changed(self, idx):
        if self.connected_mode:
            if self.remote_tree is None:
                return
            self._remote_browse_seq += 1
            self.search_box.blockSignals(True)
            self.search_box.clear()
            self.search_box.blockSignals(False)
            self._search_timer.stop()
            self.results.clear()
            self.remote_tree.set_source(idx)
            self.browse_stack.setCurrentWidget(self.remote_tree)
            return
        if getattr(self, "search_box", None) and self.search_box.text():
            self.search_box.clear()   # results belong to the old source; back to tree
        s = self.source_box.itemData(idx) if idx >= 0 else None
        if not s:
            return
        if s.get("kind") == "smb":
            self.tree.setRootIndex(QModelIndex())   # clear while connecting
            name = s.get("name") or s.get("smb", {}).get("share", "share")
            self._status(f"Connecting to {name}…", 0)
            def done(res):
                if isinstance(res, str) and self._root_at(res):
                    self._status(f"Connected to {name}", 4000)
                    return
                self._status(f"Couldn't open '{name}': {res}")
                message(self, "SMB", f"Could not open '{name}':\n{res}", QMessageBox.Warning)
            run_async(lambda: self._safe_source_path(s), done)
        else:
            self._root_at(s.get("path"))

    def _safe_source_path(self, s):
        try:
            return source_path(s)
        except Exception as e:
            return str(e)

    # ---- recursive search within the current source ----
    def _on_search_text(self, text):
        if self.connected_mode:
            self._remote_browse_seq += 1
            self._search_timer.stop()
            if text.strip():
                self.browse_stack.setCurrentWidget(self.results)
                self._search_timer.start()
            else:
                self.browse_stack.setCurrentWidget(self.remote_tree)
            return
        if text.strip():
            self._search_timer.start()        # debounce; fires _run_search
        else:
            self._search_timer.stop()
            self._search_seq += 1             # invalidate any in-flight search
            self.browse_stack.setCurrentWidget(self.tree)

    def _run_search(self):
        if self.connected_mode:
            self._remote_search()
            return
        q = self.search_box.text().strip()
        if not q:
            self.browse_stack.setCurrentWidget(self.tree)
            return
        src_idx = self.source_box.currentIndex()
        self._search_seq += 1
        seq = self._search_seq
        self.browse_stack.setCurrentWidget(self.results)
        self.results.clear()
        self.results.addItem(QListWidgetItem("Searching…"))
        # web_search is filesystem-only (and may mount an SMB share), so run it off
        # the GUI thread; ignore it if a newer keystroke already started another.
        run_async(lambda: web_search(src_idx, q),
                  lambda res, s=seq, term=q: self._fill_results(res, term, s))

    def _fill_results(self, res, q, seq):
        if seq != self._search_seq:
            return                            # superseded by a later search
        self.results.clear()
        if not isinstance(res, dict) or not res.get("ok"):
            err = res.get("error", "search failed") if isinstance(res, dict) else "search failed"
            self.results.addItem(QListWidgetItem(f"⚠ {err}"))
            return
        entries = res.get("entries", [])
        if not entries:
            self.results.addItem(QListWidgetItem(f"No videos matching “{q}”."))
            return
        for e in entries:
            icon = "📁" if e.get("dir") else "🎬"
            it = QListWidgetItem(f"{icon}  {e['name']}\n      {e.get('folder') or '/'}")
            it.setData(Qt.UserRole, e["path"])
            it.setData(Qt.UserRole + 1, bool(e.get("dir")))
            self.results.addItem(it)
        if res.get("truncated"):
            self.results.addItem(QListWidgetItem("… more matches not shown — refine your search."))

    def _result_activated(self, item):
        if self.connected_mode:
            entry = item.data(Qt.UserRole)
            if not isinstance(entry, dict):
                return
            if entry.get("dir"):
                self._remote_reveal_folder(entry.get("rel", ""))
            elif entry.get("path"):
                self._play(entry["path"])
            return

        path = item.data(Qt.UserRole)
        if not path:
            return
        if item.data(Qt.UserRole + 1):          # a matched folder -> reveal it in the tree
            self.search_box.clear()             # back to the tree view (same source root)
            idx = self.model.index(path)
            if idx.isValid():
                self.tree.setCurrentIndex(idx)
                self.tree.expand(idx)
                self.tree.scrollTo(idx)
        elif os.path.isfile(path):
            self._play(path)

    def _reload_sources(self):
        self.source_box.blockSignals(True)
        self.source_box.clear()
        for s in config.CFG.get("sources", []):
            tag = "  (SMB)" if s.get("kind") == "smb" else ""
            self.source_box.addItem((s.get("name") or s.get("path", "?")) + tag, s)
        self.source_box.blockSignals(False)
        self._source_changed(self.source_box.currentIndex())

    def _fit_to_screen(self):
        """Open no larger than the screen: on a small or high-scale display the
        default size would put Now Playing below the bottom edge."""
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        frame = 40      # title bar, roughly; the window manager adds it outside
        self.resize(min(self.width(), avail.width()),
                    min(self.height(), max(avail.height() - frame, 1)))

    def open_setup(self, tab=None):
        attribute = "_setup_dialog"
        dlg = getattr(self, attribute, None)
        if dlg is not None and dlg.isVisible():
            dlg.raise_()
            dlg.activateWindow()
            if tab:
                dlg.select_tab(tab)
            return
        dlg = SetupDialog(self, server=self.remote_controller if self.connected_mode else None)
        if tab:
            dlg.select_tab(tab)
        setattr(self, attribute, dlg)

        def completed(result):
            setattr(self, attribute, None)
            if not self.connected_mode and result == QDialog.Accepted:
                config.CFG = load_config()
                self._reload_sources()
                self._reload_targets()
                self._target_changed(self.target_box.currentIndex())
                self._health_check()       # the targets, so the tools needed, may have changed

        show_dialog(dlg, completed)

    def open_server_sources(self):
        if not self.remote_controller.connected:
            self._status("Connect to the server before managing sources")
            return
        dialog = getattr(self, "_sources_dialog", None)
        if dialog is not None and dialog.isVisible():
            dialog.raise_()
            dialog.activateWindow()
            return
        from .admin_pairing import ensure_admin
        ensure_admin(self, self.remote_controller.client, self._show_server_sources)

    def _show_server_sources(self):
        from .server_sources import ServerSourcesDialog
        dialog = ServerSourcesDialog(self.remote_controller, self)
        self._sources_dialog = dialog
        show_dialog(dialog, lambda _: setattr(self, "_sources_dialog", None))
        dialog.refresh()

    def show_continue(self):
        """Continue-watching list: resume on the current target, forget, or clear."""
        dlg = getattr(self, "_continue_dialog", None)
        if dlg is not None and dlg.isVisible():
            dlg.raise_()
            dlg.activateWindow()
            return
        if self.connected_mode:
            self._remote_continue()
            return
        if self.engine._cast_observer():
            self._status("Continue Watching changes are managed by the VizGui server")
            return
        current = self.engine._now_path if self.engine._np_playing else None
        items = [it for it in history.watch_recent(who=profiles.mine()) if it.get("path") != current]
        dlg = QDialog(self); dlg.setWindowTitle("Recent watching"); dlg.resize(460, 420)
        lay = QVBoxLayout(dlg)
        lst = QListWidget()
        for it in items:
            dur = it.get("dur", 0)
            when = f"     {fmt_time(it.get('pos', 0))} / {fmt_time(dur)}" if dur else ""
            if it.get("finished"):
                when += "  ·  Watched"
            w = QListWidgetItem(f"{it.get('title', '?')}{when}")
            w.setData(Qt.UserRole, it)
            lst.addItem(w)
        if items:
            lay.addWidget(lst, 1)
        else:
            lay.addWidget(QLabel("Nothing to continue yet — play something and it'll appear here."))

        def resume():
            w = lst.currentItem()
            if w:
                d = w.data(Qt.UserRole)
                dlg.accept()
                self.engine.cast(d["path"], self.engine.saved_place(d["path"], profiles.mine()),
                                 who=profiles.mine())

        def forget():
            w = lst.currentItem()
            if w:
                history.forget(w.data(Qt.UserRole)["path"], profiles.mine())
                self.engine.places.forget(w.data(Qt.UserRole)["path"])
                lst.takeItem(lst.row(w))

        def clear():
            def confirmed():
                history.clear(profiles.mine())
                self.engine.places.clear()
                dlg.accept()

            confirm(dlg, "Clear history", "Forget all recent watching entries?", confirmed)

        lst.itemDoubleClicked.connect(lambda _w: resume())
        row = QHBoxLayout()
        if items:
            b_resume = QPushButton("Play / Resume"); b_resume.setProperty("class", "accent")
            b_resume.clicked.connect(resume)
            b_forget = QPushButton("Forget"); b_forget.clicked.connect(forget)
            row.addWidget(b_resume); row.addWidget(b_forget)
        b_clear = QPushButton("Clear all"); b_clear.clicked.connect(clear)
        row.addStretch(1); row.addWidget(b_clear)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Close); bb.rejected.connect(dlg.reject)
        lay.addWidget(bb)
        self._show_continue_dialog(dlg)

    def _show_continue_dialog(self, dlg):
        self._continue_dialog = dlg
        show_dialog(dlg, lambda _: setattr(self, "_continue_dialog", None))

    # Transport / navigation delegate to the engine (remote.py calls these by name).
    def go_next(self):
        if self.connected_mode:
            self.remote_controller.transport("next")
        else:
            self.engine.go_next()

    def go_prev(self):
        if self.connected_mode:
            self.remote_controller.transport("prev")
        else:
            self.engine.go_prev()

    def _set_autonext(self, on):
        if self.connected_mode:
            self.remote_controller.set_autonext(on)
        else:
            self.engine.set_autonext(on)

    def _subs_menu(self):
        if self.connected_mode:
            self._remote_subs_menu()
            return
        subs = self.engine._media.get("subs", [])
        if not subs:
            return
        menu = QMenu(self)
        off = menu.addAction(("●  " if self.engine._sub is None else "     ") + "Off")
        off.triggered.connect(lambda: self.engine.select_sub(None))
        menu.addSeparator()
        for s in subs:
            active = self.engine._sub is not None and self.engine._sub.get("i") == s["i"]
            extra = ("  (image)" if s.get("kind") == "image" else "") + \
                    ("  [file]" if s.get("external") else "")
            act = menu.addAction(("●  " if active else "     ") + s["label"] + extra)
            act.triggered.connect(lambda _=False, sub=s: self.engine.select_sub(sub))
        popup_menu(menu, self.b_subs.mapToGlobal(self.b_subs.rect().bottomLeft()))

    def _audio_menu(self):
        if self.connected_mode:
            self._remote_audio_menu()
            return
        tracks = self.engine._media.get("audio", [])
        if len(tracks) < 2:
            return
        cur = self.engine._audio if self.engine._audio is not None else \
            next((t["i"] for t in tracks if t.get("default")), 0)
        menu = QMenu(self)
        for t in tracks:
            mark = "●  " if t["i"] == cur else "     "
            act = menu.addAction(mark + t["label"])
            act.triggered.connect(lambda _=False, i=t["i"]: self.engine.select_audio(i))
        popup_menu(menu, self.b_audio.mapToGlobal(self.b_audio.rect().bottomLeft()))

    def _chapters_menu(self):
        if self.connected_mode:
            self._remote_chapters_menu()
            return
        chaps = self.engine._media.get("chapters", [])
        if not chaps:
            return
        menu = QMenu(self)
        for c in chaps:
            act = menu.addAction(f"{fmt_time(c['start'])}    {c['title']}")
            act.triggered.connect(lambda _=False, s=c["start"]: self.engine.jump_to(s))
        popup_menu(menu, self.b_chapters.mapToGlobal(self.b_chapters.rect().bottomLeft()))

    # Transport buttons (used by remote.py via win._transport(win._t_*)).
    def _t_rewind(self):
        return self.engine.rewind()

    def _t_forward(self):
        return self.engine.forward()

    def _t_playpause(self):
        return self.engine.playpause()

    def _t_stop(self):
        return self.engine.stop()

    def closeEvent(self, event):
        setup = getattr(self, "_setup_dialog", None)
        if setup is not None and setup.isVisible() and setup.has_unsaved_changes():
            # Don't drop a found or paired TV with the window: Setup asks
            # Save / Discard / Cancel, then the user closes VizGui again.
            event.ignore()
            setup.raise_()
            setup.activateWindow()
            setup.reject()
            return
        dismiss_dialogs(self)
        if self.observer_controller is not None:
            self.observer_controller.close()
        if self.connected_mode:
            self.remote_controller.close()
        else:
            self.engine.shutdown()
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
        super().closeEvent(event)

    def _transport(self, fn):
        if self.connected_mode:
            actions = {
                self._t_rewind: "rewind",
                self._t_forward: "forward",
                self._t_playpause: "playpause",
                self._t_stop: "stop",
            }
            action = actions.get(fn)
            if action:
                self.remote_controller.transport(action)
        else:
            self.engine.transport(fn)

    def send_tv_key(self, cmd):
        if self.connected_mode:
            self.remote_controller.send_tv_key(cmd)
        else:
            self.engine.send_key(cmd)

    # ---- polling ----
    # ---- phone remote (web) ----
    def _update_web_label(self):
        web = config.CFG.get("web", {})
        self.web_label.setText(
            f"📱 Phone remote:  http://{local_ip()}:{web.get('port', 8950)}    ·    pair in ⚙ Setup")

    def show_pair_qr(self, pairing=None, reload=None):
        """Show a QR of the pairing URL for scan-to-pair (shown only while
        open). It carries the PIN, which changes after each phone pairs, so
        the QR refreshes itself. Falls back to typing the PIN.
        ``pairing`` ({host, port, token, pin}) comes from a connected server,
        with ``reload(callback)`` fetching it again; standalone uses this
        app's own config."""
        from PySide6.QtCore import QTimer
        existing = getattr(self, "_pair_dialog", None)
        if existing is not None and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return
        dlg = QDialog(self); dlg.setWindowTitle("Pair a phone")
        lay = QVBoxLayout(dlg)
        head = QLabel("Scan with your phone's camera — it pairs instantly. "
                      "The code changes after each phone pairs.")
        head.setWordWrap(True); lay.addWidget(head)
        img = QLabel(); img.setAlignment(Qt.AlignCenter)
        lay.addWidget(img)
        sub = QLabel(); sub.setObjectName("dim"); sub.setWordWrap(True); lay.addWidget(sub)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(dlg.reject); bb.accepted.connect(dlg.accept)
        lay.addWidget(bb)
        shown = {"url": None}

        def show(current):
            web = current or config.CFG.get("web", {})
            ip = (current or {}).get("host") or local_ip()
            port = web.get("port", 8950)
            url = f"http://{ip}:{port}/#p={web.get('pin', '')}"
            if url == shown["url"]:
                return
            shown["url"] = url
            pm = qr_pixmap(url)
            img.setVisible(pm is not None)
            if pm is not None:
                img.setPixmap(pm)
            sub.setText(f"Or open  http://{ip}:{port}  and enter PIN  {web.get('pin', '------')}")

        show(pairing)
        timer = QTimer(dlg)
        timer.setInterval(2000)
        if pairing is None:
            timer.timeout.connect(lambda: show(None))
        elif reload is not None:
            timer.timeout.connect(lambda: reload(
                lambda fresh: dlg.isVisible() and fresh and show(fresh)))
        timer.start()
        dlg._pin_timer = timer
        self._pair_dialog = dlg
        show_dialog(dlg, lambda _: (timer.stop(), setattr(self, "_pair_dialog", None)))

    def new_pairing(self):
        dialog = getattr(self, "_pair_dialog", None)
        if dialog is not None:
            dialog.reject()
        self.engine.new_pairing()

    def web_pair(self, pin, name="Phone"):
        return self.engine.web_pair(pin, name)

    def web_history(self, who=history.FIRST, sure=True):
        return self.engine.web_history(who, sure)

    def web_place(self, path, who=history.FIRST, sure=True):
        return self.engine.saved_place(path, who, sure)

    def web_status(self, who=history.FIRST):
        return self.engine.web_status(who)

    def web_add_cast(self, dev):
        self.engine.web_add_cast(dev)

    def _on_web_do(self, kind, p):
        """A phone action, delivered on the GUI thread by web_bridge -> engine."""
        self.engine.web_do(kind, p)

    # ---- rendering: reflect the engine's state into the widgets ----
    def _observer_status(self, status):
        self._observer_snapshot = status
        self._observer_online = True
        if self.engine._cast_observer():
            self._render()

    def _observer_connection_changed(self, connected):
        self._observer_online = connected
        if not connected:
            self._observer_snapshot = None
        if self.engine._cast_observer():
            self._render()

    def _render_observer_now(self):
        """Display server playback without changing local Engine ownership."""
        if not self._observer_online or self._observer_snapshot is None:
            self.np_title.setText(
                "Server disconnected — Chromecast controls unavailable")
            self.np_badge.hide()
            self.np_bar.setRange(0, 1000)
            self.np_bar.setValue(0)
            self.np_time.setText("")
            return

        now = self._observer_snapshot.get("now") or {}
        title = now.get("title") or ("Another device is using the TV."
                                     if self._observer_snapshot.get("other_sender") is True
                                     else "Nothing playing.")
        pos = int(now.get("pos") or 0)
        dur = int(now.get("dur") or 0)
        state = now.get("state") or ""
        live = bool(now.get("live"))

        self.np_title.setText(title)
        self.np_badge.setVisible(live)

        if live:
            self.np_bar.setRange(0, 0)
            self.np_time.setText(f"{fmt_time(pos)} · live")
        elif dur > 0:
            self.np_bar.setRange(0, dur)
            self.np_bar.setValue(min(pos, dur))
            tail = f" · {state.lower()}" if state and state != "PLAYING" else ""
            self.np_time.setText(
                f"{fmt_time(pos)} / {fmt_time(dur)}{tail}")
        else:
            self.np_bar.setRange(0, 1000)
            self.np_bar.setValue(0)
            self.np_time.setText(state.lower())

    def _render(self):
        """Called on every engine state change (poll result, tick, action)."""
        e = self.engine
        if self.observer_controller is not None and e._cast_observer():
            self._render_observer_now()
            self.b_chapters.hide()
            self.b_audio.hide()
            self.b_subs.hide()
            self.b_compatibility_reset.hide()
            self._compatibility_reset_request_id = None
            self.b_compatibility_retry.hide()
            self._compatibility_retry_request_id = None
            self.b_cast.setEnabled(False)
            self._sync_target_box()
            self.remote.set_target_label(
                e.active_target_name() + " (server-owned)")
            self.remote.set_tv_enabled(e.has_tv_keys(),
                                       e.has_tv_keys() or e.volume_via_target())
            self.tv_status.setText(
                (e._tv_text or "TV: …") if e.has_tv_keys() else _no_tv_text(e))
            return
        request = e._playback_request or {}
        self._sync_compatibility_reset(request)
        self._sync_compatibility_retry(request)
        if request.get("state") == "failed":
            self.np_title.setText(f"Playback failed: {request.get('title') or 'media'}")
            self.np_badge.hide()
            self.np_bar.setRange(0, 1000); self.np_bar.setValue(0)
            self.np_time.setText(request.get("error") or "Could not start playback")
        elif request.get("state") == "interrupted" and not e.now_title:
            self.np_title.setText(f"Stopped early: {request.get('title') or 'media'}")
            self.np_badge.hide()
            self.np_bar.setRange(0, 1000); self.np_bar.setValue(0)
            self.np_time.setText(request.get("error") or "")
        elif request.get("state") in ("accepted", "starting"):
            self.np_title.setText(f"Starting: {request.get('title') or 'playback'}…")
            self.np_badge.hide()
            self.np_bar.setRange(0, 0)
            self.np_time.setText("The TV got stuck. Trying once more…" if request.get("restarted")
                                 else "Trying 1080p compatibility…" if request.get("compatibility_mode")
                                 else "Waiting for playback confirmation")
        elif e._message:
            self.np_title.setText(e._message)
            self.np_badge.hide()
            self.np_bar.setRange(0, 0); self.np_time.setText("")
        elif e._casting:
            self.np_title.setText(f"Preparing: {e.now_title}…")
            self.np_badge.hide()
            self.np_bar.setRange(0, 0); self.np_time.setText("")
        elif not e._now_path:
            self.np_title.setText("Another device is using the TV." if e.other_sender_plays()
                                  else "Nothing playing.")
            self.np_badge.hide()
            self.np_bar.setRange(0, 1000); self.np_bar.setValue(0); self.np_time.setText("")
        else:
            self.np_title.setText(e._display_title)
            self._render_np()
        if e._receiver_unreachable and request.get("state") not in ("accepted", "starting", "failed"):
            self.np_time.setText("Cast receiver unreachable · last known position " + fmt_time(e.playback_position()))
        # track-selection buttons + cast button + auto-next mirror engine state
        target_caps = getattr(e.active, "capabilities", None)
        caps = {key: getattr(target_caps, key, True) for key in
                ("pause", "seek", "audio_selection", "subtitle_selection", "chapters")}
        self.remote.set_playback_capabilities(caps)
        self.b_chapters.setVisible(caps["chapters"] and bool(e._media.get("chapters")))
        self.b_audio.setVisible(caps["audio_selection"] and len(e._media.get("audio", [])) > 1)
        self.b_subs.setVisible(caps["subtitle_selection"] and bool(e._media.get("subs")))
        self.b_cast.setEnabled(not e._casting)
        if self.autonext_cb.isChecked() != e.auto_next:
            self.autonext_cb.blockSignals(True)
            self.autonext_cb.setChecked(e.auto_next)
            self.autonext_cb.blockSignals(False)
        self._sync_target_box()
        self.remote.set_target_label(e.active_target_name())
        on = e.has_tv_keys()
        # transport stays enabled; TV keys gated; volume also via Cast
        self.remote.set_tv_enabled(on, on or e.volume_via_target())
        self.tv_status.setText((e._tv_text or "TV: …") if on else _no_tv_text(e))

    def _sync_compatibility_reset(self, request):
        show = bool(request.get("state") == "playing"
                    and request.get("compatibility_mode") == "1080p"
                    and (request.get("compatibility_saved") is True
                         or request.get("compatibility_learned") is True)
                    and not request.get("compatibility_reset")
                    and isinstance(request.get("id"), str))
        self._compatibility_reset_request_id = request.get("id") if show else None
        learned = request.get("compatibility_learned") is True
        self.b_compatibility_reset.setText(
            "Retry original resolution now" if learned else "Try original resolution next time")
        self.b_compatibility_reset.setToolTip(
            "Clear this learned preference and retry the current media at source resolution."
            if learned else
            "Try this file at source resolution on its next playback, bypassing learned 1080p preferences. Current playback continues.")
        self.b_compatibility_reset.setVisible(show)

    def _reset_compatibility(self):
        request_id = self._compatibility_reset_request_id
        if not request_id:
            return
        if self.connected_mode:
            self.remote_controller.command("compatibility_reset", request_id=request_id)
            self.statusBar().showMessage(
                "Clearing the saved choice for the next playback…", 4000)
            return
        result = self.engine.web_do("compatibility_reset", {"request_id": request_id})
        if isinstance(result, dict) and result.get("ok"):
            self.statusBar().showMessage(result.get("message", "Saved choice cleared"), 6000)
        else:
            self.statusBar().showMessage(
                result.get("error", "Could not clear the saved choice")
                if isinstance(result, dict) else "Could not clear the saved choice", 6000)

    def _sync_compatibility_retry(self, request):
        show = bool(request.get("state") == "playing"
                    and request.get("compatibility_available") is True
                    and not request.get("compatibility_mode")
                    and isinstance(request.get("id"), str))
        self._compatibility_retry_request_id = request.get("id") if show else None
        self.b_compatibility_retry.setVisible(show)

    def _retry_compatibility(self):
        request_id = self._compatibility_retry_request_id
        if not request_id:
            return
        if self.connected_mode:
            self.remote_controller.command("compatibility_retry", request_id=request_id)
            self.statusBar().showMessage("Retrying playback at 1080p…", 4000)
            return
        result = self.engine.web_do("compatibility_retry", {"request_id": request_id})
        if isinstance(result, dict) and result.get("ok"):
            self.statusBar().showMessage(result.get("message", "Retrying at 1080p…"), 5000)
        else:
            self.statusBar().showMessage(
                result.get("error", "Could not retry playback at 1080p")
                if isinstance(result, dict) else "Could not retry playback at 1080p", 6000)

    def _render_np(self):
        e = self.engine
        pos, dur, state = e.playback_position(), e._np_dur, e._np_state
        self.np_badge.setVisible(e.now_live)
        if e.now_live:
            self.np_bar.setRange(0, 0)   # live: no real duration/seek
            mark = state.lower() if state and state != "PLAYING" else "live"
            self.np_time.setText(f"{fmt_time(pos)}  ·  {mark}")
        elif dur > 0:
            self.np_bar.setRange(0, dur); self.np_bar.setValue(min(int(pos), dur))
            tail = f"  ·  {state.lower()}" if state and state != "PLAYING" else ""
            self.np_time.setText(f"{fmt_time(pos)} / {fmt_time(dur)}{tail}")
        else:
            self.np_bar.setRange(0, 0)   # unknown duration (still buffering)
            self.np_time.setText(state.lower())

    def _sync_target_box(self):
        """Mirror the engine's target selection in the picker (rebuild only if the
        target list changed, e.g. a cast was added from the phone)."""
        targets = config.CFG.get("targets", [])
        if self.target_box.count() != len(targets):
            self._reload_targets()
        if self.target_box.currentIndex() != self.engine.target_index:
            self.target_box.blockSignals(True)
            self.target_box.setCurrentIndex(self.engine.target_index)
            self.target_box.blockSignals(False)


def _no_tv_text(engine):
    if not engine.volume_via_target():
        return "No TV paired"
    what = "the Cast device" if engine.target == "cast" else engine.active.name
    return f"Volume keys control {what}"


