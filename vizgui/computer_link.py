"""This computer's VLC, offered to the server as a screen ("VLC on laptop").

The app here asks the server for something to do, over its own encrypted link,
and does it: see computers.py. What it may be told is in ``Link.DOES``, and
nothing else: play a file from the server's library, and what's on the buttons
of a player. A file is always the server's: its name is only sent back, to ask
for the stream. What someone opened in VLC here by hand is never told, and
never replaced while it plays.
"""
import http.client
import os
import secrets
import socket
import threading
import time

from .paths import log
from .server_client import ServerConnectionError

NAME = "VLC on this PC"
ENDED = {"ok": False, "error": "VizGui was closed there"}
ANSWER_S = 30                # the server lets a request wait for 15 s
AGAIN_S = (1, 2, 5, 10)      # between tries, while the server can't be reached
OPENING_S = 60               # VLC may take this long until it plays a stream
CLOSE_S = 3                  # closing the app waits this long for VLC
CLEAR_S = 15                 # VLC may not say what it has for this long
FAILS = (ServerConnectionError, OSError, ValueError, http.client.HTTPException)
OWN_MENUS = ("VLC there was opened by hand: pick subtitles and sound in its own menus")
BUSY = "VLC there is playing something that was opened by hand. Stop that first"


def _whole(value, low=None):
    if type(value) is not int or low is not None and value < low:
        raise ValueError("not a number")
    return value


