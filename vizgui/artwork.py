"""Poster artwork for library items, cached on disk.

Lookup order per item: cached file -> TMDB (only if a key is configured in
Settings) -> an image in the item's folder (poster/folder/cover...) -> a frame
grabbed from the video with ffmpeg. Misses are remembered so nothing is retried
on every request.

TMDB is only contacted when the user has entered an API key; the request carries
the show or movie title (and year), nothing else: the one in its .nfo file
when it has one, else the one parsed from the file name.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.parse
import urllib.request

from . import config
from . import platforms
from .paths import CONFIG_PATH, LOG_DIR, log

ART_DIR = os.path.join(LOG_DIR, "library")
POSTER_DIR = os.path.join(ART_DIR, "posters")
STILL_DIR = os.path.join(ART_DIR, "stills")     # one frame per episode file
META_PATH = os.path.join(ART_DIR, "meta.json")

TMDB_API = "https://api.themoviedb.org/3"
TMDB_IMG = "https://image.tmdb.org/t/p/w342"
MISS_RETRY = 7 * 86400          # retry a failed lookup after a week
LOCAL_NAMES = ("poster", "folder", "cover", "show", "movie", "default")
IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")

_locks = {}
_locks_guard = threading.Lock()
_meta_lock = threading.Lock()
_meta_cache = {"stamp": None, "data": {}}
_meta_cache_lock = threading.Lock()


def _key_lock(key):
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


_disk_key = {"mtime": None, "key": ""}


def tmdb_key():
    """The configured key. A headless server re-reads config.json when it
    changes, so a key saved from Setup applies without a restart."""
    key = str(config.CFG.get("library", {}).get("tmdb_key", "") or "").strip()
    if key:
        return key
    try:
        mtime = os.path.getmtime(CONFIG_PATH)
        if mtime != _disk_key["mtime"]:
            with open(CONFIG_PATH) as f:
                lib = json.load(f).get("library", {})
            _disk_key.update(mtime=mtime, key=str(lib.get("tmdb_key", "") or "").strip())
    except (OSError, ValueError, AttributeError):
        return ""
    return _disk_key["key"]


# ── metadata cache ─────────────────────────────────────────────────────────

def _meta_snapshot():
    """meta.json parsed once and reused until the file changes. Read-only:
    every library load asks for each item's title, and re-parsing the whole
    file per item made a large library take tens of seconds to load."""
    try:
        st = os.stat(META_PATH)
    except OSError:
        return {}
    stamp = (META_PATH, st.st_mtime_ns, st.st_size, st.st_ino)
    with _meta_cache_lock:
        if _meta_cache["stamp"] == stamp:
            return _meta_cache["data"]
    try:
        with open(META_PATH) as f:
            d = json.load(f)
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    with _meta_cache_lock:
        _meta_cache.update(stamp=stamp, data=d)
    return d


def _load_meta():
    """A private copy to change and write back with _write_meta."""
    return dict(_meta_snapshot())


def _write_meta(d):
    os.makedirs(ART_DIR, exist_ok=True)
    tmp = META_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f)
    os.replace(tmp, META_PATH)


def _save_meta_entry(key, entry):
    with _meta_lock:
        d = _load_meta()
        d[key] = entry
        _write_meta(d)


def meta(key):
    """Cached TMDB metadata (title, overview, year) or {}."""
    return _meta_snapshot().get(key, {})


# ── TMDB ───────────────────────────────────────────────────────────────────

def _tmdb_get(path, params, key, opener=urllib.request.urlopen):
    headers = {"Accept": "application/json"}
    params = dict(params)
    if key.startswith("eyJ"):                  # v4 read-access token
        headers["Authorization"] = "Bearer " + key
    else:                                      # v3 API key
        params["api_key"] = key
    url = f"{TMDB_API}{path}?{urllib.parse.urlencode(params)}"
    with opener(urllib.request.Request(url, headers=headers), timeout=10) as r:
        return json.loads(r.read().decode())


def tmdb_lookup(kind, title, year, key, opener=urllib.request.urlopen):
    """Best TMDB match for a show/movie: {id, name, overview, year, poster}."""
    if kind == "show":
        path, ykey, name_f, date_f = "/search/tv", "first_air_date_year", "name", "first_air_date"
    else:
        path, ykey, name_f, date_f = "/search/movie", "year", "title", "release_date"
    attempts = [{"query": title, ykey: year}] if year else []
    attempts.append({"query": title})
    for params in attempts:
        res = _tmdb_get(path, params, key, opener).get("results") or []
        res = [r for r in res if r.get("poster_path")] or res
        if res:
            r = res[0]
            d = r.get(date_f) or ""
            return {"id": r.get("id"), "name": r.get(name_f) or title,
                    "overview": r.get("overview") or "",
                    "year": int(d[:4]) if d[:4].isdigit() else year,
                    "poster": r.get("poster_path")}
    return None


SEASON_REFRESH = 30 * 86400      # re-read a season's episode names monthly


def season_episodes(key, season, api_key=None, get=None, now=time.time):
    """TMDB names and overviews for one season of a library show, as
    {"5": {"name", "overview"}, ...} keyed by episode number. Needs a TMDB
    key and the show's TMDB match (made when its poster was looked up);
    otherwise {}. Cached in meta.json (a failed lookup is retried after
    MISS_RETRY). Blocking: call from a worker or HTTP thread.

    Sends only the show's TMDB id and the season number."""
    api_key = tmdb_key() if api_key is None else api_key
    if not api_key or not isinstance(season, int) or season < 0:
        return {}
    get = get or _tmdb_get
    with _key_lock(key):
        entry = meta(key)
        tmdb_id = entry.get("tmdb_id")
        if not tmdb_id:
            return {}
        cached = (entry.get("seasons") or {}).get(str(season)) or {}
        age = now() - cached.get("ts", 0)
        if cached and age < (MISS_RETRY if cached.get("miss") else SEASON_REFRESH):
            return cached.get("episodes") or {}
        try:
            data = get(f"/tv/{int(tmdb_id)}/season/{season}", {}, api_key)
            episodes = {str(e["episode_number"]): {"name": str(e.get("name") or ""),
                                                   "overview": str(e.get("overview") or "")}
                        for e in data.get("episodes") or []
                        if isinstance(e, dict) and isinstance(e.get("episode_number"), int)}
            record = {"ts": now(), "episodes": episodes} if episodes else {"ts": now(), "miss": True}
        except Exception as e:                       # noqa: BLE001 - offline, 404, bad JSON
            log.info("library: TMDB season %s lookup failed for %s: %s", season, key, e)
            if cached.get("episodes"):
                return cached["episodes"]            # keep showing last month's names
            record = {"ts": now(), "miss": True}
            episodes = {}
        seasons = dict(entry.get("seasons") or {})
        seasons[str(season)] = record
        _save_meta_entry(key, {**entry, "seasons": seasons})
        return episodes


