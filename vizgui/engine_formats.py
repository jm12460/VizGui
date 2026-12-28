"""When a TV can't play a file as it is: what's noted about formats it did and
didn't play, and starting again at 1080p. Part of ``Engine`` (engine.py)."""
from . import cast_compatibility, config
from .paths import log


class FormatFallback:
    FALLBACK_BUFFER_WAIT = 8
    FALLBACK_BUFFER_MIN_POLLS = 3

    def _format_observation_context(self):
        if (self.target != "cast" or self._cast_observer()
                or self.playback_role != "owner"
                or getattr(self.active, "_format_request_id", None)
                != (self._playback_request or {}).get("id")
                or getattr(self.active, "_format_generation", None) != self._launch_generation):
            return None
        targets = config.CFG.get("targets", [])
        if not (0 <= self.target_index < len(targets)):
            return None
        profile = getattr(self.active, "_format_profile", None)
        if not profile or not profile.output:
            return None
        key_builder = (cast_compatibility.cross_file_key
                       if cast_compatibility.cross_file_learning_enabled()
                       else cast_compatibility.format_key)
        key = key_builder(targets[self.target_index], profile.output, profile.delivery,
                          getattr(self.active, "_format_pipeline", None))
        file_key = cast_compatibility.media_key(targets[self.target_index], self._now_path)
        return (key, file_key) if key else None

    def _record_format_observation(self, kind, *, reason=None):
        context = self._format_observation_context()
        if context is None:
            return False
        key, file_key = context
        return cast_compatibility.record_observation(
            key, kind, file_key=file_key, reason=reason)

    def _capture_format_fallback(self, evidence):
        """Snapshot a verified owned 4K attempt before reopening at 1080p."""
        context = self._format_observation_context()
        if context is None:
            return False
        key, file_key = context
        if evidence == "user_requested_retry":
            content_id = self._receiver_content_id
            owns = getattr(type(self.active), "owns_buffering_content", None)
            if (not content_id or not callable(owns)
                    or not self.active.owns_buffering_content(content_id)):
                return False
        self._pending_format_fallback = {
            "request_id": (self._playback_request or {}).get("id"),
            "target_index": self.target_index,
            "path": self._now_path,
            "format": key,
            "file": file_key,
            "evidence": evidence,
        }
        return True

    def _record_format_fallback_success(self):
        pending = self._pending_format_fallback
        if (not pending or pending.get("request_id") != (self._playback_request or {}).get("id")
                or pending.get("target_index") != self.target_index
                or pending.get("path") != self._now_path):
            self._pending_format_fallback = None
            return False
        context = self._format_observation_context()
        if context is None:
            self._pending_format_fallback = None
            return False
        alternative, file_key = context
        if not alternative or not pending.get("format"):
            self._pending_format_fallback = None
            return False
        ok = cast_compatibility.record_observation(
            pending["format"], "lower_resolution_fallback_success",
            file_key=pending.get("file") or file_key,
            alternative_key=alternative, evidence=pending["evidence"])
        self._pending_format_fallback = None
        return ok

    def _try_early_compatibility_fallback(self, now):
        """Retry a 4K cast sooner only after sustained, verified sender buffering."""
        request = self._playback_request or {}
        candidate = self._fallback_buffer
        if (request.get("state") != "starting" or request.get("compatibility_mode")
                or self.target != "cast" or self._cast_observer() or self._casting
                or self._receiver_unreachable or self._fallback_disallowed or not self._now_path
                or getattr(self.active, "_can_fallback_1080", False) is not True
                or self._np_state != "BUFFERING" or not isinstance(candidate, dict)
                or candidate.get("count", 0) < self.FALLBACK_BUFFER_MIN_POLLS
                or now - candidate.get("since", now) < self.FALLBACK_BUFFER_WAIT
                or now - candidate.get("at", 0) > 10):
            return False
        log.info("Cast early 1080p retry after %.2fs; verified buffering lasted %.2fs across %d polls",
                 now - (self._request_started_at or now), now - candidate["since"],
                 candidate["count"])
        log.info("Cast compatibility retry request=%s attempt=%s elapsed=%.2fs",
                 request.get("id", "unknown"), self._attempt_number + 1,
                 now - (self._request_started_at or now))
        self._capture_format_fallback("automatic_verified_buffering")
        self._status("4K stream is still buffering; trying 1080p compatibility")
        self.cast(self._now_path, self._resume_base, audio=self._audio, sub=self._sub,
                  _compatibility=True, _request_id=request["id"],
                  _compatibility_origin="automatic_fallback")
        return True

    def reset_cast_compatibility(self, request_id):
        """Clear compatibility memory, retrying original quality for learned choices."""
        request = self._playback_request or {}
        if (self.playback_role != "owner" or self.target != "cast"
                or request.get("id") != request_id or request.get("state") != "playing"
                or request.get("compatibility_mode") != "1080p"
                or (request.get("compatibility_saved") is not True
                    and request.get("compatibility_learned") is not True)
                or request.get("compatibility_reset")):
            return {"ok": False, "error": "No current saved 1080p choice to reset"}
        targets = config.CFG.get("targets", [])
        if not (0 <= self.target_index < len(targets)
                and targets[self.target_index].get("type") == "cast"):
            return {"ok": False, "error": "Current Cast target changed"}
        key = cast_compatibility.media_key(targets[self.target_index], self._now_path)
        if not key or key != self._compatibility_key:
            return {"ok": False, "error": "Current media or Cast target changed"}
        if request.get("compatibility_learned") is True:
            if (self._np_state != "PLAYING" or self._receiver_unreachable
                    or self._receiver_idle or self._cast_observer()):
                return {"ok": False, "error": "Playback is not in a safe state to retry"}
            learned_key = request.get("compatibility_preference_key")
            cleared = cast_compatibility.forget_cross_file_preference(learned_key)
            if cast_compatibility.remembered(key):
                cleared = cast_compatibility.forget(key) or cleared
            if not cleared:
                return {"ok": False, "error": "Could not clear the learned compatibility choice"}
            path, position, audio, sub = (self._now_path, self.playback_position(),
                                          self._audio, self._sub)
            if not self.cast(path, position, audio=audio, sub=sub,
                             _request_id=request_id, _force_original=True,
                             _compatibility_origin="user_original_retry"):
                return {"ok": False, "error": self._message or "Could not retry source resolution"}
            message = "Retrying this media at its original resolution; learned preference cleared"
            self._status(message)
            return {"ok": True, "request_id": request_id, "state": "accepted",
                    "message": message}
        if not cast_compatibility.prepare_original_retry(key):
            return {"ok": False, "error": "Could not queue the original-resolution retry"}
        request["compatibility_saved"] = False
        request["compatibility_reset"] = True
        message = "1080p choice cleared; next playback of this file will try the source resolution"
        self._status(message)
        self._changed()
        return {"ok": True, "message": message}

    def retry_cast_compatibility(self, request_id):
        """Reopen current high-resolution Cast media at 1080p on user request."""
        request = self._playback_request or {}
        receiver_ready = self._np_state == "PLAYING"
        if self._np_state == "BUFFERING":
            content_id = self._receiver_status_content_id
            owns = getattr(type(self.active), "owns_buffering_content", None)
            receiver_ready = bool(
                content_id and self._receiver_status_file == "pipe_output"
                and content_id == self._receiver_content_id
                and callable(owns) and self.active.owns_buffering_content(content_id))
        if (self.playback_role != "owner" or self.target != "cast"
                or request.get("id") != request_id or request.get("state") != "playing"
                or request.get("compatibility_mode")
                or request.get("compatibility_available") is not True
                or not self._now_path or not receiver_ready
                or self._receiver_unreachable or self._receiver_idle
                or self._cast_observer()
                or getattr(self.active, "_can_fallback_1080", False) is not True):
            return {"ok": False, "error": "Current playback cannot be retried at 1080p"}
        path = self._now_path
        # Replaying from the point this cast request began recovers video that
        # may have been missed while the receiver played audio against a black screen.
        position = request.get("requested_position", self.playback_position())
        audio, sub = self._audio, self._sub
        self._capture_format_fallback("user_requested_retry")
        if not self.cast(path, position, audio=audio, sub=sub,
                         _compatibility=True, _request_id=request_id,
                         _compatibility_origin="user_requested_retry"):
            return {"ok": False, "error": "Could not start the 1080p retry"}
        message = "Retrying current playback at 1080p compatibility"
        self._status(message)
        return {"ok": True, "request_id": request_id, "state": "accepted",
                "message": message}
