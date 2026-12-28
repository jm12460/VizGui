"""The status card: health dots, the latest problem, and a history log."""
import time

from PySide6.QtCore import Property, QObject, Signal, Slot
from PySide6.QtGui import QGuiApplication

MAX_EVENTS = 100
TONES = ("ok", "info", "warn", "error")


def clock(ts):
    """'8:41 PM'-style time for the log, without a leading zero."""
    return time.strftime("%I:%M %p", time.localtime(ts)).lstrip("0")


class StatusFeed(QObject):
    """Collects what happened (connection, playback, library) for the UI.

    Events are newest first. ``latest`` is the newest warning or error that
    hasn't been superseded by a later "ok" about the same thing, or by going on
    (``went_on``); the status card shows it under the health dots, and the
    history shows everything."""
    JUST_NOW_S = 3
    changed = Signal()
    toast = Signal(str, str)              # tone, text: brief confirmations

    def __init__(self, parent=None, now=time.time):
        super().__init__(parent)
        self._now = now
        self._events = []
        self._server = "ok"
        self._tv = "none"
        self._tv_detail = ""
        self._media = "ok"
        self._picked_at = 0.0

    def add(self, tone, text, now=None):
        text = (text or "").strip()
        if not text:
            return
        tone = tone if tone in TONES else "info"
        if self._events and self._events[0]["text"] == text and not self._events[0].get("over"):
            return                         # repeated status lines add nothing
        ts = self._now() if now is None else now
        self._events.insert(0, {"tone": tone, "text": text, "time": clock(ts), "ts": ts})
        del self._events[MAX_EVENTS:]
        if tone == "ok":
            self.toast.emit(tone, text)
        self.changed.emit()

    def picks(self):
        """Another screen is being picked: what went wrong until now was on
        the last one (see went_on)."""
        self._picked_at = self._now()

    def went_on(self):
        """Another screen was picked, or something else plays: errors from
        before were about something that was tried then, and are over. Not a
        lost connection, and not one from just now: its status may still come."""
        if self._server != "ok":
            return
        before = max(self._now() - self.JUST_NOW_S, self._picked_at)
        self._picked_at = 0.0
        for event in self._events:
            if event["tone"] == "error" and event["ts"] < before:
                event["over"] = True
        self.changed.emit()

    def set_server(self, ok):
        self._server = "ok" if ok else "error"
        self.changed.emit()

    def set_tv(self, state, detail=""):
        """'ok' (answering), 'off' (configured, its check failed) or 'none'.
        ``detail``: why, when it's 'off' (e.g. "TV: remote keys need pairing
        again"), for the chip's tooltip and screen-reader name."""
        self._tv, self._tv_detail = state, detail
        self.changed.emit()

    def set_media(self, problem):
        self._media = "warn" if problem else "ok"
        self.changed.emit()

    def _latest(self):
        for event in self._events:
            if event["tone"] in ("warn", "error") and not event.get("over"):
                return event
            if event["tone"] == "ok":
                return {}
        return {}

    events = Property("QVariantList", lambda self: list(self._events), notify=changed)
    latest = Property("QVariantMap", _latest, notify=changed)
    serverHealth = Property(str, lambda self: self._server, notify=changed)
    tvHealth = Property(str, lambda self: self._tv, notify=changed)
    tvDetail = Property(str, lambda self: self._tv_detail, notify=changed)
    mediaHealth = Property(str, lambda self: self._media, notify=changed)
    allGood = Property(bool, lambda self: (self._server == "ok" and self._media == "ok"
                                           and self._tv in ("ok", "none")), notify=changed)

    def log_text(self):
        return "\n".join(f"{e['time']}  {e['tone']:5}  {e['text']}"
                         for e in reversed(self._events))

    @Slot()
    def copyLog(self):
        QGuiApplication.clipboard().setText(self.log_text())
        self.toast.emit("info", "Log copied")
