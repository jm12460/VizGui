"""What the simulated house found (2026-12-25), each at the pace a person
really has. All of these failed at some point before they were fixed."""
import pytest

from vizgui import history
from test_virtual_house import houses, qapp  # noqa: F401 - fixtures

DEN, BEDROOM, SERVER_VLC, OWN_VLC = range(4)
LAPTOP, DESK, PHONE = range(3)
A1, A2, A3, A4, C1, C2, C3, C4 = range(8)


@pytest.fixture
def house(houses):                             # noqa: F811
    h = houses(bad_starts=0.0, stuck=0.0)
    h.go = lambda *actions: [h.do(a if isinstance(a, tuple) else ("wait", a)) for a in actions]
    h.place = lambda n: h.saved(h.files[n]).get("pos", 0)
    h.den, h.bedroom, h.vlc = *h.tvs.values(), h.server_vlc
    h.laptop = h.computers[LAPTOP]
    h.left_at = lambda n, pos: history.record(h.files[n], pos, h.lengths[h.files[n]])    # another day
    return h


def test_switching_while_the_tv_loads(house):
    """Switching screens while the TV still loads: the server follows every
    screen, so it plays there, with its place kept, and it's offered here."""
    h = house
    h.go(("play", LAPTOP, A1, False), 2.5, ("pick", LAPTOP, SERVER_VLC), 120)
    assert h.den.state == "PLAYING" and h.laptop.offer is not None and h.place(A1) > 60
    h.go(("banner", LAPTOP, "continue"), 25)
    assert h.den.state != "PLAYING" and h.vlc.path == h.files[A1] and h.vlc.pos > 120


def test_switching_while_the_tv_loads_in_the_app(houses):    # noqa: F811
    """The desktop app follows one screen at a time: it's cancelled there."""
    h = houses(bad_starts=0.0, stuck=0.0, on_windows=True)
    for action in (("play", LAPTOP, A1, False), ("wait", 2.5), ("pick", LAPTOP, SERVER_VLC),
                   ("wait", 120)):
        h.do(action)
    assert list(h.tvs.values())[0].state != "PLAYING" and h.computers[LAPTOP].offer is not None


def test_picking_that_tv_again(house):
    """... and picked again, nothing plays there that VizGui doesn't know of."""
    h = house
    h.go(("play", LAPTOP, A1, False), 2.5, ("pick", LAPTOP, SERVER_VLC), 60,
         ("pick", LAPTOP, DEN), 60)
    assert h.den.state != "PLAYING" or (
        h.laptop.status["now"]["path"] == h.den.path and h.place(A1) > 60)


def test_switching_after_a_jump(house):
    """A jump, then switching while the TV reloads: Continue here starts at 0:00."""
    h = house
    h.go(("play", LAPTOP, A1, False), 60, ("jump", LAPTOP, 0.67), 2, ("pick", LAPTOP, BEDROOM), 3)
    h.go(("banner", LAPTOP, "continue"), 25)
    assert h.bedroom.pos > 800


def test_switching_while_vlc_opens(house):
    """Switching while VLC still opens at a saved place: Continue here starts at 0:00."""
    h = house
    h.left_at(A4, 525)
    slow = h.draw
    h.draw = lambda what, low, high: high if what == "open" else slow(what, low, high)
    h.go(("pick", LAPTOP, SERVER_VLC), 3, ("play", LAPTOP, A4, False), 3,
         ("pick", LAPTOP, DEN), 2, ("banner", LAPTOP, "continue"), 40)
    assert h.den.pos > 500 and h.place(A4) > 500


def test_the_next_episode_has_its_own_length(house):
    """VLC's own next episode keeps the length of the one before."""
    h = house
    h.go(("pick", LAPTOP, SERVER_VLC), 1, ("play", LAPTOP, C2, True), 95 + 130)
    assert h.label(h.vlc.path) == "C3" and h.place(C3) > 100
    assert not h.saved(h.files[C3])["finished"]          # 130 of 260 seconds


def test_play_after_stop(house):
    """Play after Stop in the server's VLC goes back to where it was opened."""
    h = house
    h.go(("pick", LAPTOP, SERVER_VLC), 1, ("play", LAPTOP, A1, False), 400,
         ("button", LAPTOP, "stop"), 10)
    assert h.place(A1) > 380
    h.go(("button", LAPTOP, "playpause"), 40)
    assert h.vlc.pos > 380 and h.place(A1) > 380


def test_play_after_stop_on_this_pc(house):
    """The same with VLC on this PC, and there it isn't followed any more either."""
    h = house
    h.go(("pick", LAPTOP, OWN_VLC), 1, ("play", LAPTOP, A1, False), 400,
         ("button", LAPTOP, "stop"), 10, ("button", LAPTOP, "playpause"), 60)
    assert abs(h.laptop.window.property("position") - h.laptop.vlc.pos) < 10
    assert h.laptop.vlc.pos > 380


