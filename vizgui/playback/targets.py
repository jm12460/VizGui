"""The two playback targets: CastTarget (go-chromecast) and VlcTarget (local VLC).

Each owns its own device state (a caster handle / a VLC process + control mode)
and speaks only device I/O - no UI, no threading. The controller runs these
methods off the UI thread and renders their normalized status.
"""
import dataclasses
import glob
import os
import re
import socket
import time
import urllib.parse

from .. import platforms
from .. import health
from ..paths import GC, CACHE, CASTER_LOG, LOG_DIR, log
from ..chromecast import CAST_PORT, gc
from ..transcode import (ffmpeg_command, stream_began, prepare_subtitle, encoder_name, can_tonemap,
                         can_burn_text_subtitles)
from ..helpers import cast_plan, parse_status
from ..vlc import (vlc_cmd, vlc_status, vlc_volume, mpris_volume, vlc_any_status,
                   vlc_playlist_path,
                   mpris_cmd, mpris_running, path_to_uri, launched, new_control)
from . import media, prepared
from .base import PlaybackTarget, TargetCapabilities


LAUNCH_FAILED = ("The TV couldn't start this file. It may be damaged, incomplete, "
                 "or in a format that can't be streamed. Try another file, or check "
                 "Diagnostics if every file fails.")

# Kept short: it takes the place of "Playing on ..." in the window.
NO_SUBTITLES = "Playing without subtitles: they couldn't be loaded"


# How long after launching a start can still be a normal one. On a real TV, 115
# of them took 7 s in the middle and 15 s at most; a computer that converts
# without a hardware encoder may need longer to get ahead.
PATIENCE_S, PATIENCE_CPU_S = 25, 40


