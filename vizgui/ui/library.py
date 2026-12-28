"""Streaming-style library view: Continue watching row, show/movie poster
grids, and a show page with seasons, episodes and next-up.

Data comes from a small provider so the same widget works standalone (local
library + artwork modules) and connected (the server's /api/library)."""
import math
from collections import OrderedDict

from PySide6.QtCore import (
    QAbstractListModel, QModelIndex, QSettings, Qt, QSize, QTimer, Signal,
)
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QFrame, QHBoxLayout,
    QLabel, QLineEdit, QListView, QListWidget,
    QListWidgetItem, QPushButton, QScrollArea, QStackedWidget, QVBoxLayout,
    QWidget,
)

from .. import profiles
from ..helpers import fmt_time
from ..library import SORTS, sort_items
from ..qtasync import run_async
from ..qtpopups import show_dialog

POSTER = QSize(132, 198)
KEY_ROLE = Qt.UserRole
DATA_ROLE = Qt.UserRole + 1
SCAN_POLL_MS = 3000    # while the library rescans in the background
TILE_CACHE = 600       # decorated tiles kept; a few screens' worth
ART_QUEUE = 120        # pending poster fetches; older ones (scrolled past) drop


class LocalProvider:
    """Standalone mode: read the library in this process."""

    def browse(self, source_index, sub=""):
        from ..webremote import web_browse
        return web_browse(int(source_index), sub)

    def search(self, source_index, query):
        from ..webremote import web_search
        return web_search(int(source_index), query)

    def overview(self, refresh=False):
        from ..webremote import web_library
        return web_library(refresh, profiles.mine())

    def show(self, key):
        from ..webremote import web_library_show
        return web_library_show(key, profiles.mine())

    def up_next(self, path):
        from ..webremote import web_up_next
        return web_up_next(path, who=profiles.mine())

    def movie(self, key):
        from ..webremote import web_library_movie
        return web_library_movie(key, profiles.mine())

    def art(self, key):
        from .. import artwork
        from ..library import LIBRARY
        item = LIBRARY.item(key)
        path = artwork.poster_path(item) if item else None
        if not path:
            return None
        with open(path, "rb") as f:
            return f.read()

    def still(self, path):
        """The picture of an episode file inside the configured sources."""
        from ..webremote import episode_picture, web_path_ok
        if not web_path_ok(path):
            return None
        found = episode_picture(path)
        if not found:
            return None
        with open(found, "rb") as f:
            return f.read()

    def rename(self, oids, title, year=None):
        """Save (or clear, title None) a title override in this app's config."""
        from copy import deepcopy
        from .. import artwork, config, library
        from ..config import save_config
        oids, title, year = library.validate_override(oids, title, year)
        before = library.LIBRARY.keys_for(oids)
        cfg = library.set_override(deepcopy(config.CFG), oids, title, year)
        save_config(cfg)
        config.CFG = cfg
        for key in set(before + library.LIBRARY.keys_for(oids)):
            artwork.forget(key)
        return {"ok": True}


class ServerProvider:
    """Connected mode: ask the VizGui server."""

    def __init__(self, client, server_info=lambda: {}):
        self.client = client
        self.server_info = server_info       # -> the connected server's identity

    def rename(self, oids, title, year=None):
        return self.client.manage_sources(self.server_info() or {}, "library_rename",
                                          oids=oids, title=title, year=year)

    def overview(self, refresh=False):
        return self.client.library(refresh)

    def show(self, key):
        return self.client.library_show(key)

    def up_next(self, path):
        return self.client.up_next(path)

    def movie(self, key):
        return self.client.library_movie(key)

    def art(self, key):
        return self.client.art(key)

    def browse(self, source_index, sub=""):
        return self.client.browse(source_index, sub)

    def search(self, source_index, query):
        return self.client.search(source_index, query)

    def still(self, path):
        return self.client.still(path)