def test_an_old_place_after_a_restart(house):
    """A server restart forgets whose place is the newest."""
    h = house
    h.go(("pick", LAPTOP, SERVER_VLC), 1, ("play", LAPTOP, A1, False), 100,
         ("pick", LAPTOP, DEN), 2, ("banner", LAPTOP, "continue"), 600)
    assert h.place(A1) > 650
    h.go(("button", LAPTOP, "stop"), 10, ("restart",), 30,
         ("pick", LAPTOP, SERVER_VLC), 10, ("pick", LAPTOP, DEN), 5)
    assert h.place(A1) > 650


def test_the_screen_after_a_restart(house):
    """A server restart forgets the screen that was picked."""
    h = house
    h.go(("pick", LAPTOP, SERVER_VLC), 1, ("play", LAPTOP, A1, False), 100, ("restart",), 300)
    assert h.vlc.state == "PLAYING"
    assert h.laptop.screen is h.vlc and h.place(A1) > 350


def test_stop_then_something_else(house):
    """A Stop that's still waiting cancels what was started after it."""
    h = house
    h.go(("play", LAPTOP, A1, False), 60, ("tv_drops_out", 0, 6), 4,
         ("button", LAPTOP, "stop"), 1, ("play", LAPTOP, A3, False), 40)
    assert h.den.path == h.files[A3]


def test_two_switches(house):
    """Two switches, then Continue here: the TV plays on, and it starts at the old place."""
    h = house
    h.go(("play", LAPTOP, A1, False), 60, ("pick", LAPTOP, SERVER_VLC), 120,
         ("pick", LAPTOP, OWN_VLC), 2, ("banner", LAPTOP, "continue"), 10)
    assert h.den.state != "PLAYING" and h.laptop.vlc.pos > 150


def test_someone_else_while_starting(house):
    """Someone else's video, cast while yours starts, is taken for yours."""
    h = house
    h.left_at(A4, 400)
    h.go(("play", LAPTOP, A4, False), 2, ("someone_else_casts", 0), 60)
    assert h.place(A4) >= 400


def test_play_what_is_playing(house):
    """Playing the episode that's on already starts it over without asking."""
    h = house
    h.go(("play", LAPTOP, A1, False), 400, ("play", LAPTOP, A1, False), 40)
    assert h.den.pos > 380


def test_a_paused_vlc_claims_the_place(house):
    """A paused VLC on this PC keeps claiming the place back."""
    h = house
    h.go(("pick", LAPTOP, OWN_VLC), 1, ("play", LAPTOP, A1, False), 800,
         ("button", LAPTOP, "playpause"), 5, ("play", PHONE, A1, True), 200)
    assert h.den.state == "PLAYING" and h.place(A1) < 300


def test_a_tv_that_is_off_all_night(house):
    """A TV that's gone from the network makes everything wait, a little longer every hour."""
    h = house
    h.den.unreachable(1e9)
    h.clock.run(8 * 3600)
    h.go(("pick", LAPTOP, SERVER_VLC), 1, ("play", LAPTOP, A1, False), 30)
    assert h.vlc.state == "PLAYING"


def test_the_next_choice_fails_while_the_server_restarts(house):
    """What VLC here still plays is followed again, not forgotten."""
    h = house
    h.go(("pick", LAPTOP, OWN_VLC), 3, ("play", LAPTOP, A1, False), 60, ("restart",),
         ("play", LAPTOP, A3, False), 90)
    assert h.laptop.vlc.path == h.files[A1] and h.laptop.vlc.state == "PLAYING"
    assert abs(h.laptop.window.property("position") - h.laptop.vlc.pos) < 10
    assert h.place(A1) > 120


def test_a_jump_in_a_vlc_that_was_left_paused_before_a_restart(house):
    """Play goes on from there, not from where it was left."""
    h = house
    h.go(("pick", LAPTOP, SERVER_VLC), 3, ("play", LAPTOP, A4, False), 60, ("pick", LAPTOP, DEN), 5,
         ("restart",), 10, ("pick", LAPTOP, SERVER_VLC), 10, ("jump", LAPTOP, 0.8), 1,
         ("button", LAPTOP, "playpause"), 30)
    assert h.vlc.state == "PLAYING" and h.vlc.pos > 1000 and h.place(A4) > 1000


def test_continue_here_right_after_a_jump(house):
    """The place jumped to counts, also when the window hasn't seen it yet."""
    h = house
    h.go(("pick", LAPTOP, SERVER_VLC), 3, ("play", LAPTOP, A4, False), 60, ("jump", LAPTOP, 0.6), 0.3,
         ("pick", LAPTOP, DEN), 5, ("banner", PHONE, "continue"), 40)
    assert h.den.pos > 750


def test_play_in_a_vlc_that_was_stopped_by_hand(house):
    """Back at it, Play goes on from the newest place, not from where it was opened."""
    h = house
    h.go(("pick", LAPTOP, SERVER_VLC), 3, ("play", LAPTOP, A4, False), 60, ("pick", LAPTOP, DEN), 3,
         ("banner", LAPTOP, "continue"), 90, ("by_hand", SERVER_VLC, "stop"), 1,
         ("button", LAPTOP, "stop"), 5, ("pick", LAPTOP, SERVER_VLC), 0.3,
         ("button", LAPTOP, "playpause"), 40)
    assert h.vlc.path == h.files[A4] and h.vlc.pos > 130 and h.place(A4) > 130


