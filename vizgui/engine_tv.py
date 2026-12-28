"""The TV's own remote: volume and keys, and what the TV says about itself.
Part of ``Engine`` (engine.py)."""
import time

from . import config, tvremote
from .paths import log
from .playback import PlaybackTarget
from .smartcast import KEYS, sc_key, sc_status


class TvRemote:
    VOLUME_KEYS = {"volup": "up", "voldown": "down", "mute": "mute"}

    def _target_has_volume(self):
        volume = getattr(self.active, "volume", None)
        return callable(volume) and getattr(volume, "__func__", None) is not PlaybackTarget.volume

    def volume_via_target(self):
        """Volume keys drive the playback target itself: always for VLC (it
        plays here, not on the TV), and for a Cast device when there's no TV
        remote to send them to."""
        if not self._target_has_volume():
            return False
        return self.target != "cast" or not self.has_tv_keys()

    def tv_index(self):
        """Whose remote the keys are: that TV's place in the list, or None."""
        return next((i for i, t in enumerate(config.CFG.get("targets", [])) if t.get("type") == "cast"
                     and self.tv.get("addr") and t.get("addr") == self.tv["addr"]), None)

    def _remote(self, who):
        """The engine whose TV's remote ``who`` has (a server has several)."""
        return self

    def _tv_remote(self):
        """The paired remote of a TV that isn't a Vizio, or None."""
        return tvremote.for_target(self.tv)

    def has_tv_keys(self):
        """A TV remote is paired: Vizio SmartCast, or another brand."""
        return bool(self.tv.get("smartcast_host")) or self._tv_remote() is not None

    def send_key(self, cmd):
        """Volume keys go to the playback target when it has its own volume
        (see volume_via_target); everything else is a TV remote key."""
        if cmd in self.VOLUME_KEYS and self.volume_via_target():
            target = self.active
            self._run(lambda: target.volume(self.VOLUME_KEYS[cmd]), self._volume_done)
            return
        if not self.tv.get("smartcast_host"):
            remote = self._tv_remote()
            if remote is None:
                self._status("TV remote keys need a paired TV (Settings → TVs → Pair remote).")
                return

            def press():
                try:
                    remote.send(cmd)
                    return {}
                except tvremote.PairingNeeded as exc:
                    log.warning("key %s: %s", cmd, exc)
                    return {"error": f"{exc}. Pair the TV again in Settings → TVs."}
                except (tvremote.Unreachable, tvremote.MissingLibrary, OSError) as exc:
                    log.warning("key %s FAILED: %s", cmd, exc)
                    return {"error": str(exc)}
            self._run(press, self._remote_key_sent)
            return
        tv = self.tv
        def fire():
            try:
                r = sc_key(tv, *KEYS[cmd])
                res = r.get("STATUS", {}).get("RESULT", r) if isinstance(r, dict) else r
                log.info("key %s %s -> %s", cmd, KEYS[cmd], res)
                return r
            except Exception as e:
                log.warning("key %s %s FAILED: %s", cmd, KEYS[cmd], e)
                return {"error": str(e)}
        self._run(fire, self._key_sent)

    def _volume_done(self, res):
        if not isinstance(res, dict):
            self._status(f"{self.active.name} didn't respond to the volume change.")
        elif res.get("muted"):
            self._status("Muted")
        elif res.get("volume") is not None:
            self._status(f"Volume {round(res['volume'] * 100)}%")

    def _remote_key_sent(self, res):
        if isinstance(res, dict) and res.get("error"):
            self._status(res["error"])

    def _key_sent(self, res):
        if isinstance(res, dict) and "error" in res:
            self._status("TV didn't respond — is it on and on the same Wi-Fi?")

    def poll_tv(self):
        if not self.tv.get("smartcast_host"):
            remote = self._tv_remote()
            text = remote.status_text() if remote is not None else ""
            if text != self._tv_text:
                self._tv_text = text
                self._changed()
            return
        if self._still_out(self._tv_poll_out):
            return
        self._tv_poll_out = time.monotonic()
        tv = self.tv
        self._run(lambda: sc_status(tv), self._tv_done)

    TV_PROBLEMS = {"auth": "TV: remote keys need pairing again",
                   "unreachable": "TV: not answering"}

    def _tv_done(self, s):
        self._tv_poll_out = None
        if "error" in s:
            text = self.TV_PROBLEMS.get(s.get("reason"), "TV: answered with an error")
            if text != self._tv_text and s.get("reason") != "unreachable":
                log.info("SmartCast status: %s", s["error"])   # once per change, not every poll
            self._tv_text = text
        else:
            m = "  muted" if s["mute"] == "On" else ""
            self._tv_text = f"TV {s['power']}  ·  {s['input']}  ·  vol {s['vol']}{m}"
        self._changed()
