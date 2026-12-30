"""Whose each paired phone and computer is, and who can play on which screen.

A device that belongs to someone is always that person, whatever it says it
is. One that's for anyone is whoever is picked on it, so it can't be told that
it's really them, and it doesn't get to a screen that's only for some people.

``web.token``, the key of the app on this computer, can be anyone and gets to
everything. Phones paired long ago have it too, and can't be told apart: once
there are several people it only counts from this computer, and they pair again.

With one person there's nothing to keep apart, and all of this is off.
"""
import copy

from . import computers, config, devices, profiles
from .chromecast import one_tv, other_ways, same_tv
from .history import FIRST

EVERYONE = "everyone"
PRIVATE = "This screen is only for some people"


# ── who's asking ───────────────────────────────────────────────────────────

def asker(token, here):
    """The device with this ``token``: {"who": its owner or "" (anyone),
    "sure": whether whoever it says it is can be believed}, or None when it
    isn't paired. ``here``: it asks from this computer."""
    if devices.is_shared(token):
        if here:
            return {"who": "", "sure": True}
        return None if profiles.listing() else {"who": "", "sure": False}
    device = devices.find(token)
    if device is None:
        return None
    owner = device.get("who") or ""
    if owner and not profiles.known(owner):
        return None                          # (removed: their devices went with them)
    return {"who": owner, "sure": bool(owner)}


def pair_again(token):
    """Whether a refused ``token`` is one from before each device had its own."""
    return devices.is_shared(token)


def set_owner(device_id, who):
    """``who``: "" for anyone. -> whether there's such a device."""
    if who and not (isinstance(who, str) and profiles.known(who)):
        raise ValueError("That person isn't here anymore")
    before = next((d for d in devices.listing() if d["id"] == device_id), None)
    if before is not None and before["who"] != (who or ""):
        computers.for_its_owner(device_id)   # (before that: nobody it was for keeps it meanwhile)
    return devices.set_owner(device_id, who)


# ── which screens they get to ──────────────────────────────────────────────

def people(target, everybody=None, targets=None, owners=None):
    """The ids of whom this target is for, or None: everyone. VLC on this
    computer is the first person's until it's said otherwise; the VLC on another
    one is its owner's, who always gets to it. A TV that's in
    the list as Cast and as AirPlay is for those who get to both. ``everybody``,
    ``targets``, ``owners``: the ids, screens and computers' owners there are
    (another server's, for its settings). []: nobody, as it isn't known whose
    computer it is (anymore)."""
    if everybody is None:
        everybody = [p["id"] for p in profiles.listing()]
    if not everybody:
        return None
    allowed = _said(target, everybody, owners)
    for other in config.CFG.get("targets", []) if targets is None else targets:
        theirs = _said(other, everybody, owners) if one_tv(other, target) else None
        if theirs is not None:
            allowed = theirs if allowed is None else [who for who in allowed if who in theirs] or [FIRST]
    return allowed


def _said(target, everybody, owners=None):
    said, pc = target.get("people"), computers.is_pc(target)
    owner = computers.owner(target, owners) if pc else ""
    if pc and owner not in everybody:
        return []
    if said == EVERYONE or said is None and target.get("type") != "vlc" and not pc:
        return None
    own = [owner] if pc else []
    return [who for who in dict.fromkeys(own + str(said or "").split()) if who in everybody] or [FIRST]


def among(allowed, who, sure=True):
    """Whether someone gets to what's for ``allowed`` (see people)."""
    return allowed is None or bool(sure) and who in allowed


def sure(p):
    """Whether whoever asks for ``p`` is known, not just what the device says."""
    return p is None or p.get("sure") is not False


def still(p):
    """Whether the device is still whose it was when it asked."""
    return p is None or not callable(p.get("still")) or p["still"]()


def open_to(target, who, sure=True):
    return among(people(target), who, sure)


def may_use(index, who, sure=True):
    """The same, for a place in the list of targets (None: none is meant)."""
    if index is None:
        return True
    targets = config.CFG.get("targets", [])
    return type(index) is int and (not 0 <= index < len(targets) or open_to(targets[index], who, sure))


def hides(tv, who, sure=True):
    """Whether this Cast device, found on the network, is a screen that isn't
    for them: what's at its address, or the same TV at a new address."""
    return any(not open_to(t, who, sure)
               and (bool(t.get("addr")) and t["addr"] == tv.get("addr") or same_tv(t, tv))
               for t in config.CFG.get("targets", []))


def set_people(index, who):
    """``who``: "everyone", or a list of ids. Also for the same TV by AirPlay."""
    if who != EVERYONE:
        if not isinstance(who, list) or not who or not all(
                isinstance(w, str) and profiles.known(w) for w in who):
            raise ValueError("Choose at least one person")
        who = " ".join(dict.fromkeys(who))
    with devices.locked():
        updated = copy.deepcopy(config.CFG)
        targets = updated.get("targets", [])
        if type(index) is not int or not 0 <= index < len(targets):
            raise ValueError("That screen isn't there anymore")
        for i in (index, *other_ways(targets, index)):
            targets[i]["people"] = who
        config.save_config(updated)
        config.CFG = updated


def nothing_plays(status):
    """``status`` without what plays, and with no screen picked."""
    return {**status, **{key: None for key in ("playback_request", "interrupted", "handoff")},
            "target_index": -1, "chapters": [], "volume": False, "screens": [],
            "other_sender": None, "still_playing": "", "started_by": [], "receiver_unreachable": False,
            "audio": {"tracks": [], "current": None}, "subs": {"tracks": [], "current": None},
            "now": {"title": "", "name": "", "path": "", "pos": 0, "dur": 0, "state": "",
                    "live": False, "source_dur": 0, "who": ""}}


def shown(status, who, asking):
    """``status`` (Engine.web_status) as this device may see it. A screen it
    doesn't get to keeps its place in the list, without what it is or plays.
    Whom each one is for is in the status, as the list may have changed since."""
    out, sure = {**status, "device": dict(asking)}, asking["sure"]
    if status.get("remote_playing") and profiles.listing():      # someone's own computer: only that
        out["remote_playing"] = {"title": "", "pos": 0, "dur": 0}
    listed = status.get("targets") or []
    hidden = {t["i"] for t in listed if not among(t.get("people"), who, sure)}
    out["targets"] = [{k: v for k, v in t.items() if k != "people"} for t in listed]
    # (-1: that screen was removed, and whose it was isn't known anymore)
    for key in ("taken", "handoff"):
        i = (status.get(key) or {}).get("i")
        if i in hidden or i == -1 and not sure:
            out[key] = None
    still_on = out.pop("still_on", None)
    if still_on in hidden or still_on == -1:
        out["still_playing"] = ""
    if not hidden:
        return out
    # VLC has the remote of the TV before it: whoever gets to that TV may use it.
    if status.get("tv_index") is None or status["tv_index"] in hidden:
        out.update(tv="", tv_keys=False, tv_problem=False, volume=status.get("volume_here", False))
    out["targets"] = [t if t["i"] not in hidden else {
        "i": t["i"], "name": "Private screen", "type": "", "addr": "", "note": PRIVATE,
        "selectable": False, "hidden": True} for t in out["targets"]]
    # That something plays there still holds off a restart (updates.py).
    out["screens"] = [s if s.get("i") not in hidden else {"i": s.get("i"), "state": s.get("state")}
                      for s in status.get("screens") or []]
    if status.get("target_index") in hidden:     # picked on a device that does get to it
        out = {**nothing_plays(out), "screens": out["screens"]}
    return out
