"""The playback-target contract.

A playback target plays files and answers transport commands. The controller
(MainWindow) owns the cross-cutting concerns - the current file, auto-next,
polling, and the UI - and drives the active target through this interface. SmartCast
TV control is intentionally NOT a playback target; it's a separate remote channel.

``status()`` returns a normalized dict:
    {"idle": bool, "busy": bool, "state": str, "pos": int, "dur": int,
     "file": str, "path": str, "live": bool}
- idle: nothing is playing (stopped / finished / unreachable)
- busy: our process is still starting (so an idle reading is just a transient)
- live: a live stream with no seekable duration (indeterminate progress)
"""


from dataclasses import dataclass


@dataclass(frozen=True)
class TargetCapabilities:
    """Features a target adapter can reliably provide to VizGui.

    These describe the adapter contract; they do not claim that every receiver
    model implements the feature consistently.
    """
    pause: bool = True
    stop: bool = True
    seek: bool = True
    audio_selection: bool = False
    subtitle_selection: bool = False
    chapters: bool = False
    native_playlist: bool = False
    server_owned_session: bool = False
    reconnect_recovery: bool = False
    compatibility_retry: bool = False


class PlaybackTarget:
    name = "target"
    capabilities = TargetCapabilities()

    def available(self):
        """-> (ok, message). ok False means a required tool is missing."""
        return True, ""

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        """Begin playing `path`, optionally seeking to `resume` seconds, selecting
        audio track `audio` (0-based, None = default), and showing subtitle `sub`
        (a probe sub descriptor, or None for off). `items` is the folder queue from
        `path` onward. Returns "playing" or an error string."""
        raise NotImplementedError

    def stop(self):
        """Deliberate stop (user pressed Stop)."""

    def shutdown(self):
        """Release resources on target switch / app close."""

    def pause(self):
        return True, ""

    def seek(self, secs):
        """Relative seek by `secs` seconds (may be negative)."""
        return True, ""

    def seek_to(self, secs):
        """Seek to an absolute position in seconds (for chapter jumps etc.)."""
        return True, ""

    def native_skip(self):
        """True if the target advances its own playlist (so skip() handles next/
        prev); False means the controller should load the next/prev file."""
        return False

    def skip(self, direction):
        """Native next (direction=+1) / previous (direction=-1)."""
        return True, ""

    def needs_advance_on_end(self):
        """True if, when playback ends, the controller must load the next file
        (no native playlist). False if the target advances itself."""
        return False

    def status(self):
        return {"idle": True, "busy": False}

    def volume(self, action):
        """Receiver volume: "up", "down" or "mute" (toggle). Returns
        {"volume": 0..1, "muted": bool}, or None when this target can't."""
        return None


class UnavailableTarget(PlaybackTarget):
    """Safe placeholder for an unregistered configured target type."""
    capabilities = TargetCapabilities(
        pause=False, stop=False, seek=False, audio_selection=False,
        subtitle_selection=False, chapters=False, native_playlist=False,
        server_owned_session=False, reconnect_recovery=False,
        compatibility_retry=False)

    def __init__(self, target_type):
        self.target_type = target_type

    def available(self):
        return False, f"Playback target type {self.target_type!r} is not available in this build."

    def status(self):
        return {"idle": True, "busy": False}
