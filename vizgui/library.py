"""Media library: group a source's video files into shows and movies, and work
out per-show progress ("next up") from the local watch history.

Filesystem + pure logic only (no Qt, no network), so it is safe on HTTP threads
and unit-testable with temporary directories. Artwork lives in ``artwork.py``.

Layout heuristics, chosen to cope with real-world download names:

* Leading category folders (``TV``, ``Movies``, ``Anime`` ...) are skipped.
* Under a movie category every entry is one movie (largest video in a folder),
  unless its videos have the names of several ("Trilogy").
* Elsewhere, a folder is a show when it holds several videos or any episode
  marker (``S01E02``, ``1x02``, ``EP12``); a folder with one plain video is a
  movie. Loose files with an episode marker are grouped by their parsed title and
  merged into a folder show with the same name.
* Season comes from the file name first, then the nearest ``Season N`` / ``S04``
  folder below the show root. Episodes with no numbers keep natural file order.
"""
import hashlib
import json
import os
import re
import tempfile
import threading
import time

from . import config, history, localmeta
from .paths import LOG_DIR, VIDEO_GLOBS, log
from .sources import source_path

VIDEO_EXTS = tuple(g[1:] for g in VIDEO_GLOBS)

CATEGORY_DIRS = {
    "tv", "tv shows", "tvshows", "shows", "series", "anime", "cartoons", "kids",
    "documentaries", "docs", "videos", "video", "media",
    "movies", "movie", "films", "film",
}
MOVIE_DIRS = {"movies", "movie", "films", "film"}
EXTRAS_DIRS = {
    "extras", "extra", "featurettes", "bonus", "behind the scenes",
    "deleted scenes", "trailers", "trailer", "sample", "samples", "subs",
    "subtitles", "interviews", "shorts", "other",
}

_SXE = re.compile(r"(?<![a-z0-9])s(\d{1,2})[ ._-]?e(\d{1,4})(?!\d)", re.I)
_NXN = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?![a-z0-9])", re.I)
_EP = re.compile(r"(?<![a-z0-9])(?:ep|episode|e)[ ._-]?(\d{1,4})(?!\d)", re.I)
# Anime-style absolute numbers: "[Erai-raws] One Piece - 1170 [1080p]",
# "Show - 05v2 (BD)", "[GyroSubs] One Piece 843 (BD 1080p)". At least two
# digits, and never a sequel with its year ("Rocky - 2 (1979)").
_ABS_DASH = re.compile(r"(?<=\S)\s+[-–]\s+(\d{2,4})(?:v\d)?"
                       r"(?=\s*(?:\[|\((?!(?:19|20)\d\d\))|$|[-–]\s))")
_ABS_GROUP = re.compile(r"^\s*\[[^\]]+\]\s*[^\[\]()]*?[^\d\s]\s+(\d{2,4})(?:v\d)?"
                        r"(?=\s*(?:\[|\((?!(?:19|20)\d\d\))|$))")
_SEASON_DIR = re.compile(r"(?:^|[^a-z0-9])(?:season|series)[ ._-]*(\d{1,2})(?!\d)"
                         r"|(?<![a-z0-9])s(\d{1,2})(?![a-z0-9e])", re.I)
_SPECIALS = re.compile(r"^\s*(specials?|season[ ._-]*0+)\s*$", re.I)
_SAMPLE = re.compile(r"(?<![a-z0-9])sample(?![a-z0-9])", re.I)
_SITE = re.compile(r"^\s*(?:\[\s*)?www\.[^\s\]]+\.[a-z]{2,4}(?:\s*\])?\s*-?\s*", re.I)
_YEAR = re.compile(r"(?<!\d)(19[2-9]\d|20[0-4]\d)(?!\d)")
# First token that starts release junk; the title is everything before it.
_JUNK = re.compile(
    r"(?<![a-z0-9])(?:\d{3,4}p|[0-9]{3,4}x[0-9]{3,4}|complete|seasons?|series|"
    r"s\d{1,2}(?:[ ._-]?e\d{1,4})?|\d{1,2}x\d{2,3}|ep(?:isode)?[ ._-]?\d{1,4}|web(?:-?dl|rip)?|blu-?ray|bdrip|brrip|dvd(?:rip)?|"
    r"hdtv|hdrip|remux|x26[45]|h[ ._]?26[45]|hevc|avc|hdr(?:10)?|uhd|"
    r"10bit|aac|ac3|dts|ddp?\d?|atmos|proper|repack|extended|unrated|"
    r"internal|multi|dual|amzn|nf|dsnp|hmax)(?![a-z0-9])", re.I)

SCAN_TTL = 600  # seconds a scan stays fresh before a background rescan
CHECKPOINT_S = 15  # while a first scan runs, save progress this often
PUBLISH_S = 2      # ...and show what's been found this often
STALL_S = 60       # no progress for this long: say the source isn't responding
SCAN_CACHE = os.path.join(LOG_DIR, "library", "scan.json")  # last scan, for instant start


# ── Name parsing ────────────────────────────────────────────────────────────