class CastTarget(PlaybackTarget):
    name = "Cast"
    supports_compatibility_learning = True
    capabilities = TargetCapabilities(
        audio_selection=True, subtitle_selection=True, chapters=True,
        server_owned_session=True, reconnect_recovery=True,
        compatibility_retry=True)
    device = {}                      # the TV, a target from the settings: Engine.use_tv

    def __init__(self):
        self.handle = None
        self._handle_tv = None           # the address it streams to
        self.live = False
        self._prepared = None
        self._format_profile = None
        self._format_pipeline = None
        self._format_request_id = None
        self._format_generation = None
        self._learned_compatibility = None
        self._caster_launched_at = None
        self._can_fallback_1080 = False
        self._fallback_host = None

    def _gc(self, *args, **options):
        return gc(*args, device=self.device, **options)

    def _folder(self):
        """This TV's own files: another one may be playing from its folder."""
        return os.path.join(CACHE, media.device_tag(self.device))

    def available(self):
        if not platforms.has_tool("go-chromecast", health.GC_FALLBACKS):
            return False, "go-chromecast isn't installed — can't cast to the TV."
        return True, ""

    def _kill(self):
        h = self.handle
        self.handle = None
        if h:
            h.terminate()
        if self._prepared is not None:
            self._prepared.cleanup()
            self._prepared = None

    def _wait_idle(self, budget=4.0):
        """Wait (time-budgeted) for the receiver to report idle, so a replacement
        session starts from a clean slate instead of racing the old one.
        -> the content still on it when time ran out, or None."""
        deadline, content = time.monotonic() + budget, None
        while time.monotonic() < deadline:
            time.sleep(0.4)
            ok, out = self._gc("status", timeout=3)
            line = out.splitlines()[0] if out else ""
            if not line or "Idle" in line or "Backdrop" in line:
                return None
            content = parse_status(line).get("content_id")
        return content

    SETTLE_S = 5.0            # how long a start is watched before the normal polls take over
    SETTLE_STEP_S = 0.25

    def _watch_start(self, handle, old_content, current):
        """After launching the caster: wait until the TV plays, the caster
        gives up, or SETTLE_S. -> False when a newer request took over (its
        start mustn't queue behind the rest of this wait)."""
        launched, state = time.monotonic(), ""
        for step in range(int(self.SETTLE_S / self.SETTLE_STEP_S)):
            if current is not None and not current():
                log.info("Cast start left after %.1fs: a newer request took over",
                         time.monotonic() - launched)
                return False
            if handle.poll() is not None or time.monotonic() - launched >= self.SETTLE_S:
                break
            time.sleep(self.SETTLE_STEP_S)
            if step % 2 == 0:
                continue
            ok, out = self._gc("status", timeout=3)
            st = parse_status(out.splitlines()[0]) if ok and out else {}
            if st.get("content_id") and st["content_id"] == old_content:
                continue                         # still what played before
            if st.get("state") and st["state"] != state:
                state = st["state"]
                log.info("Cast start: the TV says %s %.1fs after launch", state,
                         time.monotonic() - launched)
            if state == "PLAYING":
                break
        return True

    def start_guarded(self, path, items, auto_next, resume=0, audio=None, sub=None, *, current,
                      max_height=None, request_id=None, generation=None,
                      compatibility_lookup=None, source_profile=None,
                      probe_elapsed=None, profile_probe_completed=False, rest=0):
        return self.start(path, items, auto_next, resume, audio, sub, current=current,
                          max_height=max_height, request_id=request_id,
                          generation=generation, compatibility_lookup=compatibility_lookup,
                          source_profile=source_profile, probe_elapsed=probe_elapsed,
                          profile_probe_completed=profile_probe_completed, rest=rest)

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None, *, current=None,
              max_height=None, request_id=None, generation=None,
              compatibility_lookup=None, source_profile=None, probe_elapsed=None,
              profile_probe_completed=False, rest=0):
        """``rest``: seconds to leave the TV alone between what it had and this."""
        started = time.monotonic()
        self.start_note = None
        self.began_at = None         # where the stream really begins, when that isn't `resume`
        self._learned_compatibility = None
        self._caster_launched_at = None
        probe_started = started
        if not profile_probe_completed:
            source_profile = media.probe_media(path)
        probed = time.monotonic()
        probe_duration = (probe_elapsed if probe_elapsed is not None else probed - probe_started)
        plan = cast_plan(source_profile.video_codec if source_profile else "",
                         os.path.splitext(path)[1])
        if sub is not None:
            plan = "transcode"     # burning a subtitle requires re-encoding the video
        elif plan == "direct" and audio is not None:
            plan = "remux"         # selecting a non-default audio needs a re-map
        if max_height == 1080:
            plan = "transcode"     # a remembered compatibility choice must actually scale
        dimensions = (source_profile.size if source_profile and plan == "transcode" else None)
        hdr = source_profile.hdr if source_profile and plan == "transcode" else None
        can_fallback = bool(dimensions and (dimensions[0] > 1920 or dimensions[1] > 1080))
        host = self._fallback_sender_host()
        tone_mapped = bool(hdr and can_tonemap())
        encoder_started = time.monotonic()
        encoder = (encoder_name() if plan == "transcode" else
                   "remux-aac" if plan == "remux" else "direct")
        encoder_selected = time.monotonic()
        self.start_patience = PATIENCE_CPU_S if encoder == "cpu" else PATIENCE_S
        candidate_profile = media.cast_format_profile(
            source_profile, plan, tone_mapped=tone_mapped)
        candidate_pipeline = media.cast_pipeline_context(
            source_profile, plan, encoder, tone_mapped=tone_mapped,
            audio_selected=audio is not None, subtitle_burned=sub is not None)
        preference_started = time.monotonic()
        preference = None
        if (max_height is None and can_fallback and callable(compatibility_lookup)):
            preference = compatibility_lookup(candidate_profile, candidate_pipeline)
        if isinstance(preference, dict) and preference.get("key"):
            max_height = 1080
            self._learned_compatibility = preference
            log.info("Cast dev compatibility preference applied request=%s output=%s",
                     request_id or "unknown", preference["key"][:12])
        preference_checked = time.monotonic()
        ready = None
        planned = plan             # before a prepared copy turns remux into direct
        preparation_started = time.monotonic()
        if plan == "remux" and audio is None and sub is None and source_profile is not None:
            ready = prepared.prepare(path, CACHE, source_profile)
            if ready is not None:
                plan = "direct"
        preparation_done = time.monotonic()
        if current is not None and not current():
            if ready is not None:
                ready[0].cleanup()
            return {"error": "Playback request superseded"}
        self.live = plan != "direct"
        # The 1080p safety net (early retry after verified buffering, and the
        # "Retry at 1080p" offer) also covers 4K H.264 sent as-is: many Cast
        # TVs decode H.264 only up to about 1080p and just buffer on a 4K
        # stream (e.g. a High@5.1 2160p WEBRip). The retry re-encodes at 1080p.
        size = source_profile.size if source_profile else None
        sent_as_is_4k = bool(planned in ("direct", "remux") and size
                             and (size[0] > 1920 or size[1] > 1080))
        self._can_fallback_1080 = bool(host and (can_fallback or sent_as_is_4k))
        self._fallback_host = host
        self._format_request_id = request_id
        self._format_generation = generation
        self._format_pipeline = media.cast_pipeline_context(
            source_profile, "prepared" if ready is not None else plan, encoder,
            tone_mapped=tone_mapped, audio_selected=audio is not None,
            subtitle_burned=sub is not None)
        self._format_profile = media.cast_format_profile(
            source_profile, plan, max_height=max_height,
            tone_mapped=tone_mapped,
            prepared=ready is not None)
        if self.live and not platforms.has_tool("ffmpeg"):
            return "ffmpeg isn't installed — can't transcode/remux this file."
        if sub is not None and sub.get("kind") != "image" and not can_burn_text_subtitles():
            return ("This ffmpeg can't burn in text subtitles (it was built without "
                    "libass). Turn subtitles off, or install an ffmpeg with libass.")
        if plan == "remux" and resume:       # (before the TV is stopped: a slow disk may take a moment)
            self.began_at = stream_began(path, resume, audio)
            log.info("Cast start: asked for %ss, the stream begins at %.1fs",
                     int(resume), self.began_at)
        self._kill()
        self._prepared = ready[0] if ready is not None else None
        stop_started = time.monotonic()
        self._gc("stop")                 # end the receiver session cleanly
        stopped = time.monotonic()
        idle_started = time.monotonic()
        old_content = self._wait_idle()   # let the receiver fully reset before a new
                                   # session, or go-chromecast's app-switch handshake
                                   # times out ("context deadline exceeded") on re-cast
        idle = time.monotonic()
        while time.monotonic() - idle < rest and (current is None or current()):
            time.sleep(0.25)
        if current is not None and not current():
            # A newer request may already own the target; never stop its caster.
            if ready is not None and self._prepared is ready[0]:
                self._prepared = None
                ready[0].cleanup()
            return {"error": "Playback request superseded"}
        base = [GC, "--addr", self.device.get("addr"),
                "--port", str(self.device.get("cast_port") or CAST_PORT)]
        caster_log = os.path.join(LOG_DIR, f"caster-{media.device_tag(self.device)}.log")
        wrapper_started = time.monotonic()
        if plan == "direct":
            # Include the resume offset in LOAD. A separate seek after a fixed
            # delay can race receiver initialization and silently start at zero.
            served_path = ready[1] if ready is not None else media.symlink_serve(
                path, self._folder())
            launch_at = time.monotonic()
            self.handle = platforms.launch_caster(
                base + ["load", "--start-time", str(int(resume)),
                        served_path],
                log_path=caster_log)
            what = "direct"
        else:
            # a live stream resumes by seeking the input (-ss)
            sub_desc = prepare_subtitle(path, sub, self._folder()) if sub else None
            if sub and not sub_desc:
                self.start_note = NO_SUBTITLES
            wrapper_args = {"copy_video": plan == "remux", "start": resume,
                            "audio": audio, "sub": sub_desc}
            if max_height is not None:
                wrapper_args["max_height"] = max_height
            if hdr:
                wrapper_args["hdr"] = hdr
            command = ffmpeg_command(path, **wrapper_args)
            launch_at = time.monotonic()
            # After "--" go-chromecast runs the list as-is (no shell, no
            # splitting on spaces), the same on Linux, macOS and Windows.
            self.handle = platforms.launch_caster(
                base + ["transcode", "--content-type", "video/mp4", "--", *command],
                log_path=caster_log,
                cwd=os.path.dirname(sub_desc["file"])
                if sub_desc and sub_desc.get("kind") == "text" else None)
            tone = ", HDR to SDR" if hdr and tone_mapped else ""
            what = "live remux" if plan == "remux" else f"live transcode ({encoder}{tone})"
        launched = time.monotonic()
        self._handle_tv = self.device.get("addr")
        self._caster_launched_at = launched
        wrapper_done = launch_at
        log.info("Cast startup timing request=%s probe=%.2fs encoder_select=%.2fs "
                 "preference_lookup=%.3fs media_prepare=%.2fs receiver_stop=%.2fs "
                 "receiver_idle_wait=%.2fs stream_setup=%.2fs caster_launch=%.3fs",
                 request_id or "unknown", probe_duration,
                 encoder_selected - encoder_started, preference_checked - preference_started,
                 preparation_done - preparation_started, stopped - stop_started,
                 idle - idle_started, wrapper_done - wrapper_started,
                 launched - launch_at)
        handle, settle_started = self.handle, time.monotonic()
        if not self._watch_start(handle, old_content, current):
            return {"error": "Playback request superseded", "handle": handle}
        log.info("Cast receiver startup settle request=%s elapsed=%.2fs (engine wait; "
                 "not a measurement of first visible frame)",
                 request_id or "unknown", time.monotonic() - settle_started)
        alive = handle.poll() is None
        log.info("caster pid=%s alive=%s (%s) resume=%s", handle.pid, alive, what, resume)
        if alive:
            return "playing"
        log.warning("go-chromecast exited early (rc=%s); see %s", handle.returncode, caster_log)
        return LAUNCH_FAILED

    def _fallback_sender_host(self):
        """Find the local address used to reach the receiver, without sending data."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as route:
                route.connect((self.device.get("addr"),
                               int(self.device.get("cast_port") or CAST_PORT)))
                return route.getsockname()[0]
        except (OSError, ValueError, TypeError):
            return None

    def sender_matches_content(self, content_id):
        """Return True/False for a verifiable sender URL, otherwise None."""
        if not self._fallback_host or not self.handle or self.handle.poll() is not None:
            return None
        try:
            url = urllib.parse.urlsplit(content_id)
            if url.scheme not in ("http", "https") or not url.hostname or not url.port:
                return None
            if url.hostname != self._fallback_host:
                return False
            return platforms.process_listens_on_port(self.handle.pid, url.port)
        except (ValueError, TypeError):
            return None

    def not_ours(self, content_id):
        """Whether what the TV plays is certainly another sender's: it comes
        from another address, or from another program on this computer. None
        when that can't be told: which program a stream here comes from is
        only known on Linux."""
        host = self._fallback_host or self._fallback_sender_host()
        try:
            address = urllib.parse.urlsplit(content_id).hostname
        except (ValueError, TypeError, AttributeError):
            return None
        if not host or not address:
            return None
        if address != host:
            return True
        ours = self.sender_matches_content(content_id)
        return None if ours is None else not ours

    def lost_to(self, content_id):
        """Whether the TV went to someone else before our stream played: ours
        has ended, and what the TV has can't have come from this computer."""
        if not self._fallback_host or not self.handle or self.handle.poll() is None:
            return False
        try:
            return urllib.parse.urlsplit(content_id).hostname != self._fallback_host
        except (ValueError, TypeError, AttributeError):
            return False

    def owns_buffering_content(self, content_id):
        """Require positive sender ownership for automatic retry and memory."""
        return self.sender_matches_content(content_id) is True

    def stop(self):
        self._kill()
        self._gc("stop")
        for f in glob.glob(os.path.join(self._folder(), "*")):
            try:
                os.remove(f)       # our symlinks/temps, not their targets
            except OSError:
                pass
        return True, ""

    def stop_left(self, device, content_id=None, handle=None):
        """End our session on a TV that is no longer the active target.
        -> {"stopped": bool, "pos", "live"} with the place it had reached, or
        {"error"}. Another sender's session there is left alone."""
        ok, out = gc("status", timeout=8, device=device)
        if not ok:
            return {"stopped": False, "error": out or "no answer"}
        line = out.splitlines()[0] if out else ""
        if not line or "Idle" in line or "Backdrop" in line:
            return {"stopped": False}            # it ended by itself
        st = parse_status(line)
        content = st.get("content_id")
        if content_id and content and content != content_id:
            return {"stopped": False}
        if handle is not None and self.handle is handle:
            self._kill()                         # not a newer cast's stream
        ok, out = gc("stop", device=device)
        if not ok:
            return {"stopped": False, "error": out or "it didn't stop"}
        return {"stopped": True, "pos": st.get("pos"), "live": st.get("file") == "pipe_output"}

    def end_start(self, device, handle=None):
        """End what was starting on ``device``, which may no longer be the
        active target; ``handle``: the stream launched for it."""
        if handle is not None:
            if self.handle is handle:
                self._kill()
            else:
                handle.terminate()
        return gc("stop", device=device)

    def shutdown(self):
        self._kill()

    def pause(self):
        return self._gc("togglepause")

    def seek(self, secs):
        return self._gc("rewind", str(-secs)) if secs < 0 else self._gc("seek", str(secs))

    def seek_to(self, secs):
        return self._gc("seek-to", str(int(secs)))

    def needs_advance_on_end(self):
        return True

    def volume(self, action):
        """The Cast device's own volume: works on any Cast receiver."""
        if action == "mute":
            ok, out = self._gc("status", timeout=5)
            muted = ok and "muted=true" in out
            self._gc("unmute" if muted else "mute", timeout=5)
        elif action in ("up", "down"):
            self._gc("volume-up" if action == "up" else "volume-down", timeout=5)
        else:
            return None
        ok, out = self._gc("status", timeout=5)
        level = re.search(r"volume=([0-9.]+)", out or "") if ok else None
        if level is None:
            return {"volume": None, "muted": None}
        return {"volume": float(level.group(1)), "muted": "muted=true" in out}

    def status(self):
        ok, out = self._gc("status", timeout=8)
        if not ok:
            # A failed status request is not evidence that playback is idle.
            return {"idle": True, "busy": True, "error": out}
        line = out.splitlines()[0] if out else ""
        if not line or "Idle" in line or "Backdrop" in line:
            # Still starting: only a stream meant for this TV, not one that
            # still feeds the TV picked before.
            return {"idle": True, "busy": bool(self.handle and self.handle.poll() is None
                                               and self._handle_tv in (None, self.device.get("addr")))}
        d = parse_status(line)
        d["idle"] = False
        # A new app process doesn't know its previous CastTarget.live flag.
        # go-chromecast names the transcoded stream pipe_output, so recover that
        # fact from the receiver's current media status.
        d["live"] = self.live or d.get("file") == "pipe_output"
        return d


