"""Media keys (MPRIS): what the player reports and what its methods do.
No bus here; the adaptors are called directly."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

pytest.importorskip("PySide6.QtDBus")

from vizgui.qmlbridge import mpris as M
from vizgui.qmlbridge.backend import Backend
from vizgui.qmlbridge.playback import PlaybackModel


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


class FakeBackend(Backend):
    mode = "connected"

    def __init__(self):
        super().__init__()
        self.sent = []

    def start(self):
        pass

    def command(self, kind, **payload):
        self.sent.append((kind, payload))

    def provider(self):
        return None


PLAYING = {"targets": [{"name": "Basement TV"}], "target_index": 0,
           "now": {"title": "King.of.the.Hill.S05E05.1080p.mkv", "pos": 492, "dur": 1304,
                   "state": "PLAYING"}}


@pytest.fixture
def player():
    backend = FakeBackend()
    playback = PlaybackModel(backend)
    raised = []
    m = M.Mpris(playback, lambda: raised.append(1))
    return m, backend, playback, raised


def test_nothing_playing_is_stopped_and_ignores_keys(player):
    m, backend, _, _ = player
    assert m.player.PlaybackStatus == "Stopped"
    assert m.player.Metadata["mpris:trackid"].path() == M.NO_TRACK
    for key in ("PlayPause", "Play", "Pause", "Stop", "Next", "Previous"):
        getattr(m.player, key)()
    assert backend.sent == [] and not m.player.CanSeek


def test_playing_reports_the_show_and_episode(player):
    m, backend, _, _ = player
    backend._set_status(PLAYING)
    p = m.player
    assert p.PlaybackStatus == "Playing" and p.Position == 492 * M.US
    meta = p.Metadata
    assert meta["xesam:title"] == "S5 E5" and meta["xesam:album"] == "King of the Hill"
    assert meta["xesam:artist"] == ["King of the Hill"] and meta["mpris:length"] == 1304 * M.US
    assert meta["mpris:trackid"].path().startswith("/org/vizgui/track/")


def test_keys_send_the_engine_commands(player):
    m, backend, _, raised = player
    backend._set_status(PLAYING)
    p = m.player
    p.Play()                                   # already playing: nothing
    p.PlayPause(); p.Pause(); p.Next(); p.Previous(); p.Stop()
    p.Seek(30 * M.US)
    from PySide6.QtDBus import QDBusObjectPath
    p.SetPosition(QDBusObjectPath(M.track_path(backend and m._playback)), 600 * M.US)
    p.SetPosition(QDBusObjectPath("/org/vizgui/track/stale"), 10 * M.US)   # wrong track: ignored
    m.root.Raise()
    assert backend.sent == [("transport", {"action": "playpause"}), ("transport", {"action": "playpause"}),
                            ("transport", {"action": "next"}), ("transport", {"action": "prev"}),
                            ("transport", {"action": "stop"}), ("jump", {"secs": 522}),
                            ("jump", {"secs": 600})]
    assert raised == [1]


def test_paused_play_resumes(player):
    m, backend, _, _ = player
    backend._set_status(dict(PLAYING, now=dict(PLAYING["now"], state="PAUSED")))
    assert m.player.PlaybackStatus == "Paused"
    m.player.Play()
    assert backend.sent == [("transport", {"action": "playpause"})]


def test_not_registered_sends_no_signals(player):
    m, backend, _, _ = player
    backend._set_status(PLAYING)                # _changed runs; must not touch a bus
    assert m.registered is False


def test_tests_never_register_on_the_desktop_bus():
    assert os.environ.get("VIZGUI_NO_MPRIS") == "1"
