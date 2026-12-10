"""Limit guesses at pairing codes without locking people out for good.

A few wrong tries are free; after that each wrong try makes the next one wait
longer (1 minute, doubling, up to an hour). Guessing a 6-digit PIN that way
takes decades, while a mistyped code (or a prank) only costs a short wait.
"""
import threading
import time


class AttemptLimiter:
    FREE = 5
    FIRST_WAIT = 60
    MAX_WAIT = 3600

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self.fails = 0
        self._until = 0.0

    def wait(self):
        """Seconds until the next try is allowed (0 = allowed now)."""
        with self._lock:
            return max(0, int(self._until - self._clock() + 0.999))

    def check(self, correct):
        """Record one try. Returns None if allowed and correct, otherwise the
        refusal: {"ok": False, "locked": bool, "retry_after": seconds}.
        ``correct`` is only called when the try is allowed."""
        with self._lock:
            now = self._clock()
            if now < self._until:
                return {"ok": False, "locked": True,
                        "retry_after": int(self._until - now + 0.999)}
            if correct():
                self.fails = 0
                self._until = 0.0
                return None
            self.fails += 1
            if self.fails >= self.FREE:
                wait = min(self.FIRST_WAIT * 2 ** (self.fails - self.FREE), self.MAX_WAIT)
                self._until = now + wait
                return {"ok": False, "locked": True, "retry_after": wait}
            return {"ok": False, "locked": False}

    def begin(self):
        """Count one try up front (for exchanges where a try can't be judged
        until later). Returns the refusal while waiting, otherwise None;
        reset() after a successful try."""
        with self._lock:
            now = self._clock()
            if now < self._until:
                return {"ok": False, "locked": True,
                        "retry_after": int(self._until - now + 0.999)}
            self.fails += 1
            if self.fails >= self.FREE:
                wait = min(self.FIRST_WAIT * 2 ** (self.fails - self.FREE), self.MAX_WAIT)
                self._until = now + wait
            return None

    def reset(self):
        with self._lock:
            self.fails = 0
            self._until = 0.0


def wait_text(seconds):
    """'1 minute' / '5 minutes' / '1 hour' for a retry_after value."""
    try:
        minutes = max(1, (int(seconds) + 59) // 60)
    except (TypeError, ValueError):
        minutes = 1
    if minutes >= 60 and minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} hour" + ("s" if hours != 1 else "")
    return f"{minutes} minute" + ("s" if minutes != 1 else "")
