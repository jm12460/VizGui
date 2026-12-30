"""The VLC on another computer, played on through the app there (computers.py).

To the engine it's a VLC like the one on this computer, one file at a time.
What it says is checked: it comes from another computer."""
import dataclasses

from .. import computers
from ..paths import log
from .base import PlaybackTarget, TargetCapabilities

SOON_S, START_S = 6, 30          # opening VLC alone can take 10 s
STATES = ("PLAYING", "PAUSED", "BUFFERING")
GONE = "VizGui isn't open on that computer, or it can't be reached"
CLOSED = {"idle": True, "busy": False, "closed": True}
NOT_YOURS = "This screen is only for some people"


def _number(value):
    return max(0, int(value)) if type(value) in (int, float) and value < 10 ** 7 else 0


class PcTarget(PlaybackTarget):
    name = "VLC"
    capabilities = TargetCapabilities(audio_selection=True, subtitle_selection=True,
                                      chapters=True, server_owned_session=True)

    # Its own menus pick the tracks of one that was opened by hand (targets.py).
    BY_HAND = dataclasses.replace(capabilities, audio_selection=False, subtitle_selection=False)

    def __init__(self, links=None):
        self._links = links or computers.LINKS
        self.device = ""
        self.start_note = None

    def configure(self, target):
        self.device = str(target.get("addr") or "")

    def available(self):
        return (True, "") if self._links.there(self.device) else (False, GONE)

    def _call(self, do, timeout=None, **what):
        try:
            answer = self._links.call(self.device, do, timeout or SOON_S, **what)
        except computers.NoAnswer as exc:
            log.info("VLC on another computer: %s: %s", do, exc)
            return None
        except computers.NotAllowed:
            log.info("VLC on another computer: %s: not done, as it isn't for them anymore", do)
            return {"ok": False, "error": NOT_YOURS}
        if type(answer.get("tracks")) is bool:
            self.capabilities = type(self).capabilities if answer["tracks"] else self.BY_HAND
        return answer

    def _tell(self, do, **what):
        answer = self._call(do, **what)
        return (False, GONE) if answer is None else (answer.get("ok") is True, str(answer.get("error") or ""))

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        self.start_note = None
        if sub:                          # the file itself is fetched there, by its name
            sub = ({"name": str(sub.get("label") or "")} if sub.get("external")
                   else {"si": sub.get("si")})
        answer = self._call("play", START_S, path=path, resume=int(resume or 0), audio=audio, sub=sub)
        if answer is None:
            return GONE
        if answer.get("ok") is not True:
            return str(answer.get("error") or "VLC couldn't start it")[:300]
        note = answer.get("note")
        self.start_note = note[:300] if isinstance(note, str) and note else None
        return "playing"

    def drop_start(self):
        self._links.drop_starts(self.device)

    def stop(self):
        return self._tell("stop")

    def pause(self):
        return self._tell("pause")

    def pause_only(self):
        return self._tell("pause_only")

    def seek(self, secs):
        return self._tell("seek", secs=int(secs))

    def seek_to(self, secs):
        return self._tell("seek_to", secs=int(secs))

    def volume(self, action):
        answer = self._call("volume", action=action) if action in ("up", "down", "mute") else None
        level = (answer or {}).get("volume")
        if type(level) not in (int, float) or not 0 <= level <= 10:
            return None
        return {"volume": level, "muted": answer.get("muted") is True}

    def needs_advance_on_end(self):
        return True

    def status(self):
        if not self._links.there(self.device):
            return {**CLOSED, "unheard": True}
        st = self._call("status")
        if st is None:                               # perhaps for a moment only: see GONE_S
            return {"idle": True, "busy": True, "unheard": True}
        if st.get("idle") is not False:
            return {"idle": True, "busy": st.get("busy") is True, "closed": st.get("closed") is True}
        from ..webremote import web_path_ok
        path = st.get("path")
        if not isinstance(path, str) or not web_path_ok(path):
            return dict(CLOSED)                      # nothing of this server's
        return {"idle": False, "state": st.get("state") if st.get("state") in STATES else "",
                "pos": _number(st.get("pos")), "dur": _number(st.get("dur")),
                "file": "", "path": path, "live": False}
