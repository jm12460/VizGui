"""What's playing, where, and the buttons that control it, for QML."""
import time

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from ..helpers import fmt_time, screen_id
from ..history import FIRST
from . import watching
from .names import display_name

TV_KEYS = ("power", "input", "volup", "voldown", "mute", "up", "down", "left",
           "right", "ok", "back", "exit", "home", "menu", "info")
TRANSPORT = ("playpause", "rewind", "forward", "stop", "next", "prev")


def describe(status, me=FIRST):
    """Everything the player bar, dock and remote show, from one snapshot.

    Pure function of the status dict, so it's tested without Qt. ``me``: who's
    picked on this computer (profiles.py)."""
    status = status or {}
    now = status.get("now") or {}
    request = status.get("playback_request") or {}
    targets = status.get("targets") or []
    index = int(status.get("target_index", -1) if status.get("target_index") is not None else -1)
    target = targets[index]["name"] if 0 <= index < len(targets) else ""
    names = display_name(now.get("title") or "")
    pos = int(now.get("pos") or 0)
    dur = int(now.get("dur") or 0)
    source_dur = int(now.get("source_dur") or 0)
    if now.get("live") and source_dur > 0:
        dur = source_dur              # the receiver only knows its buffer
    elif dur <= 0 and source_dur > 0:
        dur = source_dur
    if dur > 0:
        pos = min(pos, dur)
    state = (now.get("state") or "").upper()
    live = bool(now.get("live"))
    has_media = bool(now.get("title"))
    # Someone else's video isn't shown as ours: no title, place or seeking.
    theirs = status.get("other_sender") is True and not has_media
    if theirs:
        pos, dur, state, live = 0, 0, "", False

    tone, text = "idle", "Nothing playing"
    nothing = "Another device is using the TV" if theirs else text
    if theirs:
        tone, text = "info", f"Another device is using {target}" if target else nothing
    if has_media:
        if state == "PLAYING":
            tone, text = "ok", f"Playing on {target}" if target else "Playing"
        elif state == "PAUSED":
            tone, text = "idle", "Paused"
        elif state in ("BUFFERING", "LOADING"):
            tone, text = "info", "Loading…"
        elif state:
            tone, text = "idle", state.capitalize()
        if state == "PLAYING" and request.get("state") == "playing" and request.get("note"):
            tone, text = "warn", str(request["note"])
    req_state = request.get("state")
    req_names = display_name(request.get("title") or "")
    if req_state in ("accepted", "starting"):
        tone = "info"
        text = ("The TV got stuck. Trying once more…" if request.get("restarted")
                else "Trying 1080p for this TV…" if request.get("compatibility_mode")
                else f"Starting on {target}…" if target else "Starting…")
        if not has_media:
            names = req_names
    elif req_state == "failed":
        tone = "error"
        text = "Playback stopped: " + (request.get("error") or "couldn't start")
        if not has_media:
            names = req_names
    elif req_state == "interrupted" and not has_media:
        tone, names = "warn", req_names
        text = "Stopped early" + (f": {request['error']}" if request.get("error") else "")
    if status.get("receiver_unreachable"):
        at = status.get("target_index")
        pc = type(at) is int and 0 <= at < len(targets) and targets[at].get("type") == "pc"
        tone, text = "warn", (("That computer isn't answering" if pc else "TV not answering")
                              + " · last position " + fmt_time(pos))

    # The classic window's two compatibility buttons, same conditions.
    has_id = isinstance(request.get("id"), str)
    can_retry = bool(req_state == "playing" and request.get("compatibility_available") is True
                     and not request.get("compatibility_mode") and has_id)
    learned = request.get("compatibility_learned") is True
    can_reset = bool(req_state == "playing" and request.get("compatibility_mode") == "1080p"
                     and (request.get("compatibility_saved") is True or learned)
                     and not request.get("compatibility_reset") and has_id)

    caps = status.get("capabilities") or {}
    audio = (status.get("audio") or {}).get("tracks") or []
    subs = (status.get("subs") or {}).get("tracks") or []
    return {
        "hasMedia": has_media or req_state in ("accepted", "starting", "failed"),
        "nothingText": nothing,          # in place of a title, without media
        "showTitle": names["show"],
        "episodeLabel": names["episode"],
        "episodeTitle": names["episode_title"],
        "line": names["line"],
        "fileName": now.get("title") or "",
        "filePath": now.get("path") or "",
        "playing": state == "PLAYING",
        "live": live,
        **timeline(pos, dur, live),
        "statusTone": tone,
        "statusText": text,
        "tvsAt": status.get("tvs_at") or "",
        "targets": [{"name": t.get("name", "?"), "selectable": bool(t.get("selectable", True)),
                     "note": t.get("note") or "", "hidden": t.get("hidden") is True,
                     "here": t.get("type") == "local_vlc" or t.get("own") is True,       # this computer's own, beside a server
                     "watching": watching.line(status, there, me) if there else ""}
                    for i, t in enumerate(targets) for there in [watching.on(status, i)]],
        # What other people watch on other screens.
        "elsewhere": [watching.line(status, s, me, where=True) for s in watching.screens(status)
                      if s.get("i") != index and s.get("who") != me],
        "targetIndex": index,
        "targetName": target,
        "tvText": status.get("tv") or "",
        "tvKeys": bool(status.get("tv_keys", bool(status.get("tv")))),
        "volumeKeys": status.get("volume", bool(status.get("tv"))) is True,
        "autoNext": bool(status.get("auto_next")),
        # What the target can do (AirPlay: no pause or seek); unknown = yes.
        "canPause": caps.get("pause", True) is not False,
        # A converted video starts again at the new time, so its length must be known.
        "canSeek": caps.get("seek", True) is not False and (not live or dur > 0),
        "canStop": caps.get("stop", True) is not False,
        "audioTracks": [{"index": i, "label": _track_label(t, i)} for i, t in enumerate(audio)]
        if caps.get("audio_selection", True) and len(audio) > 1 else [],
        "chapters": [{"start": int(c.get("start") or 0), "label": f"{fmt_time(int(c.get('start') or 0))}  {c.get('title') or ''}".strip()}
                     for c in status.get("chapters") or [] if isinstance(c, dict)]
        if caps.get("chapters", True) else [],
        "requestId": request.get("id") if has_id else "",
        "canRetry1080": can_retry,
        "canResetQuality": can_reset,
        "resetQualityLabel": ("Retry original resolution now" if learned
                              else "Try original resolution next time"),
        "subtitleTracks": [{"index": t.get("i", i), "label": _track_label(t, i)}
                           for i, t in enumerate(subs)]
        if caps.get("subtitle_selection", True) else [],
    }


