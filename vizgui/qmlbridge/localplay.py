"""'VLC on this PC' for a desktop connected to a VizGui server on another
computer: plays a file from the server's library in this computer's VLC.

The server gives a stream link (/api/media, player "vlc"); streamrelay.py
serves it to VLC on 127.0.0.1 and fetches it over the client's encrypted,
pinned connection. VLC is controlled as everywhere else (playback.VlcTarget).
The place is reported to the server ("progress"), so Continue watching and
next-up stay one history across TV, phones and PCs, and the next episode is
asked of the server ("neighbor").

Not offered when the server is on this computer: its own VLC is this VLC.
"""
import os
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .. import platforms
from ..paths import log
from ..qtasync import run_async

NAME = "VLC on this PC"
REPORT_S = 15          # send the place to the server this often while playing
END_SLACK = 10         # stopped this close to the end: it finished
SEEK_S = 30            # the rewind/forward step, as on other targets
VOLUME = {"volup": "up", "voldown": "down", "mute": "mute"}


def offered(client):
    """Offer it when the server is on another computer and VLC is here."""
    return client is not None and not getattr(client, "local", True) and platforms.has_vlc()


class LocalPlayer(QObject):
    changed = Signal()
    message = Signal(str, str)               # tone, text

    def __init__(self, client, parent=None, run=run_async, vlc=None, relay=None,
                 clock=time.monotonic, poll_ms=2000):
        super().__init__(parent)
        self._client, self._run, self._clock = client, run, clock
        if vlc is None:
            from ..playback.targets import VlcTarget
            vlc = VlcTarget()
        if relay is None:
            from ..streamrelay import StreamRelay
            relay = StreamRelay(client.open_stream, client.stream_url)
        self._vlc, self._relay = vlc, relay
        self.path = None
        self.title = ""
        self.now = {}                        # title, pos, dur, state (Now Playing)
        self.request = None                  # {"state": "starting" | "failed", "title", "error"}
        self.auto_next = False               # the server's setting, kept in step by the backend
        self._seq = 0                        # a newer play() supersedes an older start
        self._played = False                 # this item reached PLAYING
        self._last_report = 0.0
        self._last = {}
        self._timer = QTimer(self)
        self._timer.setInterval(poll_ms)
        self._timer.timeout.connect(self.poll)

    # ── playing ───────────────────────────────────────────────────────────

    def play(self, path, resume=0):
        if not isinstance(path, str) or not path:
            return
        self._report()                       # the place in what we're leaving
        self._seq += 1
        seq = self._seq
        self.path, self.title = path, os.path.basename(path)
        self._played, self._last, self.now = False, {}, {}
        self.request = {"state": "starting", "title": self.title}
        log.info("VLC on this PC: playing %s from %ss", self.title, int(resume or 0))
        self.changed.emit()
        client, relay, vlc = self._client, self._relay, self._vlc

        def work():
            media = client.request_media(path)
            if not isinstance(media, dict) or not media.get("ok") or not media.get("url"):
                return False, (media or {}).get("error") or "The server didn't give a stream"
            url = relay.add(media["url"])
            result = vlc.start(url, [url], False, int(resume or 0))
            return result == "playing", result

        def done(result):
            if seq != self._seq:
                return                       # another play() since
            if isinstance(result, dict) and "error" in result:
                ok, detail = False, result["error"]
            else:
                ok, detail = result
            if ok:                           # "Starting…" until VLC says it plays
                self._timer.start()
                self.poll()
            else:
                self.request = {"state": "failed", "title": self.title, "error": str(detail)}
                log.warning("VLC on this PC couldn't start %s: %s", self.title, detail)
            self.changed.emit()
        self._run(work, done)

    def poll(self):
        seq, vlc = self._seq, self._vlc

        def done(status):
            if seq != self._seq or not isinstance(status, dict) or "error" in status:
                return
            self._update(status)
        self._run(vlc.status, done)

    def _update(self, status):
        previous = self._last
        self._last = status
        if status.get("idle"):
            if status.get("busy"):
                return                       # VLC hiccup: keep showing the item
            was = previous.get("state") == "PLAYING" or self._played
            if not was:
                return                       # not started yet: keep waiting for it
            dur = int(previous.get("dur") or self.now.get("dur") or 0)
            pos = int(previous.get("pos") or self.now.get("pos") or 0)
            self.now = {}
            self._timer.stop()
            if self.path:
                finished = dur > 0 and pos >= dur - END_SLACK
                log.info("VLC on this PC: %s ended at %ss of %ss (%s)", self.title, pos, dur,
                         "finished" if finished else "VLC closed or stopped")
                self._report(pos=dur if finished else pos, dur=dur, force=True, playing=False)
                if finished and self.auto_next:
                    self.step(1)
            self.changed.emit()
            return
        state = status.get("state") or "PLAYING"
        self._played = self._played or state == "PLAYING"
        if self.request and self.request.get("state") == "starting":
            self.request = None
        self.now = {"title": self.title, "path": self.path, "pos": int(status.get("pos") or 0),
                    "dur": int(status.get("dur") or 0), "state": state,
                    "live": False, "source_dur": int(status.get("dur") or 0)}
        if state == "PLAYING" and self._clock() - self._last_report >= REPORT_S:
            self._report()
        elif state != previous.get("state"):
            self._report()                   # paused: keep the exact place
        self.changed.emit()

    def _report(self, pos=None, dur=None, force=False, playing=None):
        """Tell the server where this item is (its history), and whether it's
        still playing (so the server doesn't restart under it)."""
        if not self.path or (not self.now and not force):
            return
        pos = int(self.now.get("pos") or 0) if pos is None else int(pos)
        dur = int(self.now.get("dur") or 0) if dur is None else int(dur)
        if playing is None:
            playing = self.now.get("state") == "PLAYING"
        self._last_report = self._clock()
        client, path, title = self._client, self.path, self.title

        def work():
            return client.command("progress", path=path, pos=pos, dur=dur, title=title,
                                  playing=bool(playing))

        def done(result):
            ok = isinstance(result, dict) and result.get("ok")
            log.info("VLC on this PC: reported %s at %ss of %ss%s", title, pos, dur,
                     "" if ok else f" - the server didn't take it: {(result or {}).get('error')}"
                     if isinstance(result, dict) else " - no answer")
        self._run(work, done)

    # ── controls ──────────────────────────────────────────────────────────

    def transport(self, action):
        vlc = self._vlc
        if action == "next":
            return self.step(1)
        if action == "prev":
            return self.step(-1)
        call = {"playpause": vlc.pause, "stop": vlc.stop,
                "rewind": lambda: vlc.seek(-SEEK_S),
                "forward": lambda: vlc.seek(SEEK_S)}.get(action)
        if call is None:
            return
        if action == "stop":
            self._report(force=True, playing=False)
        self._run(call, lambda _: self.poll())

    def seek_to(self, secs):
        self._run(lambda: self._vlc.seek_to(int(max(0, secs))), lambda _: self.poll())

    def key(self, cmd):
        """Volume keys go to this VLC; -> handled?"""
        action = VOLUME.get(cmd)
        if action is None:
            return False
        self._run(lambda: self._vlc.volume(action), lambda _: None)
        return True

    def step(self, direction):
        """Next or previous episode, as the server's library orders them."""
        if not self.path:
            return
        client, path = self._client, self.path

        def work():
            return client.command("neighbor", path=path, step=1 if direction > 0 else -1)

        def done(result):
            if isinstance(result, dict) and result.get("error") and not result.get("ok"):
                self.message.emit("error", f"Couldn't ask the server: {result['error']}")
                return
            nxt = result.get("path") if isinstance(result, dict) and result.get("ok") else ""
            if nxt:
                self.play(nxt, 0)
            else:
                self.message.emit("info", "No next episode" if direction > 0
                                  else "No previous episode")
        self._run(work, done)

    def leave(self):
        """Another target was picked: save the place and pause this VLC, so
        it doesn't play on unwatched (VLC itself stays open)."""
        was_playing = self.now.get("state") == "PLAYING"
        self._report(playing=False)
        self._timer.stop()
        self._seq += 1
        if was_playing:
            log.info("VLC on this PC: another target picked, pausing %s", self.title)
            self._run(self._vlc.pause_only, lambda _: None)

    def close(self):
        self.leave()
        self._relay.stop()