def natural_key(text):
    """Sort key that orders '2' before '10'."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text.lower())]


def clean_title(name):
    """Return (title, year) from a release-style file or folder name."""
    stem = name
    if stem.lower().endswith(VIDEO_EXTS):
        stem = os.path.splitext(stem)[0]
        if not (_SXE.search(stem) or _NXN.search(stem) or _EP.search(stem)):
            m = _absolute(stem)
            if m:                     # "[Group] One Piece - 1170 [1080p]" is "One Piece"
                stem = stem[:m.start() if m.re is _ABS_DASH else m.start(1)]
    stem = _SITE.sub("", stem)
    bracket_year = re.search(r"[\[(]\s*(19[2-9]\d|20[0-4]\d)\s*[\])]", stem)
    stripped = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", stem)
    if not re.search(r"[a-z]", stripped, re.I):        # name was only tags
        stripped = re.sub(r"[\[\]{}]", " ", stem)
    text = re.sub(r"[._]+", " ", stripped).replace("(", " ").replace(")", " ")
    year = None
    cut = len(text)
    junk = _JUNK.search(text)
    if junk:
        cut = junk.start()
    for m in _YEAR.finditer(text):
        if m.start() == 0:
            continue                                   # "1917", "2012" as titles
        if m.start() <= cut:
            year = int(m.group(1))
            cut = m.start()
        break
    title = re.sub(r"\s+", " ", text[:cut]).strip(" -–—+,&")
    if not title:
        title = re.sub(r"\s+", " ", text).strip(" -–—") or name
    if year is None and bracket_year:
        year = int(bracket_year.group(1))
    if title.islower():
        title = title.title()
    return title, year


def _absolute(stem):
    """The match for an anime-style absolute episode number, or None. A
    number that reads as a year counts only after a [Group] tag, since a
    movie may be "Dune - 2021 [1080p]"."""
    grouped = stem.lstrip().startswith("[")
    for rx in (_ABS_DASH, _ABS_GROUP):
        m = rx.search(stem)
        if m and (grouped or not 1920 <= int(m.group(1)) <= 2049):
            return m
    return None


def parse_episode(filename):
    """(season, episode, remainder) from a file name; numbers may be None."""
    stem = os.path.splitext(filename)[0]
    for rx in (_SXE, _NXN):
        m = rx.search(stem)
        if m:
            return int(m.group(1)), int(m.group(2)), stem[m.end():]
    m = _EP.search(stem)
    if m:
        return None, int(m.group(1)), stem[m.end():]
    m = _absolute(stem)
    if m:                       # "(BD 1080p)" after the number is release info, not a title
        return None, int(m.group(1)), re.sub(r"\([^)]*\)", " ", stem[m.end():])
    return None, None, ""


def season_from_dir(name):
    if _SPECIALS.match(name):
        return 0
    m = _SEASON_DIR.search(name)
    if m:
        return int(m.group(1) or m.group(2))
    return None


def episode_title(remainder):
    """Readable episode name from the text after an episode marker, or ''."""
    text = re.sub(r"\[[^\]]*\]", " ", remainder)
    text = re.sub(r"[._]+", " ", text).replace("(", " ").replace(")", " ")
    text = re.sub(r"^\s*(?:e\d{1,4}\s*)+", " ", text, flags=re.I)  # S01E01E02
    junk = _JUNK.search(text)
    if junk:
        text = text[:junk.start()]
    y = _YEAR.search(text)
    if y and y.start() > 0:
        text = text[:y.start()]
    return re.sub(r"\s+", " ", text).strip(" -–—")


def _norm(title):
    return re.sub(r"[^a-z0-9]+", "", title.lower().replace("&", "and"))


def make_key(src, ident):
    return hashlib.sha1(f"{src}\0{ident}".encode()).hexdigest()[:16]


# ── Scanning ───────────────────────────────────────────────────────────────

def _videos_under(root, tick=None, nfos=None):
    """Video files under root, skipping hidden/extras folders and samples.
    ``tick`` is called once per folder, so a long walk still shows progress.
    ``nfos``, when given, is filled with the .nfo files seen (see
    ``localmeta.nfo_index``)."""
    out = []
    for cur, dirs, names in os.walk(root):
        if tick is not None:
            tick()
        dirs[:] = [d for d in dirs
                   if not d.startswith(".") and d.lower() not in EXTRAS_DIRS]
        if nfos is not None:
            nfos.update(localmeta.nfo_index(cur, names))
        for nm in names:
            if nm.startswith(".") or not nm.lower().endswith(VIDEO_EXTS):
                continue
            if _SAMPLE.search(os.path.splitext(nm)[0]):
                continue
            out.append(os.path.join(cur, nm))
    return out


def _episode(path, show_root, nfos=None):
    name = os.path.basename(path)
    season, number, rest = parse_episode(name)
    if season is None:
        rel_dirs = os.path.relpath(os.path.dirname(path), show_root).split(os.sep)
        for d in reversed(rel_dirs):
            if d != ".":
                s = season_from_dir(d)
                if s is not None:
                    season = s
                    break
    title = episode_title(rest) if number is not None else ""
    if not title:
        title = clean_title(name)[0] if number is None else ""
    ep = {"path": path, "season": season, "episode": number, "title": title,
          "rel": os.path.relpath(path, show_root), "mtime": _mtime(path)}
    nfo = (nfos or {}).get(os.path.splitext(path)[0])
    info = localmeta.read_nfo(nfo, "episodedetails") if nfo else {}
    if info.get("title"):
        ep["title"] = info["title"]
    if info.get("plot"):
        ep["overview"] = info["plot"]
    return ep


def _item_nfo(nfos, candidates, root):
    """The first readable .nfo among ``candidates`` (paths without
    extension), as {title, year, plot}; {} when there is none."""
    for stem in candidates:
        if stem in nfos:
            info = localmeta.read_nfo(nfos[stem], root)
            if info:
                return info
    return {}


def _mtime(path):
    try:
        return int(os.path.getmtime(path))
    except OSError:
        return 0


def _sort_episodes(eps):
    def key(e):
        s = e["season"]
        return (s is None, s == 0, s if s is not None else 0,
                e["episode"] is None, e["episode"] or 0, natural_key(e["rel"]))
    eps.sort(key=key)
    return eps


def _largest(paths):
    def size(p):
        try:
            return os.path.getsize(p)
        except OSError:
            return 0
    return max(paths, key=size)


# "Film CD1" and "Film CD2" are one film; so are "Part 1" and "Part 2" of the
# same year.
_PART = re.compile(r"(?<![a-z0-9])(?:cd|dis[ck]|dvd|part|pt)[ ._-]?\d{1,2}(?![a-z0-9])", re.I)
_BONUS = re.compile(r"making of|behind the scenes|deleted scenes|"
                    r"(?:bonus|extras?|featurettes?|trailers?|interviews)$", re.I)
# Names discs and rippers give: "00001.m2ts", "title_t00.mkv".
_NO_NAME = re.compile(r"(?:title|track|video|movie|film|clip|chapter)?t?\d*")


def _several_movies(vids, folder):
    """[(video, title, year)] when a movie's folder holds several movies, such
    as a trilogy; [] when it's one, with other cuts, parts or bonus videos."""
    # "Film (1982)" is one film, whatever its videos are called.
    one_film = len(set(_YEAR.findall(os.path.basename(folder)))) == 1
    sizes = {}
    for v in vids:
        try:
            sizes[v] = os.path.getsize(v)
        except OSError:
            sizes[v] = 0
    films = {}
    for v in vids:
        title, year = clean_title(os.path.basename(v))
        if year is None and os.path.dirname(v) != folder:      # "Film 2 (1990)/film.mkv"
            t, y = clean_title(os.path.basename(os.path.dirname(v)))
            title, year = (t, y) if y else (title, year)
        name = re.sub(r"[\W_]+", "", _PART.sub(" ", title).casefold())
        if _BONUS.search(title) or sizes[v] < max(sizes.values()) / (10 if year else 3):
            continue
        if year is None and (one_film or _NO_NAME.fullmatch(name)):
            continue
        films.setdefault((name, year), []).append((v, title, year))
    if len(films) < 2:
        return []
    return sorted((max(same, key=lambda f: sizes[f[0]]) for same in films.values()),
                  key=lambda f: natural_key(f[0]))


