"""Keep watching, managed: the recent viewing list with Forget per item and
Clear all, like the classic window's Recent watching dialog."""
from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from ..helpers import fmt_time
from .names import display_name


def recent_row(item):
    pos, dur = int(item.get("pos") or 0), int(item.get("dur") or 0)
    names = display_name(item.get("title") or item.get("path") or "")
    left = f"{fmt_time(max(dur - pos, 0))} left" if dur > pos > 0 else ""
    return {"path": item.get("path", ""), "title": names["line"] or item.get("path", ""),
            "detail": " · ".join(p for p in (f"at {fmt_time(pos)}" if pos else "", left) if p),
            "progress": min(pos / dur, 1.0) if dur > 0 else 0.0, "resume": pos}


class RecentModel(QObject):
    changed = Signal()
    forgotten = Signal()

    def __init__(self, backend, parent=None):
        super().__init__(parent)
        self._backend = backend
        self._items = []
        self._loads = 0                  # an answer to an older question doesn't count

    items = Property("QVariantList", lambda self: self._items, notify=changed)

    @Slot()
    def load(self):
        self._loads += 1
        load = self._loads

        def got(items):
            if load != self._loads:
                return
            self._items = [recent_row(i) for i in items or [] if isinstance(i, dict)
                           and i.get("path") and not i.get("playing")]
            self.changed.emit()
        self._backend.history(got)

    def someone_else(self):
        """Another person sits here now: it's their list."""
        self._items = []
        self.changed.emit()
        self.load()

    @Slot(str)
    def forget(self, path):
        self._backend.command("forget", path=path)
        self._items = [i for i in self._items if i["path"] != path]
        self.changed.emit()
        self._settle()

    @Slot()
    def clearAll(self):
        self._backend.command("clear")
        self._items = []
        self.changed.emit()
        self._settle()

    def _settle(self):
        # The server applies it asynchronously; read back once it has.
        QTimer.singleShot(700, self.load)
        QTimer.singleShot(700, self.forgotten.emit)
