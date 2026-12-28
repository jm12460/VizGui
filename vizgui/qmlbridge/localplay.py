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

An old place never wins either. Left for another screen, this VLC stays paused
where it was while the file may be watched on elsewhere. Picked again, it asks
the server first (enter): the same file is moved on to its newest place, and a
file from before something else was played is dropped.
"""
import collections
import itertools
import os
import secrets
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .. import platforms
from ..history import FIRST
from ..paths import log
from ..playback.targets import NO_SUBTITLES
from ..qtasync import run_async
from ..seeklog import SeekLog
from . import localtracks

NAME = "VLC on this PC"
REPORT_S = 15          # send the place to the server this often while playing
END_SLACK = 10         # stopped this close to the end: it finished (less for short clips)
SEEK_S = 30            # the rewind/forward step, as on other targets
SETTLE_S = 20          # a start or move is given this long to reach the place asked for
START_S = 60           # VLC hasn't played the stream this long after opening it: say so
AGAIN_MS = 15000       # how often a place that couldn't be sent is tried again
KEEP_UNSENT_S = 12 * 3600
OFF_S = 5              # this far from where it should be by now is worth a line in the log
MAX_NOTES = 20         # ... but not more of them than this for one video
NO_FILE = object()     # the subtitles picked couldn't be fetched
VOLUME = {"volup": "up", "voldown": "down", "mute": "mute"}
ACTIVE = ("PLAYING", "PAUSED")   # VLC holds the server's stream: the server mustn't restart


def offered(client):
    """Offer it when the server is on another computer and VLC is here."""
    return client is not None and not getattr(client, "local", True) and platforms.has_vlc()


# What is known about an item, to go back to it (see LocalPlayer._go_back).
FOLLOWED = ("path", "title", "now", "_last", "_played", "_advance", "_want", "_stopped",
            "_item", "_session", "_who", "_started_at", "_seen", "tracks", "audio", "sub")


def _tell(client, report):
    """Send a place to the server. When it can't be reached, the answer says so."""
    from ..server_client import ServerConnectionError, ServerRefused
    try:
        return client.command("progress", **report)
    except ServerRefused:
        raise
    except (ServerConnectionError, OSError) as exc:
        return {"error": str(exc), "unreachable": True}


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
        self.tracks = {}                     # what can be picked: localtracks.listed
        self.audio = self.sub = None         # the "i" picked; None: VLC decides (sub: or OFF)
        self._files = localtracks.SubtitleFiles(client)
        self.auto_next = False               # the server's setting, kept in step by the backend
        self._gen = 0                        # bumped by whatever supersedes pending work
        self._item = 0                       # the generation that chose self.path
        self._issued = 0                     # the generation whose start reached VLC
        self._url = None                     # the relay link VLC was given last
        self._before = {}                    # generation -> what VLC may still have (FOLLOWED)
        self._failed_gen = None              # the generation that couldn't start
        self._started_at = None
        self._jobs = collections.deque()     # VLC commands, one at a time, in order
        self._busy = False
        self._played = False                 # this item reached PLAYING
        self._advance = False                # an end now may play the next one
        self._want = None                    # [place asked for, since when, back?]: see _settled
        self._stopped = False                # Stop was pressed: its end isn't an end
        self._away = False                   # another target is picked
        self._entering = False               # picked again, the server not heard yet
        self._hidden = False                 # paused here, but offered from another screen
        self._ended = None                   # where it stopped, for Play (see _play_again)
        self._last_report = 0.0
        self._seeks = SeekLog(clock)
        self._seen, self._notes = None, 0    # [state, place, when]: see _note
        # Who reports, to the server: random, so it names no one, and new
        # each run. The count lets the server drop reports that arrive late.
        self.player = secrets.token_hex(8)
        self._session = 0                    # each play() here: whose place counts
        self._who = FIRST                    # the person who started it (profiles.py)
        self._reports = itertools.count(1)
        self._unsent = {}                    # (person, path) -> the place the server didn't hear
        self._told = {}                      # (person, path) -> the last one it did
        self._again = QTimer(self)
        self._again.setInterval(AGAIN_MS)
        self._again.timeout.connect(self._send_again)
        self._last = {}
        self._timer = QTimer(self)
        self._timer.setInterval(poll_ms)
        self._timer.timeout.connect(self.poll)

    # ── playing ───────────────────────────────────────────────────────────

    def play(self, path, resume=0, take=None, audio=None, sub=None, who=None, saved=False, on=""):
        """``take``: the server's TV it was left playing on (``on``: what that
        one is, besides its number). The server stops it there, and it goes on
        from where that had got to. ``audio``,
        ``sub``: the tracks picked (see select_audio). ``who``: whose playback
        goes on; else it's for the person picked on this computer now.
        ``saved``: from the place the server has by now; ``resume`` is what a
        page showed, and stands only if the server doesn't say."""
        if not isinstance(path, str) or not path:
            return
        # What the server didn't hear yet comes first: a 0.10 server doesn't
        # take an older report anymore once this one has told it something.
        first = [(lambda late=late: _tell(client, late), lambda result, report=report: self._heard(report, result))
                 for report, late in self._late()]
        self._report(run=(lambda work, done: first.append((work, done)))
                     if first or saved and path == self.path else None)      # the place in what we're leaving
        if self.path and self._ended is None and not self._hidden and not self._away:
            self._before[self._item] = {name: getattr(self, name) for name in FOLLOWED}
        gen = self._supersede()
        self._item = gen
        if path != self.path:
            self.tracks = {}
        self.path, self.title = path, os.path.basename(path)
        self.audio, self.sub, tracks = audio, sub, self.tracks
        self._played, self._last, self.now = False, {}, {}
        self._advance = self._entering = self._hidden = self._stopped = self._away = False
        self._ended = None
        self._want = [int(resume), None, False] if resume else None
        self._session += 1
        self._who = who or getattr(self._client, "profile", None) or FIRST
        self._started_at, self._seen, self._notes = self._clock(), None, 0
        self.request = {"state": "starting", "title": self.title, "path": path,
                        "pos": int(resume or 0)}
        log.info("VLC on this PC: playing %s from %ss", self.title, int(resume or 0))
        self.changed.emit()
        client, relay, vlc = self._client, self._relay, self._vlc
        heard = []                           # what became of those: (its done, the answer)

        def fetch():
            for work, done in first:
                last = heard[-1][1] if heard else None
                if isinstance(last, dict) and last.get("unreachable"):
                    heard.append((done, last))         # nor would this one get there
                    continue
                try:
                    heard.append((done, work()))
                except Exception as exc:     # noqa: BLE001 - then from its last report
                    heard.append((done, {"error": str(exc)}))
            at = int(resume or 0)
            if take is not None:
                try:
                    taken = client.take(path, take, **({"screen": on} if on else {}))
                    if taken.get("reason") == "elsewhere":
                        return taken, at, None       # (or it would play twice)
                    at = int(taken.get("pos") or at)
                except Exception as exc:     # noqa: BLE001 - then from where it was last seen
                    log.warning("VLC on this PC: the server couldn't take it over (%s)", exc)
            media = client.request_media(path, **({"saved": True} if saved else {}))
            if saved and isinstance(media, dict) and type(media.get("pos")) is int:
                at = media["pos"]
            try:
                return media, at, self._files.option(path, tracks, sub)
            except (OSError, ValueError) as exc:
                log.warning("VLC on this PC: playing without subtitles (%s)", exc)
                return media, at, NO_FILE

        def fetched(answer):
            nonlocal resume
            for done, result in heard:
                done(result)                 # (here, as it may start a timer)
            if gen != self._gen:
                return                       # superseded while the server answered
            media, at, subtitles = (answer if isinstance(answer, tuple)
                                    else (answer, int(resume or 0), None))
            if at != int(resume or 0):
                resume, self._want = at, [at, None, False] if at else None
                log.info("VLC on this PC: %s goes on from %ss", self.title, at)
            if not isinstance(media, dict) or not media.get("ok") or not media.get("url"):
                error = media.get("error") if isinstance(media, dict) else None
                return self._failed(error or "The server didn't give a stream")
            if subtitles is NO_FILE:
                subtitles, self.sub = False, localtracks.OFF
                self.message.emit("error", NO_SUBTITLES)

            def start():
                if gen != self._gen:
                    return None              # superseded before VLC was told
                url = relay.add(media["url"])
                return url, vlc.start(url, [url], False, int(resume or 0), audio=audio,
                                      sub=subtitles)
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
            if gen != self._gen:             # what superseded it deals with VLC
                return self._go_back() if self._failed_gen == self._gen else None
            self._before = {}
            self._timer.start()              # "Starting..." until VLC says it plays
            self.poll()
            self._run(lambda: localtracks.listed(client, path), listed)

        def listed(tracks):
            if path == self.path and isinstance(tracks, dict):
                self.tracks = tracks
                self.changed.emit()
        self._run(fetch, fetched)

    # ── subtitles and audio ───────────────────────────────────────────────

    def pickable(self):
        """The tracks to offer now. None for a VLC opened by hand (MPRIS),
        which takes no such options: its own menus do it."""
        return self.tracks if self.now and getattr(self._vlc, "mode", "") != "mpris" else {}

    def select_audio(self, i):
        self._pick(int(i), self.sub)

    def select_subtitle(self, i):
        """``i``: a listed track, or None for off."""
        self._pick(self.audio, localtracks.OFF if i is None else int(i))

    def _pick(self, audio, sub):
        """Open it again at the same place with other tracks, as on a TV."""
        if not self.pickable() or self._starting() or (audio, sub) == (self.audio, self.sub):
            return
        self.play(self.path, self.now.get("pos") or 0, audio=audio, sub=sub, who=self._who)

    def _supersede(self):
        """A new generation: pending work for older ones is dropped."""
        self._gen += 1
        self._timer.stop()
        self._seeks.drop()
        return self._gen

    def _starting(self):
        """This item was chosen but VLC hasn't been told yet."""
        return bool(self.path) and self._issued != self._item

    def _failed(self, detail):
        self.request = {"state": "failed", "title": self.title,
                        "error": str(detail or "VLC couldn't start it")}
        log.warning("VLC on this PC couldn't start %s: %s", self.title, detail)
        self._failed_gen = self._gen
        self._go_back()
        self.changed.emit()

    def _go_back(self):
        """What was picked never got to VLC (the server was restarting, say),
        so VLC plays on what it had: that's followed again, and what went wrong
        is said once instead of standing over what plays."""
        before = self._before.get(self._issued)
        if before is None or self._issued == self._item:
            return
        failed, self.request, self._before = self.request, None, {}
        for name, value in before.items():
            setattr(self, name, value)
        log.info("VLC on this PC: still on %s", self.title)
        self._timer.start()
        self.poll()
        if failed and failed.get("state") == "failed":
            self.message.emit("error", f"Couldn't start {failed['title']}: {failed['error']}")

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
        if not self.path or self._issued != item or self._entering or self._away:
            return                           # VLC isn't playing this item (yet), or not for us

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
            if self._hidden:                 # closed while something else is offered
                return self._forget()
            was = (previous.get("state") == "PLAYING" or self._played
                   or bool(self._stopped and self.now))      # paused before it ever played
            if not was:
                self._check_start()          # not started yet: keep waiting, for a while
                return
            dur = int(previous.get("dur") or self.now.get("dur") or 0)
            pos = int(previous.get("pos") or self.now.get("pos") or 0)
            self.now, self._played = {}, False      # ended: a later idle isn't another end
            self._seen = self._seen and ["", pos, 0]
            self._ended = pos if self._want is None else self._want[0]
            self._timer.stop()
            if self.path and self._want is None:    # (else closed before it got to its place)
                finished = dur > 0 and pos >= dur - min(END_SLACK, max(4, dur // 10))
                self._ended = 0 if finished and not self._stopped else pos
                log.info("VLC on this PC: %s ended at %ss of %ss (%s)", self.title, pos, dur,
                         "finished" if finished else "VLC closed or stopped")
                self._report(pos=dur if finished else pos, dur=dur, force=True, playing=False)
                if (finished and self.auto_next and self._advance and not self._stopped
                        and not status.get("closed")):
                    self.step(1)
            self.changed.emit()
            return
        state = status.get("state") or "PLAYING"
        if self._hidden and state != "PLAYING":
            return                           # Play pressed in VLC itself shows it again
        self._hidden = False
        if state == "PLAYING" and not self._stopped:
            self._ended = None
        self._played = self._played or state == "PLAYING"
        self._advance = self._advance or state == "PLAYING"
        if self.request and (self.request.get("state") == "starting"
                             or self.request.get("slow")):
            self.request = None
        pos = self._settled(int(status.get("pos") or 0), state)
        if self._want is None:
            self._note(state, pos)           # (before a skip counts as answered)
        self._seeks.reported(NAME, state, pos)
        self.now = {"title": self.title, "path": self.path, "pos": pos,
                    "dur": int(status.get("dur") or 0), "state": state,
                    "live": False, "source_dur": int(status.get("dur") or 0)}
        if self._want is not None:
            pass                             # not at its place yet: nothing to save
        elif state in ACTIVE and self._clock() - self._last_report >= REPORT_S:
            self._report()
        elif state != previous.get("state") or previous.get("settling"):
            self._report()                   # paused: keep the exact place
        self._last = dict(status, settling=self._want is not None)
        self.changed.emit()

    def _note(self, state, pos):
        """Log what explains a place later on: pauses, and a place that isn't
        as far on as the time that passed (skipped in VLC itself, or VLC stood
        still). What VizGui skips has its own lines (SeekLog)."""
        now, seen = self._clock(), self._seen
        if seen is None:
            log.info("%s: %s at %ss, %.0fs after it was asked for", NAME,
                     "paused" if state == "PAUSED" else "plays", pos, now - self._started_at)
        elif state != seen[0]:
            log.info("%s: %s %ss", NAME, "paused at" if state == "PAUSED" else "plays on from", pos)
        elif not self._seeks.pending:
            due = seen[1] + (now - seen[2] if state == "PLAYING" else 0)
            if abs(pos - due) <= OFF_S:
                return                       # as it should be: go on counting from there
            self._notes += 1
            if self._notes <= MAX_NOTES:     # (played faster, it never is)
                log.info("%s: at %ss, not %.0fs: skipped in VLC, or it stood still", NAME, pos, due)
        self._seen = [state, pos, now]

    def _settled(self, pos, state):
        """The place to show for VLC's ``pos``. Asked to start at 5:30 it says
        0:00 until it gets there; reporting that erased the saved place."""
        if self._want is None:
            return pos
        want, since, back = self._want
        if since is None and state == "PLAYING":
            since = self._want[1] = self._clock()
        if ((pos <= want + SEEK_S / 2 if back else pos >= want - SEEK_S / 2)
                or (since is not None and self._clock() - since > SETTLE_S)):
            self._want = None
            return pos
        return want

    def _forget(self):
        """What VLC here was left at no longer matters."""
        self._timer.stop()
        self.path, self.title, self.now, self._last = None, "", {}, {}
        self._played = self._hidden = False
        self._want = self._ended = None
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

    def _report(self, pos=None, dur=None, force=False, playing=None, run=None):
        """Tell the server where this item is (its history), and whether it's
        still playing (so the server doesn't restart under it). ``run``: how,
        when it can't just be sent on its own."""
        if not self.path or (not self.now and not force):
            return
        pos = int(self.now.get("pos") or 0) if pos is None else int(pos)
        dur = int(self.now.get("dur") or 0) if dur is None else int(dur)
        if playing is None:
            playing = self.now.get("state") in ACTIVE     # paused still holds the stream
        self._last_report = self._clock()
        client, path, title = self._client, self.path, self.title
        who = self._who
        report = dict(path=path, pos=pos, dur=dur, title=title, playing=bool(playing),
                      player=self.player, seq=next(self._reports), session=self._session, who=who)

        def work():
            return _tell(client, report)

        def done(result):
            self._heard(report, result)
            ok = isinstance(result, dict) and result.get("ok")
            if ok and result.get("stale"):
                log.info("VLC on this PC: %s at %ss not saved, it was watched further elsewhere",
                         title, pos)
                return
            log.info("VLC on this PC: reported %s at %ss of %ss%s", title, pos, dur,
                     "" if ok else f" - the server didn't take it: {(result or {}).get('error')}"
                     if isinstance(result, dict) else " - no answer")
        (run or self._run)(work, done)

    def _heard(self, report, result):
        """Keep a place that never got to the server, to send it again: it may
        have been the last one, with the connection gone until after the end."""
        key, seq = (report["who"], report["path"]), report["seq"]
        kept = self._unsent.get(key)
        if seq < self._told.get(key, 0) or (kept is not None and kept[0]["seq"] > seq):
            return                           # an older one's answer
        if not (isinstance(result, dict) and result.get("unreachable")):
            self._told[key] = seq            # it knows, or doesn't want it
            self._unsent.pop(key, None)
        elif kept is None or kept[0]["seq"] < seq:
            self._unsent[key] = report, self._clock()
        if self._unsent and not self._again.isActive():
            self._again.start()

    def _late(self):
        """[(a report that didn't arrive, the same as it's sent now)], in order."""
        now, out = self._clock(), []
        for key, (report, when) in sorted(self._unsent.items(), key=lambda it: it[1][0]["seq"]):
            if now - when > KEEP_UNSENT_S:
                del self._unsent[key]
            else:
                out.append((report, dict(report, playing=False, late=int(now - when))))
        return out

    def _send_again(self):
        client = self._client
        for report, late in self._late():
            self._run(lambda late=late: _tell(client, late),
                      lambda result, report=report: self._heard(report, result))
        if not self._unsent:
            self._again.stop()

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
        if call is None or not self.path or self._starting() or self._entering:
            return                           # nothing of ours in VLC to control yet
        if action != "playpause":
            self._want = None
            self._seeks.asked(NAME, f"skip {'back' if action == 'rewind' else 'ahead'} {SEEK_S}s",
                              self.now.get("pos") or 0)
        elif self._ended is not None and self.path:
            return self._play_again()
        self._command(call, lambda _: self.poll())

    def _play_again(self):
        """Play after it stopped. VLC would start its item where that was
        first opened, with nobody following it, and that place would be saved
        over the one it was stopped at. So it's opened again at its place, or
        a newer one. If someone used VLC itself since, that's what goes on."""
        path, at, url, vlc, client = self.path, self._ended, self._url, self._vlc, self._client
        gen, idle = self._gen, not self.now      # not idle yet: only just told to stop
        who = self._who
        picked = {"audio": self.audio, "sub": self.sub, "who": who}

        def by_hand():
            st = vlc.status() if idle else None
            if not isinstance(st, dict) or st.get("idle") or st.get("path") != url:
                return False
            if st.get("state") == "PAUSED":
                vlc.pause()                      # plays on
            return True

        def looked(on):
            if gen != self._gen:
                return                           # something else was asked for since
            if on is True:
                self._stopped, self._ended = False, None
                self._timer.start()
                return self.poll()
            self._run(lambda: client.command("arrive", player=self.player, path=path, who=who),
                      newest)

        def newest(answer):
            if gen != self._gen:
                return
            place = (answer.get("place") if isinstance(answer, dict) else None) or {}
            if place and not place.get("yours"):
                return self.play(path, 0 if place.get("finished") else int(place.get("pos") or 0),
                                 **picked)
            self.play(path, at, **picked)
        self._command(by_hand, looked)

    def stop(self):
        """Stop: a start still on its way is cancelled before it reaches VLC;
        what VLC plays of ours stops, at its place."""
        item, starting, before = self._item, self._starting(), self._before
        self._before = {}
        if not starting:
            self._report(force=True, playing=False)
            if self.now:                     # (else it ended before: that place stays)
                self._ended = int(self.now.get("pos") or 0)
            elif self._ended is None:
                self._ended = self._want[0] if self._want else 0
        gen = self._supersede()
        # A stop near the end isn't an end, even if VLC says it plays a
        # moment longer: only playing something again changes that.
        self.request, self._stopped = None, True
        if starting:                         # never started: no place to record
            self.path, self.now = None, {}
            self.changed.emit()
        vlc = self._vlc

        def work():
            # Ours is in VLC (perhaps only just), or still what it had before.
            if self._issued == item or self._issued in before:
                return vlc.stop()
        self._command(work, lambda _: self._after_stop(gen))

    def _after_stop(self, gen):
        if gen == self._gen and self.path and self._issued == self._item:
            self._timer.start()              # see VLC stop, and record where
            self.poll()

    def seek_to(self, secs):
        if self._starting():
            return
        self._want = None
        self._seeks.asked(NAME, f"seek to {int(max(0, secs))}s", self.now.get("pos") or 0)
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
        client, path, gen, who = self._client, self.path, self._gen, self._who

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
                self.play(nxt, 0, who=who)
            else:
                self.message.emit("info", "No next episode" if direction > 0
                                  else "No previous episode")
        self._run(work, done)

    def leave(self):
        """Another target was picked: save the place and pause this VLC, so
        it doesn't play on unwatched (VLC itself stays open). A start still on
        its way is cancelled; one that reached VLC regardless is paused too."""
        starting, before = self._starting(), self._issued
        was_playing = self.now.get("state") == "PLAYING"
        # Not seen playing, but it may in a moment: what it was told to open, or
        # what it had before, when it hasn't been told about the next one yet.
        opening = bool(self._issued and self.path) and not self.now and self._ended is None \
            and not (self._entering or self._hidden or self._away)
        self._report(playing=False)
        self._supersede()
        self._entering, self._away = False, True
        if starting:
            self.request = None
        vlc = self._vlc

        def work():
            from ..playback.targets import pause_opening
            if was_playing or opening or self._issued != before:     # (it has something new by now)
                log.info("VLC on this PC: another target picked, pausing %s", self.title)
                return vlc.pause_only() if was_playing else pause_opening(vlc)
        self._command(work)

    def enter(self):
        """Picked again: what VLC shows now, not what it showed when left
        (it may have been paused, played on, or closed meanwhile). First the
        server says what was played there since and where this file is by now;
        it also pauses its own VLC if that was playing for this computer."""
        self.now, self._advance, self._hidden, self._away = {}, False, False, False
        self._seen = self._seen and ["", 0, 0]
        gen, client, player, who = self._gen, self._client, self.player, self._who
        held = self.path if self.path and self._issued == self._item else ""
        self._entering = True                # nothing is shown or reported until then

        def done(answer):
            if gen != self._gen:
                return                       # something played here, or left again, since
            self._entering = False
            if held:
                self._catch_up(answer if isinstance(answer, dict) else {})
        self._run(lambda: client.command("arrive", player=player, path=held, who=who), done)
        self.changed.emit()

    def hand_over(self, path, resume, then):
        """"Continue here" on another screen, from this VLC. It was paused when
        that was picked, but someone may have pressed Play in VLC itself since:
        then it goes on from there, and this one is paused. then(the place)"""
        if path != self.path or not self._away or self._issued != self._item:
            return then(resume)
        vlc, url, want = self._vlc, self._url, self._want

        def work():
            from ..playback.targets import has_open
            st = vlc.status()
            if not has_open(st, url) or want is not None:
                return None
            if st.get("state") == "PLAYING":
                vlc.pause_only()
                return st.get("pos")
            return st.get("pos") if (st.get("pos") or 0) > resume else None

        def done(pos):
            moved = type(pos) is int and abs(pos - resume) > 3
            if moved:
                log.info("VLC on this PC: played on to %ss by hand: going on from there", pos)
            then(pos if moved else resume)
        self._command(work, done)

    def _catch_up(self, answer):
        from ..playback.targets import has_open, parked, seek_parked
        last, newest = answer.get("last") or {}, answer.get("place") or {}
        vlc, url = self._vlc, self._url
        elsewhere = bool(newest) and not newest.get("yours")
        if (last.get("path") not in (None, self.path)
                or (elsewhere and newest.get("finished"))):
            gen, self._entering = self._gen, True

            def drop():
                st = vlc.status()
                if has_open(st, url) and st.get("state") == "PLAYING":
                    return True                  # Play was pressed in VLC itself
                return vlc.stop() if parked(vlc, url) else None

            def dropped(plays):
                if gen != self._gen:
                    return                       # something played here, or left again, since
                self._entering = False
                if plays is True:
                    log.info("VLC on this PC: %s is being played by hand: following it", self.title)
                    return self._caught_up(True)
                log.info("VLC on this PC: %s was left behind, dropping it", self.title)
                self._forget()
            return self._command(drop, dropped)
        # Still on the screen it was continued on: that's what is offered.
        self._hidden = bool(last.get("there"))
        if elsewhere and newest.get("pos"):
            pos = int(newest["pos"])
            log.info("VLC on this PC: %s was watched to %ss elsewhere", self.title, pos)
            self._want = [pos, None, pos < int(self._last.get("pos") or 0)]
            self._command(lambda: seek_parked(vlc, url, pos), self._caught_up)
        else:
            self._caught_up(True)

    def _caught_up(self, moved):
        if moved is not True:
            self._want = None                # closed, or already playing: as VLC says
        self._timer.start()
        self.poll()

    def close(self):
        self.leave()
        self._files.close()                  # VLC has read it by now
        self._relay.stop()