def _download(url, dest, opener=urllib.request.urlopen):
    tmp = dest + ".part"
    with opener(url, timeout=15) as r, open(tmp, "wb") as f:
        shutil.copyfileobj(r, f)
    os.replace(tmp, dest)


# ── local fallbacks ────────────────────────────────────────────────────────

def local_image(folder):
    """A poster-like image in the item's folder, by conventional name."""
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    imgs = {os.path.splitext(n)[0].lower(): n for n in names
            if n.lower().endswith(IMAGE_EXTS)}
    for base in LOCAL_NAMES:
        if base in imgs:
            return os.path.join(folder, imgs[base])
    return None


def grab_frame(video, dest, at=120, ffmpeg=None, run=subprocess.run, size=(342, 513)):
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    tmp = dest + ".part.jpg"
    w, h = size
    for ts in (at, 5):                      # short clips: retry near the start
        try:
            run([ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-ss", str(ts),
                 "-i", video, "-frames:v", "1",
                 "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}",
                 "-q:v", "4", tmp], timeout=30, check=False,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **platforms.no_window())
        except (OSError, subprocess.TimeoutExpired):
            continue
        if os.path.isfile(tmp) and os.path.getsize(tmp) > 0:
            os.replace(tmp, dest)
            return True
    return False


STILL_SIZE = (480, 270)
STILL_AT = 150                  # seconds in: past most cold opens and title cards


