"""'VLC on this PC' for a desktop connected to a VizGui server on another
computer: plays a file from the server's library in this computer's VLC.

The server gives a stream link (/api/media, player "vlc"); streamrelay.py
serves it to VLC on 127.0.0.1 and fetches it over the client's encrypted,
pinned connection. VLC is controlled as everywhere else (playback.VlcTarget).
The place is reported to the server ("progress"), so Continue watching and
next-up stay one history across TV, phones and PCs, and the next episode is
asked of the server ("neighbor").

Not offered when the server is on this computer: its own VLC is this VLC.

Late work never wins. Every action that replaces what's playing (a new item,
Stop, another target, closing) starts a new generation; work begun for an
older one is dropped, before it reaches VLC as well as when its result comes
back. Commands to VLC go out one at a time, in the order they were given, so a
pause sent after a start is never overtaken by it. A poll counts only for the
item VLC was actually told to play.
"""
import collections
import itertools
import os
import secrets
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .. import platforms
from ..paths import log
from ..qtasync import run_async

NAME = "VLC on this PC"
REPORT_S = 15          # send the place to the server this often while playing
END_SLACK = 10         # stopped this close to the end: it finished
SEEK_S = 30            # the rewind/forward step, as on other targets
START_S = 60           # VLC hasn't played the stream this long after opening it: say so
VOLUME = {"volup": "up", "voldown": "down", "mute": "mute"}
ACTIVE = ("PLAYING", "PAUSED")   # VLC holds the server's stream: the server mustn't restart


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
        self._gen = 0                        # bumped by whatever supersedes pending work
        self._item = 0                       # the generation that chose self.path
        self._issued = 0                     # the generation whose start reached VLC
        self._url = None                     # the relay link VLC was given for self.path
        self._started_at = None
        self._jobs = collections.deque()     # VLC commands, one at a time, in order
        self._busy = False
        self._played = False                 # this item reached PLAYING
        self._advance = False                # an end now may play the next one
        self._last_report = 0.0
        # Who reports, to the server: random, so it names no one, and new
        # each run. The count lets the server drop reports that arrive late.
        self._player = secrets.token_hex(8)
        self._reports = itertools.count(1)
        self._last = {}
        self._timer = QTimer(self)
        self._timer.setInterval(poll_ms)
        self._timer.timeout.connect(self.poll)

    # ── playing ───────────────────────────────────────────────────────────

    def play(self, path, resume=0):
        if not isinstance(path, str) or not path:
            return
        self._report()                       # the place in what we're leaving
        gen = self._supersede()
        self._item = gen
        self.path, self.title = path, os.path.basename(path)
        self._played, self._last, self.now, self._url = False, {}, {}, None
        self._advance = False
        self._started_at = self._clock()
        self.request = {"state": "starting", "title": self.title}
        log.info("VLC on this PC: playing %s from %ss", self.title, int(resume or 0))
        self.changed.emit()
        client, relay, vlc = self._client, self._relay, self._vlc

        def fetched(media):
            if gen != self._gen:
                return                       # superseded while the server answered
            if not isinstance(media, dict) or not media.get("ok") or not media.get("url"):
                error = media.get("error") if isinstance(media, dict) else None
                return self._failed(error or "The server didn't give a stream")

            def start():
                if gen != self._gen:
                    return None              # superseded before VLC was told
                url = relay.add(media["url"])
                return url, vlc.start(url, [url], False, int(resume or 0))
            self._command(start, started)

        def started(result):
            if result is None:
                return
            if isinstance(result, dict) and "error" in result:
                return self._failed(result["error"]) if gen == self._gen else None
            url, outcome = result
            if outcome != "playing":
                return self._failed(outcome) if gen == self._gen else None
            self._issued, self._url = gen, url   # VLC has it, even if superseded since
            if gen != self._gen:
                return                       # what superseded it deals with VLC
            self._timer.start()              # "Starting..." until VLC says it plays
            self.poll()
        self._run(lambda: client.request_media(path), fetched)

    def _supersede(self):
        """A new generation: pending work for older ones is dropped."""
        self._gen += 1
        self._timer.stop()
        return self._gen

    def _starting(self):
        """This item was chosen but VLC hasn't been told yet."""
        return bool(self.path) and self._issued != self._item

    def _failed(self, detail):
        self.request = {"state": "failed", "title": self.title,
                        "error": str(detail or "VLC couldn't start it")}
        log.warning("VLC on this PC couldn't start %s: %s", self.title, detail)
        self.changed.emit()

    def _command(self, fn, done=None):
        """Send a command to VLC after those already given, never alongside."""
        self._jobs.append((fn, done))
        self._pump()

    def _pump(self):
        if self._busy or not self._jobs:
            return
        self._busy = True
        fn, done = self._jobs.popleft()

        def finished(result):
            self._busy = False
            try:
                if done is not None:
                    done(result)
            finally:
                self._pump()
        self._run(fn, finished)

    def poll(self):
        gen, item, vlc = self._gen, self._item, self._vlc
        if not self.path or self._issued != item:
            return                           # VLC isn't playing this item (yet)

        def done(status):
            if gen != self._gen or item != self._item or self._issued != item:
                return                       # superseded while VLC answered
            if not isinstance(status, dict) or "error" in status:
                return
            if self._stale(status):
                return                       # VLC still shows what it played before
            self._update(status)
        self._run(vlc.status, done)

    def _stale(self, status):
        """VLC reports another of this player's links: it hasn't switched yet."""
        playing = str(status.get("path") or "")
        return (not status.get("idle") and bool(self._url) and playing != self._url
                and playing.startswith("http://127.0.0.1:"))

    def _update(self, status):
        previous = self._last
        self._last = status
        if status.get("idle"):
            if status.get("busy"):
                return                       # VLC hiccup: keep showing the item
            was = previous.get("state") == "PLAYING" or self._played
            if not was:
                self._check_start()          # not started yet: keep waiting, for a while
                return
            dur = int(previous.get("dur") or self.now.get("dur") or 0)
            pos = int(previous.get("pos") or self.now.get("pos") or 0)
            self.now, self._played = {}, False      # ended: a later idle isn't another end
            self._timer.stop()
            if self.path:
                finished = dur > 0 and pos >= dur - END_SLACK
                log.info("VLC on this PC: %s ended at %ss of %ss (%s)", self.title, pos, dur,
                         "finished" if finished else "VLC closed or stopped")
                self._report(pos=dur if finished else pos, dur=dur, force=True, playing=False)
                if finished and self.auto_next and self._advance:
                    self.step(1)
            self.changed.emit()
            return
        state = status.get("state") or "PLAYING"
        self._played = self._played or state == "PLAYING"
        self._advance = self._advance or state == "PLAYING"
        if self.request and (self.request.get("state") == "starting"
                             or self.request.get("slow")):
            self.request = None
        self.now = {"title": self.title, "path": self.path, "pos": int(status.get("pos") or 0),
                    "dur": int(status.get("dur") or 0), "state": state,
                    "live": False, "source_dur": int(status.get("dur") or 0)}
        if state in ACTIVE and self._clock() - self._last_report >= REPORT_S:
            self._report()
        elif state != previous.get("state"):
            self._report()                   # paused: keep the exact place
        self.changed.emit()

    def _check_start(self):
        """VLC was given the stream but hasn't played it for START_S: say so,
        with what to do (polling goes on, so it still shows up if it starts)."""
        if (self.request and self.request.get("state") == "starting" and self._started_at
                is not None and self._clock() - self._started_at >= START_S):
            self.request = {"state": "failed", "title": self.title, "slow": True,
                            "error": "VLC hasn't started playing it. Play it again, "
                                     "or press Stop to cancel"}
            log.warning("VLC on this PC: %s not playing %ss after opening", self.title, START_S)
            self.changed.emit()

    def _report(self, pos=None, dur=None, force=False, playing=None):
        """Tell the server where this item is (its history), and whether it's
        still playing (so the server doesn't restart under it)."""
        if not self.path or (not self.now and not force):
            return
        pos = int(self.now.get("pos") or 0) if pos is None else int(pos)
        dur = int(self.now.get("dur") or 0) if dur is None else int(dur)
        if playing is None:
            playing = self.now.get("state") in ACTIVE     # paused still holds the stream
        self._last_report = self._clock()
        client, path, title = self._client, self.path, self.title
        player, seq = self._player, next(self._reports)

        def work():
            return client.command("progress", path=path, pos=pos, dur=dur, title=title,
                                  playing=bool(playing), player=player, seq=seq)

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
        if action == "stop":
            return self.stop()
        call = {"playpause": vlc.pause,
                "rewind": lambda: vlc.seek(-SEEK_S),
                "forward": lambda: vlc.seek(SEEK_S)}.get(action)
        if call is None or self._starting():
            return                           # nothing of ours in VLC to control yet
        self._command(call, lambda _: self.poll())

    def stop(self):
        """Stop: a start still on its way is cancelled before it reaches VLC;
        what VLC plays of ours stops, at its place."""
        item, starting = self._item, self._starting()
        if not starting:
            self._report(force=True, playing=False)
        gen = self._supersede()
        self.request, self._advance = None, False   # a stop near the end isn't an end
        if starting:                         # never started: no place to record
            self.path, self.now = None, {}
            self.changed.emit()
        vlc = self._vlc

        def work():
            if self._issued == item:         # ours is in VLC (perhaps only just)
                return vlc.stop()
        self._command(work, lambda _: self._after_stop(gen))

    def _after_stop(self, gen):
        if gen == self._gen and self.path and self._issued == self._item:
            self._timer.start()              # see VLC stop, and record where
            self.poll()

    def seek_to(self, secs):
        if self._starting():
            return
        self._command(lambda: self._vlc.seek_to(int(max(0, secs))), lambda _: self.poll())

    def key(self, cmd):
        """Volume keys go to this VLC; -> handled?"""
        action = VOLUME.get(cmd)
        if action is None:
            return False
        self._command(lambda: self._vlc.volume(action))
        return True

    def step(self, direction):
        """Next or previous episode, as the server's library orders them."""
        if not self.path:
            return
        client, path, gen = self._client, self.path, self._gen

        def work():
            return client.command("neighbor", path=path, step=1 if direction > 0 else -1)

        def done(result):
            if gen != self._gen:
                return                       # Stop, another item or target since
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
        it doesn't play on unwatched (VLC itself stays open). A start still on
        its way is cancelled; one that reached VLC regardless is paused too."""
        was_playing = self.now.get("state") == "PLAYING"
        item, starting = self._item, self._starting()
        self._report(playing=False)
        self._supersede()
        if starting:
            self.request = None
        vlc = self._vlc

        def work():
            if was_playing or (starting and self._issued == item):
                log.info("VLC on this PC: another target picked, pausing %s", self.title)
                return vlc.pause_only()
        self._command(work)

    def enter(self):
        """Picked again: what VLC shows now, not what it showed when left
        (it may have been paused, played on, or closed meanwhile)."""
        self.now, self._advance = {}, False  # the last place stays, for the history
        if self.path and self._issued == self._item:
            self._timer.start()
            self.poll()
        self.changed.emit()

    def close(self):
        self.leave()
        self._relay.stop()
