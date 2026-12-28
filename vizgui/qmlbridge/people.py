"""Who's watching, for the desktop interface: the people (profiles.py), the
one picked on this computer, and adding, renaming and removing them."""
from PySide6.QtCore import Property, QObject, Signal, Slot

from ..history import FIRST
from ..profiles import COLORS


def rows(status, picked):
    """[{id, name, color, initial, mine}], empty while there's only one person."""
    return [{"id": str(p["id"]), "name": str(p.get("name") or "?"), "color": str(p.get("color") or COLORS[0]),
             "initial": (str(p.get("name") or "?").strip() or "?")[0].upper(), "mine": p["id"] == picked,
             "noTakeover": p.get("no_takeover") is True}
            for p in (status or {}).get("profiles") or [] if isinstance(p, dict) and p.get("id")]


class PeopleModel(QObject):
    changed = Signal()
    switched = Signal()              # someone else watches here now: their lists

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self._backend, self._status = backend, {}
        self._people, self._watcher, self._supported, self._locked = [], "", False, False
        self._sure = True
        self._mine = backend.picked()
        backend.statusChanged.connect(self._read)

    def _read(self, status):
        self._status = status or {}
        before = (self._people, self._watcher, self._supported, self._locked, self._sure)
        device = self._status.get("device") or {}
        self._locked, self._sure = bool(device.get("who")), device.get("sure") is not False
        self._people = rows(self._status, self._backend.picked())
        self._supported = "profiles" in self._status      # (a server from before 0.11 has none)
        who = (self._status.get("now") or {}).get("who")
        self._watcher = next((p["name"] for p in self._people if p["id"] == who and not p["mine"]), "")
        if before != (self._people, self._watcher, self._supported, self._locked, self._sure):
            self.changed.emit()
        if self._mine != self._backend.picked():          # the server said whose this computer is
            self._mine = self._backend.picked()
            self.switched.emit()

    people = Property("QVariantList", lambda self: self._people, notify=changed)
    colors = Property("QVariantList", lambda self: list(COLORS), constant=True)
    supported = Property(bool, lambda self: self._supported, notify=changed)
    several = Property(bool, lambda self: len(self._people) > 1, notify=changed)
    current = Property("QVariantMap", lambda self: next((p for p in self._people if p["mine"]), {}),
                       notify=changed)
    # This computer was paired for someone: nobody else can be picked on it.
    locked = Property(bool, lambda self: self._locked, notify=changed)
    # From a phone or computer for anyone, people aren't removed: with one left,
    # no screen would be private anymore.
    canRemove = Property(bool, lambda self: not self._locked and self._sure, notify=changed)
    # Nobody is picked on this computer yet, or that person was removed.
    asking = Property(bool, lambda self: len(self._people) > 1
                      and not any(p["mine"] for p in self._people), notify=changed)
    # Whose playback this is, when it's someone else's.
    watcher = Property(str, lambda self: self._watcher, notify=changed)

    @Slot(str)
    def pick(self, who):
        self._backend.pick(who)
        self._mine = self._backend.picked()
        self._read(self._status)
        self.switched.emit()

    @Slot(str, str)
    def add(self, name, first):
        """``first``: the name of the person who had VizGui to themself."""
        if not self._people:
            self._backend.pick(FIRST)            # that's who sits here
        self._backend.command("profile_add", name=name, **({"first": first} if first else {}))

    @Slot(str, str, str, bool)
    def edit(self, who, name, color, noTakeover):          # noqa: N803 - as QML has it
        self._backend.command("profile_edit", id=who, name=name, color=color, no_takeover=noTakeover)

    @Slot(str)
    def remove(self, who):
        self._backend.command("profile_remove", id=who)
