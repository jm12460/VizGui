"""Media keys and the desktop's media controls (Linux): VizGui as an MPRIS
player on the session bus, so keyboard play/pause/next keys, playerctl and
desktop media widgets control what's casting, in both modes.

Only the QML interface registers it. VizGui's own VLC control talks to VLC
by name (playerctl -p vlc), so it never picks this player up."""
import os
import sys
import zlib

from PySide6.QtCore import ClassInfo, Property, QObject, Slot
from PySide6.QtDBus import (QDBusAbstractAdaptor, QDBusConnection, QDBusMessage,
                            QDBusObjectPath)

OBJECT_PATH = "/org/mpris/MediaPlayer2"
SERVICE = "org.mpris.MediaPlayer2.vizgui"
PLAYER = "org.mpris.MediaPlayer2.Player"
US = 1_000_000                      # MPRIS times are microseconds
NO_TRACK = "/org/mpris/MediaPlayer2/TrackList/NoTrack"


def playback_status(p):
    if p.playing:
        return "Playing"
    return "Paused" if p.hasMedia else "Stopped"


def track_path(p):
    if not p.hasMedia:
        return NO_TRACK
    return f"/org/vizgui/track/{zlib.crc32((p.fileName or p.line).encode('utf-8', 'replace')):08x}"


def metadata(p):
    meta = {"mpris:trackid": QDBusObjectPath(track_path(p))}
    if not p.hasMedia:
        return meta
    title = p.episodeTitle or (p.episodeLabel if p.episodeLabel else "") or p.showTitle or p.line
    meta["xesam:title"] = title
    if p.showTitle and title != p.showTitle:
        meta["xesam:album"] = p.showTitle
        meta["xesam:artist"] = [p.showTitle]
    if p.duration > 0:
        meta["mpris:length"] = int(p.duration) * US
    return meta


@ClassInfo({"D-Bus Interface": "org.mpris.MediaPlayer2"})
class RootAdaptor(QDBusAbstractAdaptor):
    def __init__(self, parent, raise_window):
        super().__init__(parent)
        self._raise = raise_window

    Identity = Property(str, lambda self: "VizGui", constant=True)
    DesktopEntry = Property(str, lambda self: os.environ.get("FLATPAK_ID") or "vizgui", constant=True)
    CanQuit = Property(bool, lambda self: False, constant=True)
    CanRaise = Property(bool, lambda self: True, constant=True)
    HasTrackList = Property(bool, lambda self: False, constant=True)
    SupportedUriSchemes = Property("QStringList", lambda self: [], constant=True)
    SupportedMimeTypes = Property("QStringList", lambda self: [], constant=True)

    @Slot()
    def Raise(self):
        self._raise()

    @Slot()
    def Quit(self):
        pass


@ClassInfo({"D-Bus Interface": PLAYER})
class PlayerAdaptor(QDBusAbstractAdaptor):
    def __init__(self, parent, playback):
        super().__init__(parent)
        self._p = playback

    PlaybackStatus = Property(str, lambda self: playback_status(self._p))
    Metadata = Property("QVariantMap", lambda self: metadata(self._p))
    Position = Property("qlonglong", lambda self: int(self._p.position) * US)
    Rate = Property(float, lambda self: 1.0, constant=True)
    MinimumRate = Property(float, lambda self: 1.0, constant=True)
    MaximumRate = Property(float, lambda self: 1.0, constant=True)
    CanControl = Property(bool, lambda self: True, constant=True)
    CanPlay = Property(bool, lambda self: self._p.hasMedia)
    CanPause = Property(bool, lambda self: self._p.hasMedia)
    CanGoNext = Property(bool, lambda self: self._p.hasMedia)
    CanGoPrevious = Property(bool, lambda self: self._p.hasMedia)
    CanSeek = Property(bool, lambda self: self._p.hasMedia and self._p.duration > 0)

    @Slot()
    def PlayPause(self):
        if self._p.hasMedia:
            self._p.transport("playpause")

    @Slot()
    def Play(self):
        if self._p.hasMedia and not self._p.playing:
            self._p.transport("playpause")

    @Slot()
    def Pause(self):
        if self._p.playing:
            self._p.transport("playpause")

    @Slot()
    def Stop(self):
        if self._p.hasMedia:
            self._p.transport("stop")

    @Slot()
    def Next(self):
        if self._p.hasMedia:
            self._p.transport("next")

    @Slot()
    def Previous(self):
        if self._p.hasMedia:
            self._p.transport("prev")

    @Slot("qlonglong")
    def Seek(self, offset):
        """Relative, in microseconds."""
        self._seek_to(self._p.position + offset / US)

    @Slot(QDBusObjectPath, "qlonglong")
    def SetPosition(self, track, position):
        if track.path() == track_path(self._p):
            self._seek_to(position / US)

    def _seek_to(self, seconds):
        dur = self._p.duration
        if self._p.hasMedia and dur > 0:
            self._p.seekTo(max(0.0, min(1.0, seconds / dur)))