def _with_nfo(item, nfo):
    """Keep what an .nfo says beside the parsed name: ``title`` stays the
    parsed one (it groups loose episodes), the .nfo's title is shown instead
    (``artwork.display_title``), and its year fills a missing one."""
    if nfo:
        item["nfo"] = nfo
        if item.get("year") is None and nfo.get("year"):
            item["year"] = nfo["year"]
    return item


class SourceScan:
    """Scan one source root in resumable steps.

    Each top-level entry (a show or movie folder, or a loose video file; the
    contents of category folders like "TV Shows" count as top-level) is one
    *unit*. ``done`` maps each finished unit to the keys it produced, so a
    scan saved part-way can carry on from the first unfinished unit, and a
    unit whose saved entries turn out to be damaged is simply scanned again.
    Loose episode files are grouped with their show only in ``result()``.
    """

    def __init__(self, src_idx, root, state=None, tick=None):
        state = state or {}
        self.src, self.root = src_idx, root
        self.shows = dict(state.get("shows") or {})
        self.movies = dict(state.get("movies") or {})
        self.loose = {k: [v[0], v[1], list(v[2])] for k, v in (state.get("loose") or {}).items()}
        self.done = dict(state.get("done") or {})
        self._tick = tick or (lambda: None)

    def state(self):
        """JSON-ready progress, for saving and resuming."""
        return {"shows": self.shows, "movies": self.movies, "loose": self.loose,
                "done": self.done}

    def run(self, on_unit=None):
        self._visit(self.root, False, on_unit or (lambda: None))

    def _add_movie(self, path, ident, title, year, folder, nfo=None, shared=False):
        """``shared``: other movies are in ``folder`` too, so a poster there
        isn't this one's."""
        key = make_key(self.src, "m:" + ident)
        self.movies[key] = _with_nfo({"key": key, "kind": "movie", "title": title, "year": year,
                                      "path": path, "folder": folder, "src": self.src,
                                      "added": _mtime(path),
                                      "oid": os.path.join(self.root, ident),
                                      **({"shared": True} if shared else {})}, nfo)
        return key

    def _add_show(self, folder, eps, title, year, ident, into=None, nfo=None):
        key = make_key(self.src, "s:" + ident)
        (self.shows if into is None else into)[key] = _with_nfo({
            "key": key, "kind": "show", "title": title, "year": year,
            "folder": folder, "src": self.src,
            "oid": os.path.join(self.root, ident),
            "episodes": _sort_episodes(eps)}, nfo)
        return key

    def _visit(self, folder, in_movies, on_unit):
        try:
            names = sorted(os.listdir(folder), key=natural_key)
        except OSError:
            return
        self._tick()
        here = localmeta.nfo_index(folder, names)
        for nm in names:
            if nm.startswith("."):
                continue
            full = os.path.join(folder, nm)
            rel = os.path.relpath(full, self.root)
            if rel in self.done:
                continue                       # finished before a restart
            low = nm.lower()
            is_dir = os.path.isdir(full)
            if not is_dir and low.endswith(VIDEO_EXTS):
                if _SAMPLE.search(nm):
                    continue
                season, number, _ = parse_episode(nm)
                title, year = clean_title(nm)
                if in_movies or number is None:
                    nfo = _item_nfo(here, [os.path.splitext(full)[0]], "movie")
                    self.done[rel] = {"keys": [self._add_movie(full, rel, title, year, folder,
                                                               nfo)]}
                else:
                    group = self.loose.setdefault(_norm(title), [title, year, []])
                    group[2].append(dict(_episode(full, folder, here), unit=rel))
                    self.done[rel] = {"keys": [], "loose": _norm(title)}
                on_unit()
                continue
            if not is_dir or low in EXTRAS_DIRS:
                continue
            if low in CATEGORY_DIRS:
                self._visit(full, in_movies or low in MOVIE_DIRS, on_unit)
                continue
            nfos = {}
            vids = _videos_under(full, self._tick, nfos)
            keys = []
            if vids:
                title, year = clean_title(nm)
                marked = any(parse_episode(os.path.basename(v))[1] is not None
                             for v in vids)
                several = _several_movies(vids, full) if in_movies and len(vids) > 1 else []
                if several:
                    folders = [os.path.dirname(v) for v, _, _ in several]
                    for (video, title, year), where in zip(several, folders):
                        alone = where != full and folders.count(where) == 1
                        nfo = _item_nfo(nfos, [os.path.splitext(video)[0],
                                               *([os.path.join(where, "movie")] if alone else [])],
                                        "movie")
                        keys.append(self._add_movie(video, os.path.relpath(video, self.root),
                                                    title, year, where, nfo, shared=not alone))
                elif in_movies or (len(vids) == 1 and not marked):
                    video = _largest(vids)
                    nfo = _item_nfo(nfos, [os.path.splitext(video)[0],
                                           os.path.join(os.path.dirname(video), "movie"),
                                           os.path.join(full, "movie")], "movie")
                    keys.append(self._add_movie(video, rel, title, year, full, nfo))
                else:
                    nfo = _item_nfo(nfos, [os.path.join(full, "tvshow")], "tvshow")
                    keys.append(self._add_show(full, [_episode(v, full, nfos) for v in vids],
                                               title, year, rel, nfo=nfo))
            self.done[rel] = {"keys": keys}
            on_unit()

    def result(self):
        """(shows, movies) with loose episode files joined to their show.
        Leaves the scan state untouched, so it can be called mid-scan."""
        shows, movies = dict(self.shows), dict(self.movies)
        by_name = {_norm(sh["title"]): k for k, sh in shows.items()}
        for norm, (title, year, eps) in self.loose.items():
            eps = [{k: v for k, v in e.items() if k != "unit"} for e in eps]
            target = by_name.get(norm)
            if target:
                show = dict(shows[target])
                for e in eps:
                    e["rel"] = os.path.relpath(e["path"], show["folder"])
                show["episodes"] = _sort_episodes(list(show["episodes"]) + eps)
                shows[target] = show
            elif eps:
                self._add_show(os.path.dirname(eps[0]["path"]), eps, title, year,
                               "~" + norm, into=shows)
        return shows, movies


