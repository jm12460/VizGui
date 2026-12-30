"""The VLC on other computers, as screens of this server ("VLC on laptop").

An app that's connected to this server can offer the VLC on its computer. It
then asks here for something to do (/api/computer), over the encrypted link
and with the token of its own that it was paired with, and answers with how
that went. Nothing on that computer listens, and it does only what's on its
own short list (computer_link.py).

The screen is known by the id of the paired device, never by its name, so no
other device can pass for it. It's in the list of targets from when that's
turned on until it's turned off, or the device is removed. While the app isn't
there it can't be picked. Who can use it is as for every screen (access.py):
its owner, until someone else is added.
"""
import collections
import copy
import itertools
import threading
import time

from . import config, devices, profiles
from .paths import log

KIND = "pc"
WAIT_S = 15                  # how long a request waits for something to do
GONE_S = 35                  # not heard from for this long: it isn't there (it says nothing
                             # while it waits, or while it does something)
WHOSE = ("First say whose computer this is: in VizGui's Settings → Server and phone, under the "
         "paired devices, on the computer VizGui's server runs on")


class NoAnswer(Exception):
    """The computer isn't there, or didn't answer in time."""


class _Link:
    def __init__(self, session, now):
        self.session, self.seen = session, now
        self.waiting = collections.deque()       # commands it hasn't been given yet
        self.answers = {}                        # the id of one that's waited for -> its answer


class Links:
    """The apps that are connected. Used by the HTTP threads, and by the worker
    of each screen, which is the only one that waits for its computer."""
    def __init__(self, clock=time.monotonic):
        self._links, self._clock = {}, clock
        self._changed = threading.Condition()
        self._ids = itertools.count(1)
        self._closed = False

    def join(self, device, session):
        """The app there starts (again): what was asked of the last one is void."""
        with self._changed:
            self._links[device] = _Link(session, self._clock())
            self._closed = False
            self._changed.notify_all()

    def leave(self, device, session=None):
        with self._changed:
            link = self._links.get(device)
            if link is not None and session in (None, link.session):
                del self._links[device]
                self._changed.notify_all()

    def there(self, device):
        with self._changed:
            link = self._links.get(device)
            return link is not None and self._clock() - link.seen < GONE_S

    def exchange(self, device, session, answer=None, wait=None, still=lambda: True):
        """One request of an app: its ``answer`` to the last command, and the
        next one to do ({} when there's none for now). None: it isn't connected
        (anymore), and has to join. ``still()``: whether it's still paired."""
        with self._changed:
            link = self._links.get(device)
            if link is None or link.session != session:
                return None
            link.seen = self._clock()
            if isinstance(answer, dict) and answer.get("id") in link.answers:
                link.answers[answer["id"]] = answer
                self._changed.notify_all()
            until = time.monotonic() + (WAIT_S if wait is None else wait)
            while not self._closed and self._links.get(device) is link and not link.waiting:
                left = until - time.monotonic()
                if left <= 0:
                    break
                self._changed.wait(left)
            if self._closed or self._links.get(device) is not link:
                return None
            link.seen = self._clock()
            if link.waiting and not still():
                del self._links[device]
                self._changed.notify_all()
                return None
            return link.waiting.popleft() if link.waiting else {}

    def call(self, device, do, timeout, **what):
        """Have it do something, and wait for its answer. One that wasn't
        given out in time is taken back: done later it would surprise."""
        with self._changed:
            link = self._links.get(device)
            if self._closed or link is None or self._clock() - link.seen >= GONE_S:
                raise NoAnswer("it isn't connected")
            number = next(self._ids)
            command = {"id": number, "do": do, **what}
            link.answers[number] = None
            link.waiting.append(command)
            self._changed.notify_all()
            until = time.monotonic() + timeout
            try:
                while link.answers[number] is None:
                    left = until - time.monotonic()
                    if left <= 0 or self._closed or self._links.get(device) is not link:
                        raise NoAnswer("it didn't answer")
                    self._changed.wait(left)
                return link.answers[number]
            finally:
                del link.answers[number]
                if command in link.waiting:
                    link.waiting.remove(command)

    def close(self):
        """The server stops: nobody waits anymore."""
        with self._changed:
            self._closed = True
            self._links.clear()
            self._changed.notify_all()


LINKS = Links()


# ── in the list of screens ─────────────────────────────────────────────────

def is_pc(target):
    return target.get("type") == KIND


def device_of(target):
    """The paired device this is the VLC of, or None: it was removed."""
    return next((d for d in (config.CFG.get("web") or {}).get("devices", []) or []
                 if isinstance(d, dict) and d.get("id") == target.get("addr")), None)


def owner(target):
    """Whose computer it is, or "" (anyone's)."""
    return str((device_of(target) or {}).get("who") or "")


def _save(change):
    """``change(targets)`` -> the new list. -> the one before, or None when
    there's nothing to change. Raises when it can't be saved."""
    with devices.locked():
        before = config.CFG.get("targets", [])
        after = change(before)
        if after == before:
            return None
        updated = copy.deepcopy(config.CFG)
        updated["targets"] = copy.deepcopy(after)
        config.save_config(updated)
        config.CFG = updated
    return before


def refusal(device):
    """Why this device's VLC can't be a screen, or ""."""
    if device.get("kind") == "phone":
        return "Only a computer's VLC can be used"
    # Anyone can say they're anyone on it: nobody could be kept from it.
    return WHOSE if profiles.listing() and not device.get("who") else ""


def add(device, name):
    """-> the list before (see _save)."""
    name = "VLC on " + devices._clean_name(name)
    return _save(lambda targets: targets if any(is_pc(t) and t.get("addr") == device["id"] for t in targets)
                 else [*targets, {"type": KIND, "name": name, "addr": device["id"]}])


def remove(device_id):
    return _save(lambda targets: [t for t in targets if not (is_pc(t) and t.get("addr") == device_id)])


def for_its_owner(device_id):
    """It's given to someone else: whom the last one shared it with is over."""
    return _save(lambda targets: [{k: v for k, v in t.items() if k != "people"}
                                  if is_pc(t) and t.get("addr") == device_id else t for t in targets])


def forget_removed(links=None):
    """Take out those whose device isn't paired anymore, however that went, or
    is nobody's now that there are several people. Its app is told when it asks
    for something to do: it offers its VLC again, and hears why not."""
    def stays(target):
        device = device_of(target) if is_pc(target) else None
        return not is_pc(target) or device is not None and not refusal(device)
    gone = [t for t in config.CFG.get("targets", []) if not stays(t)]
    for target in gone:
        (links or LINKS).leave(target.get("addr"))
    return _save(lambda targets: [t for t in targets if stays(t)]) if gone else None