class Mpris(QObject):
    """Registers the player and tells listeners when its state changes."""
    WATCHED = ("PlaybackStatus", "Metadata", "CanPlay", "CanPause", "CanGoNext",
               "CanGoPrevious", "CanSeek")

    def __init__(self, playback, raise_window, parent=None, bus=None):
        super().__init__(parent)
        self._playback = playback
        self._holder = QObject(self)
        self.root = RootAdaptor(self._holder, raise_window)
        self.player = PlayerAdaptor(self._holder, playback)
        self._bus = bus
        self.registered = False
        self._last = None
        playback.changed.connect(self._changed)

    def register(self):
        """Claim the MPRIS name; False (and nothing else happens) off Linux,
        without a session bus, or when it can't be claimed."""
        if not sys.platform.startswith("linux"):
            return False
        bus = self._bus or QDBusConnection.sessionBus()
        if not bus.isConnected():
            return False
        if not bus.registerObject(OBJECT_PATH, self._holder, QDBusConnection.ExportAdaptors):
            return False
        # A second VizGui window takes an instance name, as MPRIS allows.
        if not (bus.registerService(SERVICE)
                or bus.registerService(f"{SERVICE}.instance{os.getpid()}")):
            bus.unregisterObject(OBJECT_PATH)
            return False
        self._bus = bus
        self.registered = True
        self._last = self._snapshot()
        return True

    def unregister(self):
        if self.registered:
            self._bus.unregisterObject(OBJECT_PATH)
            self._bus.unregisterService(SERVICE)
            self._bus.unregisterService(f"{SERVICE}.instance{os.getpid()}")
            self.registered = False

    def _snapshot(self):
        p = self.player
        return {"PlaybackStatus": p.PlaybackStatus, "Metadata": p.Metadata,
                "CanPlay": p.CanPlay, "CanPause": p.CanPause, "CanGoNext": p.CanGoNext,
                "CanGoPrevious": p.CanGoPrevious, "CanSeek": p.CanSeek}

    @staticmethod
    def _comparable(value):
        if isinstance(value, dict):
            return {k: (v.path() if isinstance(v, QDBusObjectPath) else v) for k, v in value.items()}
        return value

    def _changed(self):
        """PropertiesChanged for what actually changed (Position never: per
        MPRIS, listeners read it and extrapolate)."""
        if not self.registered:
            return
        now = self._snapshot()
        before = self._last or {}
        changed = {k: v for k, v in now.items()
                   if self._comparable(v) != self._comparable(before.get(k))}
        self._last = now
        if not changed:
            return
        message = QDBusMessage.createSignal(OBJECT_PATH, "org.freedesktop.DBus.Properties",
                                            "PropertiesChanged")
        message.setArguments([PLAYER, changed, _no_strings()])
        self._bus.send(message)


def _no_strings():
    """An empty D-Bus string array ("as"): a bare [] goes out as "av", which
    listeners such as playerctl reject, so they'd miss the change."""
    from PySide6.QtCore import QMetaType
    from PySide6.QtDBus import QDBusArgument
    arg = QDBusArgument()
    arg.beginArray(QMetaType(QMetaType.Type.QString))
    arg.endArray()
    return arg
