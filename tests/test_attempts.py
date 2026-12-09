from vizgui.attempts import AttemptLimiter, wait_text


def test_wrong_tries_wait_longer_and_success_resets():
    now = [0.0]
    limiter = AttemptLimiter(clock=lambda: now[0])
    for _ in range(4):
        assert limiter.check(lambda: False) == {"ok": False, "locked": False}
    assert limiter.check(lambda: False)["retry_after"] == 60
    # Even the right code waits, and isn't checked while waiting.
    assert limiter.check(lambda: 1 / 0)["locked"] is True
    now[0] = 61
    assert limiter.check(lambda: False)["retry_after"] == 120
    now[0] = 61 + 120 * 40
    for _ in range(10):
        limiter.check(lambda: False)
        now[0] += 10_000
    assert limiter.check(lambda: False)["retry_after"] == AttemptLimiter.MAX_WAIT
    now[0] += 10_000
    assert limiter.check(lambda: True) is None and limiter.fails == 0 and limiter.wait() == 0


def test_reset_clears_the_wait():
    limiter = AttemptLimiter(clock=lambda: 0.0)
    for _ in range(5):
        limiter.check(lambda: False)
    assert limiter.wait() == 60
    limiter.reset()
    assert limiter.check(lambda: True) is None


def test_wait_text():
    assert wait_text(60) == "1 minute"
    assert wait_text(61) == "2 minutes"
    assert wait_text(3600) == "1 hour"
    assert wait_text(None) == "1 minute"