def _same_media(has, path):
    """``has``: what a player says it plays, if it does."""
    return not has or os.path.normcase(os.path.normpath(has)) == os.path.normcase(
        os.path.normpath(path))


def has_open(status, path):
    """Whether a player with this ``status`` has ``path`` loaded."""
    return isinstance(status, dict) and not status.get("idle") and "error" not in status \
        and _same_media(status.get("path"), path)


def parked(player, path):
    """Whether ``player`` still has ``path`` loaded, paused: a player left
    for another screen may since have been closed, used or played on."""
    st = player.status()
    return has_open(st, path) and st.get("state") == "PAUSED"


def seek_parked(player, path, pos):
    """Move a paused player on to the newest place in ``path``."""
    if not parked(player, path):
        return False
    log.info("paused player moved on to %ss, where it was watched to elsewhere", pos)
    player.seek_to(int(pos))
    return True


def seek_opened(player, path, pos, now):
    """Move what ``player`` just opened by itself on to ``pos``, if it still
    has that and nothing else was asked for since (``now()``)."""
    st = player.status()
    if (isinstance(st, dict) and not st.get("idle") and _same_media(st.get("path"), path) and now()):
        player.seek_to(int(pos))


def pause_opening(player, tries=4, now=lambda: True):
    """Pause something ``player`` was told to open only just now: VLC can miss
    a pause that comes right behind it, so see that it took. Not anymore once
    something else was asked for (``now()``)."""
    for _ in range(tries):
        if not now():
            return
        player.pause_only()
        time.sleep(0.5)
        st = player.status()
        if not isinstance(st, dict) or st.get("state") != "PLAYING":
            return


