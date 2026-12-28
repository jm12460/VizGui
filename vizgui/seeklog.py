"""Seeks and skips in the log: what was asked for, and where the player ended up."""
import time

from .paths import log

SETTLE = 1.0        # VLC can still report the old place just after it was told to seek


class SeekLog:
    """Several quick skips are answered by one line, once the last has settled."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._pending = None            # [player, place before the first, how many, when to look]

    @property
    def pending(self):
        return self._pending is not None

    def asked(self, player, what, at):
        log.info("%s: %s asked at %ss", player, what, int(at))
        first, count = (self._pending[1:3] if self._pending else (int(at), 0))
        self._pending = [player, first, count + 1, self._clock() + SETTLE]

    def reported(self, player, state, pos):
        """``player`` says it's at ``pos``."""
        if self._pending and player != self._pending[0]:
            self._pending = None        # another screen was picked meanwhile
        if (self._pending is None or state not in ("PLAYING", "PAUSED")
                or self._clock() < self._pending[3]):
            return
        _, first, count, _ = self._pending
        self._pending = None
        log.info("%s: at %ss now, from %ss, after %d seek%s", player, int(pos), first, count,
                 "" if count == 1 else "s")

    def drop(self):
        """Something else plays now."""
        self._pending = None