def _placeholder(title):
    pm = QPixmap(POSTER)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    g = QLinearGradient(0, 0, POSTER.width(), POSTER.height())
    g.setColorAt(0, QColor("#26304a")); g.setColorAt(1, QColor("#151922"))
    p.setBrush(g); p.setPen(Qt.NoPen)
    p.drawRoundedRect(pm.rect(), 10, 10)
    f = QFont(); f.setBold(True); f.setPointSize(11)
    p.setFont(f); p.setPen(QColor("#aab3c2"))
    p.drawText(pm.rect().adjusted(10, 10, -10, -10),
               Qt.AlignCenter | Qt.TextWordWrap, title)
    p.end()
    return pm


def _fit_poster(pm):
    """Crop and scale artwork to tile size once, so big posters aren't kept."""
    scaled = pm.scaled(POSTER, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x = (scaled.width() - POSTER.width()) // 2
    y = (scaled.height() - POSTER.height()) // 2
    return scaled.copy(x, y, POSTER.width(), POSTER.height())


def _decorate(base, pct=0.0, check=False):
    """Poster with a progress bar and/or watched badge painted on."""
    pm = QPixmap(POSTER)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    if base.size() != POSTER:
        base = _fit_poster(base)
    p.drawPixmap(0, 0, base)
    if pct > 0:
        h = 5
        p.fillRect(0, POSTER.height() - h, POSTER.width(), h, QColor(0, 0, 0, 160))
        p.fillRect(0, POSTER.height() - h, int(POSTER.width() * min(pct, 1.0)), h,
                   QColor("#e5484d"))
    if check:
        p.setBrush(QColor(0, 0, 0, 190)); p.setPen(Qt.NoPen)
        p.drawRoundedRect(POSTER.width() - 30, 6, 24, 20, 8, 8)
        f = QFont(); f.setBold(True); p.setFont(f)
        p.setPen(QColor("#7ee08a"))
        p.drawText(POSTER.width() - 30, 6, 24, 20, Qt.AlignCenter, "✓")
    p.end()
    return pm


class PosterModel(QAbstractListModel):
    """One section's tiles. Posters are drawn only when Qt asks for a visible
    tile, so a library of thousands costs no more than the screen shows."""

    def __init__(self, view, section, parent=None):
        super().__init__(parent)
        self.view = view               # LibraryView: art cache and tile text
        self.section = section
        self.items = []
        self.rows = {}                 # key -> [row]

    def set_items(self, items):
        self.beginResetModel()
        self.items = list(items)
        self.rows = {}
        for i, it in enumerate(self.items):
            self.rows.setdefault(it["key"], []).append(i)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid() or index.row() >= len(self.items):
            return None
        it = self.items[index.row()]
        if role == Qt.DisplayRole:
            return self.view._tile_text(it, self.section)
        if role == Qt.DecorationRole:
            return self.view._tile_icon(it, self.section)
        if role == KEY_ROLE:
            return it["key"]
        if role == DATA_ROLE:
            return it
        if role == Qt.ToolTipRole:
            return it["title"] + (f" ({it['year']})" if it.get("year") else "")
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignHCenter | Qt.AlignTop)
        return None

    def art_ready(self, key):
        for r in self.rows.get(key, ()):
            i = self.index(r)
            self.dataChanged.emit(i, i, [Qt.DecorationRole])