class VlcTarget(PlaybackTarget):
    name = "VLC"
    capabilities = TargetCapabilities(
        audio_selection=True, subtitle_selection=True, chapters=True,
        native_playlist=True)

    # One opened by hand takes no options with a file: its own menus do that.
    BY_HAND = dataclasses.replace(capabilities, audio_selection=False, subtitle_selection=False)

    def __init__(self):
        self.proc = None
        self.mode = None

    @property
    def mode(self):
        """"http" (we launched it) or "mpris" (manual VLC)"""
        return self._mode

    @mode.setter
    def mode(self, mode):
        self._mode = mode
        # Whether the server may play on it stays as the server set it.
        self.capabilities = dataclasses.replace(
            self.BY_HAND if mode == "mpris" else type(self).capabilities,
            server_owned_session=self.capabilities.server_owned_session)

    def available(self):
        if not platforms.has_vlc():
            return False, "VLC isn't installed — can't use the VLC target."
        return True, ""

    def _own(self):
        """True if we launched this VLC and it's still alive (so we control it
        over HTTP and must not flip to MPRIS on a transient HTTP hiccup)."""
        return self.proc is not None and self.proc.poll() is None

    @staticmethod
    def _item_opts(audio, sub):
        """Per-item VLC MRL options (the `:opt=val` form) for a chosen audio/sub
        track. Same option names as the launch flags, so a reused VLC applies the
        selection exactly as a freshly-launched one does."""
        opts = []
        if audio is not None:
            opts.append(f":audio-track={int(audio)}")
        if sub is False:                     # off; without it VLC shows a default track
            opts.append(":no-spu")
        if sub:
            if sub.get("external"):
                opts.append(f":sub-file={sub['external']}")
            elif sub.get("si") is not None:
                opts.append(f":sub-track={int(sub['si'])}")
        return opts

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        # 1) Reuse our own HTTP VLC (preferred) -> send the folder as a native playlist.
        if self._own() or "error" not in vlc_status():
            self.mode = "http"
            vlc_cmd("pl_empty")
            # audio/sub ride along as per-item options on the first item, so reuse
            # honors the selection instead of ignoring it (the launch path applies
            # the same options via --audio-track/--sub-file/--sub-track).
            play = "in_play&input=" + urllib.parse.quote(items[0])
            # The start position rides on the item, as on the launch path: a
            # seek sent a moment later was lost whenever the item took longer
            # to open (a stream from a server), and it played from 0:00.
            # Every item names its own start, overriding a global start-time
            # left by older VizGui launches or VLC preferences.
            for opt in [f":start-time={int(resume or 0)}", *self._item_opts(audio, sub)]:
                play += "&option=" + urllib.parse.quote(opt)
            vlc_cmd(play)
            for it in items[1:]:
                vlc_cmd("in_enqueue&input=" + urllib.parse.quote(it)
                        + "&option=" + urllib.parse.quote(":start-time=0"))
            log.info("VLC(http) reuse: %d item(s), from %ss", len(items), int(resume or 0))
            return "playing"
        # 2) A VLC opened by hand (we didn't launch one) -> control over MPRIS.
        if platforms.supports_mpris() and mpris_running():
            self.mode = "mpris"
            first = items[0]
            mpris_cmd("open", first if "://" in first else path_to_uri(first))   # a stream link as is
            if auto_next:
                mpris_cmd("loop", "None")   # so a finished item STOPS -> we load next
            if resume:
                time.sleep(1)
                mpris_cmd("position", str(int(resume)))
            log.info("VLC(mpris) open: %s", items[0])
            return "playing"
        # 3) No VLC -> launch our own (HTTP), stays open, native playlist.
        self.mode = "http"
        start_arg = ["--start-time=0"]
        # A global nonzero --start-time is inherited by every playlist entry.
        # VLC's :option syntax applies only to the immediately preceding input.
        # The same goes for the tracks: they were for this item only.
        playlist = [items[0]]
        if resume:
            playlist.append(f":start-time={int(resume)}")
        playlist += [*self._item_opts(audio, sub), *items[1:]]
        # The server can start at boot, before anyone logs in to the desktop:
        # its VLC would have no display and quit at once (VLC's Qt window can't
        # open, so it falls back to a console interface that exits on EOF).
        env, have_desktop = platforms.desktop_env()
        if not have_desktop:
            return ("No desktop to show VLC on: log in to this computer's desktop, "
                    "then try again")
        if env is not None:
            log.info("VLC: using the logged-in desktop's display")
        control = new_control()
        vlc_run_password = control["password"]
        self.proc = platforms.launch_detached(
            [platforms.vlc_exe(), "--extraintf", "http", "--http-host", "127.0.0.1",
             "--http-port", str(control["port"]), "--http-password", vlc_run_password,
             # --no-one-instance: VLC's single-instance mode (on by default) would
             # otherwise forward our files to a lingering instance and exit without
             # opening a window — so casts silently stop working after a while.
             "--no-one-instance", "--no-random", "--no-loop", "--no-repeat",
             *start_arg, *playlist],
            log_path=CASTER_LOG, env=env)
        launched(self.proc, control)
        for _ in range(20):
            time.sleep(0.5)
            if self.proc.poll() is not None:
                break
            if "error" not in vlc_status():
                log.info("vlc pid=%s up", self.proc.pid)
                return "playing"
        return "VLC failed to start (see caster.log)"

    def stop(self):               # stop playback but leave VLC open
        return mpris_cmd("stop") if self.mode == "mpris" else vlc_cmd("pl_stop")

    def shutdown(self):
        pass                      # leave VLC running on its own

    def pause(self):
        return mpris_cmd("play-pause") if self.mode == "mpris" else vlc_cmd("pl_pause")

    def pause_only(self):
        """Pause, never resume (pause() toggles): for leaving VLC when another
        target is picked, so it doesn't play on unwatched."""
        return mpris_cmd("pause") if self.mode == "mpris" else vlc_cmd("pl_forcepause")

    def seek(self, secs):
        if self.mode == "mpris":
            return mpris_cmd("position", f"{abs(secs)}{'-' if secs < 0 else '+'}")
        return vlc_cmd(f"seek&val={'+' if secs >= 0 else '-'}{abs(secs)}")

    def seek_to(self, secs):
        if self.mode == "mpris":
            return mpris_cmd("position", str(int(secs)))     # absolute seconds
        return vlc_cmd(f"seek&val={int(secs)}")              # absolute seconds

    def volume(self, action):
        if action not in ("up", "down", "mute"):
            return None
        return mpris_volume(action) if self.mode == "mpris" else vlc_volume(action)

    def native_skip(self):
        return self.mode == "http"

    def skip(self, direction):
        return vlc_cmd("pl_next" if direction > 0 else "pl_previous")

    def needs_advance_on_end(self):
        return self.mode == "mpris"

    def status(self):
        if not self._own() and not platforms.supports_mpris() and not platforms.has_vlc():
            # No VLC to ask (Windows, macOS; Linux can follow a hand-opened
            # VLC over MPRIS, e.g. a Flatpak one): on Windows each refused
            # connection to VLC's port ties up a worker for about 2 s, every poll.
            return {"idle": True, "busy": False, "closed": True}
        if self._own():
            s = vlc_status()                 # our VLC -> trust HTTP; don't flip to MPRIS
            if "error" in s:
                return {"idle": True, "busy": True}   # transient hiccup, not ended
            self.mode = "http"
            # map the current playlist item back to its real path so the app tracks
            # which file is playing after a native Next/Prev (for Continue-watching)
            s["path"] = vlc_playlist_path() or s.get("path", "")
        else:
            s = vlc_any_status()
            if not isinstance(s, dict) or "error" in s:
                return {"idle": True, "busy": False, "closed": True}   # not "it ended"
            self.mode = s.get("_mode", self.mode)
            if s.get("_mode") == "http":
                # Opened before a restart, or by the other of app and server.
                # Its file, so the place in it is saved; a link is a stream
                # the app plays from a server, which keeps that place itself.
                path = vlc_playlist_path()
                s["path"], s["link"] = ("", path) if "://" in path else (path, "")
        if s.get("state") == "STOPPED":
            return {"idle": True, "busy": False}
        return {"idle": False, "state": s.get("state", ""), "pos": s.get("pos", 0),
                "dur": s.get("dur", 0), "file": s.get("file", ""),
                "path": s.get("path", ""), "live": False,
                **({"link": s["link"]} if s.get("link") else {})}
