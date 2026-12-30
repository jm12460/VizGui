"""This computer's VLC, offered to the server as a screen ("VLC on laptop").

The app here asks the server for something to do, over its own encrypted link,
and does it: see computers.py. What it may be told is in ``Link.DOES``, and
nothing else: play a file from the server's library, and what's on the buttons
of a player. A file is always the server's: its name is only sent back, to ask
for the stream. What someone opened in VLC here by hand is never told, and
never replaced while it plays.
"""
import os
import secrets
import socket
import threading
import time

from .paths import log
from .server_client import ServerConnectionError

NAME = "VLC on this PC"
ANSWER_S = 30                # the server lets a request wait for 15 s
AGAIN_S = (1, 2, 5, 10)      # between tries, while the server can't be reached
OPENING_S = 60               # VLC may take this long until it plays a stream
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
        except (ServerConnectionError, OSError) as exc:
            log.info("%s: the server didn't hear that it's gone (%s)", NAME, exc)
        with self._doing:
            try:
                if self._ours(self._vlc.status()):
                    self._vlc.pause_only()
            finally:
                self._subtitles.close()
                self._relay.stop()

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
                    joined = False                   # the server was started again, say
                    self._ended.wait(1)
                    continue
            except (ServerConnectionError, OSError, ValueError, AttributeError) as exc:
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
            with self._doing:
                if self._ended.is_set():
                    return {"ok": False, "error": "VizGui was closed there"}
                return getattr(self, "_" + do)(command)
        except (ServerConnectionError, OSError, ValueError, KeyError, TypeError) as exc:
            log.warning("%s: couldn't %s (%s)", NAME, do, exc)
            return {"ok": False, "error": f"VLC there couldn't do it: {exc}"[:300]}

    def _ours(self, st, last=False):
        """Whether what VLC has is from the server (``last``: and what it was
        given last). One that was opened before the app was started again
        doesn't say what it is."""
        if not isinstance(st, dict) or st.get("idle") or "error" in st:
            return False
        url = str(st.get("path") or "")
        return bool(self._url) and (url in ("", self._url) or not last and url in self._given)

    def _only_ours(self):
        """For the buttons: not on what someone opened here by hand."""
        if not self._ours(self._vlc.status()):
            raise ValueError("nothing from the server is open")

    def _play(self, command):
        path, resume = command["path"], _whole(command.get("resume") or 0, 0)
        if not isinstance(path, str) or not path:
            raise ValueError("no file")
        audio, sub, note = command.get("audio"), command.get("sub"), ""
        if audio is not None:
            _whole(audio, 0)
        st = self._vlc.status()
        if isinstance(st, dict) and st.get("state") == "PLAYING" and not self._ours(st):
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
        url = self._relay.add(media["url"])
        log.info("%s: the server plays %s here from %ss", NAME, os.path.basename(path), resume)
        self._given[url] = path
        self._url, self._opening = url, self._clock()
        outcome = self._vlc.start(url, [url], False, resume, audio=audio,
                                  sub=False if sub is False else sub or None)
        if outcome != "playing":
            self._url = self._opening = None
            return {"ok": False, "error": str(outcome)}
        while len(self._given) > 20:
            self._given.pop(next(iter(self._given)))
        return {"ok": True, "note": note}

    def _status(self, _command):
        st = self._vlc.status()
        if not isinstance(st, dict) or "error" in st:
            return {"ok": True, "idle": True, "busy": True}
        opening = self._opening is not None and self._clock() - self._opening < OPENING_S
        if st.get("idle"):
            return {"ok": True, "idle": True, "closed": bool(st.get("closed")),
                    "busy": bool(st.get("busy")) or opening and not st.get("closed")}
        if not self._ours(st, last=True):
            # Just after a start it can still say what it had before that.
            return {"ok": True, "idle": True, "busy": opening, "closed": not opening}
        if st.get("state") == "PLAYING":
            self._opening = None
        return {"ok": True, "idle": False, "state": st.get("state"), "pos": st.get("pos"),
                "dur": st.get("dur"), "path": self._given.get(self._url, "")}

    def _stop(self, _command):
        self._opening = None
        if self._ours(self._vlc.status()):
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
