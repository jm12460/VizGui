"""Library data for QML: home rows, shows, movies, one show's seasons, posters."""
import base64
import datetime

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot
from PySide6.QtGui import QImage
from PySide6.QtQuick import QQuickImageProvider

from ..helpers import fmt_time
from ..qtasync import run_async


def greeting(hour):
    if 5 <= hour < 12:
        return "Good morning."
    if 12 <= hour < 18:
        return "Good afternoon."
    return "Good evening."


def _art(item):
    """``image://art/<key>?<version>``: QML keeps pictures by address, so the
    version (artwork.art_version) makes it ask again for one that changed."""
    key, version = item.get("key"), item.get("art_v")
    return f"image://art/{key}" + (f"?{version}" if version else "") if key else ""


def still_url(path, picture=""):
    """``image://still/<id>`` for an episode file. The path is base64url
    encoded so slashes, spaces and '#' survive the image URL untouched.
    ``picture``: TMDB's name for it, as the version (see _art)."""
    if not path:
        return ""
    version = "?" + "".join(c for c in picture if c.isalnum()) if picture else ""
    token = base64.urlsafe_b64encode(path.encode("utf-8", "surrogateescape")).decode("ascii")
    return "image://still/" + token.rstrip("=") + version


def still_path(token):
    token = token.partition("?")[0]
    padded = token + "=" * (-len(token) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", "surrogateescape")


def _pct(pos, dur):
    return min(pos / dur, 1.0) if pos and dur and dur > 0 else 0.0


def _short_label(label):
    """'S05E05' -> 'S5 E5'; other labels unchanged."""
    if len(label) == 6 and label[0] == "S" and label[3] == "E" and label[1:3].isdigit() \
            and label[4:].isdigit():
        return f"S{int(label[1:3])} E{int(label[4:])}"
    return label


def card(item):
    """A show or movie summary from the library, shaped for a QML card."""
    kind = item.get("kind")
    out = {"key": item.get("key", ""), "kind": kind, "title": item.get("title", ""),
           "year": item.get("year") or 0, "art": _art(item),
           "progress": 0.0, "subtitle": "", "detail": "", "path": "", "resume": 0,
           "added": item.get("added") or 0, "lastWatched": item.get("last_ts") or 0,
           "src": item["src"] if isinstance(item.get("src"), int) else -1}
    if kind == "show":
        nxt = item.get("next") or {}
        out["path"] = nxt.get("path", "")
        out["resume"] = int(nxt.get("pos") or 0)
        out["progress"] = _pct(nxt.get("pos"), nxt.get("dur"))
        label = _short_label(nxt.get("label", ""))
        title = nxt.get("title") or ""
        out["subtitle"] = " · ".join(p for p in (label, title if title != nxt.get("label") else "") if p)
        left = (nxt.get("dur") or 0) - (nxt.get("pos") or 0)
        out["detail"] = (f"{left // 60} min left" if nxt.get("pos") and left > 0
                         else "Up next" if nxt else "")
        out["state"] = item.get("state", "")
        seasons = item.get("seasons") or 0
        count = f"{seasons} season{'s' if seasons != 1 else ''}" if isinstance(seasons, int) and seasons else ""
        watched, total = item.get("watched") or 0, item.get("total") or 0
        progress = ("Watched" if total and watched >= total
                    else f"{watched} of {total} watched" if watched else "")
        out["meta"] = " · ".join(p for p in (str(item["year"]) if item.get("year") else "", count, progress) if p)
    else:
        out["path"] = item.get("path", "")
        out["resume"] = int(item.get("pos") or 0) if not item.get("finished") else 0
        out["progress"] = _pct(item.get("pos"), item.get("dur"))
        out["subtitle"] = f"Movie · {item['year']}" if item.get("year") else "Movie"
        left = (item.get("dur") or 0) - (item.get("pos") or 0)
        out["detail"] = f"{fmt_time(left)} left" if item.get("pos") and left > 0 else ""
        out["meta"] = str(item.get("year") or "")
    return out


def episode_row(ep):
    pos, dur = int(ep.get("pos") or 0), int(ep.get("dur") or 0)
    if ep.get("finished"):
        state = "Watched"
    elif pos and dur > pos:
        state = f"{(dur - pos) // 60} min left"
    else:
        state = ""
    title = ep.get("title") or ""
    label = ep.get("label", "")
    number = ep.get("episode")
    return {"path": ep.get("path", ""), "still": still_url(ep.get("path", ""), str(ep.get("still") or "")),
            "number": str(number) if number is not None else "",
            "title": title if title and title != label else _short_label(label),
            "label": _short_label(label), "state": state, "finished": bool(ep.get("finished")),
            "overview": str(ep.get("overview") or ""),
            "progress": 1.0 if ep.get("finished") else _pct(pos, dur),
            "resume": pos if not ep.get("finished") else 0,
            "length": f"{dur // 60} min" if dur else ""}


def show_page(data):
    """A library show detail, shaped for the show page."""
    seasons = []
    for s in data.get("seasons") or []:
        seasons.append({"label": s.get("label", ""), "season": s.get("season"),
                        "watched": s.get("watched", 0), "total": s.get("total", 0),
                        "episodes": [episode_row(e) for e in s.get("episodes") or []]})
    nxt = data.get("next") or {}
    return {"key": data.get("key", ""), "title": data.get("title", ""),
            "year": data.get("year") or 0, "overview": data.get("overview", ""),
            "source": data.get("source", ""), "art": _art(data),
            "seasons": seasons, "watched": data.get("watched", 0), "total": data.get("total", 0),
            "nextPath": nxt.get("path", ""), "nextResume": int(nxt.get("pos") or 0),
            "nextLabel": " · ".join(p for p in (_short_label(nxt.get("label", "")),
                                                nxt.get("title") or "") if p),
            "nextSeason": nxt.get("season"),
            "members": list(data.get("members") or []), "custom": bool(data.get("custom")),
            "src": data.get("src") if isinstance(data.get("src"), int) else -1,
            "folderRel": data.get("folder_rel")}


def dominant_tint(image, fallback=""):
    """A vivid, mid-dark color from artwork for the background glow: the
    saturation-weighted average of a 24x24 thumbnail, brought to a lightness
    that reads as a glow on the dark ground. ``fallback`` when the image is
    missing or grey."""
    from PySide6.QtGui import QColor
    if image is None or image.isNull() or image.width() < 2:
        return fallback
    small = image.scaled(24, 24)
    total = r = g = b = 0.0
    for y in range(small.height()):
        for x in range(small.width()):
            c = QColor(small.pixel(x, y))
            weight = c.hsvSaturationF() ** 2 * (0.2 + c.valueF())
            r += c.redF() * weight
            g += c.greenF() * weight
            b += c.blueF() * weight
            total += weight
    # Mostly grey or dark artwork (a few colored pixels on a black frame)
    # keeps the default rather than glowing neon.
    if total < small.width() * small.height() * 0.04:
        return fallback
    color = QColor.fromRgbF(r / total, g / total, b / total)
    h, s, _, _ = color.getHslF()
    return QColor.fromHslF(max(h, 0.0), min(0.68, max(s, 0.5)), 0.40).name()


def _picture(media):
    """'4K · H.264 · HDR' style summary of a file's picture."""
    width, height = media.get("width") or 0, media.get("height") or 0
    size = ("4K" if width >= 3200 or height >= 1800 else "1080p" if height >= 1000 or width >= 1800
            else "720p" if height >= 700 or width >= 1200 else f"{height}p" if height else "")
    codec = {"h264": "H.264", "hevc": "HEVC", "av1": "AV1", "vp9": "VP9",
             "mpeg4": "MPEG-4", "mpeg2video": "MPEG-2"}.get(media.get("codec") or "",
                                                           (media.get("codec") or "").upper())
    return " · ".join(p for p in (size, codec, "HDR" if media.get("hdr") else "") if p)


_LANGS = {"eng": "English", "en": "English", "spa": "Spanish", "es": "Spanish", "fre": "French",
          "fra": "French", "fr": "French", "ger": "German", "deu": "German", "de": "German",
          "ita": "Italian", "it": "Italian", "jpn": "Japanese", "ja": "Japanese", "por": "Portuguese",
          "rus": "Russian", "kor": "Korean", "chi": "Chinese", "zho": "Chinese"}


def audio_chip(label):
    """'eng  ·  GalaxyRG - Office.Space…(5.1)' -> 'English 5.1': the language
    and channel layout, without the release's own track title."""
    import re
    layout = re.search(r"\((mono|stereo|5\.1|7\.1)\)\s*$", label or "")
    first = (label or "").split("  ·  ")[0].strip()
    first = re.sub(r"\s*\((mono|stereo|5\.1|7\.1)\)\s*$", "", first)
    name = _LANGS.get(first.lower(), first if len(first) <= 20 else "")
    return " ".join(p for p in (name, layout.group(1) if layout else "") if p) or "Audio"


def movie_page(data):
    """A library movie detail, shaped for the movie page."""
    from .files import size_text
    media = data.get("media") or {}
    duration = int(media.get("duration") or data.get("dur") or 0)
    pos = int(data.get("pos") or 0)
    finished = bool(data.get("finished"))
    left = duration - pos if duration else 0
    if finished:
        state = "Watched"
    elif pos and left > 60:
        state = f"{fmt_time(left)} left"
    else:
        state = ""
    audio = [a for a in media.get("audio") or [] if a]
    chips = [c for c in (_picture(media),
                         (audio_chip(audio[0]) if len(audio) == 1 else f"{len(audio)} audio tracks")
                         if audio else "",
                         f"{media['subtitles']} subtitle{'s' if media['subtitles'] != 1 else ''}"
                         if media.get("subtitles") else "",
                         size_text(data.get("size"))) if c]
    return {"key": data.get("key", ""), "title": data.get("title", ""),
            "year": data.get("year") or 0, "overview": data.get("overview", ""),
            "source": data.get("source", ""), "art": _art(data),
            "path": data.get("path", ""), "file": data.get("file", ""),
            "length": f"{duration // 3600} h {duration % 3600 // 60} min" if duration >= 3600
            else f"{duration // 60} min" if duration else "",
            "resume": pos if pos and not finished and left > 60 else 0,
            "progress": 1.0 if finished else _pct(pos, duration), "state": state,
            "chips": chips, "src": data.get("src") if isinstance(data.get("src"), int) else -1,
            "members": list(data.get("members") or []), "custom": bool(data.get("custom")),
            "folderRel": data.get("folder_rel")}


class LibraryModel(QObject):
    changed = Signal()
    showChanged = Signal()
    upNextChanged = Signal()
    problem = Signal(str)

    def __init__(self, provider, parent=None, clock=datetime.datetime.now, run=run_async,
                 store=None):
        super().__init__(parent)
        self._provider = provider
        self._store = store              # QSettings: the source menu's choice, by name
        self._clock = clock
        self._run = run
        self._rescan_poll = QTimer(self)             # see _loaded
        self._rescan_poll.setSingleShot(True)
        self._rescan_poll.setInterval(1500)
        self._rescan_poll.timeout.connect(lambda: self.load(quiet=not self._loading))
        self._followed = None            # what plays for them, everywhere (see follow)
        self._watched = QTimer(self)
        self._watched.setSingleShot(True)
        self._watched.setInterval(2000)              # its last place is saved by then
        self._watched.timeout.connect(self.catch_up)
        self._loading = False
        self._scanning = False           # from Rescan until the scan behind it has ended
        self._load_seq = 0
        self._data = {"continue": [], "shows": [], "movies": [], "sources": []}
        self._show = {}
        self._show_seq = 0
        self._movie = {}
        self._movie_seq = 0
        self._turn, self._caught_up = 0, {}      # see catch_up
        self._playing = ""                 # the playing file's path, from the playback status
        self._up_next = []
        self._up_next_seq = 0
        self._error = ""
        self._source = -1                  # the top bar's source menu; -1 = all

    def _active_source(self):
        """The chosen source, or -1 (all) when it's gone or there's only one."""
        sources = self._data.get("sources", [])
        if len(sources) > 1 and any(s["index"] == self._source for s in sources):
            return self._source
        return -1

    def _get(name):                      # noqa: N805 - property factory
        def get(self):
            items, src = self._data.get(name, []), self._active_source()
            return items if src < 0 else [i for i in items if i.get("src") == src]
        return get

    def _set_source(self, index):
        if int(index) != self._source:
            self._source = int(index)
            if self._store is not None:
                name = next((s["name"] for s in self._data.get("sources", [])
                             if s["index"] == self._source), "")
                self._store.setValue("library/source", name)
            self.changed.emit()

    def _restore_source(self):
        """The saved choice, by name (indexes shift when sources change)."""
        if self._store is None:
            return
        name = str(self._store.value("library/source", "") or "")
        self._source = next((s["index"] for s in self._data.get("sources", [])
                             if name and s["name"] == name), -1)

    continueItems = Property("QVariantList", _get("continue"), notify=changed)
    shows = Property("QVariantList", _get("shows"), notify=changed)
    movies = Property("QVariantList", _get("movies"), notify=changed)
    del _get
    sources = Property("QVariantList", lambda self: self._data.get("sources", []), notify=changed)
    # Narrows Home, Shows and Movies to one source (-1: every source).
    sourceFilter = Property(int, _active_source, _set_source, notify=changed)
    sourceLabel = Property(str, lambda self: next(
        (s["name"] for s in self._data.get("sources", []) if s["index"] == self._active_source()),
        self._data["sources"][0]["name"] if len(self._data.get("sources", [])) == 1 else "All sources"),
        notify=changed)
    loading = Property(bool, lambda self: self._loading, notify=changed)
    scanning = Property(bool, lambda self: self._scanning, notify=changed)
    error = Property(str, lambda self: self._error, notify=changed)
    greetingText = Property(str, lambda self: greeting(self._clock().hour), notify=changed)
    currentShow = Property("QVariantMap", lambda self: self._show, notify=showChanged)
    movieChanged = Signal()
    currentMovie = Property("QVariantMap", lambda self: self._movie, notify=movieChanged)

    @Slot()
    def refresh(self):
        self.load(refresh=True)

    @Slot()
    def reload(self):
        self.load(refresh=False)

    def someone_else(self):
        """Another person sits here now. What's listed is the last one's: gone
        at once, also when theirs can't be loaded."""
        self._data = {key: rows if key == "sources" else [] for key, rows in self._data.items()}
        show, movie = self._show.get("key"), self._movie.get("key")
        self._show, self._movie = {}, {}
        self.showChanged.emit()
        self.movieChanged.emit()
        if show:
            self.openShow(show)
        if movie:
            self.openMovie(movie)
        self.load()

    # ── after playing ──────────────────────────────────────────────────────

    def follow(self, status):
        """Something of theirs started, stopped or went on to the next, here
        or on another screen: the pages show where they are with it now."""
        now, status = (status or {}).get("now") or {}, status or {}
        plays = [now.get("path") if now.get("state") else None,
                 *((s.get("i"), s.get("who"), s.get("title")) for s in status.get("screens") or []),
                 (status.get("remote_playing") or {}).get("title")]
        if plays != self._followed:
            if self._followed is not None:
                self._watched.start()
            self._followed = plays

    def catch_up(self):
        """Read the lists and the open show or movie again, without a sign of
        loading, and without touching a page where nothing changed."""
        self.load(quiet=not self._loading)
        self._turn += 1
        turn = self._turn
        for name, seq_name, ask, shaped, changed in (
                ("_show", "_show_seq", self._provider.show, show_page, self.showChanged),
                ("_movie", "_movie_seq", self._provider.movie, movie_page, self.movieChanged)):
            page, seq = getattr(self, name), getattr(self, seq_name)
            if not page.get("key") or page.get("loading"):
                continue

            def done(result, name=name, seq_name=seq_name, seq=seq, shaped=shaped, changed=changed):
                if (seq != getattr(self, seq_name) or turn < self._caught_up.get(name, 0)
                        or not isinstance(result, dict) or not result.get("ok")):
                    return                       # (or an answer to an older question)
                self._caught_up[name] = turn
                page = getattr(self, name)
                new = dict(page, **shaped(result))
                if new != page:
                    setattr(self, name, new)
                    changed.emit()
            self._run(lambda ask=ask, key=page["key"]: ask(key), done)

    def load(self, refresh=False, quiet=False):
        if not quiet:
            self._loading = True
            self._scanning = self._scanning or refresh
            self.changed.emit()
        self._load_seq += 1
        provider, seq = self._provider, self._load_seq
        # An older load (from before a rename, say) must not undo a newer one.
        self._run(lambda: provider.overview(refresh),
                  lambda result: self._loaded(result, quiet) if seq == self._load_seq else None)

    def _loaded(self, result, quiet=False):
        if quiet and (not isinstance(result, dict) or result.get("ok") is False):
            if self._scanning:
                self._rescan_poll.start()          # (it may have replaced a check-back)
            return                     # (what's shown stays; the status card says it's gone)
        self._loading, before = False, (self._data, self._scanning)
        self._scanning = isinstance(result, dict) and bool(result.get("scanning"))
        # A scan still running (Refresh, a first scan, the 10-minute rescan):
        # ask again shortly, until it has finished, so removed folders go and
        # new ones show up without leaving the page.
        if self._scanning:
            self._rescan_poll.start()
        else:
            self._rescan_poll.stop()
        if not isinstance(result, dict) or result.get("ok") is False:
            self._error = (result or {}).get("error", "Couldn't load the library") \
                if isinstance(result, dict) else "Couldn't load the library"
            self.problem.emit(self._error)
        else:
            self._error = ""
            self._data = {
                "continue": [card(i) for i in result.get("continue") or []],
                "shows": [card(i) for i in result.get("shows") or []],
                "movies": [card(i) for i in result.get("movies") or []],
                "sources": [{"index": s.get("i", n), "name": s.get("name", "")}
                            for n, s in enumerate(result.get("sources") or [])],
            }
            self._restore_source()
            ended = before[1] and not self._scanning     # what a rescan couldn't reach is said once
            for err in () if quiet and not ended else result.get("errors") or []:
                self.problem.emit(str(err))
            if not result.get("scanning"):
                self._ask_up_next()            # new files or a rename can change the order
        if not quiet or (self._data, self._scanning) != before:
            self.changed.emit()

    def _tint(self, seq, key):
        """Color the open show's page from its poster (async; the poster is
        usually cached already)."""
        provider = self._provider

        def work():
            try:
                data = provider.art(key)
            except Exception:                      # noqa: BLE001 - no tint is fine
                return ""
            image = QImage()
            if data:
                image.loadFromData(data)
            return dominant_tint(image)

        def done(tint):
            if seq == self._show_seq and isinstance(tint, str) and tint:
                self._show = dict(self._show, tint=tint)
                self.showChanged.emit()
        self._run(work, done)

    @Slot(str, result=str)
    def artFor(self, title):
        """The poster of the library show or movie called ``title`` (what's
        playing, read from its file name), or "" when none matches."""
        from ..library import _norm
        want = _norm(title or "")
        if not want:
            return ""
        for item in self._data.get("shows", []) + self._data.get("movies", []):
            if _norm(item.get("title", "")) == want:
                return item.get("art", "")
        return ""

    # ── up next ────────────────────────────────────────────────────────────
    # Asked of whoever plays it (the server, when connected) by the playing
    # file's whole path, exactly as the server gave it: it answers from the
    # order Next uses, whichever page is open. No answer (an older server):
    # nothing is suggested, rather than a guess from the file's name.

    def _set_playing(self, path):
        path = str(path or "")
        if path == self._playing:
            return
        self._playing = path
        self._show_up_next([])
        self._ask_up_next()

    def _show_up_next(self, rows):
        if rows != self._up_next:
            self._up_next = rows
            self.upNextChanged.emit()

    def _ask_up_next(self):
        self._up_next_seq += 1
        seq, path, ask = self._up_next_seq, self._playing, getattr(self._provider, "up_next", None)
        if not path or ask is None:
            return

        def done(result):
            if seq == self._up_next_seq and isinstance(result, dict) and result.get("ok"):
                self._show_up_next([episode_row(e) for e in result.get("episodes") or []])
        self._run(lambda: ask(path), done)

    playingPath = Property(str, lambda self: self._playing, _set_playing, notify=upNextChanged)
    upNext = Property("QVariantList", lambda self: self._up_next, notify=upNextChanged)

    renamed = Signal(str)             # message for the status card

    @Slot(str, str, str, str)
    def rename(self, kind, key, title, year):
        """Give a show or movie the right name (and year), or with an empty
        title go back to the name read from its files. Saved as an override,
        as the classic library's Rename does; the page reloads."""
        page = self._show if kind == "show" else self._movie
        members = page.get("members") or []
        if not members:
            return
        title = " ".join((title or "").split()) or None
        year_value = int(year) if (year or "").strip().isdigit() else None
        provider = self._provider

        def work():
            try:
                return provider.rename(members, title, year_value)
            except Exception as exc:                 # noqa: BLE001 - shown to the user
                return {"ok": False, "error": str(exc)}

        def done(result):
            if isinstance(result, dict) and result.get("ok"):
                self.renamed.emit(f"Renamed to {title}" if title else "Back to the name from the files")
                self.reload()
                (self.openShow if kind == "show" else self.openMovie)(key)
            else:
                self.problem.emit("Couldn't rename: " + str((result or {}).get("error", "no answer")
                                                           if isinstance(result, dict) else "no answer"))
        self._run(work, done)

    @Slot(str)
    def openMovie(self, key):
        """Load a movie's page (its file is probed, so it's async). Until it
        arrives the page shows what the grid already knew."""
        self._movie_seq += 1
        seq = self._movie_seq
        known = next((m for m in self._data.get("movies", []) if m.get("key") == key), {})
        self._movie = {"key": key, "title": known.get("title", ""), "year": known.get("year") or 0,
                       "art": known.get("art", ""), "path": known.get("path", ""),
                       "resume": known.get("resume", 0), "progress": known.get("progress", 0.0),
                       "chips": [], "loading": True, "opened": seq}
        self.movieChanged.emit()
        provider = self._provider

        def done(result):
            if seq != self._movie_seq:
                return
            if isinstance(result, dict) and result.get("ok"):
                self._movie = dict(movie_page(result), opened=seq)
                self._tint_movie(seq, key)
            else:
                self._movie = dict(self._movie, loading=False)
                self.problem.emit((result or {}).get("error", "Movie not found")
                                  if isinstance(result, dict) else "Movie not found")
            self.movieChanged.emit()
        self._run(lambda: provider.movie(key), done)

    def _tint_movie(self, seq, key):
        provider = self._provider

        def work():
            try:
                data = provider.art(key)
            except Exception:                      # noqa: BLE001 - no tint is fine
                return ""
            image = QImage()
            if data:
                image.loadFromData(data)
            return dominant_tint(image)

        def done(tint):
            if seq == self._movie_seq and isinstance(tint, str) and tint:
                self._movie = dict(self._movie, tint=tint)
                self.movieChanged.emit()
        self._run(work, done)

    @Slot(str)
    def openShow(self, key):
        self._show_seq += 1
        seq = self._show_seq
        provider = self._provider

        def done(result):
            if seq != self._show_seq:
                return                     # a newer show was opened meanwhile
            if isinstance(result, dict) and result.get("ok"):
                self._show = dict(show_page(result), opened=seq)
                self._tint(seq, result.get("key", key))
            else:
                self._show = {}
                self.problem.emit((result or {}).get("error", "Show not found")
                                  if isinstance(result, dict) else "Show not found")
            self.showChanged.emit()
        self._run(lambda: provider.show(key), done)


class ArtProvider(QQuickImageProvider):
    """``image://art/<library key>``: posters from the library's provider."""

    def __init__(self, provider):
        super().__init__(QQuickImageProvider.Image)
        self._provider = provider

    def requestImage(self, key, size, requested):
        image = QImage()
        try:
            data = self._provider.art(key.partition("?")[0])
        except Exception:
            data = None
        if data:
            image.loadFromData(data)
        if not image.isNull() and requested.isValid() and requested.width() > 0:
            image = image.scaledToWidth(requested.width())
        if size is not None:
            size.setWidth(image.width())
            size.setHeight(image.height())
        if image.isNull():
            # 1x1 transparent: QML reads "no art" from the size and shows the
            # typeset title (a null image would log a warning per poster).
            image = QImage(1, 1, QImage.Format_ARGB32)
            image.fill(0)
        return image


class StillProvider(QQuickImageProvider):
    """``image://still/<id>`` (see still_url): an episode's picture,
    from this PC or the server. A 1x1 transparent image means "none"."""

    def __init__(self, provider):
        super().__init__(QQuickImageProvider.Image)
        self._provider = provider

    def requestImage(self, token, size, requested):
        image = QImage()
        try:
            data = self._provider.still(still_path(token))
        except Exception:
            data = None
        if data:
            image.loadFromData(data)
        if image.isNull():
            image = QImage(1, 1, QImage.Format_ARGB32)
            image.fill(0)
        if size is not None:
            size.setWidth(image.width())
            size.setHeight(image.height())
        return image


class NoiseProvider(QQuickImageProvider):
    """``image://noise/<n>``: a small tile of random grain, laid over the
    background glow so its gradients don't show bands on 8-bit screens."""

    def __init__(self, size=128, seed=7):
        super().__init__(QQuickImageProvider.Image)
        import random
        rng = random.Random(seed)
        self._tile = QImage(size, size, QImage.Format_ARGB32)
        for y in range(size):
            for x in range(size):
                v = rng.randrange(256)
                self._tile.setPixel(x, y, (255 << 24) | (v << 16) | (v << 8) | v)

    def requestImage(self, _id, size, requested):
        if size is not None:
            size.setWidth(self._tile.width())
            size.setHeight(self._tile.height())
        return self._tile
