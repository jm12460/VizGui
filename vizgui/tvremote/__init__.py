"""TV remote keys for more than Vizio: one backend per TV brand.

A cast target can carry a paired TV remote in flat fields (so they pass the
server's target validation): ``tv_brand`` plus that brand's ``tv_host``,
``tv_mac`` and credentials (``tv_token`` / ``tv_key`` / ``tv_cert`` +
``tv_certkey``). Vizio SmartCast keeps its original fields
(``smartcast_host`` / ``auth_token``) and code path.
"""
import threading

from .. import config
from .base import KEYS, MissingLibrary, PairingNeeded, TvRemote, Unreachable

BRANDS = {"androidtv": "Google TV / Android TV", "samsung": "Samsung", "lg": "LG"}
TV_FIELDS = ("tv_brand", "tv_host", "tv_mac", "tv_token", "tv_key", "tv_cert", "tv_certkey")

_cache = {}
_lock = threading.Lock()


def _factory(brand):
    if brand == "samsung":
        from .samsung import SamsungRemote
        return SamsungRemote
    if brand == "lg":
        from .lg import LgRemote
        return LgRemote
    if brand == "androidtv":
        from .androidtv import AndroidTvRemote
        return AndroidTvRemote
    return None


def has_smartcast(target):
    return bool(target and target.get("smartcast_host") and target.get("auth_token"))


def for_target(target):
    """The remote for this target's paired TV (cached, so connections are
    reused), or None. Vizio SmartCast is handled by smartcast.py."""
    if not target or target.get("tv_brand") not in BRANDS:
        return None
    signature = tuple(str(target.get(k, "")) for k in TV_FIELDS) + (str(target.get("addr")),)
    with _lock:
        remote = _cache.get(signature)
        if remote is None:
            for old in _cache.values():
                old.close()
            _cache.clear()
            remote = _cache[signature] = _factory(target["tv_brand"])(target)
        return remote


def active():
    """The remote for the active cast target's TV, or None."""
    return for_target(getattr(config, "ACTIVE_CAST", None))


def paired_label(target):
    """'Vizio SmartCast' / 'Samsung' / … for a target with a paired TV, or ''."""
    if has_smartcast(target):
        return "Vizio SmartCast"
    return BRANDS.get((target or {}).get("tv_brand"), "")


def without_tv(target):
    """A copy of ``target`` with any paired TV remote removed."""
    clean = {k: v for k, v in target.items() if k not in TV_FIELDS}
    clean.pop("smartcast_host", None)
    clean.pop("auth_token", None)
    return clean


__all__ = ["BRANDS", "KEYS", "MissingLibrary", "PairingNeeded", "TvRemote", "Unreachable",
           "active", "for_target", "has_smartcast", "paired_label", "without_tv"]