def timeline(pos, dur, live=False):
    """Position, progress and the two times either side of the seek bar."""
    return {"position": pos, "duration": dur,
            "progress": (min(pos, dur) / dur) if dur > 0 else 0.0,
            "positionText": fmt_time(pos) if (dur or live or pos) else "",
            "remainingText": ("−" + fmt_time(max(dur - pos, 0))) if dur > 0
            else ("live" if live else "")}


def _track_label(track, i):
    if isinstance(track, dict):
        for key in ("label", "title", "name", "lang"):
            if track.get(key):
                return str(track[key])
    elif track:
        return str(track)
    return f"Track {i + 1}"


class PlaybackModel(QObject):
    """QML-facing playback state. Every property changes with ``changed``."""
    changed = Signal()
    # A file with a saved position was asked for: path, seconds, display name.
    resumeOffer = Signal(str, int, str)
    resumeOver = Signal()
    picking = Signal()
    playStarted = Signal()            # requestPlay started without asking

    def __init__(self, backend, parent=None, clock=time.monotonic):
        super().__init__(parent)
        self._backend = backend
        self._values = describe({})
        # The server is polled every 2 s; while playing, the clock advances
        # every second in between, from the last reported position.
        self._clock = clock
        self._reported = (0, clock())
        self._ticker = QTimer(self)
        self._ticker.setInterval(1000)
        self._ticker.timeout.connect(self.advance)
        self._connected = backend.connected
        self._asked = 0                  # a newer choice supersedes one still being looked up
        # Going somewhere with the keys: {path, on, at, since, back}. Shown until
        # the player is there, which takes a converted video a few seconds.
        self._going = None
        self._nudged = QTimer(self)
        self._nudged.setSingleShot(True)
        self._nudged.setInterval(self.NUDGE_MS)
        self._nudged.timeout.connect(self._go)
        backend.statusChanged.connect(self._update)
        backend.connectionChanged.connect(self._connection)

    NUDGE_MS, GOING_S = 400, 12

    @Slot(int)
    def nudge(self, seconds):
        """On (or back) by ``seconds``. Pressed several times it's one jump."""
        v = self._values
        if not (v["filePath"] and v["canSeek"] and v["duration"] > 0):
            return
        last = max(v["position"], v["duration"] - 5) if seconds > 0 else v["duration"]
        at = max(0, min(v["position"] + int(seconds), last))     # (its very end would be the next one)
        if at == v["position"]:
            return
        self._going = {"path": v["filePath"], "on": v["targetIndex"], "request": v["requestId"], "at": at,
                       "since": self._clock(), "back": at < v["position"]}
        self._reported = (at, self._clock())
        v.update(timeline(at, v["duration"], v["live"]))
        self._nudged.start()
        self.changed.emit()

    def _go(self):
        if self._here():
            self._going["since"] = self._clock()
            self._jump(self._going["at"])

    def _jump(self, secs):
        """``secs`` in what's shown now: by the time the command arrives
        something else may play, or another screen may be picked."""
        v = self._values
        meant = {"path": v["filePath"], "screen": screen_id(self._backend.status, v["targetIndex"])}
        self._backend.command("jump", secs=int(secs), **{k: it for k, it in meant.items() if it})

    def _drop_nudge(self, send=False):
        """Something newer was asked for than where the keys were going."""
        if send and self._nudged.isActive():
            self._go()
        self._nudged.stop()
        self._going = None

    def _here(self):
        """Whether what the keys were pressed for still plays on the screen that's picked."""
        going, v = self._going, self._values
        return going is not None and (going["path"], going["on"], going["request"]) == (
            v["filePath"], v["targetIndex"], v["requestId"])

    def _still_going(self):
        """Where the keys are taking it, while the player isn't there yet."""
        going, v = self._going, self._values
        if going is None:
            return None
        there = v["position"] <= going["at"] + 5 if going["back"] else v["position"] >= going["at"] - 5
        if self._here() and (self._nudged.isActive()
                             or not there and self._clock() - going["since"] < self.GOING_S):
            return going["at"]
        self._going = None
        return None

    def _update(self, status):
        self._values = describe(status, self._backend.picked() or FIRST)
        at = self._still_going()
        if at is not None:
            self._values.update(timeline(at, self._values["duration"], self._values["live"]))
        self._reported = (self._values["position"], self._clock())
        if self._values["playing"]:
            self._ticker.start()
        else:
            self._ticker.stop()
        self.changed.emit()

    def advance(self):
        """Move the shown position on by the time since the last report."""
        if not self._values["playing"]:
            return
        pos, at = self._reported
        shown = pos + int(self._clock() - at)
        dur = self._values["duration"]
        if dur > 0:
            shown = min(shown, dur)
        if shown != self._values["position"]:
            self._values.update(timeline(shown, dur, self._values["live"]))
            self.changed.emit()

    def _connection(self, ok):
        self._connected = bool(ok)
        self.changed.emit()

    def _get(name):                      # noqa: N805 - property factory
        return lambda self: self._values[name]

    hasMedia = Property(bool, _get("hasMedia"), notify=changed)
    nothingText = Property(str, _get("nothingText"), notify=changed)
    showTitle = Property(str, _get("showTitle"), notify=changed)
    episodeLabel = Property(str, _get("episodeLabel"), notify=changed)
    episodeTitle = Property(str, _get("episodeTitle"), notify=changed)
    line = Property(str, _get("line"), notify=changed)
    fileName = Property(str, _get("fileName"), notify=changed)
    filePath = Property(str, _get("filePath"), notify=changed)
    playing = Property(bool, _get("playing"), notify=changed)
    live = Property(bool, _get("live"), notify=changed)
    position = Property(int, _get("position"), notify=changed)
    duration = Property(int, _get("duration"), notify=changed)
    progress = Property(float, _get("progress"), notify=changed)
    positionText = Property(str, _get("positionText"), notify=changed)
    remainingText = Property(str, _get("remainingText"), notify=changed)
    statusTone = Property(str, _get("statusTone"), notify=changed)
    statusText = Property(str, _get("statusText"), notify=changed)
    targets = Property("QVariantList", _get("targets"), notify=changed)
    tvsAt = Property(str, _get("tvsAt"), notify=changed)     # "" unless a server has the TVs
    elsewhere = Property("QVariantList", _get("elsewhere"), notify=changed)
    targetIndex = Property(int, _get("targetIndex"), notify=changed)
    targetName = Property(str, _get("targetName"), notify=changed)
    tvText = Property(str, _get("tvText"), notify=changed)
    tvKeys = Property(bool, _get("tvKeys"), notify=changed)
    volumeKeys = Property(bool, _get("volumeKeys"), notify=changed)
    autoNext = Property(bool, _get("autoNext"), notify=changed)
    canPause = Property(bool, _get("canPause"), notify=changed)
    canSeek = Property(bool, _get("canSeek"), notify=changed)
    canStop = Property(bool, _get("canStop"), notify=changed)
    audioTracks = Property("QVariantList", _get("audioTracks"), notify=changed)
    subtitleTracks = Property("QVariantList", _get("subtitleTracks"), notify=changed)
    chapters = Property("QVariantList", _get("chapters"), notify=changed)
    canRetry1080 = Property(bool, _get("canRetry1080"), notify=changed)
    canResetQuality = Property(bool, _get("canResetQuality"), notify=changed)
    resetQualityLabel = Property(str, _get("resetQualityLabel"), notify=changed)
    connected = Property(bool, lambda self: self._connected, notify=changed)
    mode = Property(str, lambda self: self._backend.mode, constant=True)
    del _get

    @Slot(str)
    def transport(self, action):
        if action == "stop":
            self._asked += 1
        if action != "playpause":
            self._drop_nudge(send=action in ("rewind", "forward"))     # (they go on from there)
        if action in TRANSPORT:
            self._backend.command("transport", action=action)

    @Slot(str)
    def sendKey(self, key):
        if key in TV_KEYS:
            self._backend.command("key", cmd=key)

    @Slot(int)
    def selectTarget(self, index):
        self.picking.emit()
        self._backend.command("target", index=int(index))

    @Slot(bool)
    def setAutoNext(self, on):
        self._backend.command("autonext", on=bool(on))

    @Slot(float)
    def seekTo(self, fraction):
        dur = self._values["duration"]
        if dur > 0:
            self._drop_nudge()
            self._jump(max(0.0, min(1.0, fraction)) * dur)

    @Slot(int)
    def selectAudio(self, index):
        self._backend.command("audio", i=int(index))

    @Slot("QVariant")
    def selectSubtitle(self, index):
        self._backend.command("sub", i=None if index is None or index == -1 else int(index))

    @Slot()
    def retry1080(self):
        if self._values["canRetry1080"]:
            self._backend.command("compatibility_retry", request_id=self._values["requestId"])

    @Slot()
    def resetQuality(self):
        if self._values["canResetQuality"]:
            self._backend.command("compatibility_reset", request_id=self._values["requestId"])

    def someone_else(self):
        """Another person sits here now: the last one's place isn't theirs."""
        self._asked += 1
        self.resumeOver.emit()

    @Slot(str)
    def requestPlay(self, path):
        """Play a file, first offering its saved position if it has one (as
        the classic window does for files picked from a folder or search)."""
        self._asked += 1
        asked = self._asked

        def found(items):
            if asked != self._asked:
                return                    # another file, or Stop, since: that one counts
            pos = next((int(i.get("pos") or 0) for i in items or []
                        if isinstance(i, dict) and i.get("path") == path
                        and not i.get("finished")), 0)
            if pos > 30:
                self.resumeOffer.emit(path, pos, display_name(path)["line"] or path)
            else:
                self.play(path, 0)
                self.playStarted.emit()
        self._backend.history(found)

    @Slot(int, result=str)
    def formatTime(self, seconds):
        return fmt_time(int(seconds))

    @Slot(int)
    def jumpTo(self, seconds):
        self._drop_nudge()
        self._jump(max(0, seconds))

    @Slot(str, int)
    def play(self, path, resume):
        self._asked += 1
        self._backend.command("cast", path=path, resume=int(resume))

    @Slot(str, int)
    def goOn(self, path, shown):
        """Resume (or play a new one): from where they are with it now.
        ``shown``, the page's own number, is for servers too old to look it up."""
        self._asked += 1
        self._backend.command("cast", path=path, resume=int(shown), saved=True)
