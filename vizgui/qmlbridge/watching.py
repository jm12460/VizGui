"""Who's watching what on which screen, for the desktop interface: in words,
and the question when someone else is watching where you pressed Play."""
from PySide6.QtCore import Property, QObject, Signal, Slot

from ..helpers import fmt_time, screen_id
from ..history import FIRST


def length(seconds):
    """"1 h 12 min", "17 min", "1 min"."""
    minutes = max(1, round(seconds / 60))
    hours = f"{minutes // 60} h" if minutes >= 60 else ""
    return " ".join(part for part in (hours, f"{minutes % 60} min" if minutes % 60 else "") if part)


def screens(status):
    """What plays on each screen the server follows (Engine.screens_playing)."""
    return [s for s in (status or {}).get("screens") or [] if isinstance(s, dict) and s.get("path")]


def on(status, index):
    return next((s for s in screens(status) if is_there(s, index)), None)


def is_there(s, index):
    """Whether ``s`` plays on that screen, or on the same TV by another way."""
    return s.get("i") == index or index in (s.get("also") or [])


def name_of(status, who):
    return next((str(p.get("name")) for p in (status or {}).get("profiles") or []
                 if isinstance(p, dict) and p.get("id") == who), "Someone")


def screen_name(status, index):
    targets = (status or {}).get("targets") or []
    return str(targets[index].get("name", "")) if 0 <= index < len(targets) else "that screen"


def progress(s):
    """"17 min left", "paused 12 min ago, 17 min left", "starting"."""
    if s.get("state") == "LOADING":
        return "starting"
    left = int(s.get("dur") or 0) - int(s.get("pos") or 0)
    left = f"{length(left)} left" if int(s.get("dur") or 0) > 0 and left > 0 else ""
    if s.get("state") != "PAUSED":
        return left
    ago = int(s.get("paused_s") or 0)
    return ", ".join(part for part in ("paused" + (f" {length(ago)} ago" if ago >= 60 else ""), left)
                     if part)


def line(status, s, me, where=False):
    """"Bob is watching Show A · S1 E1 on Den TV" (without ``where``, no TV)."""
    what = str(s.get("name") or s.get("title") or "something")
    place = f" on {screen_name(status, s['i'])}" if where else ""
    if s.get("who") == me:
        return what + (" is paused" if s.get("state") == "PAUSED" else " is playing") + place
    return f"{name_of(status, s.get('who'))} is watching {what}{place}"


class InUseModel(QObject):
    """Play was refused, as someone else is watching on that screen: play it on
    another one, take over, or leave it. Or as no screen is picked: on which?"""
    changed = Signal()

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self._backend, self._asked = backend, None
        backend.refused.connect(self._refused)
        backend.statusChanged.connect(lambda _: self._asked and self.changed.emit())

    def _refused(self, result):
        nowhere = result.get("reason") == "no_screen"
        screen = {} if nowhere else result.get("screen")
        if ((nowhere or result.get("reason") == "in_use") and isinstance(screen, dict)
                and result.get("path")):
            self._asked = {"screen": screen, "nowhere": nowhere,
                           "name": screen_id(self._status, screen.get("i")), "play": {
                "path": result["path"], "resume": int(result.get("resume") or 0),
                **({"saved": True} if result.get("saved") is True else {}),
                **({"move_from": result["move_from"]} if result.get("move_from") is not None else {})}}
            if nowhere and not self._others():
                self._asked = None
                self._backend.message.emit("error", str(result.get("error") or "Pick a screen first"))
            self.changed.emit()

    @property
    def _status(self):
        return self._backend.status or {}

    def _text(self):
        s = (self._asked or {}).get("screen")
        if s is None:
            return ""
        if self._asked["nowhere"]:
            return "No screen is picked yet."
        parts = [str(s.get("name") or s.get("title") or ""), progress(s)]
        text = " · ".join(part for part in parts if part) + "."
        if s.get("protected"):
            return text + f" {name_of(self._status, s.get('who'))} doesn't want others to take over."
        return text + " If you take over, their place is saved."

    def _others(self):
        """The other screens it can play on, the free ones first."""
        if self._asked is None:
            return []
        me = self._backend.picked() or FIRST
        found = []
        for i, target in enumerate(self._status.get("targets") or []):
            if is_there(self._asked["screen"], i) or not target.get("selectable", True) or target.get("note"):
                continue
            there = on(self._status, i)
            found.append({"index": i, "screen": screen_id(self._status, i), "name": str(target.get("name", "?")), "free": there is None,
                          "note": line(self._status, there, me) if there else ""})
        return sorted(found, key=lambda t: not t["free"])

    asking = Property(bool, lambda self: self._asked is not None, notify=changed)
    nowhere = Property(bool, lambda self: self._asked is not None and self._asked["nowhere"],
                       notify=changed)
    title = Property(str, lambda self: "" if self._asked is None
                     else "Where should it play?" if self._asked["nowhere"] else "{} {} on {}".format(
        name_of(self._status, self._asked["screen"].get("who")),
        "left something paused" if self._asked["screen"].get("left") else "is watching",
        screen_name(self._status, self._asked["screen"].get("i", -1))), notify=changed)
    text = Property(str, _text, notify=changed)
    others = Property("QVariantList", _others, notify=changed)
    canTakeOver = Property(bool, lambda self: self._asked is not None and not self._asked["nowhere"]
                           and not self._asked["screen"].get("protected"), notify=changed)

    def _play(self, index, **how):
        """There, in one go: another of their devices may pick a screen, or
        this one be refused, in between."""
        asked, self._asked = self._asked, None
        self.changed.emit()
        if asked is not None:
            self._backend.command("cast", index=index, **asked["play"], **how)

    @Slot()
    def takeOver(self):
        if self.canTakeOver:
            name = {"screen": self._asked["name"]} if self._asked["name"] else {}
            self._play(self._asked["screen"].get("i"), take_over=True, **name)

    @Slot(int, str)
    def playOn(self, index, screen=""):
        """``screen``: which one that was when it was offered (others)."""
        self._play(index, **({"screen": screen} if screen else {}))

    @Slot()
    def leave(self):
        self._asked = None
        self.changed.emit()


def taken_banner(status):
    """(title, body, whether it can go on here) of "Bob took over Den TV", or None."""
    taken = (status or {}).get("taken")
    if not isinstance(taken, dict) or not taken.get("id"):
        return None
    here = (status.get("target_index") not in (-1, None, taken.get("i"))
            and not (status.get("now") or {}).get("title"))
    return (f"{name_of(status, taken.get('by'))} took over {taken.get('on') or 'your screen'}",
            f"Your place in {taken.get('name') or taken.get('title') or 'it'} is saved at "
            f"{fmt_time(int(taken.get('pos') or 0))}." + ("" if here else " Pick another screen to go on there."),
            here)