def scan_source(src_idx, root):
    """Group one source root into (shows, movies). Pure filesystem walk."""
    scan = SourceScan(src_idx, root)
    scan.run()
    return scan.result()


def _valid_item(it):
    """A saved show or movie that can be used as is."""
    if not isinstance(it, dict) or not isinstance(it.get("key"), str):
        return False
    if not isinstance(it.get("title"), str) or not isinstance(it.get("src"), int):
        return False
    if it.get("kind") == "movie":
        return isinstance(it.get("path"), str)
    if it.get("kind") == "show":
        eps = it.get("episodes")
        return (isinstance(eps, list) and bool(eps) and isinstance(it.get("folder"), str)
                and all(isinstance(e, dict) and isinstance(e.get("path"), str) for e in eps))
    return False


def repair_state(state):
    """Drop damaged entries from saved progress; their units are scanned
    again. Returns a clean state (possibly empty) and how many were dropped."""
    if not isinstance(state, dict):
        return {}, 1
    dropped = 0
    shows = {k: v for k, v in (state.get("shows") or {}).items() if _valid_item(v)} \
        if isinstance(state.get("shows"), dict) else {}
    movies = {k: v for k, v in (state.get("movies") or {}).items() if _valid_item(v)} \
        if isinstance(state.get("movies"), dict) else {}
    loose = {}
    raw_loose = state.get("loose") if isinstance(state.get("loose"), dict) else {}
    for norm, group in raw_loose.items():
        if (isinstance(group, list) and len(group) == 3 and isinstance(group[0], str)
                and isinstance(group[2], list)):
            eps = [e for e in group[2] if isinstance(e, dict) and isinstance(e.get("path"), str)
                   and isinstance(e.get("unit"), str)]
            dropped += len(group[2]) - len(eps)
            loose[norm] = [group[0], group[1], eps]
        else:
            dropped += 1
    loose_units = {e["unit"] for g in loose.values() for e in g[2]}
    done = {}
    raw_done = state.get("done") if isinstance(state.get("done"), dict) else {}
    for rel, unit in raw_done.items():
        keys = unit.get("keys") if isinstance(unit, dict) else None
        ok = isinstance(keys, list) and all(k in shows or k in movies for k in keys)
        if ok and unit.get("loose") is not None:
            ok = rel in loose_units
        if ok:
            done[rel] = unit
        else:
            dropped += 1
            for k in keys if isinstance(keys, list) else []:
                shows.pop(k, None); movies.pop(k, None)
    # entries no finished unit vouches for are dropped (and so rescanned)
    owned = {k for u in done.values() for k in u["keys"]}
    for d in (shows, movies):
        for k in [k for k in d if k not in owned]:
            del d[k]; dropped += 1
    for g in loose.values():
        g[2][:] = [e for e in g[2] if e["unit"] in done]
    return {"shows": shows, "movies": movies, "loose": loose, "done": done}, dropped


# ── Title overrides ────────────────────────────────────────────────────────

def apply_overrides(items, overrides):
    """Apply user title overrides ({oid: {"title", "year"}}) to scanned items.

    An item's ``oid`` is its absolute folder/file identity, so overrides survive
    source reordering. Shows whose (overridden) titles match are combined when
    at least one of them was renamed: that is how a misnamed folder ("1p") and
    loose episodes ("One Piece EP1167") become one show. The biggest show keeps
    its key; ``alias`` maps the absorbed keys to it. Returns (items, alias)."""
    view, alias = {}, {}
    for key, it in items.items():
        it = dict(it)
        it["members"] = [it["oid"]]
        o = overrides.get(it.get("oid")) if overrides else None
        if isinstance(o, dict) and isinstance(o.get("title"), str) and o["title"].strip():
            it["title"] = o["title"].strip()
            it["year"] = o.get("year") if type(o.get("year")) is int else None
            it["custom"] = True
        view[key] = it
    groups = {}
    for it in view.values():
        if it["kind"] == "show":
            groups.setdefault(_norm(it["title"]), []).append(it)
    for group in groups.values():
        if len(group) < 2 or not any(g.get("custom") for g in group):
            continue
        group.sort(key=lambda g: (-len(g["episodes"]), g["key"]))
        main, rest = group[0], group[1:]
        main["episodes"] = _sort_episodes(
            main["episodes"] + [e for g in rest for e in g["episodes"]])
        for g in rest:
            main["members"] += g["members"]
            alias[g["key"]] = main["key"]
            del view[g["key"]]
        if main.get("year") is None:
            main["year"] = next((g["year"] for g in rest if g.get("year")), None)
    for it in view.values():
        if it["kind"] == "show":
            it["episodes"] = arc_seasons(it["episodes"])
    return view, alias


# Fan edits named by story arc, e.g. One Pace:
#   "[One Pace][69-71] Arlong Park 01 [1080p][En Dub][4D9A1C0A].mp4"
# group, the original episodes it covers (the first number orders the arcs),
# the arc's name, and the part within the arc (an "Extended" cut is the same part).
_ARC = re.compile(r"^\[[^\]]+\]\[\s*(\d+)[^\]]*\]\s*(.+?)\s+(\d{1,3})"
                  r"(?:\s+(?:extended|alternate|alt|redux|v\d+))?(?=\s*(?:[\[(]|$))", re.I)


