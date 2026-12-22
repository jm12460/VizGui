"""The Files tab (browse a source's folders) and Search, for QML."""
from PySide6.QtCore import Property, QObject, Signal, Slot

from ..qtasync import run_async
from .names import display_name


def size_text(size):
    if not isinstance(size, int) or size < 0:
        return ""
    for unit, scale in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if size >= scale:
            value = size / scale
            return f"{value:.1f} {unit}" if value < 10 and unit == "GB" else f"{value:.0f} {unit}"
    return f"{size} B"


def entry_row(entry):
    """A web_browse / web_search entry, shaped for a row."""
    name = entry.get("name", "")
    is_dir = bool(entry.get("dir"))
    names = display_name(name) if not is_dir else None
    match = ""
    if names and names["episode"]:
        match = " · ".join(p for p in (names["episode"], names["episode_title"]) if p)
    elif names:
        match = names["line"]
    return {"name": name, "dir": is_dir, "path": entry.get("path", ""),
            "rel": entry.get("rel", ""), "folder": entry.get("folder", ""),
            "size": size_text(entry.get("size")), "match": match,
            "show": names["show"] if names else "",
            "isEpisode": bool(names and names["episode"])}


def crumbs(sub):
    """['', 'TV', 'TV/1p'] style breadcrumb targets for a subfolder."""
    parts = [p for p in (sub or "").replace("\\", "/").split("/") if p]
    return [{"label": part, "sub": "/".join(parts[:i + 1])} for i, part in enumerate(parts)]


class FilesModel(QObject):
    changed = Signal()
    problem = Signal(str)

    def __init__(self, backend, provider, parent=None, run=run_async):
        super().__init__(parent)
        self._provider = provider
        self._run = run
        self._sources = []
        self._src = 0
        self._sub = ""
        self._up = None
        self._entries = []
        self._loading = False
        self._error = ""
        self._seq = 0
        self._loaded_once = False
        backend.statusChanged.connect(self._status)
        self._status(backend.status)

    def _status(self, status):
        sources = [{"index": s.get("i", n), "name": s.get("name", "?")}
                   for n, s in enumerate((status or {}).get("sources") or [])]
        if sources != self._sources:
            previous = next((x["name"] for x in self._sources if x["index"] == self._src), None)
            self._sources = sources
            same = next((x for x in sources if x["index"] == self._src and x["name"] == previous), None)
            if same is None:
                # The open source was removed or renumbered: start from the
                # first one rather than show another source's folder.
                self._src, self._sub = (sources[0]["index"] if sources else 0), ""
            if self._loaded_once and sources:
                self.open(self._src, self._sub)
                return
            self.changed.emit()

    sources = Property("QVariantList", lambda self: self._sources, notify=changed)
    sourceIndex = Property(int, lambda self: self._src, notify=changed)
    sourceName = Property(str, lambda self: next((s["name"] for s in self._sources
                                                  if s["index"] == self._src), ""), notify=changed)
    folder = Property(str, lambda self: self._sub, notify=changed)
    crumbs = Property("QVariantList", lambda self: crumbs(self._sub), notify=changed)
    canGoUp = Property(bool, lambda self: self._up is not None, notify=changed)
    entries = Property("QVariantList", lambda self: self._entries, notify=changed)
    loading = Property(bool, lambda self: self._loading, notify=changed)
    error = Property(str, lambda self: self._error, notify=changed)

    @Slot()
    def ensureLoaded(self):
        if not self._loaded_once:
            self.open(self._src, self._sub)

    @Slot(int, str)
    def open(self, source_index, sub=""):
        self._loaded_once = True
        self._seq += 1
        seq = self._seq
        self._src, self._sub = int(source_index), sub or ""
        self._loading = True
        self.changed.emit()
        provider, src, sub = self._provider, self._src, self._sub

        def done(result):
            if seq != self._seq:
                return                           # a newer folder was opened
            self._loading = False
            if isinstance(result, dict) and result.get("ok"):
                self._error = ""
                self._up = result.get("up")
                self._entries = [entry_row(e) for e in result.get("entries") or []]
            elif isinstance(result, dict) and result.get("error") == "no such source":
                # The source list changed under us (a folder was just added or
                # removed); _status opens the right one when the new list
                # arrives. Nothing to warn about.
                self._error = ""
                self._entries = []
                self._up = None
            else:
                self._error = (result or {}).get("error", "Couldn't open this folder") \
                    if isinstance(result, dict) else "Couldn't open this folder"
                self._entries = []
                self._up = None
                self.problem.emit(self._error)
            self.changed.emit()
        self._run(lambda: provider.browse(src, sub), done)

    @Slot(str)
    def openFolder(self, sub):
        self.open(self._src, sub)

    @Slot()
    def goUp(self):
        if self._up is not None:
            self.open(self._src, self._up)

    @Slot()
    def reload(self):
        self.open(self._src, self._sub)


