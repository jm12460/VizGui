"""Show, movie and episode details already on disk: ``.nfo`` files and the
description tag inside a video file. No network.

``.nfo`` files are what Kodi, Jellyfin, Emby, Sonarr and Radarr write beside
the videos: ``tvshow.nfo`` in a show's folder, ``movie.nfo`` or
``<video name>.nfo`` for a movie, ``<video name>.nfo`` for an episode. Only the
first ``<tvshow>``, ``<movie>`` or ``<episodedetails>`` block is read, so the
variants in the wild (a trailing link line, several episodes in one file, an
XML declaration or none) all work, and nothing before the block (a DOCTYPE
with entity definitions) is ever parsed.
"""
import os
import re
import xml.etree.ElementTree as ET

NFO_MAX = 512 * 1024          # a real .nfo is a few KB; never read a stray huge file
TITLE_MAX = 200
PLOT_MAX = 4000

_YEAR = re.compile(r"(?<!\d)(1[89]\d\d|20\d\d)(?!\d)")
# Tags written by encoders and release groups rather than describing the video.
_JUNK_TAG = re.compile(r"www\.|https?://|\.(?:com|net|org)\b|encoded|ripped|"
                       r"(?<![a-z0-9])(?:\d{3,4}p|x26[45]|hevc|web-?dl|webrip|bluray|hdtv)"
                       r"(?![a-z0-9])", re.I)


def _block(text, root):
    m = re.search(rf"<{root}(?:\s[^>]*)?>.*?</{root}\s*>", text, re.S | re.I)
    return m.group(0) if m else None


def _text(el, *names, limit=TITLE_MAX):
    for name in names:
        child = el.find(name)
        if child is not None and child.text and child.text.strip():
            text = child.text.strip()
            return text[:limit] if limit == PLOT_MAX else " ".join(text.split())[:limit]
    return ""


def _year(el):
    for name in ("year", "premiered", "aired", "releasedate"):
        m = _YEAR.search(_text(el, name))
        if m:
            return int(m.group(1))
    return None


def read_nfo(path, root):
    """{title, year, plot} from one .nfo file (only the fields it has), or {}
    when it can't be read or holds no ``<root>`` block."""
    try:
        with open(path, "rb") as f:
            raw = f.read(NFO_MAX + 1)
    except OSError:
        return {}
    if len(raw) > NFO_MAX:
        return {}
    block = _block(raw.decode("utf-8", "replace").lstrip("\ufeff"), root)
    if not block:
        return {}
    try:
        el = ET.fromstring(block)
    except ET.ParseError:
        return {}
    out = {"title": _text(el, "title"), "year": _year(el),
           "plot": _text(el, "plot", "outline", limit=PLOT_MAX)}
    return {k: v for k, v in out.items() if v}


def nfo_index(folder, names):
    """{video path without extension: .nfo path} for the .nfo files in one
    folder's listing (any letter case of the extension)."""
    return {os.path.splitext(os.path.join(folder, n))[0]: os.path.join(folder, n)
            for n in names if n.lower().endswith(".nfo")}


def plausible(text, filename=""):
    """True when an embedded tag reads like a real description, not the
    release name or an encoder's note."""
    text = (text or "").strip()
    if not text or _JUNK_TAG.search(text):
        return False
    if filename:
        stem = os.path.splitext(os.path.basename(filename))[0]
        if re.sub(r"[\W_]+", "", text).lower() == re.sub(r"[\W_]+", "", stem).lower():
            return False
    return True


def embedded_plot(data, path=""):
    """A description from the file's own tags (ffprobe's JSON for it), or ""
    when it has none that reads like one."""
    tags = ((data or {}).get("format") or {}).get("tags") or {}
    tags = {str(k).lower(): str(v) for k, v in tags.items()} if isinstance(tags, dict) else {}
    for name in ("description", "synopsis", "summary", "comment"):
        plot = tags.get(name, "").strip()[:PLOT_MAX]
        if len(plot) >= 20 and plausible(plot, path):
            return plot
    return ""