def episode_still(video, frame=None, now=time.time):
    """Path to a cached 16:9 frame from an episode file, grabbing it with
    ffmpeg the first time. None if the file can't be read or ffmpeg fails
    (remembered for MISS_RETRY so a bad file isn't retried on every view).
    Blocking - call from a worker or HTTP thread, never the UI thread.

    Cached by the file's real path, size and modification time, so a
    replaced file gets a fresh frame."""
    frame = frame or grab_frame
    try:
        real = os.path.realpath(video)
        st = os.stat(real)
    except (OSError, TypeError, ValueError):
        return None
    ident = hashlib.sha1(f"{real}\0{st.st_size}\0{int(st.st_mtime)}".encode(
        "utf-8", "surrogateescape")).hexdigest()
    dest = os.path.join(STILL_DIR, ident + ".jpg")
    miss = dest + ".miss"
    with _key_lock("still:" + ident):
        if os.path.isfile(dest):
            return dest
        try:
            if now() - os.path.getmtime(miss) < MISS_RETRY:
                return None
        except OSError:
            pass
        os.makedirs(STILL_DIR, exist_ok=True)
        if frame(real, dest, at=STILL_AT, size=STILL_SIZE):
            return dest
        try:
            with open(miss, "w"):
                pass
        except OSError:
            pass
        return None


# ── entry point ────────────────────────────────────────────────────────────

def poster_path(item, tmdb=None, download=None, frame=None, now=time.time):
    """Path to a cached poster image for a library item, creating it if
    needed. Returns None when no artwork could be found. Blocking - call from
    a worker or HTTP thread, never the UI thread."""
    tmdb, download, frame = tmdb or tmdb_lookup, download or _download, frame or grab_frame
    key = item["key"]
    dest = os.path.join(POSTER_DIR, key + ".jpg")
    with _key_lock(key):
        if os.path.isfile(dest):
            return dest
        entry = meta(key)
        if entry.get("miss") and now() - entry.get("ts", 0) < MISS_RETRY:
            return None
        os.makedirs(POSTER_DIR, exist_ok=True)
        api_key = tmdb_key()
        if api_key and not entry.get("tmdb_checked"):
            try:
                found = tmdb(item["kind"], search_title(item), item.get("year"), api_key)
            except Exception as e:
                log.info("library: TMDB lookup failed for %s: %s", item["title"], e)
                found = False                  # network error: don't mark checked
            if found is not False:
                entry = {**entry, "tmdb_checked": True, "ts": now()}
                if found:
                    entry.update(tmdb_id=found["id"], name=found["name"],
                                 overview=found["overview"], year=found["year"])
                    if found.get("poster"):
                        try:
                            download(TMDB_IMG + found["poster"], dest)
                        except Exception as e:
                            log.info("library: poster download failed: %s", e)
                _save_meta_entry(key, entry)
                if os.path.isfile(dest):
                    return dest
        folder = item.get("folder")
        img = local_image(folder) if folder else None
        if img:
            try:
                shutil.copyfile(img, dest)
                return dest
            except OSError:
                pass
        video = item.get("path") or (item.get("episodes") or [{}])[0].get("path")
        if video and frame(video, dest):
            return dest
        _save_meta_entry(key, {**entry, "miss": True, "ts": now()})
        return None


def forget_misses():
    """Retry every failed lookup on the next request (e.g. after adding a key)."""
    with _meta_lock:
        d = _load_meta()
        changed = False
        for k, v in d.items():
            if v.get("miss") or (v.get("tmdb_checked") and not v.get("tmdb_id")):
                d[k] = {}
                changed = True
        if changed:
            _write_meta(d)


def search_title(item):
    """The title to look an item up by: a user-chosen one, else its .nfo's,
    else the parsed one."""
    if item.get("custom"):
        return item["title"]
    return (item.get("nfo") or {}).get("title") or item.get("nfo_title") or item["title"]


def display_title(item):
    """A user-chosen title, else the one in its .nfo file, else TMDB's
    canonical name ('King of the Hill'), else the parsed one."""
    if item.get("custom"):
        return item["title"]
    return ((item.get("nfo") or {}).get("title") or item.get("nfo_title")
            or _meta_snapshot().get(item["key"], {}).get("name") or item["title"])


def forget(key):
    """Drop an item's cached poster and TMDB match (e.g. after a rename)."""
    with _key_lock(key):
        try:
            os.remove(os.path.join(POSTER_DIR, key + ".jpg"))
        except OSError:
            pass
        with _meta_lock:
            d = _load_meta()
            if d.pop(key, None) is not None:
                _write_meta(d)


_SAFE_KEY = re.compile(r"^[0-9a-f]{16}$")


def valid_key(key):
    return bool(_SAFE_KEY.match(key or ""))
