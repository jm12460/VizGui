"""Who's watching: a name and a color for each person, with a watch history of
their own. There is no password: a paired device can pick anyone, unless it
was said whose it is (access.py).

The first person has no entry until a second one is added: everything watched
before is theirs (``history.json``). Until then nothing shows that profiles
exist. The others' histories are ``history-<id>.json`` beside it (history.py).

What plays counts for whoever started it (places.py keeps that in the name of
each start). A device sends the profile picked on it with every request, so
the shared token of an older pairing works too.
"""
import copy
import secrets

from . import config, history
from .devices import locked
from .history import FIRST

MAX = 12
NAME_MAX = 24
COLORS = ("#4f8cff", "#ff6b8b", "#35c48d", "#f5a524", "#a97bff", "#22b8cf", "#ff8552", "#8f9bb3")


class ProfileError(ValueError):
    """What's wrong, in words for the person who asked."""


def _saved():
    """The people in the config, the first one always there and in front."""
    found, seen = [], set()
    entries = config.CFG.get("profiles")
    for entry in entries if isinstance(entries, list) else []:
        who = entry.get("id") if isinstance(entry, dict) else None
        if (isinstance(who, str) and who.isascii() and who.isalnum() and who not in seen
                and isinstance(entry.get("name"), str)):
            seen.add(who)
            color = entry.get("color")
            found.append({"id": who, "name": entry["name"],
                          "color": color if color in COLORS else COLORS[len(found) % len(COLORS)],
                          "no_takeover": entry.get("no_takeover") is True})
    first = next((p for p in found if p["id"] == FIRST),
                 {"id": FIRST, "name": "Me", "color": COLORS[0], "no_takeover": False})
    return [first] + [p for p in found if p["id"] != FIRST]


def listing():
    """Everyone, to pick from; empty while there's only one person."""
    people = _saved()
    return people if len(people) > 1 else []


def ids():
    return [p["id"] for p in _saved()]


def known(who):
    return who == FIRST or who in ids()


def resolve(who):
    """``who``, or the first person when that's nobody (an older app that
    doesn't say, or someone who has been removed)."""
    return who if isinstance(who, str) and known(who) else FIRST


def person(who):
    """{id, name, color, no_takeover} of ``who`` (the first one if it's nobody)."""
    people = _saved()
    return next((p for p in people if p["id"] == who), people[0])


def mine():
    """The person picked in the app on this computer (standalone, or beside
    the server on the same computer)."""
    return resolve(config.CFG.get("profile"))


def _name(name, people, but=None):
    text = " ".join("".join(c for c in str(name or "") if c.isprintable()).split())[:NAME_MAX]
    if not text:
        raise ProfileError("Enter a name")
    if any(p["name"].casefold() == text.casefold() for p in people if p["id"] != but):
        raise ProfileError(f"There's already someone called {text}")
    return text


def _color(color, people, but=None):
    if color in COLORS:
        return color
    taken = {p["color"] for p in people if p["id"] != but}
    return next((c for c in COLORS if c not in taken), COLORS[0])


def _save(people, gone=None):
    updated = copy.deepcopy(config.CFG)
    updated["profiles"] = people
    if gone:                                 # their phones and computers are signed out
        web = updated.setdefault("web", {})
        web["devices"] = [d for d in web.get("devices") or []
                          if not (isinstance(d, dict) and d.get("who") == gone)]
    config.save_config(updated)
    config.CFG = updated


def add(name, color=None, first=None):
    """Add a person -> their id. ``first``: what to call the first one, asked
    for when this is the second."""
    with locked():
        people = _saved()
        if len(people) >= MAX:
            raise ProfileError(f"There can be {MAX} people at most")
        if first is not None:
            people[0]["name"] = _name(first, people, but=FIRST)
        who = secrets.token_hex(4)
        people.append({"id": who, "name": _name(name, people), "color": _color(color, people),
                       "no_takeover": False})
        _save(people)
    return who


def edit(who, name=None, color=None, no_takeover=None):
    """``no_takeover``: nobody else may start something on the screen they're
    watching on (screens.py says until when)."""
    with locked():
        people = _saved()
        person = next((p for p in people if p["id"] == who), None)
        if person is None:
            raise ProfileError("That person isn't here anymore")
        if name is not None:
            person["name"] = _name(name, people, but=who)
        if color is not None:
            person["color"] = _color(color, people, but=who)
        if no_takeover is not None:
            person["no_takeover"] = no_takeover is True
        _save(people)


def remove(who):
    """Remove a person, their watch history and their paired devices. The
    first one stays."""
    with locked():
        people = _saved()
        if who == FIRST:
            raise ProfileError("The first person can't be removed, only renamed")
        if all(p["id"] != who for p in people):
            raise ProfileError("That person isn't here anymore")
        _save([p for p in people if p["id"] != who], gone=who)
    history.delete(who)