def arc_seasons(eps):
    """Arc-named episodes (no season or episode numbers of their own) become
    one season per arc, in story order, numbered by part: "Romance Dawn",
    "Orange Town", ... instead of one long unnumbered list. Other episodes are
    untouched; arcs come after any real seasons. Returns a new sorted list,
    or ``eps`` itself when there are no arcs."""
    found = {}
    for i, e in enumerate(eps):
        if e.get("season") is not None or e.get("episode") is not None:
            continue
        m = _ARC.match(os.path.splitext(os.path.basename(e["path"]))[0])
        if m:
            found[i] = (int(m.group(1)), m.group(2).strip(), int(m.group(3)))
    if len({arc for _, arc, _ in found.values()}) < 1 or len(found) < 2:
        return eps
    first = {}
    for start, arc, _ in found.values():
        first[arc] = min(start, first.get(arc, start))
    after = max((e["season"] for e in eps if isinstance(e.get("season"), int)), default=0)
    number = {arc: after + n for n, arc in enumerate(sorted(first, key=lambda a: (first[a], a)), 1)}
    out = []
    for i, e in enumerate(eps):
        if i in found:
            _, arc, part = found[i]
            e = dict(e, season=number[arc], episode=part, arc=arc)
        out.append(e)
    return _sort_episodes(out)


def library_overrides():
    lib = config.CFG.get("library") or {}
    o = lib.get("overrides") if isinstance(lib, dict) else None
    return o if isinstance(o, dict) else {}


def validate_override(oids, title, year):
    """Check an override edit from a client; raises ValueError."""
    if (not isinstance(oids, list) or not 0 < len(oids) <= 64
            or not all(isinstance(o, str) and os.path.isabs(o) and len(o) <= 4096
                       and not any(ord(c) < 32 for c in o) for o in oids)):
        raise ValueError("Invalid library item")
    if title is not None:
        if (not isinstance(title, str) or not title.strip() or len(title) > 200
                or any(ord(c) < 32 for c in title)):
            raise ValueError("Enter a title")
        title = title.strip()
    if year is not None and (type(year) is not int or not 1870 <= year <= 2100):
        raise ValueError("Invalid year")
    return oids, title, year


def set_override(cfg, oids, title, year=None):
    """Write (title) or clear (title None) the override for every oid in cfg."""
    lib = cfg.get("library")
    lib = dict(lib) if isinstance(lib, dict) else {}
    overrides = dict(lib.get("overrides") or {})
    for oid in oids:
        if title is None:
            overrides.pop(oid, None)
        else:
            overrides[oid] = {"title": title, "year": year}
    lib["overrides"] = overrides
    cfg["library"] = lib
    return cfg


# ── Progress ───────────────────────────────────────────────────────────────

def _label(ep):
    if ep.get("arc"):                       # arc seasons are VizGui's numbering, not the show's
        return f"{ep['arc']} {ep['episode']:02d}"
    s, n = ep.get("season"), ep.get("episode")
    if s is not None and n is not None:
        return f"S{s:02d}E{n:02d}"
    if n is not None:
        return f"Episode {n}"
    return ep.get("title") or os.path.basename(ep["path"])


def _with_progress(ep, hist):
    h = hist.get(os.path.abspath(ep["path"])) or {}
    out = dict(ep)
    out["label"] = _label(ep)
    out["pos"] = int(h.get("pos", 0)) if h else 0
    out["dur"] = int(h.get("dur", 0)) if h else 0
    out["finished"] = bool(h.get("finished")) if h else False
    out["ts"] = h.get("ts", 0) if h else 0
    return out


def show_progress(show, hist):
    """Annotate episodes and pick next-up:

    * nothing watched yet -> first episode, state "new"
    * most recent episode unfinished -> resume it, state "watching"
    * most recent finished -> the following episode, state "watching"
    * most recent finished and it was the last -> next None, state "done"
    """
    eps = [_with_progress(e, hist) for e in show["episodes"]]
    main = [e for e in eps if e["season"] != 0] or eps   # specials aren't "next"
    touched = [e for e in eps if e["ts"]]
    state, nxt, last_ts = "new", (main[0] if main else None), 0
    if touched:
        last = max(touched, key=lambda e: e["ts"])
        last_ts = last["ts"]
        order = eps if last["season"] == 0 else main
        i = next(j for j, e in enumerate(order) if e is last)
        if not last["finished"]:
            state, nxt = "watching", last
        elif i + 1 < len(order) and (order[i + 1]["season"] == 0) == (last["season"] == 0):
            state, nxt = "watching", order[i + 1]
        elif last["season"] == 0 and main is not eps:
            unfinished = [e for e in main if not e["finished"]]
            state, nxt = ("watching", unfinished[0]) if unfinished else ("done", None)
        else:
            state, nxt = "done", None
    return eps, {"state": state, "next": nxt, "last_ts": last_ts,
                 "watched": sum(1 for e in eps if e["finished"]),
                 "total": len(eps)}


def _seasons(eps):
    groups = {}
    for e in eps:
        groups.setdefault(e["season"], []).append(e)
    loose = groups.get(None)
    if loose and 0 in groups and all(e["episode"] is None for e in loose):
        # Unnumbered one-offs join the show's own Specials (display only:
        # their season stays None, so next-up and Next don't change).
        groups[0] = groups[0] + groups.pop(None)
    out = []
    for s in sorted(groups, key=lambda s: (s is None, s == 0, s or 0)):
        items = groups[s]
        arc = items[0].get("arc")
        if arc:
            label = arc
        elif s is not None:
            label = "Specials" if s == 0 else f"Season {s}"
        elif len(groups) == 1:
            label = "Episodes"
        elif all(e["episode"] is None for e in items):
            # Unnumbered files beside real seasons are the one-offs: movies,
            # specials, live shows (Family Guy's Star Wars parodies).
            label = "Specials"
        else:
            label = "Other"
        out.append({"season": s, "label": label, "episodes": items,
                    "watched": sum(1 for e in items if e["finished"]),
                    "total": len(items)})
    return out


