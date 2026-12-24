"""Banners in the QML window (update + restart choice, interrupted playback,
missing tools, reset history) and the resume offer. Fakes only."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from vizgui.qmlbridge.backend import Backend
from vizgui.qmlbridge.notices import NoticesModel
from vizgui.qmlbridge.playback import PlaybackModel


@pytest.fixture(autouse=True)
def qapp():
    return QApplication.instance() or QApplication([])


def sync(fn, done):
    done(fn())


class FakeBackend(Backend):
    def __init__(self, mode="connected", history=()):
        super().__init__()
        self.mode = mode
        self.sent = []
        self._history = list(history)

    def start(self):
        pass

    def command(self, kind, **payload):
        self.sent.append((kind, payload))

    def provider(self):
        return None

    def history(self, done):
        done(self._history)


class Updates:
    def __init__(self, can=True, result=None):
        self.can, self.result, self.applied = can, result or {"ok": True, "changed": True}, 0

    def latest(self):
        return {"version": "0.8.0", "url": "https://example.invalid/releases"}

    def can_update_itself(self):
        return self.can

    def how_to_update(self):
        return "Download the new installer."

    def apply_update(self):
        self.applied += 1
        return dict(self.result)

    def restart_server_if_idle(self):
        return ""


class Appearance:
    def __init__(self):
        self.dismissed = ""

    def update_check_enabled(self):
        return True

    def dismissed_update(self):
        return self.dismissed

    def dismiss_update(self, version):
        self.dismissed = version


def model(backend=None, updates=None, **kw):
    backend = backend or FakeBackend()
    playback = PlaybackModel(backend)
    appearance = Appearance()
    m = NoticesModel(backend, playback, run=sync, updates=updates or Updates(),
                     appearance=appearance, open_url=lambda url: None, **kw)
    return m, backend, playback, appearance


def ids(m, bid):
    banner = next(b for b in m.banners if b["id"] == bid)
    return banner, [a["id"] for a in banner["actions"]]


def test_update_then_restart_now_or_later():
    updates = Updates()
    m, _, _, _ = model(updates=updates)
    restarts = []
    m.restartRequested.connect(lambda: restarts.append(1))
    m.check_update()
    banner, actions = ids(m, "update")
    assert banner["title"] == "VizGui 0.8.0 is available" and actions == ["update", "notes", "skip"]
    m.act("update", "update")
    banner, actions = ids(m, "update")
    assert updates.applied == 1 and banner["title"] == "Updated to VizGui 0.8.0"
    assert "needs to restart" in banner["body"] and actions == ["restart", "later"]
    m.act("update", "later")
    assert m.banners == [] and restarts == []          # later: nothing restarts now
    m._set(m._restart_banner())
    m.act("update", "restart")
    assert restarts == [1]


def test_restart_while_playing_here_asks_first():
    backend = FakeBackend(mode="standalone")
    m, _, playback, _ = model(backend=backend)
    m._update = {"version": "0.8.0", "url": ""}
    backend._set_status({"now": {"title": "x.S01E01.mkv", "pos": 5, "dur": 100, "state": "PLAYING"}})
    restarts = []
    m.restartRequested.connect(lambda: restarts.append(1))
    m._set(m._restart_banner())
    assert "stops what's playing" in ids(m, "update")[0]["body"]
    m.act("update", "restart")
    banner, actions = ids(m, "update")
    assert restarts == [] and actions == ["restart_confirmed", "later"]
    m.act("update", "restart_confirmed")
    assert restarts == [1]


def test_installer_builds_say_how_and_skip_remembers():
    m, _, _, appearance = model(updates=Updates(can=False))
    m.check_update()
    banner, actions = ids(m, "update")
    assert "Download the new installer." in banner["body"] and actions == ["notes", "skip"]
    m.act("update", "skip")
    assert appearance.dismissed == "0.8.0" and m.banners == []
    m.check_update()                                   # skipped version: no banner
    assert m.banners == []


def test_failed_update_offers_try_again():
    m, _, _, _ = model(updates=Updates(result={"ok": False, "message": "git pull failed"}))
    m.check_update()
    m.act("update", "update")
    banner, actions = ids(m, "update")
    assert banner["tone"] == "error" and banner["body"] == "git pull failed" and actions[0] == "update"


def test_interrupted_playback_offer_once():
    backend = FakeBackend()
    m, _, _, _ = model(backend=backend)
    status = {"interrupted": {"id": "c1", "pos": 1390, "title": "King.of.the.Hill.S05E05.mkv"},
              "target_index": 0, "server": {"id": "s"}}
    backend._set_status(status)
    banner, actions = ids(m, "interrupted")
    assert banner["body"] == "Resume King of the Hill · S5 E5 from 23:10?" and actions == ["resume", "not_now"]
    m.act("interrupted", "not_now")
    assert backend.sent == [("dismiss_interrupted", {"id": "c1", "target_index": 0})]
    backend._set_status(status)                        # same checkpoint again: not offered again
    assert m.banners == []
    backend._set_status(dict(status, interrupted={"id": "c2", "pos": 60, "title": "Other.S01E01.mkv"}))
    m.act("interrupted", "resume")
    assert backend.sent[-1] == ("resume_interrupted", {"id": "c2", "target_index": 0})


def test_missing_tools_and_reset_history_standalone(monkeypatch):
    from vizgui import config
    monkeypatch.setattr(config, "CFG", {})
    health = type("H", (), {"missing": staticmethod(lambda cfg: [("ffmpeg", "converts video")]),
                            "report": staticmethod(lambda miss: "Install ffmpeg: sudo pacman -S ffmpeg")})
    history = type("Hist", (), {"on_damaged": None, "take_damaged": staticmethod(lambda: ["/x/history.json.damaged"])})
    m, _, _, _ = model(backend=FakeBackend(mode="standalone"), health=health, history_module=history)
    m.start()
    assert [b["id"] for b in m.banners] == ["tools", "history"]
    m.act("tools", "tools_help")
    assert ids(m, "tools")[0]["body"] == "Install ffmpeg: sudo pacman -S ffmpeg"
    assert "history.json.damaged" in ids(m, "history")[0]["body"]
    assert history.on_damaged == m.history_damaged     # later damage shows too
    m.act("history", "dismiss")
    assert [b["id"] for b in m.banners] == ["tools"]


def test_resume_offer_or_direct_play():
    backend = FakeBackend(history=[{"path": "/tv/a.S01E01.mkv", "pos": 492},
                                   {"path": "/tv/b.mkv", "pos": 900, "finished": True}])
    playback = PlaybackModel(backend)
    offers, started = [], []
    playback.resumeOffer.connect(lambda p, pos, name: offers.append((p, pos, name)))
    playback.playStarted.connect(lambda: started.append(1))
    playback.requestPlay("/tv/a.S01E01.mkv")
    assert offers == [("/tv/a.S01E01.mkv", 492, "A · S1 E1")] and backend.sent == []
    playback.requestPlay("/tv/b.mkv")                  # finished: plays from the start
    playback.requestPlay("/tv/new.mkv")
    assert backend.sent == [("cast", {"path": "/tv/b.mkv", "resume": 0}),
                            ("cast", {"path": "/tv/new.mkv", "resume": 0})] and started == [1, 1]


def test_chapters_jump():
    backend = FakeBackend()
    playback = PlaybackModel(backend)
    backend._set_status({"now": {"title": "x.mkv", "pos": 1, "dur": 100, "state": "PLAYING"},
                         "chapters": [{"start": 0, "title": "Opening"}, {"start": 754, "title": "Act 2"}]})
    assert [c["label"] for c in playback.chapters] == ["0:00  Opening", "12:34  Act 2"]
    playback.jumpTo(754)
    assert backend.sent == [("jump", {"secs": 754})]


# ── continue on the newly picked target ───────────────────────────────────

TARGETS = [{"name": "VLC on cachyos"}, {"name": "Basement Display (Cast)"}]
EP4 = "/tank/media/TV/Dexter/Dexter (2006) - S01E04 - Let's Give the Boy a Hand.mkv"


def status(index, title="", path="", pos=0, state=""):
    return {"ok": True, "target_index": index, "targets": TARGETS,
            "now": {"title": title, "path": path, "pos": pos, "state": state}}


def test_switching_target_while_playing_offers_to_continue_there():
    m, backend, _, _ = model()
    backend.statusChanged.emit(status(0, "Dexter (2006) - S01E04.mkv", EP4, 815, "PLAYING"))
    backend.statusChanged.emit(status(0, "Dexter (2006) - S01E04.mkv", EP4, 820, "PLAYING"))
    backend.statusChanged.emit(status(1))                              # the TV picked
    banner, actions = ids(m, "handoff")
    assert banner["title"].endswith("on Basement Display (Cast)?") and "Dexter" in banner["title"]
    assert banner["body"] == "From 13:40, where it was on VLC on cachyos."
    assert actions == ["continue", "dismiss"]
    m.act("handoff", "continue")
    assert backend.sent[-1] == ("cast", {"path": EP4, "resume": 820, "move_from": 0})
    assert not any(b["id"] == "handoff" for b in m.banners)


def test_no_offer_without_playback_and_it_goes_when_something_plays():
    m, backend, _, _ = model()
    backend.statusChanged.emit(status(0))                              # nothing playing
    backend.statusChanged.emit(status(1))
    assert not any(b["id"] == "handoff" for b in m.banners)
    backend.statusChanged.emit(status(1, "a.mkv", "/m/a.mkv", 30, "PAUSED"))
    backend.statusChanged.emit(status(0))
    assert any(b["id"] == "handoff" for b in m.banners)
    backend.statusChanged.emit(status(0, "b.mkv", "/m/b.mkv", 5, "PLAYING"))   # played something else
    assert not any(b["id"] == "handoff" for b in m.banners)


def test_not_now_and_switching_again_drop_the_offer():
    m, backend, _, _ = model()
    backend.statusChanged.emit(status(0, "a.mkv", "/m/a.mkv", 100, "PLAYING"))
    backend.statusChanged.emit(status(1))
    m.act("handoff", "dismiss")
    assert not any(b["id"] == "handoff" for b in m.banners) and m._handoff is None
    backend.statusChanged.emit(status(1))
    assert not any(b["id"] == "handoff" for b in m.banners)            # not offered again
    backend.statusChanged.emit(status(1, "a.mkv", "/m/a.mkv", 100, "PLAYING"))
    backend.statusChanged.emit(status(0))
    assert ids(m, "handoff")[0]["title"].endswith("on VLC on cachyos?")
    backend.statusChanged.emit(status(1))     # switched away again, nothing played on 0
    assert not any(b["id"] == "handoff" for b in m.banners)


def test_server_and_local_status_carry_the_playing_path():
    from vizgui import engine as E
    e = E.Engine(run_async=E.run_sync)
    e._now_path, e.now_title = "/m/a.mkv", "a.mkv"
    from unittest import mock
    with mock.patch.object(E.config, "CFG", {"targets": []}):
        assert e.web_status()["now"]["path"] == "/m/a.mkv"
