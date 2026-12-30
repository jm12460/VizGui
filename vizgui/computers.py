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
import contextvars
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


# Whether whoever asked for what's being done still may, on the VLC of the
# computer with this id: a function, while a command of theirs is done. It goes
# along to the screen's worker, where it may wait (server.py).
ASKED = contextvars.ContextVar("asked", default=None)


class NoAnswer(Exception):
    """The computer isn't there, or didn't answer in time."""


class NotAllowed(Exception):
    """Whoever asked for it may not use that computer's VLC (anymore)."""


class _Link:
    def __init__(self, session, now):
        self.session, self.seen = session, now
        self.waiting = collections.deque()       # commands it hasn't been given yet
        self.answers = {}                        # the id of one that's waited for -> its answer
        self.asked = {}                          # ... -> (until when it's waited for, ASKED)


class Links:
    """The apps that are connected. Used by the HTTP threads, and by the worker
    of each screen, which is the only one that waits for its computer."""
    def __init__(self, clock=time.monotonic):
        self._links, self._clock = {}, clock
        self._last = {}                      # device -> the app that joined last, also once it left
        self._changed = threading.Condition()
        self._ids = itertools.count(1)
        self._closed = False

    def join(self, device, session):
        """The app there starts (again): what was asked of the last one is void."""
        with self._changed:
            self._links[device] = _Link(session, self._clock())
            self._last[device] = session
            self._closed = False
            self._changed.notify_all()

    def leave(self, device, session=None):
        """-> False when another app was there since, for that computer."""
        with self._changed:
            link = self._links.get(device)
            if session is not None and self._last.get(device, session) != session:
                return False
            if link is not None:
                del self._links[device]
                self._changed.notify_all()
            return True

    def replaced(self, device, session):
        """Whether another app is connected with the same pairing."""
        with self._changed:
            link = self._links.get(device)
            return link is not None and link.session != session and self._clock() - link.seen < GONE_S

    def wanted(self, device, session, number, left=10):
        """Whether what it's about to do still is: it's waited for, for long
        enough, and whoever asked for it still may."""
        with self._changed:
            link = self._links.get(device)
            if link is None or link.session != session or number not in link.asked:
                return False
            link.seen = self._clock()
            until, may, _ = link.asked[number]
            return until - time.monotonic() >= left and (may is None or may(device))

    def drop_starts(self, device):
        """What it was asked to open isn't wanted anymore. One that's being
        fetched there is asked about once more before it's opened (wanted)."""
        with self._changed:
            link = self._links.get(device)
            for number, (_, may, do) in list(link.asked.items()) if link is not None else ():
                if do == "play":
                    link.asked[number] = (float("-inf"), may, do)
                    link.waiting = collections.deque(c for c in link.waiting if c["id"] != number)
                    link.answers[number] = link.answers[number] or {"ok": False, "error": "It isn't wanted anymore"}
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
            while (not self._closed and self._links.get(device) is link
                   and not self._next(device, link)):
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

    def _next(self, device, link):
        """Whether something waits to be done. What someone asked for who may
        not anymore is taken out: nothing is done for them."""
        for command in list(link.waiting):
            may = link.asked[command["id"]][1]
            if may is not None and not may(device):
                link.waiting.remove(command)
                link.answers[command["id"]] = NotAllowed
                self._changed.notify_all()
        return bool(link.waiting)

    def call(self, device, do, timeout, **what):
        """Have it do something, and wait for its answer. One that wasn't
        given out in time is taken back: done later it would surprise."""
        may = None if do == "status" else ASKED.get()
        if may is not None and not may(device):
            raise NotAllowed(do)
        with self._changed:
            link = self._links.get(device)
            if self._closed or link is None or self._clock() - link.seen >= GONE_S:
                raise NoAnswer("it isn't connected")
            number = next(self._ids)
            command = {"id": number, "do": do, **what}
            until = time.monotonic() + timeout
            link.answers[number], link.asked[number] = None, (until, may, do)
            link.waiting.append(command)
            self._changed.notify_all()
            try:
                while link.answers[number] is None:
                    left = until - time.monotonic()
                    if left <= 0 or self._closed or self._links.get(device) is not link:
                        raise NoAnswer("it didn't answer")
                    self._changed.wait(left)
                if link.answers[number] is NotAllowed:
                    raise NotAllowed(do)
                return link.answers[number]
            finally:
                del link.answers[number], link.asked[number]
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


def screen(device_id):
    """The screen of this computer in the list, or None."""
    return next((t for t in config.CFG.get("targets", []) if is_pc(t) and t.get("addr") == device_id), None)


def owners():
    """Whose each computer in the list is: for the settings on another one."""
    return {t["addr"]: owner(t) for t in config.CFG.get("targets", []) if is_pc(t) and t.get("addr")}


def owner(target, owners=None):
    """Whose computer it is, or "" (anyone's). ``owners``: see access.people."""
    if owners is not None:
        return str(owners.get(target.get("addr")) or "")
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