def _ident(item):
    out = {"members": item.get("members") or [item.get("oid")],
           "custom": bool(item.get("custom"))}
    name = (item.get("nfo") or {}).get("title")
    if name:
        out["nfo_title"] = name
    return out


def _summary(show, prog):
    nxt = prog["next"]
    return {"key": show["key"], "kind": "show", "title": show["title"],
            "year": show["year"], "src": show["src"], **_ident(show),
            "added": max((e.get("mtime") or 0 for e in show["episodes"]), default=0),
            "state": prog["state"], "watched": prog["watched"],
            "total": prog["total"], "last_ts": prog["last_ts"],
            "seasons": len({e["season"] for e in show["episodes"]}),
            "next": None if nxt is None else {
                k: nxt[k] for k in ("path", "label", "title", "pos", "dur",
                                    "season", "episode")}}


def _movie_summary(movie, hist):
    m = _with_progress({"path": movie["path"], "season": None, "episode": None,
                        "title": movie["title"]}, hist)
    return {"key": movie["key"], "kind": "movie", "title": movie["title"],
            "year": movie["year"], "src": movie["src"], "path": movie["path"],
            **_ident(movie), "added": movie.get("added", 0),
            "pos": m["pos"], "dur": m["dur"], "finished": m["finished"],
            "last_ts": m["ts"]}


# ── Sorting ────────────────────────────────────────────────────────────────

SORTS = (("title", "Title A–Z"), ("title_desc", "Title Z–A"),
         ("added", "Recently added"), ("watched", "Recently watched"),
         ("year_desc", "Year (newest)"), ("year", "Year (oldest)"))


def sort_items(items, mode):
    """Sort show/movie summaries for the grids. Ties (and items with no year
    or no watch history) fall back to title order, placed after the rest."""
    by_title = sorted(items, key=lambda it: natural_key(it["title"]))
    if mode == "title_desc":
        return by_title[::-1]
    if mode == "added":
        return sorted(by_title, key=lambda it: -(it.get("added") or 0))
    if mode == "watched":
        return sorted(by_title, key=lambda it: -(it.get("last_ts") or 0))
    if mode in ("year", "year_desc"):
        sign = -1 if mode == "year_desc" else 1
        return sorted(by_title, key=lambda it: (it.get("year") is None,
                                                sign * (it.get("year") or 0)))
    return by_title


# ── Library (cached scan) ──────────────────────────────────────────────────

def _cache_signature(sources):
    """Fingerprint of the source list for the on-disk scan cache. SMB
    credentials are left out so they never reach the cache file."""
    clean = []
    for src in sources:
        src = dict(src)
        if isinstance(src.get("smb"), dict):
            src["smb"] = {k: v for k, v in src["smb"].items()
                          if k not in ("user", "domain", "password")}
        clean.append(src)
    return hashlib.sha256(repr(clean).encode()).hexdigest()


def _remove_stale_temps(folder, older_than=600):
    """Temp files left by a save that was killed part-way (the real file was
    never touched: saves are renamed into place only when complete)."""
    cutoff = time.time() - older_than
    try:
        names = os.listdir(folder)
    except OSError:
        return
    for name in names:
        if name.startswith(".scan-"):
            path = os.path.join(folder, name)
            try:
                if os.path.getmtime(path) < cutoff:
                    os.unlink(path)
            except OSError:
                pass


def _spawn(fn):
    threading.Thread(target=fn, name="library-scan", daemon=True).start()