class SearchModel(QObject):
    """Searches every source's files (web_search, all words must match) and
    the library's titles. Shows and movies come from the library; files that
    name an episode are Episodes, the rest Files and Folders."""
    changed = Signal()

    def __init__(self, provider, library, files, parent=None, run=run_async):
        super().__init__(parent)
        self._provider = provider
        self._library = library
        self._files = files
        self._run = run
        self._query = ""
        self._seq = 0
        self._searching = False
        self._results = {"shows": [], "movies": [], "episodes": [], "files": [], "folders": []}
        self._errors = []

    def _get(name):                              # noqa: N805 - property factory
        return lambda self: self._results[name]

    shows = Property("QVariantList", _get("shows"), notify=changed)
    movies = Property("QVariantList", _get("movies"), notify=changed)
    episodes = Property("QVariantList", _get("episodes"), notify=changed)
    files = Property("QVariantList", _get("files"), notify=changed)
    folders = Property("QVariantList", _get("folders"), notify=changed)
    del _get
    query = Property(str, lambda self: self._query, notify=changed)
    searching = Property(bool, lambda self: self._searching, notify=changed)
    errors = Property("QVariantList", lambda self: self._errors, notify=changed)
    empty = Property(bool, lambda self: bool(self._query) and not self._searching
                     and not any(self._results.values()), notify=changed)

    @staticmethod
    def _title_hit(words, title):
        low = (title or "").lower()
        return all(w in low for w in words)

    @Slot(str)
    def search(self, text):
        query = " ".join((text or "").split())
        self._seq += 1
        seq = self._seq
        self._query = query
        words = query.lower().split()
        if not words:
            self._searching = False
            self._results = {k: [] for k in self._results}
            self._errors = []
            self.changed.emit()
            return
        self._results = {
            "shows": [s for s in self._library.shows if self._title_hit(words, s["title"])],
            "movies": [m for m in self._library.movies if self._title_hit(words, m["title"])],
            "episodes": [], "files": [], "folders": []}
        self._searching = True
        self.changed.emit()
        provider = self._provider
        sources = [s["index"] for s in self._files.sources] or [0]

        def work():
            found, errors = [], []
            for index in sources:
                try:
                    result = provider.search(index, query)
                except Exception as exc:            # noqa: BLE001 - shown in the results
                    result = {"ok": False, "error": str(exc)}
                if isinstance(result, dict) and result.get("ok"):
                    found += [dict(e, src=index) for e in result.get("entries") or []]
                elif isinstance(result, dict):
                    errors.append(result.get("error", "Search failed"))
            return found, errors

        def done(result):
            if seq != self._seq:
                return                               # typed more since
            found, errors = result if isinstance(result, tuple) else ([], ["Search failed"])
            movie_paths = {m.get("path") for m in self._library.movies}
            seen = set()
            for entry in found:
                if entry.get("path") in seen:
                    continue                         # two sources sharing a folder
                seen.add(entry.get("path"))
                row = dict(entry_row(entry), src=entry.get("src", 0))
                if row["dir"]:
                    self._results["folders"].append(row)
                elif row["path"] in movie_paths:
                    continue                         # already listed under Movies
                elif row["isEpisode"]:
                    self._results["episodes"].append(row)
                else:
                    self._results["files"].append(row)
            self._errors = errors
            self._searching = False
            self.changed.emit()
        self._run(work, done)