class Link:
    """``told(state, text)``, from its own thread: "on" (text: the screen's
    id), "lost" (the server can't be reached; it goes on trying), or it's over:
    "old" (the server doesn't know this yet), "refused" (text: why)."""

    def __init__(self, client, told, vlc=None, relay=None, subtitles=None, clock=time.monotonic):
        if vlc is None:
            from .playback.targets import VlcTarget
            vlc = VlcTarget()
        if relay is None:
            from .streamrelay import StreamRelay
            relay = StreamRelay(client.open_stream, client.stream_url)
        if subtitles is None:
            from .qmlbridge.localtracks import SubtitleFiles
            subtitles = SubtitleFiles(client)
        self._client, self._told, self._clock = client, told, clock
        self._vlc, self._relay, self._subtitles = vlc, relay, subtitles
        self._session = secrets.token_hex(8)
        self._ended = threading.Event()
        self._doing = threading.Lock()       # held while VLC is told something
        self._given = {}                     # the links VLC was given -> the server's files
        self._url = None                     # the last of them
        self._opening = None                 # since when that's being opened
        self._ended_opening = None           # it was stopped before VLC had opened it: until when that counts
        self._unclear = None                 # since when VLC doesn't say what it has

    def start(self):
        threading.Thread(target=self._serve, name="vizgui-computer", daemon=True).start()

    def stop(self, withdraw=False):
        """The app closes, or (``withdraw``) this VLC isn't a screen anymore.
        What it plays from the server is paused: its stream ends with the app."""
        if self._ended.is_set():
            return
        self._ended.set()
        try:
            self._client.computer("withdraw" if withdraw else "leave", self._session, 3)
        except FAILS as exc:
            log.info("%s: the server didn't hear that it's gone (%s)", NAME, exc)
        free = self._doing.acquire(timeout=CLOSE_S)      # (VLC can take long to open: then
        try:                                             # _open stops it)
            st = self._look() if free else {}
            if self._ours(st, last=True):
                self._vlc.pause_only()
            elif self._is_opening() and free and not self._is_by_hand(st):
                self._vlc.stop()
            elif self._ours(st):
                self._vlc.pause_only()
        finally:
            self._subtitles.close()
            self._relay.stop()
            if free:
                self._doing.release()

    # ── asking the server ─────────────────────────────────────────────────

    def _serve(self):
        failed, joined, answer = 0, False, None
        while not self._ended.is_set():
            try:
                if not joined:
                    said = self._client.computer("offer", self._session, 10, name=socket.gethostname())
                    if said.get("ok") is not True:
                        return self._over("refused", str(said.get("error") or "The server refused"))
                    joined, failed, answer = True, 0, None
                    self._tell("on", str(said.get("screen") or ""))
                    continue
                said = self._client.computer("next", self._session, ANSWER_S,
                                             **({"answer": answer} if answer else {}))
                failed, answer = 0, None
                if said.get("ok") is not True:
                    if said.get("reason") == "replaced":
                        return self._over("refused", "Another VizGui with the same pairing does it now")
                    joined = False                   # the server was started again, say
                    self._ended.wait(1)
                    continue
            except (*FAILS, AttributeError) as exc:
                code = getattr(exc.__cause__, "code", None)
                if code == 404:
                    return self._over("old", "Update VizGui on the server to use this")
                if code == 401:
                    return self._over("refused", "This computer isn't paired with the server anymore")
                if joined or not failed:
                    log.info("%s: the server can't be reached (%s)", NAME, exc)
                    self._tell("lost", "")
                joined = False                       # what it was waiting for is void by then
                self._ended.wait(AGAIN_S[min(failed, len(AGAIN_S) - 1)])
                failed += 1
                continue
            command = said.get("command")
            if isinstance(command, dict) and command.get("do"):
                answer = {**self._do(command), "id": command.get("id")}

    def _tell(self, state, text):
        if not self._ended.is_set():
            self._told(state, text)

    def _over(self, state, text):
        log.warning("%s isn't a screen of the server: %s", NAME, text)
        self._tell(state, text)

    # ── what it does ──────────────────────────────────────────────────────

    DOES = ("play", "stop", "pause", "pause_only", "seek", "seek_to", "volume", "status")

    def _do(self, command):
        do = command["do"]
        if do not in self.DOES:
            return {"ok": False, "error": "This version of VizGui can't do that"}
        try:
            if do == "play":                     # (closing the app doesn't wait for the server)
                return self._play(command)
            with self._doing:
                if self._ended.is_set():
                    return dict(ENDED)
                return getattr(self, "_" + do)(command)
        except (*FAILS, KeyError, TypeError) as exc:
            log.warning("%s: couldn't %s (%s)", NAME, do, exc)
            return {"ok": False, "error": f"VLC there couldn't do it: {exc}"[:300]}

    def _ours(self, st, last=False):
        """Whether what VLC has is from the server (``last``: and what it was
        given last). When it doesn't say what it has, that isn't known."""
        if not isinstance(st, dict) or st.get("idle") or "error" in st:
            return False
        url = self._has(st)
        return bool(url) and (url == self._url or not last and url in self._given)

    @staticmethod
    def _has(st):
        return str(st.get("link") or st.get("path") or "")

    def _is_opening(self):
        return self._opening is not None and self._clock() - self._opening < OPENING_S

    def _look(self):
        """What VLC has. Asked once more when it doesn't say which file."""
        st = self._vlc.status()
        if isinstance(st, dict) and not st.get("idle") and "error" not in st and not self._has(st):
            time.sleep(0.3)
            st = self._vlc.status()
        return st

    def _by_hand(self):
        """Whether VLC plays something that isn't the server's."""
        return self._is_by_hand(self._look())

    def _is_by_hand(self, st):
        return isinstance(st, dict) and st.get("state") == "PLAYING" and not self._ours(st)

    def _only_ours(self):
        """For the buttons: not on what someone opened here by hand."""
        if not self._ours(self._look()):
            raise ValueError("nothing from the server is open")

    def _play(self, command):
        path, resume = command["path"], _whole(command.get("resume") or 0, 0)
        if not isinstance(path, str) or not path:
            raise ValueError("no file")
        audio, sub, note = command.get("audio"), command.get("sub"), ""
        if audio is not None:
            _whole(audio, 0)
        if self._by_hand():
            return {"ok": False, "error": BUSY}
        media = self._client.request_media(path)
        if not isinstance(media, dict) or not media.get("ok") or not media.get("url"):
            return {"ok": False, "error": str((media or {}).get("error") or "The server didn't give a stream")}
        if sub:
            try:
                sub = ({"external": self._subtitles.fetch(path, str(sub["name"]))} if "name" in sub
                       else {"si": _whole(sub["si"], 0)})
            except (OSError, ValueError, KeyError, TypeError, ServerConnectionError) as exc:
                from .playback.targets import NO_SUBTITLES
                log.warning("%s: playing without subtitles (%s)", NAME, exc)
                sub, note = False, NO_SUBTITLES
        # That took a moment: it may have been stopped or taken back since, or
        # something was opened here by hand.
        said = self._client.computer("wanted", self._session, 5, id=command.get("id"))
        with self._doing:
            if not isinstance(said, dict) or said.get("ok") is not True:
                return {"ok": False, "error": "It isn't wanted anymore"}
            by_hand = self._by_hand()            # (that can take a moment, too)
            if self._ended.is_set():
                return dict(ENDED)
            if by_hand:
                return {"ok": False, "error": BUSY}
            return self._open(path, media["url"], resume, audio, sub, note)

    def _again(self, path):
        media = self._client.request_media(path)
        return media.get("url") if isinstance(media, dict) and media.get("ok") else None

    def _open(self, path, media_url, resume, audio, sub, note):
        url = self._relay.add(media_url, lambda: self._again(path))
        log.info("%s: the server plays %s here from %ss", NAME, os.path.basename(path), resume)
        self._given[url] = path
        self._url, self._opening, self._ended_opening, self._unclear = url, self._clock(), None, None
        outcome = self._vlc.start(url, [url], False, resume, audio=audio,
                                  sub=False if sub is False else sub or None)
        if outcome != "playing":
            self._url = self._opening = None
            return {"ok": False, "error": str(outcome)}
        if self._ended.is_set():                 # turned off, or closed, while it opened
            self._vlc.stop()
            return dict(ENDED)
        while len(self._given) > 20:
            self._given.pop(next(iter(self._given)))
        if (audio is not None or sub) and not self._tracks():
            note = OWN_MENUS
        return {"ok": True, "note": note, "tracks": self._tracks()}

    def _tracks(self):
        """Whether tracks can be picked in this VLC: not by MPRIS."""
        return getattr(getattr(self._vlc, "capabilities", None), "subtitle_selection", True) is not False

    def _status(self, _command):
        st = self._vlc.status()
        if not isinstance(st, dict) or "error" in st:
            return {"ok": True, "idle": True, "busy": True}
        opening = self._is_opening()
        if st.get("idle"):
            return {"ok": True, "idle": True, "closed": bool(st.get("closed")),
                    "busy": bool(st.get("busy")) or opening and not st.get("closed")}
        if not self._has(st) and self._url:          # it couldn't be asked: not "it's over"
            self._unclear = self._clock() if self._unclear is None else self._unclear
            waits = self._clock() - self._unclear < CLEAR_S
            return {"ok": True, "idle": True, "busy": waits, "closed": not waits}
        self._unclear = None
        if self._ended_opening and self._clock() > self._ended_opening:
            self._ended_opening = None
        if self._ended_opening and self._ours(st, last=True):    # stopped before it was open
            log.info("%s: open now, but it was stopped meanwhile: stopping it", NAME)
            self._ended_opening = None
            self._vlc.stop()
            return {"ok": True, "idle": True, "busy": False}
        if not self._ours(st, last=True):
            # Just after a start it can still say what it had before that.
            return {"ok": True, "idle": True, "busy": opening, "closed": not opening}
        if st.get("state") == "PLAYING":
            self._opening = None
        return {"ok": True, "idle": False, "state": st.get("state"), "pos": st.get("pos"),
                "dur": st.get("dur"), "path": self._given.get(self._url, ""), "tracks": self._tracks()}

    def _stop(self, _command):
        st, opening = self._look(), self._is_opening()
        until, self._opening = (self._opening or 0) + OPENING_S, None
        if self._is_by_hand(st) or not (opening or self._ours(st)):
            return {"ok": True}
        if opening and not self._ours(st, last=True):    # too early: it still has what it had
            self._ended_opening = until                  # before that (see _status)
        self._vlc.stop()
        return {"ok": True}

    def _pause(self, _command):
        self._only_ours()
        self._vlc.pause()
        return {"ok": True}

    def _pause_only(self, _command):
        self._only_ours()
        self._vlc.pause_only()
        return {"ok": True}

    def _seek(self, command):
        self._only_ours()
        self._vlc.seek(_whole(command["secs"]))
        return {"ok": True}

    def _seek_to(self, command):
        self._only_ours()
        self._vlc.seek_to(_whole(command["secs"], 0))
        return {"ok": True}

    def _volume(self, command):
        self._only_ours()
        said = self._vlc.volume(str(command.get("action")))
        return {"ok": True, **{k: said[k] for k in ("volume", "muted") if k in said}} \
            if isinstance(said, dict) else {"ok": True}
