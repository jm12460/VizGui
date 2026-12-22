"""Library data for QML: home rows, shows, movies, one show's seasons, posters."""
import base64
import datetime
import os

from PySide6.QtCore import Property, QObject, Signal, Slot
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


def _art(key):
    return f"image://art/{key}" if key else ""


def still_url(path):
    """``image://still/<id>`` for an episode file. The path is base64url
    encoded so slashes, spaces and '#' survive the image URL untouched."""
    if not path:
        return ""
    token = base64.urlsafe_b64encode(path.encode("utf-8", "surrogateescape")).decode("ascii")
    return "image://still/" + token.rstrip("=")


def still_path(token):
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
           "year": item.get("year") or 0, "art": _art(item.get("key")),
           "progress": 0.0, "subtitle": "", "detail": "", "path": "", "resume": 0,
           "added": item.get("added") or 0, "lastWatched": item.get("last_ts") or 0}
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
    return {"path": ep.get("path", ""), "still": still_url(ep.get("path", "")),
            "number": str(number) if number is not None else "",
            "title": title if title and title != label else _short_label(label),
            "label": _short_label(label), "state": state, "finished": bool(ep.get("finished")),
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
            "source": data.get("source", ""), "art": _art(data.get("key")),
            "seasons": seasons, "watched": data.get("watched", 0), "total": data.get("total", 0),
            "nextPath": nxt.get("path", ""), "nextResume": int(nxt.get("pos") or 0),
            "nextLabel": " · ".join(p for p in (_short_label(nxt.get("label", "")),
                                                nxt.get("title") or "") if p),
            "nextSeason": nxt.get("season"),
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


class LibraryModel(QObject):
    changed = Signal()
    showChanged = Signal()
    problem = Signal(str)

    def __init__(self, provider, parent=None, clock=datetime.datetime.now, run=run_async):
        super().__init__(parent)
        self._provider = provider
        self._clock = clock
        self._run = run
        self._loading = False
        self._data = {"continue": [], "shows": [], "movies": [], "sources": []}
        self._show = {}
        self._show_seq = 0
        self._error = ""

    def _get(name):                      # noqa: N805 - property factory
        return lambda self: self._data.get(name, [])

    continueItems = Property("QVariantList", _get("continue"), notify=changed)
    shows = Property("QVariantList", _get("shows"), notify=changed)
    movies = Property("QVariantList", _get("movies"), notify=changed)
    sources = Property("QVariantList", _get("sources"), notify=changed)
    del _get
    loading = Property(bool, lambda self: self._loading, notify=changed)
    error = Property(str, lambda self: self._error, notify=changed)
    greetingText = Property(str, lambda self: greeting(self._clock().hour), notify=changed)
    currentShow = Property("QVariantMap", lambda self: self._show, notify=showChanged)

    @Slot()
    def refresh(self):
        self.load(refresh=True)

    @Slot()
    def reload(self):
        self.load(refresh=False)

    def load(self, refresh=False):
        self._loading = True
        self.changed.emit()
        provider = self._provider
        self._run(lambda: provider.overview(refresh), self._loaded)

    def _loaded(self, result):
        self._loading = False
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
                "sources": [s.get("name", "") for s in result.get("sources") or []],
            }
            for err in result.get("errors") or []:
                self.problem.emit(str(err))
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

    @Slot(str, result="QVariantList")
    def upNextAfter(self, file_name, count=3):
        """The open show's episodes after the one named ``file_name``."""
        if not file_name:
            return []
        episodes = [e for s in self._show.get("seasons") or [] for e in s["episodes"]]
        name = os.path.basename(file_name)
        for i, ep in enumerate(episodes):
            if os.path.basename(ep["path"]) == name:
                return episodes[i + 1:i + 1 + count]
        return []

    @Slot(str)
    def openShow(self, key):
        self._show_seq += 1
        seq = self._show_seq
        provider = self._provider

        def done(result):
            if seq != self._show_seq:
                return                     # a newer show was opened meanwhile
            if isinstance(result, dict) and result.get("ok"):
                self._show = show_page(result)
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
            data = self._provider.art(key)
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
    """``image://still/<id>`` (see still_url): one frame from an episode file,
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
