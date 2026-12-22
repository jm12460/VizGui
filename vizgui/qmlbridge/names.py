"""Human titles for what's playing: never show a release-style filename.

``King.of.the.Hill.S05E05.1080p.WEBRip.x265-KONTRAST.mkv`` reads as
show "King of the Hill", "S5 E5" (plus the episode's own title when the name
carries one). A movie file reads as its cleaned title and year.
"""
import os
import re

from ..library import clean_title, episode_title, parse_episode

_MARKER = re.compile(r"[Ss]\d{1,2}[Ee]\d{1,4}|\b\d{1,2}x\d{1,3}\b")


def display_name(name):
    """Split a file name (or path) into what the interface shows.

    Returns a dict with ``show`` (series or movie title), ``episode`` (e.g.
    "S5 E5", "" for a movie), ``episode_title`` ("" when the name has none),
    ``year`` (int or None) and ``line`` (one line for a bar or a list)."""
    base = os.path.basename((name or "").rstrip("/\\"))
    if not base:
        return {"show": "", "episode": "", "episode_title": "", "year": None, "line": ""}
    season, number, remainder = parse_episode(base)
    if number is not None:
        stem = os.path.splitext(base)[0]
        marker = _MARKER.search(stem)
        head = stem[:marker.start()] if marker else ""
        show = clean_title(head)[0] if head.strip(" ._-") else ""
        code = f"S{season} E{number}" if season is not None else f"Episode {number}"
        title = episode_title(remainder)
        if title.islower():
            title = title.title()
        line = " · ".join(p for p in (show, code, title) if p)
        return {"show": show, "episode": code, "episode_title": title,
                "year": None, "line": line}
    title, year = clean_title(base)
    line = f"{title} ({year})" if year else title
    return {"show": title, "episode": "", "episode_title": "", "year": year, "line": line}
