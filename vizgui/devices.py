"""Paired devices: each phone (or desktop on another computer) gets its own
playback token, so one lost device can be removed without un-pairing the rest.

Only a hash of each token is saved. The shared ``web.token`` still works for
the desktop app on the server machine and for devices paired before
per-device tokens; New PIN & QR replaces it and removes every device.
"""
import copy
import hashlib
import secrets
import threading
import time

from . import config
from .securelink import same_secret

MAX_DEVICES = 50
WHOSE = ("First say whose phone or computer this is: in VizGui, Settings → Server and phone → "
         "Pair a phone. Then use the new code it shows.")
_last_seen = {}                 # device id -> wall time, this run only
# Re-entrant: a credential reset holds it across copy, save and swap of
# config.CFG and calls helpers here that take it too.
_lock = threading.RLock()
# Bumped whenever a pairing credential is replaced ("pin": New PIN & QR,
# "admin": New admin code). A counter only goes up, so a code changed and then
# changed back still counts as revoked. Pending pairings live in memory, so the
# counter needs no saving.
_generations = {"pin": 0, "admin": 0}


class CodeChanged(Exception):
    """The PIN was used up, or replaced, while a device was pairing with it."""


def locked():
    """Hold while replacing credentials in config.CFG (copy, save, swap), so a
    pairing finishing on another thread can't save an older copy over them."""
    return _lock


def generation(kind):
    """The current credential generation for ``kind`` ("pin" or "admin")."""
    with _lock:
        return _generations.get(kind, 0)


def revoke(kind):
    """Invalidate every pairing started with the current ``kind`` credential."""
    with _lock:
        _generations[kind] = _generations.get(kind, 0) + 1


def _hash(token):
    return hashlib.sha256(token.encode("utf-8", "surrogatepass")).hexdigest()


def _clean_name(name):
    text = "".join(c for c in str(name or "") if c.isprintable()).strip()
    return text[:60] or "Device"


def describe(user_agent):
    """A readable name from a browser's User-Agent ("iPhone · Safari")."""
    ua = str(user_agent or "")
    device = next((label for key, label in (
        ("iPhone", "iPhone"), ("iPad", "iPad"), ("Android", "Android"),
        ("Windows", "Windows"), ("Macintosh", "Mac"), ("CrOS", "Chromebook"),
        ("Linux", "Linux")) if key in ua), "Phone")
    browser = next((label for key, label in (
        ("Firefox/", "Firefox"), ("FxiOS", "Firefox"), ("EdgA/", "Edge"), ("Edg/", "Edge"),
        ("SamsungBrowser", "Samsung Internet"), ("CriOS", "Chrome"), ("Chrome/", "Chrome"),
        ("Safari/", "Safari")) if key in ua), "")
    return f"{device} · {browser}" if browser else device


def issue(name, kind="phone", pin=None, who=""):
    """Create a device and its token; saves the config. Returns the token.

    ``who``: the person it belongs to ("": anyone's, see access.py).
    ``pin``: the phone PIN to switch to in the same save (a one-time PIN is
    used up by this pairing). Device and PIN reach the disk together or not
    at all, so a restart can never bring a used PIN back next to its device.
    Raises (and changes nothing) when the save fails."""
    token = secrets.token_urlsafe(24)
    entry = {"id": secrets.token_hex(4), "name": _clean_name(name), "kind": kind,
             "added": int(time.time()), "hash": _hash(token), **({"who": who} if who else {})}
    with _lock:
        updated = copy.deepcopy(config.CFG)
        web = updated.setdefault("web", {})
        listed = [d for d in web.get("devices", []) if isinstance(d, dict)]
        web["devices"] = (listed + [entry])[-MAX_DEVICES:]
        if pin is not None:
            web["pin"] = pin
        config.save_config(updated)
        config.CFG = updated
    return token


def is_shared(token):
    shared = (config.CFG.get("web") or {}).get("token", "")
    return bool(token and shared and same_secret(token, shared))


def find(token):
    """The paired device with this token of its own, or None."""
    digest = _hash(token) if token else ""
    for device in (config.CFG.get("web") or {}).get("devices", []) or [] if token else ():
        if isinstance(device, dict) and same_secret(digest, device.get("hash", "")):
            _last_seen[device.get("id")] = time.time()
            return device
    return None


def authorized(token):
    """True for the shared token or a paired device's token."""
    return is_shared(token) or find(token) is not None


def listing(cfg=None):
    """Paired devices for display: id, name, kind, added, last_seen (or None), who."""
    web = (cfg if cfg is not None else config.CFG).get("web") or {}
    return [{"id": str(d.get("id", "")), "name": str(d.get("name", "Device")),
             "kind": str(d.get("kind", "phone")), "added": d.get("added"),
             "last_seen": _last_seen.get(d.get("id")), "who": str(d.get("who") or "")}
            for d in web.get("devices", []) or [] if isinstance(d, dict)]


def set_owner(device_id, who):
    """Whose this device is from now on ("": anyone's). Saves the config;
    returns False if there is no such device."""
    with _lock:
        updated = copy.deepcopy(config.CFG)
        device = next((d for d in (updated.get("web") or {}).get("devices", []) or []
                       if isinstance(d, dict) and d.get("id") == device_id), None)
        if device is None:
            return False
        device.pop("who", None)
        if who:
            device["who"] = who
        config.save_config(updated)
        config.CFG = updated
    return True


def remove(device_id):
    """Remove one device (its token stops working at once). Saves the config;
    returns False if there is no such device."""
    with _lock:
        updated = copy.deepcopy(config.CFG)
        web = updated.setdefault("web", {})
        kept = [d for d in web.get("devices", []) or []
                if isinstance(d, dict) and d.get("id") != device_id]
        if len(kept) == len(web.get("devices", []) or []):
            return False
        web["devices"] = kept
        config.save_config(updated)
        config.CFG = updated
    _last_seen.pop(device_id, None)
    return True


def forget_all(cfg):
    """Drop every device from ``cfg`` (New PIN & QR); the caller saves. Also
    revokes pairings still in progress with the old PIN."""
    revoke("pin")
    with _lock:
        cfg.setdefault("web", {})["devices"] = []
    _last_seen.clear()


def forget_token(token):
    """Remove the device that ``token`` was issued to (a pairing that lost a
    race with New PIN & QR). True if one was removed."""
    digest = _hash(str(token or ""))
    with _lock:
        updated = copy.deepcopy(config.CFG)
        web = updated.setdefault("web", {})
        listed = [d for d in web.get("devices", []) if isinstance(d, dict)]
        kept = [d for d in listed if not same_secret(digest, d.get("hash", ""))]
        if len(kept) == len(listed):
            return False
        web["devices"] = kept
        config.save_config(updated)
        config.CFG = updated
    return True


def ago(timestamp, now=None):
    """'just now' / '5 min ago' / '3 h ago' / '2 days ago'."""
    if not timestamp:
        return ""
    seconds = max(0, (now or time.time()) - timestamp)
    if seconds < 90:
        return "just now"
    if seconds < 3600:
        return f"{int(seconds // 60)} min ago"
    if seconds < 86400:
        return f"{int(seconds // 3600)} h ago"
    days = int(seconds // 86400)
    return f"{days} day{'s' if days != 1 else ''} ago"