def test_play_after_stop_and_a_restart(house):
    """What VLC was stopped at is remembered."""
    h = house
    h.go(("pick", LAPTOP, SERVER_VLC), 3, ("play", LAPTOP, A1, False), 100, ("jump", LAPTOP, 0.6), 30,
         ("button", LAPTOP, "stop"), 5, ("restart",), 15, ("button", LAPTOP, "playpause"), 40)
    assert h.vlc.path == h.files[A1] and h.vlc.pos > 780 and h.place(A1) > 780


@pytest.mark.parametrize("gone,goes_on", [(25, True), (900, False)])
def test_a_tv_that_goes_off_at_the_end(house, gone, goes_on):
    """The next episode doesn't start by itself when it's switched on much later."""
    h = house
    h.go(("play", LAPTOP, C2, False), 97, ("tv_drops_out", DEN, gone), gone + 60)
    assert (h.den.state == "PLAYING" and h.den.path == h.files[C3]) is goes_on
    assert h.saved(h.files[C2])["finished"]


def test_scrubbing_on_windows_keeps_the_episode(houses):       # noqa: F811
    """The desktop asks the TV what it plays while a converted episode restarts
    where it was scrubbed to, and Windows can't tell whose stream that is: it
    said "Another device started casting" and let go of its own episode."""
    for seed in range(12):
        h = houses(seed, bad_starts=0.0, stuck=0.0, on_windows=True)
        h.do(("play", LAPTOP, C1, True))
        for wait, share in ((15 + seed / 4, 0.5), (9 + seed / 4, 0.3), (12, 0.86)):
            h.do(("wait", wait))
            h.do(("jump", LAPTOP, share))
        h.do(("wait", 75))
        den = h.tvs["192.0.2.1"]
        assert den.path == h.files[C2], (seed, "\n".join(h.trace))    # and the next one follows
        assert h.computers[LAPTOP].status["now"]["path"] == h.files[C2]
        assert not h.broken, h.broken


# ── what plays keeps its title, and with it the Stop button ───────────────

def window_of(h, who):
    w = h.computers[who].window
    return w.hasMedia, w.fileName, w.playing


@pytest.mark.parametrize("screen", [SERVER_VLC, DEN])
def test_coming_back_to_the_screen_the_server_is_on(house, screen):
    """2026-12-27: one episode on the laptop's own VLC, stopped, then another on
    the server's from the desk. Back on the server's, the laptop's pick made
    every window say "Nothing playing", and Stop did nothing, while it played."""
    h = house
    h.go(("pick", DESK, screen), 3, ("pick", LAPTOP, OWN_VLC), 3, ("play", LAPTOP, A1, True), 120,
         ("button", LAPTOP, "stop"), 5, ("play", DESK, A3, True), 60, ("pick", LAPTOP, screen), 10)
    for who in (LAPTOP, DESK):
        assert window_of(h, who) == (True, "S01E03.mkv", True)
    playing = h.computers[LAPTOP].screen
    h.go(("button", LAPTOP, "playpause"), 5)
    assert playing.state == "PAUSED"
    h.go(("button", DESK, "playpause"), 5)
    assert playing.state == "PLAYING"
    assert h.do(("button", LAPTOP, "stop"))
    h.go(5)
    assert playing.state != "PLAYING" and playing.last[1] > 45
    assert h.place(A3) == pytest.approx(playing.last[1], abs=5)
    assert h.place(A1) == pytest.approx(120, abs=5)


def test_playing_again_in_vlc_itself_is_shown(house):
    """Stopped in VizGui, then Play in the VLC window: it's shown, and Stop works."""
    h = house
    h.go(("pick", DESK, SERVER_VLC), 3, ("play", DESK, A3, True), 60, ("button", DESK, "stop"), 10)
    assert window_of(h, DESK)[0] is False
    h.go(("by_hand", 2, "play"), 40)
    assert h.vlc.state == "PLAYING" and window_of(h, DESK) == (True, "S01E03.mkv", True)
    assert h.do(("button", DESK, "stop"))
    h.go(5)
    assert h.vlc.state != "PLAYING" and window_of(h, DESK)[0] is False


def test_after_a_restart_vlc_is_followed_by_name(house):
    h = house
    h.go(("pick", DESK, SERVER_VLC), 3, ("play", DESK, A3, True), 60, ("restart",), 40)
    assert h.vlc.state == "PLAYING" and window_of(h, DESK) == (True, "S01E03.mkv", True)


def test_stopped_after_only_being_seen_paused_since_a_restart(house):
    """2026-12-27, evening 279 with two people: Play began at 0:00, and that
    place was saved over the one it was stopped at."""
    h = house
    h.go(("pick", DESK, SERVER_VLC), 3, ("play", DESK, A3, True), 60, ("button", DESK, "playpause"), 5,
         ("restart",), 7, ("button", DESK, "stop"), 40)
    at = h.vlc.last[1]
    h.go(("button", LAPTOP, "playpause"), 10)
    assert h.vlc.state == "PLAYING" and h.vlc.pos == pytest.approx(at + 10, abs=5)