class Library:
    """Thread-safe cache of the last scan; progress is recomputed per call
    from the current history so it is always fresh.

    Once any scan exists (in memory, or the last one saved to disk) requests
    are answered from it at once; a stale scan, or an explicit refresh, is
    redone in the background (one at a time).

    A first scan (or one after the sources change) can take a long time on a
    big NAS. With ``background_first`` it runs in the background too: what's
    found so far is shown every few seconds, and progress is saved to disk
    every ``checkpoint_s`` so a crash, a dropped connection or closing the app
    loses only the last few seconds. The next start shows the saved part at
    once and carries on from the first unfinished folder. Without
    ``background_first`` (tests, callers that need the answer) it waits.
    """

    def __init__(self, sources=None, resolve=source_path, load_history=history.load,
                 clock=time.monotonic, ttl=SCAN_TTL, overrides=library_overrides,
                 cache_path=None, spawn=_spawn, background_first=False,
                 ticker=time.monotonic, checkpoint_s=CHECKPOINT_S,
                 publish_s=PUBLISH_S, stall_s=STALL_S):
        self._sources = sources          # callable -> list, default config
        self._overrides = overrides      # callable -> {oid: {title, year}}
        self._resolve = resolve
        self._load_history = load_history
        self._clock = clock
        self._ttl = ttl
        self._cache_path = cache_path    # None: keep the scan in memory only
        self._spawn = spawn
        self._background_first = background_first
        self._ticker = ticker            # checkpoints, progress, stall detection
        self._checkpoint_s, self._publish_s, self._stall_s = checkpoint_s, publish_s, stall_s
        self._lock = threading.Lock()
        self._scan_lock = threading.Lock()
        self._items = None               # {key: show|movie}
        self._errors = []
        self._scanned_at = None          # None: loaded from disk, not yet rescanned
        self._sources_seen = None
        self._background = False
        self._complete = False           # the items in memory are a finished scan
        self._resume = None              # saved progress to carry on from
        self._progress = None            # {"src", "name", "found"} while partial
        self._last_tick = None           # last sign of life from the scan

    def _source_list(self):
        if self._sources is not None:
            return self._sources()
        return config.CFG.get("sources", [])

    @property
    def scanning(self):
        """True while a background rescan is running."""
        with self._lock:
            return self._background

    def scan(self, force=False):
        signature = repr(list(self._source_list()))
        with self._lock:
            have = self._items is not None and signature == self._sources_seen
            stale = have and (self._scanned_at is None or not self._complete
                              or self._clock() - self._scanned_at >= self._ttl)
            running = self._background
        if not have and not force and not running and self._load_cache():
            have, stale = True, True
        if have:
            if stale or force:
                self._refresh_in_background()   # no-op if one is already running
            return
        if self._background_first:
            self._refresh_in_background()       # show results as they're found
            return
        self._scan_now()

    def _refresh_in_background(self):
        with self._lock:
            if self._background:
                return
            self._background = True
            self._last_tick = self._ticker()

        def run():
            try:
                self._scan_now()
            except Exception:
                log.exception("Background library scan failed")
            finally:
                with self._lock:
                    self._background = False
        try:
            self._spawn(run)
        except Exception:
            with self._lock:
                self._background = False
            raise

    def _tick(self):
        self._last_tick = self._ticker()

    def _scan_now(self):
        with self._scan_lock:
            started = time.monotonic()
            # Read sources inside the lock so a scan never saves an old list.
            sources = list(self._source_list())
            sig = _cache_signature(sources)
            with self._lock:
                resume, self._resume = self._resume, None
                # Replacing a finished scan: keep showing it until this one is
                # done, and leave its saved copy alone if this one is cut short.
                show_progress = not (self._complete and self._sources_seen == repr(sources))
            if resume and resume["sig"] != sig:
                resume = None
            items, errors, finished = {}, [], []
            last = {"save": self._ticker(), "publish": self._ticker()}
            for idx, src in enumerate(sources):
                name = src.get("name", "")
                if resume and idx in resume["finished"]:
                    items.update(resume["items"][idx])
                    finished.append(idx)
                    continue
                self._tick()
                try:
                    root = self._resolve(src)
                except Exception:
                    root = None
                if not root or not os.path.isdir(root):
                    errors.append({"src": idx, "name": name,
                                   "error": "Source is not available"})
                    continue
                state = resume["partial"].get(idx) if resume else None
                job = SourceScan(idx, os.path.realpath(root), state, tick=self._tick)

                def on_unit(idx=idx, name=name, job=job):
                    self._tick()
                    if not show_progress:
                        return
                    now = self._ticker()
                    if now - last["publish"] >= self._publish_s:
                        last["publish"] = now
                        self._publish_partial(sources, items, job, errors, idx, name)
                    if now - last["save"] >= self._checkpoint_s:
                        last["save"] = now
                        self._save_cache(sources, items, errors, finished=finished,
                                         partial={idx: job.state()})
                job.run(on_unit)
                shows, movies = job.result()
                items.update(shows)
                items.update(movies)
                finished.append(idx)
            with self._lock:
                self._items, self._errors = items, errors
                self._scanned_at = self._clock()
                self._sources_seen = repr(sources)
                self._complete = True
                self._progress = None
            log.info("library: scanned %d source(s), %d shows and movies, in %.1f s",
                     len(sources), len(items), time.monotonic() - started)
            self._save_cache(sources, items, errors)

    def _publish_partial(self, sources, items, job, errors, idx, name):
        """Let requests see what's been found so far."""
        shows, movies = job.result()
        shown = dict(items); shown.update(shows); shown.update(movies)
        with self._lock:
            self._items, self._errors = shown, list(errors)
            self._sources_seen = repr(sources)
            self._complete = False
            self._progress = {"src": idx, "name": name, "found": len(shown)}

    def _load_cache(self):
        """Adopt the scan saved on disk if it was made from the current
        sources. A scan saved part-way is shown as far as it got, and the next
        scan carries on from there; damaged entries are dropped and scanned
        again. An unreadable file is moved aside and ignored."""
        if not self._cache_path:
            return False
        try:
            with open(self._cache_path, encoding="utf-8") as f:
                data = json.load(f)
        except FileNotFoundError:
            return False
        except (OSError, ValueError):
            self._set_aside_cache()
            return False
        sources = list(self._source_list())
        sig = _cache_signature(sources)
        if (not isinstance(data, dict) or data.get("v") not in (1, 2)
                or data.get("sig") != sig or not isinstance(data.get("items"), dict)):
            return False
        complete = data.get("v") == 1 or data.get("complete") is True
        raw = data["items"]
        items = {k: v for k, v in raw.items() if _valid_item(v)}
        resume = None
        if complete:
            if len(items) != len(raw):          # shown without them; rescanned now
                log.warning("library: %d damaged entries in the saved scan",
                            len(raw) - len(items))
        else:
            finished = {i for i in data.get("finished") or [] if isinstance(i, int)}
            by_src = {}
            for k, v in items.items():
                by_src.setdefault(v["src"], {})[k] = v
            # a finished source with a damaged entry is scanned again
            for i in list(finished):
                if any(v.get("src") == i and not _valid_item(v) for v in raw.values()):
                    finished.discard(i)
            partial, dropped = {}, 0
            for i, st in (data.get("partial") or {}).items():
                try:
                    i = int(i)
                except (TypeError, ValueError):
                    continue
                partial[i], n = repair_state(st)
                dropped += n
            if dropped or len(items) != len(raw):
                log.warning("library: repaired the saved partial scan (%d damaged entries)",
                            dropped + len(raw) - len(items))
            resume = {"sig": sig, "finished": finished,
                      "items": {i: by_src.get(i, {}) for i in finished},
                      "partial": partial}
            items = {}
            for i in finished:
                items.update(resume["items"][i])
            for i, st in partial.items():
                if i not in finished:
                    shows, movies = SourceScan(i, "", st).result()
                    items.update(shows)
                    items.update(movies)
        with self._lock:
            if self._items is not None and self._sources_seen == repr(sources):
                return True              # a scan finished meanwhile
            self._items = items
            self._errors = list(data.get("errors") or [])
            self._scanned_at = None
            self._sources_seen = repr(sources)
            self._complete = complete
            self._resume = resume
            if not complete:
                self._progress = {"src": None, "name": "", "found": len(items)}
        return True

    def _set_aside_cache(self):
        """Keep one copy of an unreadable scan file for diagnosis."""
        try:
            os.replace(self._cache_path, self._cache_path + ".damaged")
            log.warning("library: the saved scan was unreadable; kept it as %s.damaged "
                        "and scanning again", self._cache_path)
        except OSError:
            pass

    def _save_cache(self, sources, items, errors, finished=None, partial=None):
        """Write the scan atomically (temp file, then rename), so a crash
        leaves the previous save intact. ``partial`` marks it unfinished."""
        if not self._cache_path:
            return
        tmp = None
        try:
            folder = os.path.dirname(self._cache_path)
            os.makedirs(folder, exist_ok=True)
            _remove_stale_temps(folder)
            fd, tmp = tempfile.mkstemp(prefix=".scan-", dir=folder)
            record = {"v": 2, "sig": _cache_signature(sources), "complete": partial is None,
                      "items": items, "errors": errors}
            if partial is not None:
                record["finished"] = list(finished or [])
                record["partial"] = {str(i): st for i, st in partial.items()}
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(record, f)
            os.replace(tmp, self._cache_path)
            tmp = None
        except OSError:
            log.warning("Could not save the library scan cache", exc_info=True)
        finally:
            if tmp:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass

    def status(self):
        """What a running scan is doing, for the library header."""
        with self._lock:
            progress = dict(self._progress) if self._progress else None
            running, last = self._background, self._last_tick
        if not running:
            return {"scanning": False}
        out = {"scanning": True}
        if progress:
            out["progress"] = progress
        if last is not None and self._ticker() - last >= self._stall_s:
            out["stalled"] = int(self._ticker() - last)
        return out

    def _snapshot(self, refresh=False):
        """Scanned items with overrides applied (cheap; recomputed per call so
        a rename shows up without rescanning)."""
        self.scan(force=refresh)
        with self._lock:
            raw, errors = dict(self._items or {}), list(self._errors)
        items, alias = apply_overrides(raw, self._overrides())
        return items, errors, alias

    def item(self, key):
        """An item by key; a key absorbed by a merge resolves to the merged show."""
        items, _, alias = self._snapshot()
        return items.get(key) or items.get(alias.get(key))

    def keys_for(self, oids):
        """Keys of items (including merged shows) that contain any of oids."""
        wanted = set(oids)
        items, _, _ = self._snapshot()
        return [k for k, it in items.items() if wanted & set(it["members"])]

    def episode_order(self, path):
        """Paths of the episodes of the scanned show that contains ``path``,
        in the library's order (season, then episode number, across folders),
        for Next/Previous and the play queue. Specials (season 0) are their own
        sequence, as for next-up. Each episode number appears once, so Next
        doesn't replay an episode another release of which is also there: the
        file playing for its own number, the largest copy for the others.
        None if ``path`` isn't an episode of a scanned show. Uses the scan in
        memory and never starts one, so playback never waits on a source."""
        _, show, cur = self._show_with(path)
        if show is None:
            return None
        special = cur["season"] == 0
        same = [e for e in show["episodes"] if (e["season"] == 0) == special]
        copies = {}
        for e in same:
            if e["episode"] is not None:
                copies.setdefault((e["season"], e["episode"]), []).append(e["path"])
        cur_num = (cur["season"], cur["episode"])
        order, done = [], set()
        for e in same:
            if e["episode"] is None:
                order.append(e["path"])
                continue
            num = (e["season"], e["episode"])
            if num in done:
                continue
            done.add(num)
            paths = copies[num]
            order.append(cur["path"] if num == cur_num
                         else paths[0] if len(paths) == 1 else _largest(paths))
        return order

    def show_key(self, path):
        """The key of the scanned show that has the file ``path``, or None."""
        return self._show_with(path)[0]

    def episode_at(self, path):
        """(show, episode) of the scanned show that has the file ``path``, or
        (None, None)."""
        return self._show_with(path)[1:]

    def _show_with(self, path):
        """(key, show, episode) of the scanned show that has the file
        ``path``, by its whole path: names repeat across shows. Never scans."""
        with self._lock:
            raw = dict(self._items) if self._items else None
        if not raw:
            return None, None, None
        try:
            items, _ = apply_overrides(raw, self._overrides())
        except Exception:                      # noqa: BLE001 - playback falls back
            log.warning("library: overrides unreadable; using folder order", exc_info=True)
            return None, None, None
        want = os.path.normpath(path)
        for key, it in items.items():
            if it.get("kind") != "show":
                continue
            for e in it.get("episodes") or []:
                if os.path.normpath(e["path"]) == want:
                    return key, it, e
        return None, None, None

    def _history(self, who):
        """One person's watch history (profiles.py)."""
        return self._load_history() if who == history.FIRST else self._load_history(who)

    def overview(self, refresh=False, continue_limit=20, who=history.FIRST):
        """Home screen: continue-watching row, shows, movies.

        ``scanning`` is read before the items: a rescan that ends in between
        is already in them, and one still running says so, so the caller
        asks again (a status read last could say "done" beside stale items)."""
        self.scan(force=refresh)
        status = self.status()
        items, errors, _ = self._snapshot()
        hist = self._history(who)
        shows, movies, cont = [], [], []
        for it in items.values():
            if it["kind"] == "show":
                _, prog = show_progress(it, hist)
                s = _summary(it, prog)
                shows.append(s)
                if prog["state"] == "watching":
                    cont.append(s)
            else:
                m = _movie_summary(it, hist)
                movies.append(m)
                if m["pos"] and not m["finished"]:
                    cont.append(m)
        shows.sort(key=lambda s: natural_key(s["title"]))
        movies.sort(key=lambda m: natural_key(m["title"]))
        cont.sort(key=lambda x: x["last_ts"], reverse=True)
        return {"ok": True, "continue": cont[:continue_limit], "shows": shows,
                "movies": movies, "errors": errors, **status}

    def movie(self, key, who=history.FIRST):
        """Movie detail: the summary (progress included) plus where it is."""
        it = self.item(key)
        if not it or it["kind"] != "movie":
            return {"ok": False, "error": "Movie not found"}
        out = _movie_summary(it, self._history(who))
        out["folder"] = it.get("folder")
        out["ok"] = True
        return out

    def show(self, key, who=history.FIRST):
        """Show detail with seasons, per-episode progress and next-up."""
        it = self.item(key)
        if not it or it["kind"] != "show":
            return {"ok": False, "error": "Show not found"}
        eps, prog = show_progress(it, self._history(who))
        out = _summary(it, prog)
        out["seasons"] = _seasons(eps)
        out["ok"] = True
        return out


LIBRARY = Library(cache_path=SCAN_CACHE, background_first=True)
