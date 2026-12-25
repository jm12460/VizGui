"""Deterministic receiver model for the in-process virtual device lab.

This models PlaybackTarget status and controls. It does not speak Google Cast
or emulate a TV decoder; tests can advance a fake clock through network/startup
profiles without sleeping or touching a real receiver.
"""

from vizgui.playback import media


class VirtualReceiver:
    name = "Virtual Cast receiver"
    _can_fallback_1080 = True
    supports_compatibility_learning = True

    def __init__(self, clock, *, startup_delay=0.0, buffering_duration=0.0,
                 retry_startup_delay=0.0, retry_buffering_duration=0.0,
                 outages=()):
        self.clock = clock
        self.startup_delay = startup_delay
        self.buffering_duration = buffering_duration
        self.retry_startup_delay = retry_startup_delay
        self.retry_buffering_duration = retry_buffering_duration
        self.outages = tuple(outages)
        self.launches = []
        self.operations = []
        self._origin = None
        self._active = None
        self._generation = 0
        self._stopped = True
        self._format_profile = None
        self._source_profile = None
        self._format_pipeline = None
        self._format_request_id = None
        self._format_generation = None
        self._learned_compatibility = None
        self._caster_launched_at = None

    def available(self):
        return True, ""

    def start_guarded(self, path, items, auto_next, resume=0, audio=None, sub=None,
                      *, current, max_height=None, request_id=None, generation=None,
                      compatibility_lookup=None, source_profile=None, probe_elapsed=None,
                      profile_probe_completed=False):
        if not current():
            return {"error": "superseded"}
        self._source_profile = source_profile
        self._format_request_id = request_id
        self._format_generation = generation
        self._learned_compatibility = None
        plan = "transcode" if source_profile and source_profile.video_codec != "h264" else "direct"
        candidate = media.cast_format_profile(source_profile, plan)
        pipeline = media.cast_pipeline_context(source_profile, plan, "virtual-x264")
        if (max_height is None and plan == "transcode" and compatibility_lookup is not None
                and source_profile and source_profile.width and source_profile.width > 1920):
            match = compatibility_lookup(candidate, pipeline)
            if isinstance(match, dict) and match.get("key"):
                max_height = 1080
                self._learned_compatibility = match
        if max_height == 1080:
            plan = "transcode"
        self._format_pipeline = media.cast_pipeline_context(source_profile, plan, "virtual-x264")
        self._format_profile = media.cast_format_profile(
            source_profile, plan, max_height=max_height)
        now = self.clock()
        self._caster_launched_at = now
        if self._origin is None:
            self._origin = now
        self._generation += 1
        mode = "1080p" if max_height == 1080 else "source"
        self._active = {
            "path": path,
            "mode": mode,
            "started": now,
            "resume": int(resume or 0),
            "position": int(resume or 0),
            "content_id": f"http://virtual-receiver/stream/{self._generation}",
            "paused_at": None,
            "position_at": now,
        }
        self._stopped = False
        self.launches.append({"mode": mode, "path": path, "resume": int(resume or 0),
                              "audio": audio, "sub": sub, "at": now})
        self.operations.append(("start", mode, path, int(resume or 0)))
        return "playing"

    def _timing(self):
        if self._active["mode"] == "1080p":
            return self.retry_startup_delay, self.retry_buffering_duration
        return self.startup_delay, self.buffering_duration

    def status(self):
        if self._active is None or self._stopped:
            return {"idle": True, "busy": False}
        now = self.clock()
        since_origin = now - self._origin
        if any(start <= since_origin < end for start, end in self.outages):
            return {"idle": True, "busy": False, "error": "simulated network outage"}

        startup_delay, buffering_duration = self._timing()
        elapsed = now - self._active["started"]
        if elapsed < startup_delay:
            return {"idle": True, "busy": True}
        buffered_for = elapsed - startup_delay
        buffering = (buffering_duration is None or buffered_for < buffering_duration)
        playing_since = self._active["started"] + startup_delay + (
            buffering_duration if buffering_duration is not None else 0.0)
        if buffering:
            state = "BUFFERING"
            position = self._active["resume"]
        elif self._active["paused_at"] is not None:
            state = "PAUSED"
            position = self._active["position"]
        else:
            state = "PLAYING"
            elapsed_playing = max(0.0, now - max(playing_since, self._active["position_at"]))
            position = self._active["position"] + int(elapsed_playing)
        return {"idle": False, "state": state, "pos": position, "dur": 0,
                "file": "pipe_output", "content_id": self._active["content_id"],
                "live": True}

    def sender_matches_content(self, content_id):
        return self._active is not None and content_id == self._active["content_id"]

    def owns_buffering_content(self, content_id):
        return self.sender_matches_content(content_id)

    def pause(self):
        if self._active is None:
            return False, "nothing to pause"
        now = self.clock()
        if self._active["paused_at"] is None:
            current = self.status()
            self._active["position"] = current.get("pos", self._active["position"])
            self._active["paused_at"] = now
            self.operations.append("pause")
        else:
            self._active["position_at"] = now
            self._active["paused_at"] = None
            self.operations.append("play")
        return True, ""

    def seek(self, seconds):
        if self._active is None:
            return False, "nothing to seek"
        self._active["position"] = max(0, self.status().get("pos", 0) + int(seconds))
        self._active["position_at"] = self.clock()
        self.operations.append(("seek", int(seconds)))
        return True, ""

    def seek_to(self, seconds):
        if self._active is None:
            return False, "nothing to seek"
        self._active["position"] = max(0, int(seconds))
        self._active["position_at"] = self.clock()
        self.operations.append(("seek_to", int(seconds)))
        return True, ""

    def stop(self):
        self._stopped = True
        self.operations.append("stop")
        return True, ""

    def shutdown(self):
        self._stopped = True
        self.operations.append("shutdown")