class PosterGrid(QListView):
    """Icon-mode list that grows to fit its rows (grid) or scrolls sideways
    (row), so several can stack inside one scroll area."""

    def __init__(self, row=False, parent=None):
        super().__init__(parent)
        self.row = row
        self.setViewMode(QListView.IconMode)
        self.setIconSize(POSTER)
        lines = self.fontMetrics().lineSpacing() * 2
        self.setGridSize(QSize(POSTER.width() + 18, POSTER.height() + lines + 30))
        self.setMovement(QListView.Static)
        self.setResizeMode(QListView.Adjust)
        self.setUniformItemSizes(True)
        self.setWordWrap(False)              # two fixed lines: title + subtitle
        self.setTextElideMode(Qt.ElideRight)
        self.setSelectionMode(QListView.SingleSelection)
        self.setFrameShape(QFrame.NoFrame)
        self.setObjectName("posters")      # transparent: posters sit on the card
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        if row:
            self.setFlow(QListView.LeftToRight)
            self.setWrapping(False)
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            self.setFixedHeight(self.gridSize().height() + 22)
        else:
            self.setWrapping(True)
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

    def count(self):
        return self.model().rowCount() if self.model() else 0

    def fit(self):
        if self.row:
            return
        per_row = max(1, self.viewport().width() // self.gridSize().width())
        rows = math.ceil(self.count() / per_row) if self.count() else 0
        self.setFixedHeight(rows * self.gridSize().height() + 8)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit()


def scan_note(result):
    """One line about a running scan: how far it got, or that a source has
    stopped answering. Empty when there's nothing to say."""
    if not result.get("scanning"):
        return ""
    prog = result.get("progress") or {}
    name = prog.get("name") or ""
    if result.get("stalled"):
        mins = max(1, int(result["stalled"]) // 60)
        who = name or "A media source"
        return (f"{who} isn't responding (nothing for {mins} min). VizGui keeps "
                "waiting; check that the NAS and network are up.")
    if "found" in prog:
        found = f"{prog['found']:,} shows and movies so far"
        return f"Scanning {name}… {found}" if name else f"Scanning… {found}"
    return ""


class LibraryView(QWidget):
    """Home (rows + grids) and show page in a stack."""
    play_requested = Signal(str, int)      # path, resume seconds (-1: start over)
    status = Signal(str)
    add_media = Signal()                   # the empty state's "add a folder" button

    def __init__(self, provider, parent=None, add_label="Add a media folder…"):
        super().__init__(parent)
        self.provider = provider
        self.data = None
        self.show_data = None
        self._seq = 0
        self._show_seq = 0
        self._art = {}            # key -> tile-sized QPixmap (or None when missing)
        self._art_queue = []      # newest last: what is on screen now goes first
        self._art_busy = set()   # keys being fetched
        self._tiles = OrderedDict()   # (key, pct, check, has_art) -> QPixmap, LRU

        root = QVBoxLayout(self); root.setContentsMargins(0, 0, 0, 0)
        self.stack = QStackedWidget(); root.addWidget(self.stack)

        # ---- home ----
        home = QWidget(); hv = QVBoxLayout(home); hv.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        self.search = QLineEdit(); self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("Search shows and movies…")
        self.search.textChanged.connect(lambda _: self._filter_timer.start())
        self.b_rescan = QPushButton("⟳ Rescan")
        self.b_rescan.setToolTip("Look for new files and retry missing artwork")
        self.b_rescan.clicked.connect(lambda: self.load(refresh=True))
        self.src_filter = QComboBox()
        self.src_filter.setToolTip("Show the library from one source or all of them")
        self.src_filter.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.src_filter.addItem("All sources", None)
        self.src_filter.currentIndexChanged.connect(lambda _: self._render())
        self.sort_box = QComboBox()
        self.sort_box.setToolTip("Sort shows and movies")
        self.sort_box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        for mode, label in SORTS:
            self.sort_box.addItem(label, mode)
        saved = QSettings("vizgui", "library").value("sort", "title")
        self.sort_box.setCurrentIndex(max(self.sort_box.findData(saved), 0))
        self.sort_box.currentIndexChanged.connect(self._sort_changed)
        top.addWidget(self.search, 1); top.addWidget(self.sort_box)
        top.addWidget(self.src_filter); top.addWidget(self.b_rescan)
        hv.addLayout(top)
        self._filter_timer = QTimer(self); self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(150); self._filter_timer.timeout.connect(self._render)

        self.msg = QLabel(); self.msg.setObjectName("status"); self.msg.setWordWrap(True)
        hv.addWidget(self.msg)
        scroll = QScrollArea(); scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setObjectName("flat")
        body = QWidget(); self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 0, 6, 0)
        # empty state: what to do next, not just "nothing here"
        self.empty = QFrame(); self.empty.setObjectName("empty")
        ev = QVBoxLayout(self.empty); ev.setContentsMargins(4, 18, 4, 18); ev.setSpacing(8)
        self.empty_head = QLabel(); self.empty_head.setObjectName("emptyhead")
        self.empty_body = QLabel(); self.empty_body.setObjectName("status")
        self.empty_body.setWordWrap(True)
        self.b_add_media = QPushButton(add_label); self.b_add_media.setProperty("class", "accent")
        self.b_add_media.clicked.connect(self.add_media)
        erow = QHBoxLayout(); erow.addWidget(self.b_add_media); erow.addStretch(1)
        ev.addWidget(self.empty_head); ev.addWidget(self.empty_body); ev.addLayout(erow)
        self.empty.hide()
        self.body.addWidget(self.empty)
        self.sections = {}
        for name, title, row in (("continue", "Continue watching", True),
                                 ("shows", "Shows", False),
                                 ("movies", "Movies", False)):
            lbl = QLabel(title); lbl.setObjectName("title")
            grid = PosterGrid(row=row)
            grid.setModel(PosterModel(self, name, grid))
            grid.activated.connect(self._activated)
            grid.clicked.connect(self._activated)
            self.body.addWidget(lbl); self.body.addWidget(grid)
            self.sections[name] = (lbl, grid)
        self.body.addStretch(1)
        scroll.setWidget(body)
        hv.addWidget(scroll, 1)
        self.stack.addWidget(home)

        # ---- show page ----
        page = QWidget(); pv = QVBoxLayout(page); pv.setContentsMargins(0, 0, 0, 0)
        back = QPushButton("← Library"); back.clicked.connect(self.go_home)
        self.b_rename = QPushButton("✎ Rename…"); self.b_rename.clicked.connect(self._rename)
        self.b_rename.setToolTip("Fix the title or year (also used to look up the poster)")
        brow = QHBoxLayout(); brow.addWidget(back); brow.addStretch(1)
        brow.addWidget(self.b_rename); pv.addLayout(brow)
        head = QHBoxLayout()
        self.d_poster = QLabel(); self.d_poster.setFixedSize(POSTER)
        head.addWidget(self.d_poster, 0, Qt.AlignTop)
        info = QVBoxLayout()
        self.d_title = QLabel(); self.d_title.setWordWrap(True)
        self.d_title.setStyleSheet("font-size: 20px; font-weight: 700; color: #eef1f5;")
        self.d_meta = QLabel(); self.d_meta.setObjectName("dim")
        self.d_over = QLabel(); self.d_over.setWordWrap(True)
        self.d_over.setAlignment(Qt.AlignTop | Qt.AlignLeft)
        self.d_play = QPushButton(); self.d_play.setProperty("class", "accent")
        self.d_play.clicked.connect(self._play_next)
        self.d_restart = QPushButton("Start over")
        self.d_restart.clicked.connect(self._play_from_start)
        arow = QHBoxLayout(); arow.addWidget(self.d_play); arow.addWidget(self.d_restart)
        arow.addStretch(1)
        for w in (self.d_title, self.d_meta, self.d_over):
            info.addWidget(w)
        info.addLayout(arow); info.addStretch(1)
        head.addLayout(info, 1)
        pv.addLayout(head)
        srow = QHBoxLayout()
        self.season_box = QComboBox(); self.season_box.currentIndexChanged.connect(self._show_season)
        self.season_box.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.season_box.setMinimumWidth(200)
        srow.addWidget(self.season_box); srow.addStretch(1)
        self.b_play_ep = QPushButton("Play episode"); self.b_play_ep.clicked.connect(self._play_selected)
        srow.addWidget(self.b_play_ep)
        pv.addLayout(srow)
        self.episodes = QListWidget()
        self.episodes.itemActivated.connect(lambda it: self._play_episode(it.data(DATA_ROLE)))
        self.episodes.itemDoubleClicked.connect(lambda it: self._play_episode(it.data(DATA_ROLE)))
        pv.addWidget(self.episodes, 1)
        self.episodes.setMinimumHeight(140)
        # In a short window the show page scrolls rather than forcing the
        # main window taller than the screen.
        page_scroll = QScrollArea(); page_scroll.setObjectName("flat")
        page_scroll.setWidgetResizable(True); page_scroll.setFrameShape(QFrame.NoFrame)
        page_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        page_scroll.setWidget(page)
        self.stack.addWidget(page_scroll)
        self._movie = None

    # ── loading ──
    def load(self, refresh=False):
        self._seq += 1
        seq = self._seq
        if refresh:
            self._art.clear()
            self._tiles.clear()
        if self.data is None or refresh:
            self.msg.setText("Rescanning…" if refresh else "Loading library…")
        self.b_rescan.setEnabled(False)

        def done(result):
            if seq != self._seq:
                return
            self._show_scanning(isinstance(result, dict) and bool(result.get("scanning")))
            if isinstance(result, Exception) or not isinstance(result, dict) or not result.get("ok"):
                err = result.get("error") if isinstance(result, dict) else None
                self.msg.setText(err or "Could not load the library.")
                return
            self.data = result
            errs = [f"{e.get('name') or 'Source %d' % (e.get('src', 0) + 1)}: {e.get('error')}"
                    for e in result.get("errors", [])]
            note = scan_note(result)
            self.msg.setText(" · ".join(([note] if note else []) + errs))
            self.msg.setVisible(bool(note or errs))
            if result.get("scanning"):
                # Shown from the last scan; reload once the rescan behind it ends.
                # Bound to the view: the timer is dropped if the view goes away.
                QTimer.singleShot(SCAN_POLL_MS, self, lambda: seq == self._seq and self.load())
            self._set_sources(result.get("sources") or [])
            self._render()
            key = getattr(self, "_reopen_movie", None)
            self._reopen_movie = None
            movie = next((m for m in result.get("movies", []) if m["key"] == key), None)
            if movie is not None and self._movie and self._movie["key"] == key:
                self.open_movie(movie)

        run_async(lambda: self._safe(self.provider.overview, refresh), done)

    def _show_scanning(self, scanning):
        """Rescan says what's happening instead of just greying out: a big
        NAS can take minutes, and the library stays usable meanwhile."""
        self.b_rescan.setEnabled(not scanning)
        self.b_rescan.setText("⟳ Scanning…" if scanning else "⟳ Rescan")
        self.b_rescan.setToolTip(
            "VizGui is checking your folders for new videos. You can keep "
            "browsing; new titles appear when it finishes." if scanning
            else "Look for new files and retry missing artwork")

    def _set_sources(self, sources):
        """Refill the source filter if the server's source list changed."""
        names = [s.get("name", "") for s in sources]
        current = [self.src_filter.itemText(i) for i in range(1, self.src_filter.count())]
        if names == current:
            return
        keep = self.src_filter.currentData()
        self.src_filter.blockSignals(True)
        self.src_filter.clear()
        label = "All sources" if len(sources) != 1 else f"Source: {names[0]}"
        self.src_filter.addItem(label, None)
        if len(sources) > 1:
            for s in sources:
                self.src_filter.addItem(s.get("name", ""), s.get("i"))
        i = self.src_filter.findData(keep) if keep is not None else 0
        self.src_filter.setCurrentIndex(max(i, 0))
        self.src_filter.blockSignals(False)

    def _sort_changed(self, _):
        QSettings("vizgui", "library").setValue("sort", self.sort_box.currentData())
        self._render()

    def source_name(self, src):
        for s in (self.data or {}).get("sources") or []:
            if s.get("i") == src:
                return s.get("name", "")
        return ""

    @staticmethod
    def _safe(fn, *a):
        try:
            return fn(*a)
        except Exception as e:     # surfaced as a message, never a crash
            return {"ok": False, "error": str(e)}

    def refresh_progress(self):
        """Re-read progress (cheap) after playback changes, keeping scroll."""
        if self.data is not None:
            self.load()
        if self.stack.currentIndex() == 1 and self.show_data:
            self.open_show(self.show_data["key"], keep_season=True)

    # ── home rendering ──
    def _render(self):
        if not self.data:
            return
        words = self.search.text().lower().split()

        src = self.src_filter.currentData()

        def ok(it):
            if src is not None and it.get("src") != src:
                return False
            hay = f"{it['title']} {it.get('year') or ''}".lower()
            return all(w in hay for w in words)

        cont = [] if words else [c for c in self.data.get("continue", []) if ok(c)]
        mode = self.sort_box.currentData()
        shows = sort_items([s for s in self.data.get("shows", []) if ok(s)], mode)
        movies = sort_items([m for m in self.data.get("movies", []) if ok(m)], mode)
        self._fill("continue", cont)
        self._fill("shows", shows)
        self._fill("movies", movies)
        nothing = not (cont or shows or movies)
        scanning = bool(self.data.get("scanning"))   # a first scan: more is coming
        self.empty.setVisible(nothing and not words and not scanning)
        if nothing and words:
            self.msg.setText("No matches.")
            self.msg.setVisible(True)
        elif nothing and not scanning:
            self._show_empty()

    def _show_empty(self):
        """The library has no videos: say why, and offer the fix."""
        names = [s.get("name") or "?" for s in (self.data or {}).get("sources") or []]
        if not names:
            self.empty_head.setText("No media folders yet")
            self.empty_body.setText(
                "Tell VizGui where your videos are: a folder on this computer, "
                "an external drive or a NAS share.")
        else:
            shown = ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")
            self.empty_head.setText("No videos found yet")
            self.empty_body.setText(
                f"VizGui looked in {shown} and found no video files. Add another "
                "folder, or copy videos in and click ⟳ Rescan.")

    def _tile_text(self, it, section):
        if it["kind"] == "show":
            if section == "continue":
                return f"{it['title']}\n{(it.get('next') or {}).get('label', '')}"
            # The Shows grid is the catalog: always the size; progress is the
            # poster's bar/✓ and next-up lives in Continue watching.
            n = it["total"]
            return f"{it['title']}\n{n} episode{'s' if n != 1 else ''}"
        sub = f"Resume {fmt_time(it['pos'])}" if (section == "continue" and it.get("pos")) \
            else (str(it["year"]) if it.get("year") else "")
        return f"{it['title']}\n{sub}"

    @staticmethod
    def _progress(it):
        n = it.get("next") if it["kind"] == "show" else it
        if not n or not n.get("dur") or not n.get("pos") or n.get("finished"):
            return 0.0
        return n["pos"] / n["dur"]

    def _fill(self, section, items):
        lbl, grid = self.sections[section]
        grid.model().set_items(items)
        lbl.setVisible(bool(items)); grid.setVisible(bool(items))
        grid.fit()

    # ── artwork ──
    def _tile_icon(self, it, section):
        """The decorated poster for a tile Qt is about to paint."""
        pct = self._progress(it) if section == "continue" or it["kind"] == "movie" else 0.0
        check = (it.get("state") == "done") if it["kind"] == "show" else bool(it.get("finished"))
        key = it["key"]
        if key not in self._art:
            self._want_art(key)
        base = self._art.get(key)
        tile = (key, round(pct, 3), check, base is not None)
        pm = self._tiles.get(tile)
        if pm is None:
            pm = _decorate(base or _placeholder(it["title"]), pct, check)
            self._tiles[tile] = pm
            if len(self._tiles) > TILE_CACHE:
                self._tiles.popitem(last=False)
        else:
            self._tiles.move_to_end(tile)
        return pm

    def _want_art(self, key):
        if key in self._art_busy:
            return
        if key in self._art_queue:
            self._art_queue.remove(key)
        self._art_queue.append(key)
        del self._art_queue[:-ART_QUEUE]
        self._pump_art()

    def _pump_art(self):
        while len(self._art_busy) < 3 and self._art_queue:
            key = self._art_queue.pop()
            self._art_busy.add(key)

            def done(data, key=key):
                self._art_busy.discard(key)
                pm = None
                if isinstance(data, (bytes, bytearray)) and data:
                    pm = QPixmap(); pm.loadFromData(bytes(data))
                    pm = None if pm.isNull() else _fit_poster(pm)
                self._art[key] = pm
                if pm is not None:
                    for _lbl, grid in self.sections.values():
                        grid.model().art_ready(key)
                    if self.show_data and self.show_data.get("key") == key \
                            or self._movie and self._movie.get("key") == key:
                        self.d_poster.setPixmap(_decorate(pm))
                self._pump_art()

            run_async(lambda key=key: self._safe_art(key), done)

    def _safe_art(self, key):
        try:
            return self.provider.art(key)
        except Exception:
            return None

    def _poster_for(self, key, title):
        pm = self._art.get(key)
        if key not in self._art:
            self._want_art(key)
        return _decorate(pm or _placeholder(title))

    # ── navigation ──
    def _activated(self, w):
        it = w.data(DATA_ROLE)
        if not it:
            return
        if it["kind"] == "show":
            self.open_show(it["key"])
        else:
            self.open_movie(it)

    def go_home(self):
        self.show_data = None
        self._movie = None
        self.stack.setCurrentIndex(0)

    def open_movie(self, m):
        self.show_data = None
        self._movie = m
        self.d_poster.setPixmap(self._poster_for(m["key"], m["title"]))
        self.d_title.setText(m["title"])
        self.d_meta.setText(" · ".join(x for x in (
            str(m["year"]) if m.get("year") else "",
            self.source_name(m.get("src")),
            "Watched" if m.get("finished") else (f"Stopped at {fmt_time(m['pos'])}" if m.get("pos") else ""),
        ) if x))
        self.d_over.setText("")
        resumable = bool(m.get("pos")) and not m.get("finished")
        self.d_play.setText(f"▶ Resume {fmt_time(m['pos'])}" if resumable else "▶ Play")
        self.d_play.setEnabled(True)
        self.d_restart.setVisible(resumable)
        self.season_box.setVisible(False); self.b_play_ep.setVisible(False)
        self.episodes.clear(); self.episodes.setVisible(False)
        self.stack.setCurrentIndex(1)

    def open_show(self, key, keep_season=False):
        self._show_seq += 1
        seq = self._show_seq
        prev_season = self.season_box.currentIndex() if keep_season else None
        self._movie = None
        if not keep_season:
            self.d_title.setText("Loading…"); self.d_meta.setText(""); self.d_over.setText("")
            self.episodes.clear()
            self.stack.setCurrentIndex(1)

        def done(s):
            if seq != self._show_seq:
                return
            if not isinstance(s, dict) or not s.get("ok"):
                self.d_title.setText((s or {}).get("error") or "Could not load show.")
                return
            self.show_data = s
            self.d_poster.setPixmap(self._poster_for(s["key"], s["title"]))
            self.d_title.setText(s["title"])
            n_seasons = len(s["seasons"])
            self.d_meta.setText(" · ".join(x for x in (
                str(s["year"]) if s.get("year") else "",
                f"{n_seasons} season{'s' if n_seasons != 1 else ''}",
                s.get("source") or self.source_name(s.get("src")),
                f"{s['watched']}/{s['total']} watched") if x))
            self.d_over.setText(s.get("overview") or "")
            n = s.get("next")
            if n:
                if n.get("pos") and not n.get("finished"):
                    label = f"▶ Resume {n['label']} · {fmt_time(n['pos'])}"
                else:
                    label = f"▶ {'Start' if s['state'] == 'new' else 'Play'} {n['label']}"
                self.d_play.setText(label); self.d_play.setEnabled(True)
            else:
                self.d_play.setText("All watched"); self.d_play.setEnabled(False)
            self.d_restart.setVisible(bool(n and n.get("pos") and not n.get("finished")))
            self.season_box.setVisible(True); self.b_play_ep.setVisible(True)
            self.episodes.setVisible(True)
            self.season_box.blockSignals(True)
            self.season_box.clear()
            for se in s["seasons"]:
                done_mark = " ✓" if se["watched"] == se["total"] else ""
                self.season_box.addItem(f"{se['label']}  ({se['watched']}/{se['total']}){done_mark}")
            idx = prev_season if prev_season is not None and 0 <= prev_season < n_seasons else next(
                (i for i, se in enumerate(s["seasons"]) if n and se["season"] == n.get("season")), 0)
            self.season_box.setCurrentIndex(idx)
            self.season_box.blockSignals(False)
            self._show_season(idx)

        run_async(lambda: self._safe(self.provider.show, key), done)

    def _show_season(self, idx):
        self.episodes.clear()
        s = self.show_data
        if not s or not (0 <= idx < len(s["seasons"])):
            return
        nxt = (s.get("next") or {}).get("path")
        target = None
        for ep in s["seasons"][idx]["episodes"]:
            num = f"E{ep['episode']:02d}" if ep.get("episode") is not None else "   "
            title = ep.get("title") or (
                f"Episode {ep['episode']}" if ep.get("episode") is not None else ep["label"])
            if ep.get("finished"):
                tail = "  ✓"
            elif ep.get("pos") and ep.get("dur"):
                tail = f"  ·  {fmt_time(ep['pos'])} / {fmt_time(ep['dur'])}"
            else:
                tail = ""
            w = QListWidgetItem(f"{num}   {title}{tail}")
            w.setData(DATA_ROLE, ep)
            if ep["path"] == nxt:
                f = w.font(); f.setBold(True); w.setFont(f)
                w.setText("▶ " + w.text())
                target = w
            self.episodes.addItem(w)
        if target is not None:
            self.episodes.setCurrentItem(target)
            self.episodes.scrollToItem(target, QListWidget.PositionAtCenter)

    # ── title overrides ──
    def _rename(self):
        it = self._movie or self.show_data
        if not it or not it.get("members"):
            return
        client = getattr(self.provider, "client", None)
        if client is not None:
            from .admin_pairing import ensure_admin
            ensure_admin(self, client, lambda: self._rename_dialog(it))
        else:
            self._rename_dialog(it)

    def _rename_dialog(self, it):
        dlg = QDialog(self)
        dlg.setWindowTitle("Rename")
        form = QFormLayout(dlg)
        title = QLineEdit(it["title"]); title.selectAll()
        year = QLineEdit(str(it["year"]) if it.get("year") else "")
        year.setPlaceholderText("optional"); year.setMaximumWidth(90)
        form.addRow("Title:", title)
        form.addRow("Year:", year)
        hint = QLabel("Renaming a show to the same title as another show combines "
                      "them into one. The poster is looked up again.")
        hint.setObjectName("status"); hint.setWordWrap(True)
        form.addRow(hint)
        error = QLabel(); error.setWordWrap(True); error.setVisible(False)
        error.setStyleSheet("color: #e8bd65;")
        form.addRow(error)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        reset = bb.addButton("Reset to automatic", QDialogButtonBox.ResetRole)
        reset.setVisible(bool(it.get("custom")))
        form.addRow(bb)

        def submit(new_title):
            y = year.text().strip()
            if new_title is not None and y and not y.isdigit():
                error.setText("Year must be a number."); error.setVisible(True)
                return
            for b in bb.buttons():
                b.setEnabled(False)

            def done(result):
                for b in bb.buttons():
                    b.setEnabled(True)
                if not isinstance(result, dict) or not result.get("ok"):
                    error.setText((result or {}).get("error") or "Could not rename.")
                    error.setVisible(True)
                    return
                dlg.accept()
                self._renamed(it, new_title)

            run_async(lambda: self._safe(self.provider.rename, list(it["members"]),
                                         new_title, int(y) if y and new_title else None),
                      done)

        def save():
            if title.text().strip():
                submit(title.text().strip())
            else:
                error.setText("Enter a title."); error.setVisible(True)

        bb.accepted.connect(save)
        bb.rejected.connect(dlg.reject)
        reset.clicked.connect(lambda: submit(None))
        show_dialog(dlg)

    def _renamed(self, it, new_title):
        self._art.pop(it["key"], None)
        self._tiles.clear()
        self.status.emit(f"Renamed to {new_title}" if new_title else "Title reset")
        self.load()
        if it is self.show_data:
            self.open_show(it["key"], keep_season=True)
        else:
            self._reopen_movie = it["key"]

    # ── playback ──
    def _play_episode(self, ep):
        if ep:
            self.play_requested.emit(ep["path"], 0 if ep.get("finished") else int(ep.get("pos") or 0))

    def _play_next(self):
        if self._movie:
            m = self._movie
            self.play_requested.emit(m["path"], 0 if m.get("finished") else int(m.get("pos") or 0))
        elif self.show_data and self.show_data.get("next"):
            self._play_episode(self.show_data["next"])

    def _play_from_start(self):
        if self._movie:
            self.play_requested.emit(self._movie["path"], -1)
        elif self.show_data and self.show_data.get("next"):
            self.play_requested.emit(self.show_data["next"]["path"], -1)

    def _play_selected(self):
        w = self.episodes.currentItem()
        if w is not None:
            self._play_episode(w.data(DATA_ROLE))

    def play_current(self):
        """Cast selected: play what the show/movie page has highlighted -> played?"""
        if self.stack.currentIndex() != 1:
            return False
        if self._movie:
            self._play_next()
            return True
        w = self.episodes.currentItem()
        if w is not None and w.data(DATA_ROLE):
            self._play_selected()
            return True
        return False
