"""The QML interface's Python side: titles, playback state, library shapes,
status feed and commands. No QML is loaded here (see test_qml_interface)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QApplication

from vizgui.qmlbridge import library as qlib
from vizgui.qmlbridge.app import AppState, tv_health
from vizgui.qmlbridge.backend import Backend, tone_of
from vizgui.qmlbridge.names import display_name
from vizgui.qmlbridge.playback import PlaybackModel, describe
from vizgui.qmlbridge.status import StatusFeed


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


# ── names ──────────────────────────────────────────────────────────────────

def test_release_filename_reads_as_show_and_episode():
    d = display_name("King.of.the.Hill.S05E05.1080p.WEBRip.x265-KONTRAST.mkv")
    assert (d["show"], d["episode"], d["episode_title"]) == ("King of the Hill", "S5 E5", "")
    assert d["line"] == "King of the Hill · S5 E5"


def test_episode_title_in_the_name_is_kept_and_capitalised():
    d = display_name("/media/tv/KOTH 5x08 bill of sales.avi")
    assert d["episode"] == "S5 E8"
    assert d["episode_title"] == "Bill Of Sales"


def test_movie_filename_reads_as_title_and_year():
    d = display_name("Alien.1979.Directors.Cut.1080p.BluRay.mkv")
    assert (d["show"], d["year"], d["episode"]) == ("Alien", 1979, "")
    assert d["line"] == "Alien (1979)"


def test_empty_name_is_empty():
    assert display_name("")["line"] == ""
    assert display_name(None)["line"] == ""


# ── playback state ─────────────────────────────────────────────────────────

STATUS = {
    "targets": [{"name": "Basement TV", "selectable": True},
                {"name": "VLC (this PC)", "selectable": False}],
    "target_index": 0, "tv": "TV On  ·  HDMI 2", "tv_keys": True, "volume": True,
    "auto_next": True,
    "now": {"title": "King.of.the.Hill.S05E05.1080p.mkv", "pos": 492, "dur": 1304,
            "state": "PLAYING", "live": False},
    "audio": {"tracks": [{"label": "English"}, {"label": "Commentary"}]},
    "subs": {"tracks": [{"i": 3, "lang": "eng"}]},
}


def test_describe_playing():
    d = describe(STATUS)
    assert d["hasMedia"] and d["playing"]
    assert d["showTitle"] == "King of the Hill" and d["episodeLabel"] == "S5 E5"
    assert d["statusTone"] == "ok" and d["statusText"] == "Playing on Basement TV"
    assert d["positionText"] == "8:12" and d["remainingText"] == "−13:32"
    assert d["progress"] == pytest.approx(492 / 1304)
    assert d["targets"][1] == {"name": "VLC (this PC)", "selectable": False, "note": "",
                               "hidden": False, "here": False, "watching": ""}
    assert [t["label"] for t in d["audioTracks"]] == ["English", "Commentary"]
    assert d["subtitleTracks"] == [{"index": 3, "label": "eng"}]


def test_describe_nothing_playing_has_no_filename_or_times():
    d = describe({})
    assert not d["hasMedia"]
    assert d["statusText"] == "Nothing playing" and d["positionText"] == ""
    assert d["targetIndex"] == -1 and d["targetName"] == ""


def test_describe_paused_and_failed_and_unreachable():
    paused = dict(STATUS, now=dict(STATUS["now"], state="PAUSED"))
    assert describe(paused)["statusText"] == "Paused"
    failed = dict(STATUS, now={}, playback_request={
        "state": "failed", "title": "Bill.of.Sales.S05E08.avi", "error": "the TV couldn't open this file"})
    d = describe(failed)
    assert d["statusTone"] == "error" and d["hasMedia"]
    assert d["statusText"] == "Playback stopped: the TV couldn't open this file"
    assert d["episodeLabel"] == "S5 E8"
    lost = dict(STATUS, receiver_unreachable=True)
    assert describe(lost)["statusTone"] == "warn"
    assert "last position 8:12" in describe(lost)["statusText"]


def test_describe_starting_mentions_target():
    starting = dict(STATUS, now={}, playback_request={"state": "starting", "title": "x.S01E02.mkv"})
    assert describe(starting)["statusText"] == "Starting on Basement TV…"
    compat = dict(starting, playback_request={"state": "accepted", "compatibility_mode": True})
    assert describe(compat)["statusText"] == "Trying 1080p for this TV…"


def test_single_audio_track_offers_no_menu():
    one = dict(STATUS, audio={"tracks": [{"label": "English"}]})
    assert describe(one)["audioTracks"] == []


def test_playback_model_sends_the_engine_commands():
    backend = FakeBackend()
    model = PlaybackModel(backend)
    backend._set_status(STATUS)
    assert model.showTitle == "King of the Hill" and model.targetName == "Basement TV"
    model.transport("playpause")
    model.transport("rm -rf")                      # not a transport action: ignored
    model.sendKey("ok")
    model.sendKey("format")                        # not a TV key: ignored
    model.selectTarget(1)
    model.setAutoNext(False)
    model.seekTo(0.5)
    model.selectAudio(1)
    model.selectSubtitle(-1)
    model.play("/media/tv/x.mkv", 30)
    assert backend.sent == [
        ("transport", {"action": "playpause"}),
        ("key", {"cmd": "ok"}),
        ("target", {"index": 1}),
        ("autonext", {"on": False}),
        ("jump", {"secs": 652}),
        ("audio", {"i": 1}),
        ("sub", {"i": None}),
        ("cast", {"path": "/media/tv/x.mkv", "resume": 30}),
    ]


def test_seek_without_a_duration_sends_nothing():
    backend = FakeBackend()
    PlaybackModel(backend).seekTo(0.5)
    assert backend.sent == []


# ── library shapes ─────────────────────────────────────────────────────────

def ep(n, title, finished=False, pos=0, dur=1300):
    return {"path": f"/tv/KotH/S05E{n:02d}.mkv", "label": f"S05E{n:02d}", "title": title,
            "season": 5, "episode": n, "pos": pos, "dur": dur, "finished": finished}


def test_show_card_points_at_next_episode():
    card = qlib.card({"key": "k", "kind": "show", "title": "King of the Hill", "year": 1997,
                      "seasons": 13, "next": ep(6, "Naked Ambition", pos=500)})
    assert card["path"] == "/tv/KotH/S05E06.mkv" and card["resume"] == 500
    assert card["subtitle"] == "S5 E6 · Naked Ambition"
    assert card["detail"] == "13 min left" and card["meta"] == "1997 · 13 seasons"
    assert card["art"] == "image://art/k"


def test_show_card_meta_and_sort_fields():
    card = qlib.card({"key": "k", "kind": "show", "title": "Archer", "seasons": 1,
                      "watched": 3, "total": 10, "added": 50, "last_ts": 70, "next": None})
    assert card["meta"] == "1 season · 3 of 10 watched"
    assert (card["added"], card["lastWatched"]) == (50, 70)
    done = qlib.card({"key": "k", "kind": "show", "title": "A", "seasons": 2, "watched": 4, "total": 4})
    assert done["meta"] == "2 seasons · Watched"


def test_finished_movie_starts_from_the_beginning():
    card = qlib.card({"key": "m", "kind": "movie", "title": "Alien", "year": 1979,
                      "path": "/m/Alien.mkv", "pos": 7000, "dur": 7000, "finished": True})
    assert card["resume"] == 0 and card["subtitle"] == "Movie · 1979"


def test_show_page_rows():
    page = qlib.show_page({"key": "k", "title": "KotH", "next": ep(2, "B", pos=60),
                           "seasons": [{"season": 5, "label": "Season 5", "watched": 1, "total": 2,
                                        "episodes": [ep(1, "A", finished=True, pos=1300), ep(2, "B", pos=60)]}]})
    rows = page["seasons"][0]["episodes"]
    assert rows[0]["state"] == "Watched" and rows[0]["resume"] == 0 and rows[0]["progress"] == 1.0
    assert rows[1]["state"] == "20 min left" and rows[1]["resume"] == 60
    assert page["nextLabel"] == "S5 E2 · B" and page["nextSeason"] == 5


def test_greeting_by_hour():
    assert qlib.greeting(8) == "Good morning."
    assert qlib.greeting(14) == "Good afternoon."
    assert qlib.greeting(21) == "Good evening." and qlib.greeting(2) == "Good evening."


class SyncProvider:
    def __init__(self, overview=None, show=None):
        self._overview, self._show = overview, show

    def overview(self, refresh=False):
        return self._overview

    def show(self, key):
        return self._show


def sync(fn, done):
    done(fn())


def test_library_model_loads_and_reports_problems():
    problems = []
    model = qlib.LibraryModel(SyncProvider(
        overview={"ok": True, "continue": [], "movies": [],
                  "shows": [{"key": "k", "kind": "show", "title": "KotH", "next": None}],
                  "errors": ["NAS · movies is offline"]}), run=sync)
    model.problem.connect(problems.append)
    model.reload()
    assert [s["title"] for s in model.shows] == ["KotH"]
    assert problems == ["NAS · movies is offline"] and not model.loading


def test_library_model_failure_keeps_old_data_and_says_why():
    model = qlib.LibraryModel(SyncProvider(overview={"ok": False, "error": "Server unavailable"}), run=sync)
    model.reload()
    assert model.error == "Server unavailable" and model.shows == []


# ── status feed ────────────────────────────────────────────────────────────

def test_status_feed_latest_problem_until_something_recovers():
    feed = StatusFeed(now=lambda: 0)
    toasts = []
    feed.toast.connect(lambda tone, text: toasts.append(text))
    feed.add("info", "Server restarted")
    assert feed.latest == {}
    feed.add("warn", "E8 has no English subtitles")
    assert feed.latest["text"] == "E8 has no English subtitles"
    feed.add("warn", "E8 has no English subtitles")          # repeat: not logged twice
    assert len(feed.events) == 2
    feed.add("ok", "Basement TV connected")
    assert feed.latest == {} and toasts == ["Basement TV connected"]
    assert feed.log_text().splitlines()[0].endswith("Server restarted")


def test_status_feed_health():
    feed = StatusFeed()
    assert feed.allGood
    feed.set_tv("off")
    assert not feed.allGood and feed.tvHealth == "off"
    feed.set_tv("none")
    feed.set_server(False)
    assert feed.serverHealth == "error" and not feed.allGood


def test_tv_health_and_message_tone():
    assert tv_health({}) == "none"
    assert tv_health({"tv_keys": True, "tv": "TV: unreachable"}) == "off"
    assert tv_health({"tv_keys": True, "tv": "TV On · HDMI 2"}) == "ok"
    assert tone_of("Cast receiver unreachable") == "warn"
    assert tone_of("Added Basement TV") == "info"


def test_glass_setting_persists(tmp_path):
    settings = QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat)
    state = AppState(settings)
    assert state.glass is True
    state.setGlass(False)
    assert AppState(QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat)).glass is False


# ── files and search ───────────────────────────────────────────────────────

def test_size_text_and_crumbs():
    from vizgui.qmlbridge.files import crumbs, size_text
    assert size_text(340 << 20) == "340 MB" and size_text(int(1.5 * (1 << 30))) == "1.5 GB"
    assert size_text(None) == "" and size_text(512) == "512 B"
    assert crumbs("TV/1p") == [{"label": "TV", "sub": "TV"}, {"label": "1p", "sub": "TV/1p"}]
    assert crumbs("") == []


def test_entry_rows_read_episodes_and_movies():
    from vizgui.qmlbridge.files import entry_row
    ep = entry_row({"name": "KOTH 5x08 bill of sales.avi", "path": "/x", "size": 1})
    assert ep["isEpisode"] and ep["match"] == "S5 E8 · Bill Of Sales"
    movie = entry_row({"name": "Alien.1979.1080p.mkv", "path": "/y"})
    assert not movie["isEpisode"] and movie["match"] == "Alien (1979)"
    folder = entry_row({"name": "Season 05", "dir": True, "rel": "TV/KotH/Season 05"})
    assert folder["dir"] and folder["match"] == ""


def test_files_model_keeps_the_newest_folder_only():
    from vizgui.qmlbridge.files import FilesModel
    pending = []
    backend = FakeBackend()
    backend.status = {"sources": [{"i": 0, "name": "media"}]}
    model = FilesModel(backend, object(), run=lambda fn, done: pending.append(done))
    model.open(0, "Slow")
    model.open(0, "Fast")
    pending[1]({"ok": True, "up": "", "entries": [{"name": "a.mkv", "path": "/a.mkv"}]})
    pending[0]({"ok": True, "up": "", "entries": [{"name": "stale.mkv", "path": "/s.mkv"}]})
    assert [e["name"] for e in model.entries] == ["a.mkv"] and model.folder == "Fast"


def test_files_model_reports_unreadable_folders():
    from vizgui.qmlbridge.files import FilesModel
    problems = []
    backend = FakeBackend()
    model = FilesModel(backend, object(), run=lambda fn, done: done({"ok": False, "error": "path outside source"}))
    model.problem.connect(problems.append)
    model.open(0, "../../etc")
    assert model.error == "path outside source" and model.entries == [] and problems


def test_1080p_buttons_follow_the_classic_conditions():
    base = dict(STATUS, playback_request={"id": "r1", "state": "playing",
                                          "compatibility_available": True})
    d = describe(base)
    assert d["canRetry1080"] and not d["canResetQuality"] and d["requestId"] == "r1"
    retried = dict(STATUS, playback_request={"id": "r1", "state": "playing", "compatibility_mode": "1080p",
                                             "compatibility_available": True, "compatibility_saved": True})
    d = describe(retried)
    assert not d["canRetry1080"] and d["canResetQuality"]
    assert d["resetQualityLabel"] == "Try original resolution next time"
    learned = dict(retried, playback_request=dict(retried["playback_request"], compatibility_learned=True))
    assert describe(learned)["resetQualityLabel"] == "Retry original resolution now"
    failed = dict(STATUS, playback_request={"id": "r1", "state": "failed", "compatibility_available": True})
    assert not describe(failed)["canRetry1080"]


def test_1080p_commands_carry_the_request_id():
    backend = FakeBackend()
    model = PlaybackModel(backend)
    model.retry1080()                                   # nothing to retry yet: nothing sent
    backend._set_status(dict(STATUS, playback_request={"id": "r9", "state": "playing",
                                                       "compatibility_available": True}))
    model.retry1080()
    assert backend.sent == [("compatibility_retry", {"request_id": "r9"})]


# ── settings ───────────────────────────────────────────────────────────────

LIVE = dict(STATUS, now={"title": "Office.Space.1999.2160p.mkv", "pos": 1107, "dur": 96,
                         "state": "PLAYING", "live": True, "source_dur": 5355})


def test_live_stream_uses_the_files_own_length():
    """A converted stream's receiver reports only its buffer (96 s), which
    showed −0:00 and a full bar; the file is 89 minutes long."""
    d = describe(LIVE)
    assert d["duration"] == 5355 and d["remainingText"] == "−1:10:48"
    assert d["progress"] == pytest.approx(1107 / 5355)
    direct = dict(STATUS, now=dict(STATUS["now"], source_dur=9999))
    assert describe(direct)["duration"] == 1304          # not live: the receiver's own length
    unknown = dict(STATUS, now=dict(STATUS["now"], dur=0, source_dur=600))
    assert describe(unknown)["duration"] == 600


def test_scrubbing_a_live_stream_jumps_to_an_absolute_time():
    backend = FakeBackend()
    model = PlaybackModel(backend)
    backend._set_status(LIVE)
    model.seekTo(0.5)
    assert backend.sent == [("jump", {"secs": 2677})]


def test_position_ticks_every_second_between_polls():
    now = [100.0]
    backend = FakeBackend()
    model = PlaybackModel(backend, clock=lambda: now[0])
    backend._set_status(LIVE)
    assert model.positionText == "18:27"
    now[0] += 1.2
    model.advance()
    assert model.positionText == "18:28" and model.remainingText == "−1:10:47"
    now[0] += 1.0
    model.advance()
    assert model.position == 1109
    backend._set_status(dict(LIVE, now=dict(LIVE["now"], pos=1110)))   # next poll wins
    assert model.position == 1110
    paused = dict(LIVE, now=dict(LIVE["now"], pos=1110, state="PAUSED"))
    backend._set_status(paused)
    now[0] += 5
    model.advance()
    assert model.position == 1110                                      # paused: no ticking


def test_ticking_stops_at_the_end():
    now = [0.0]
    backend = FakeBackend()
    model = PlaybackModel(backend, clock=lambda: now[0])
    backend._set_status(dict(STATUS, now=dict(STATUS["now"], pos=1300, dur=1304)))
    now[0] += 30
    model.advance()
    assert model.position == 1304 and model.remainingText == "−0:00"


def test_dominant_tint_picks_the_artworks_color():
    from PySide6.QtGui import QColor, QImage
    from vizgui.qmlbridge.library import dominant_tint
    image = QImage(40, 60, QImage.Format_RGB32)
    image.fill(QColor("#1d6b2a"))                       # mostly green poster...
    for y in range(10):
        for x in range(40):
            image.setPixel(x, y, QColor("#ffffff").rgb())   # ...with a white title band
    tint = QColor(dominant_tint(image))
    assert 100 < tint.hslHue() < 150 and abs(tint.lightnessF() - 0.40) < 0.02 and tint.hslSaturationF() <= 0.69
    grey = QImage(20, 20, QImage.Format_RGB32)
    grey.fill(QColor("#777777"))
    assert dominant_tint(grey, "#c2410c") == "#c2410c"
    assert dominant_tint(QImage(), "x") == "x"
    dark = QImage(24, 24, QImage.Format_RGB32)
    dark.fill(QColor("#050505"))
    for x in range(5):
        dark.setPixel(x, 0, QColor("#00ff00").rgb())        # a few neon pixels on black
    assert dominant_tint(dark, "default") == "default"


def test_open_show_gets_its_tint():
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtGui import QColor, QImage
    image = QImage(30, 30, QImage.Format_RGB32)
    image.fill(QColor("#1e40af"))
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QBuffer.WriteOnly)
    image.save(buffer, "PNG")
    provider = SyncProvider(show={"ok": True, "key": "k", "title": "Blue Show", "seasons": []})
    provider.art = lambda key: bytes(data)
    model = qlib.LibraryModel(provider, run=sync)
    model.openShow("k")
    assert 200 < QColor(model.currentShow["tint"]).hslHue() < 240


def test_movie_page_shapes():
    page = qlib.movie_page({"key": "m", "title": "Office Space", "year": 1999, "path": "/m/os.mkv",
                            "pos": 1107, "dur": 0, "finished": False, "size": 3670016000,
                            "media": {"duration": 5355, "codec": "h264", "width": 3840, "height": 2076,
                                      "audio": ["eng (5.1)"], "subtitles": 0}})
    assert page["chips"] == ["4K · H.264", "English 5.1", "3.4 GB"]
    assert page["length"] == "1 h 29 min" and page["resume"] == 1107
    done = qlib.movie_page({"key": "m", "title": "x", "pos": 5300, "finished": True, "media": {"duration": 5355}})
    assert done["state"] == "Watched" and done["resume"] == 0 and done["progress"] == 1.0
    nearly = qlib.movie_page({"key": "m", "title": "x", "pos": 5330, "media": {"duration": 5355}})
    assert nearly["resume"] == 0                         # under a minute left: start over


def test_audio_chip_drops_the_release_title():
    assert qlib.audio_chip("eng  ·  GalaxyRG - Office.Space.1999.2160p.WEBRip-GalaxyRG (5.1)") == "English 5.1"
    assert qlib.audio_chip("jpn (stereo)") == "Japanese stereo"
    assert qlib.audio_chip("Audio 1") == "Audio 1"
    assert qlib.audio_chip("") == "Audio"


def test_rename_saves_an_override_and_reloads_the_page():
    calls = []
    provider = SyncProvider(overview={"ok": True, "continue": [], "shows": [], "movies": []},
                            show={"ok": True, "key": "k", "title": "Koth", "members": ["/tv/KotH"],
                                  "custom": False, "seasons": []})
    provider.rename = lambda oids, title, year: calls.append((oids, title, year)) or {"ok": True}
    model = qlib.LibraryModel(provider, run=sync)
    messages = []
    model.renamed.connect(messages.append)
    model.openShow("k")
    assert model.currentShow["members"] == ["/tv/KotH"]
    model.rename("show", "k", "  King of the  Hill ", "1997")
    model.rename("show", "k", "", "")                   # back to the files' name
    assert calls == [(["/tv/KotH"], "King of the Hill", 1997), (["/tv/KotH"], None, None)]
    assert messages == ["Renamed to King of the Hill", "Back to the name from the files"]


def test_rename_failure_is_reported():
    provider = SyncProvider(show={"ok": True, "key": "k", "title": "x", "members": ["/a"], "seasons": []})
    provider.rename = lambda *a: {"ok": False, "error": "Enter this server's admin code to manage it"}
    model = qlib.LibraryModel(provider, run=sync)
    problems = []
    model.problem.connect(problems.append)
    model.openShow("k")
    model.rename("show", "k", "Y", "")
    assert problems == ["Couldn't rename: Enter this server's admin code to manage it"]


def test_recent_forget_and_clear():
    from vizgui.qmlbridge.recent import RecentModel, recent_row
    backend = FakeBackend()
    backend.history = lambda done: done([{"path": "/tv/a.S01E02.mkv", "title": "a.S01E02.mkv", "pos": 600, "dur": 1300}])
    model = RecentModel(backend)
    model.load()
    assert model.items[0]["title"] == "A · S1 E2" and model.items[0]["detail"] == "at 10:00 · 11:40 left"
    model.forget("/tv/a.S01E02.mkv")
    assert model.items == [] and backend.sent == [("forget", {"path": "/tv/a.S01E02.mkv"})]
    model.clearAll()
    assert backend.sent[-1] == ("clear", {})
    assert recent_row({"path": "/m/x.mkv"})["detail"] == ""


def test_interface_choice_is_saved(monkeypatch, tmp_path):
    from PySide6.QtCore import QSettings
    from vizgui import appearance
    store = QSettings(str(tmp_path / "a.ini"), QSettings.IniFormat)
    monkeypatch.setattr(appearance, "settings", lambda: store)
    assert appearance.interface() == "new"
    assert appearance.set_interface("classic") and appearance.interface() == "classic"
    appearance.set_interface("anything")
    assert appearance.interface() == "new"


def test_art_for_what_is_playing_matches_the_library_title():
    model = qlib.LibraryModel(SyncProvider(overview={"ok": True, "continue": [], "movies": [
        {"key": "m1", "kind": "movie", "title": "Office Space", "path": "/m/os.mkv"}],
        "shows": [{"key": "s1", "kind": "show", "title": "Family Guy", "next": None}]}), run=sync)
    model.reload()
    assert model.artFor("Family Guy") == "image://art/s1"
    assert model.artFor("family guy") == "image://art/s1"         # as read from a file name
    assert model.artFor("Office Space") == "image://art/m1"
    assert model.artFor("Unknown Show") == "" and model.artFor("") == ""


def test_library_cards_carry_their_source_and_sources_their_index():
    model = qlib.LibraryModel(SyncProvider(overview={"ok": True, "continue": [], "movies": [
        {"key": "m1", "kind": "movie", "title": "Office Space", "path": "/m/os.mkv", "src": 1}],
        "shows": [{"key": "s1", "kind": "show", "title": "Family Guy", "next": None}],
        "sources": [{"i": 0, "name": "This PC"}, {"i": 1, "name": "NAS"}]}), run=sync)
    model.reload()
    assert model.sources == [{"index": 0, "name": "This PC"}, {"index": 1, "name": "NAS"}]
    assert model.movies[0]["src"] == 1
    assert model.shows[0]["src"] == -1          # unknown source: only under "All sources"


def test_buttons_follow_what_the_target_can_do():
    airplay = describe({"capabilities": {"pause": False, "seek": False, "stop": True},
                        "now": {"title": "a.mp4", "pos": 5, "dur": 60, "state": "PLAYING"}})
    assert (airplay["canPause"], airplay["canSeek"], airplay["canStop"]) == (False, False, True)
    unknown = describe({"now": {"title": "a.mkv", "pos": 5, "dur": 60, "state": "PLAYING"}})
    assert unknown["canPause"] and unknown["canSeek"] and unknown["canStop"]
    live = describe({"now": {"title": "a.mkv", "pos": 5, "dur": 0, "state": "PLAYING", "live": True}})
    assert not live["canSeek"]                          # an endless stream
    assert describe(LIVE)["canSeek"]                    # a converted file: starts again there


def test_the_source_menu_choice_is_remembered_by_name(tmp_path):
    store = QSettings(str(tmp_path / "ui.ini"), QSettings.IniFormat)
    overview = {"ok": True, "continue": [], "movies": [],
                "shows": [{"key": "a", "kind": "show", "title": "Archer", "src": 0, "next": None},
                          {"key": "b", "kind": "show", "title": "Bluey", "src": 1, "next": None}],
                "sources": [{"i": 0, "name": "This PC"}, {"i": 1, "name": "NAS"}]}
    first = qlib.LibraryModel(SyncProvider(overview=overview), run=sync, store=store)
    first.reload()
    first.sourceFilter = 1
    assert [s["title"] for s in first.shows] == ["Bluey"]
    # Next start, and the NAS is now listed first: still the NAS.
    moved = dict(overview, sources=[{"i": 0, "name": "NAS"}, {"i": 1, "name": "This PC"}],
                 shows=[dict(overview["shows"][0], src=1), dict(overview["shows"][1], src=0)])
    second = qlib.LibraryModel(SyncProvider(overview=moved), run=sync, store=store)
    second.reload()
    assert second.sourceLabel == "NAS" and [s["title"] for s in second.shows] == ["Bluey"]
    second.sourceFilter = -1
    third = qlib.LibraryModel(SyncProvider(overview=moved), run=sync, store=store)
    third.reload()
    assert third.sourceFilter == -1 and len(third.shows) == 2


def test_text_size_and_update_notices_are_set_from_settings():
    from vizgui import appearance
    from vizgui.qmlbridge.settings import SCALES, SettingsModel
    appearance.save("system", "auto")
    appearance.set_update_check(True)
    model = SettingsModel(FakeBackend())
    assert model.scaleLabel == "System default" and not model.scaleNeedsRestart
    model.setScale([v for v, _ in SCALES].index("1.5"))
    assert appearance.load() == ("1.5", "auto")          # the display backend is kept
    assert model.scaleLabel.startswith("150%") and model.scaleNeedsRestart
    model.setScale(0)
    assert not model.scaleNeedsRestart
    model.setUpdateCheck(False)
    assert appearance.update_check_enabled() is False and model.updateCheck is False
    model.setUpdateCheck(True)
    assert appearance.update_check_enabled() is True


def test_phone_remote_turns_on_and_off_now(monkeypatch):
    from vizgui import config
    from vizgui.qmlbridge.settings import SettingsModel
    saved = []
    monkeypatch.setattr(config, "CFG", {"web": {"enabled": True, "port": 8950, "pin": "123456"}})
    monkeypatch.setattr(config, "save_config", lambda cfg: saved.append(cfg["web"]["enabled"]))

    class Server:
        httpd = object()
        def start(self): self.httpd = object(); calls.append("start")
        def stop(self): self.httpd = None; calls.append("stop")
    calls = []
    backend = FakeBackend()
    backend.mode = "standalone"
    backend.phone, backend.phone_error = Server(), "Phone remote off: port in use"
    model = SettingsModel(backend)
    model.setPhoneEnabled(False)
    assert calls == ["stop"] and saved == [False] and model.phoneEnabled is False
    assert config.CFG["web"]["pin"] == "123456"           # the rest of the config is kept
    model.setPhoneEnabled(True)
    assert calls == ["stop", "start"] and saved == [False, True] and backend.phone_error == ""
    # Connected: the server serves the phone page; nothing changes here.
    backend.mode = "connected"
    model.setPhoneEnabled(False)
    assert saved == [False, True]


def test_schema_serves_rows_by_section_and_applies_changes():
    from PySide6.QtCore import QObject, Signal
    from vizgui.qmlbridge.schema import Button, SchemaModel, Setting

    class Source(QObject):
        changed = Signal()
    source = Source()
    state = {"on": False, "size": 0, "advanced": False, "pressed": 0}
    settings = [
        Setting("a.toggle", "a", "A switch", "Turns it on", get=lambda: state["on"],
                set=lambda v: state.update(on=v)),
        Setting("a.choice", "a", "A choice", lambda: f"now {state['size']}", kind="choice",
                options=("Small", "Large"), get=lambda: state["size"], set=lambda v: state.update(size=v),
                buttons=(Button("Apply", lambda: state.update(pressed=state["pressed"] + 1),
                                when=lambda: state["size"] == 1),)),
        Setting("b.hidden", "b", "Advanced", when=lambda: state["advanced"]),
    ]
    model = SchemaModel(settings, watch=(source.changed,))
    layouts = []
    model.layoutChanged.connect(lambda: layouts.append(True))
    assert model.layout == {"a": ["a.toggle", "a.choice"]}
    assert model.rows["a.choice"]["valueLabel"] == "Small" and model.rows["a.choice"]["buttons"] == []
    model.setValue("a.toggle", 1)
    model.setValue("a.choice", 1)
    model.setValue("a.choice", 7)                 # out of range: ignored
    assert state["on"] is True and state["size"] == 1
    rows = model.rows
    assert rows["a.choice"]["detail"] == "now 1" and rows["a.choice"]["buttons"][0]["label"] == "Apply"
    model.press("a.choice", 0)
    assert state["pressed"] == 1 and layouts == []          # values changed, not the layout
    state["advanced"] = True
    source.changed.emit()
    assert model.layout["b"] == ["b.hidden"] and layouts == [True]
    with pytest.raises(ValueError):
        SchemaModel([settings[0], settings[0]])


def test_every_settings_row_reads_and_writes_through_its_model():
    from vizgui.qmlbridge import settings_rows
    from vizgui.qmlbridge.settings import SettingsModel

    class Playback(QObject):
        changed = Signal()
        autoNext = True
        def setAutoNext(self, on): self.autoNext = on
    playback = Playback()
    state = AppState(QSettings(os.path.join(os.environ["XDG_CONFIG_HOME"], "rows.ini"), QSettings.IniFormat))
    backend = FakeBackend()
    backend.mode = "standalone"
    settings = SettingsModel(backend)
    model = settings_rows.model(playback, state, settings)
    rows = model.rows
    assert set(model.layout) == {"server", "background", "playback", "appearance", "about"}
    assert rows["playback.autonext"]["value"] is True and rows["appearance.glass"]["kind"] == "toggle"
    model.setValue("playback.autonext", False)
    model.setValue("appearance.glass", False)
    assert playback.autoNext is False and state.glass is False
    backend_row = model.rows["appearance.backend"]
    assert backend_row["kind"] == "choice" and backend_row["buttons"] == []
    model.setValue("appearance.backend", 2)
    assert model.rows["appearance.backend"]["valueLabel"].startswith("X11")
    assert model.rows["appearance.backend"]["buttons"][0]["label"] == "Restart now"
    assert model.rows["appearance.textsize"]["buttons"] == []      # only the changed one asks
    model.setValue("appearance.backend", 0)


def test_a_text_setting_saves_only_what_passes_its_check():
    from vizgui.qmlbridge.schema import SchemaModel, Setting
    saved = []
    model = SchemaModel([Setting("x.port", "x", "Port", kind="text", get=lambda: "8950",
                                 set=saved.append, problem=lambda v: None if v.isdigit() else "A number")])
    model.setValue("x.port", "abc")
    assert saved == [] and model.rows["x.port"]["error"] == "A number"
    model.setValue("x.port", "9000")
    assert saved == ["9000"] and model.rows["x.port"]["error"] == ""


def test_files_doesnt_warn_when_a_source_is_removed_and_opens_one_that_exists():
    from vizgui.qmlbridge.files import FilesModel

    class Provider:
        def __init__(self):
            self.count = 2
            self.opened = []

        def browse(self, index, sub=""):
            self.opened.append((index, sub))
            if index >= self.count:
                return {"ok": False, "error": "no such source"}
            return {"ok": True, "up": None, "entries": [{"name": f"from {index}", "path": "/x", "rel": "x"}]}
    backend = FakeBackend()
    backend.status = {"sources": [{"i": 0, "name": "Videos"}, {"i": 1, "name": "NAS"}]}
    provider = Provider()
    model = FilesModel(backend, provider, run=sync)
    problems = []
    model.problem.connect(problems.append)
    model.open(1, "TV")
    provider.count = 1                                     # NAS removed in Settings…
    model.reload()                                         # …and Files reloads first
    assert problems == [] and model.error == ""
    backend.statusChanged.emit({"sources": [{"i": 0, "name": "Videos"}]})   # then the new list
    assert model.sourceIndex == 0 and model.folder == "" and provider.opened[-1] == (0, "")
    assert model.entries[0]["name"] == "from 0" and problems == []


def test_a_working_setup_change_clears_an_old_warning_in_the_status_card():
    feed = StatusFeed(now=lambda: 0)
    feed.add("warn", "no such source")
    assert feed.latest["text"] == "no such source"
    feed.add("ok", "Added Videos")
    assert feed.latest == {}


def test_library_model_checks_back_until_a_rescan_finishes():
    """Refresh library: a rescan that's still running is asked about again,
    so a removed show disappears without leaving the page."""
    old = {"key": "a", "kind": "show", "title": "King of the hill", "next": None}
    new = {"key": "b", "kind": "show", "title": "King of The Hill", "next": None}
    answers = [{"ok": True, "continue": [], "movies": [], "shows": [old, new], "scanning": True},
               {"ok": True, "continue": [], "movies": [], "shows": [new]}]

    class Provider(SyncProvider):
        def overview(self, refresh=False):
            return answers.pop(0)
    model = qlib.LibraryModel(Provider(), run=sync)
    model.refresh()
    assert len(model.shows) == 2 and model._rescan_poll.isActive()
    model._rescan_poll.timeout.emit()                   # the check-back
    assert [s["title"] for s in model.shows] == ["King of The Hill"]
    assert not model._rescan_poll.isActive()


def test_rescan_says_scanning_the_whole_time_without_flicker():
    """The Rescan button flipped between "Rescan" and "Scanning..." at every
    check-back, while one and the same scan was running."""
    busy = {"ok": True, "continue": [], "movies": [], "shows": [], "scanning": True}
    done = {"ok": True, "continue": [], "movies": [], "shows": [], "errors": ["NAS is offline"]}
    answers, asked, seen = [busy, busy, {"ok": False, "error": "gone"}, busy, done], [], []

    class Provider(SyncProvider):
        def overview(self, refresh=False):
            asked.append(refresh)
            return answers.pop(0)
        movie = SyncProvider.show
    model = qlib.LibraryModel(Provider(), run=sync)
    problems = []
    model.problem.connect(problems.append)
    model.changed.connect(lambda: seen.append((model.scanning, model.loading)))
    model.refresh()
    assert seen == [(True, True), (True, False)]            # from the click on
    model._rescan_poll.timeout.emit()                       # still running: nothing to redraw
    assert len(seen) == 2 and model._rescan_poll.isActive()
    model.catch_up()                                        # an unanswered one in between
    assert model.scanning and model._rescan_poll.isActive()  # doesn't end the checking
    model._rescan_poll.timeout.emit()
    assert len(seen) == 2
    model._rescan_poll.timeout.emit()
    assert seen[2:] == [(False, False)] and not model._rescan_poll.isActive()
    assert asked == [True, False, False, False, False] and problems == ["NAS is offline"]


def test_rescan_that_fails_can_be_pressed_again():
    model = qlib.LibraryModel(SyncProvider(overview={"ok": False, "error": "gone"}), run=sync)
    model.refresh()
    assert not model.scanning and not model.loading


def test_refresh_never_reports_done_beside_the_old_results(tmp_path):
    """A rescan that finishes while the answer is being put together: the
    answer either has the new results or says a scan is running."""
    from vizgui import library as L
    show = tmp_path / "TV" / "Old Show"
    show.mkdir(parents=True)
    for n in (1, 2):
        (show / f"Old.Show.S01E0{n}.mkv").write_bytes(b"x")
    jobs = []
    lib = L.Library(sources=lambda: [{"path": str(tmp_path)}], resolve=lambda s: s["path"],
                    load_history=dict, spawn=jobs.append)
    assert [s["title"] for s in lib.overview()["shows"]] == ["Old Show"]   # first scan: right away
    import shutil
    shutil.rmtree(show)
    real_status = lib.status

    def status_after_scan():
        # The background rescan runs to completion just as status is read.
        while jobs:
            jobs.pop()()
        return real_status()
    lib.status = status_after_scan
    result = lib.overview(refresh=True)
    assert result["shows"] == [] or result["scanning"] is True


# ── Settings rows are built once per refresh (getter counts) ──────────────

def _counted_settings(n, state):
    """n settings whose getters, details and button checks count their calls."""
    from vizgui.qmlbridge.schema import Button, Setting
    calls = {"get": 0, "detail": 0, "when": 0, "button": 0}

    def counted(kind, value):
        def fn():
            calls[kind] += 1
            return value() if callable(value) else value
        return fn
    settings = [Setting(f"s.{i}", "s", f"Row {i}", counted("detail", lambda i=i: f"detail {i}"),
                        get=counted("get", lambda i=i: state.get(i, False)),
                        set=lambda v, i=i: state.__setitem__(i, v),
                        when=counted("when", True),
                        buttons=(Button("Go", lambda: None, when=counted("button", True)),))
                for i in range(n)]
    return settings, calls


def test_settings_rows_are_built_once_however_often_theyre_read():
    from PySide6.QtCore import QObject, Signal
    from vizgui.qmlbridge.schema import SchemaModel

    class Source(QObject):
        changed = Signal()
    source, state = Source(), {}
    settings, calls = _counted_settings(14, state)
    model = SchemaModel(settings, watch=(source.changed,))
    assert calls == {"get": 14, "detail": 14, "when": 14, "button": 14}
    for _ in range(50):
        for i in range(14):
            assert model.rows[f"s.{i}"]["title"] == f"Row {i}"
    assert calls == {"get": 14, "detail": 14, "when": 14, "button": 14}   # reads are free


def test_a_watched_signal_that_changes_nothing_redraws_nothing():
    from PySide6.QtCore import QObject, Signal
    from vizgui.qmlbridge.schema import SchemaModel

    class Source(QObject):
        changed = Signal()
    source, state = Source(), {}
    settings, calls = _counted_settings(14, state)
    model = SchemaModel(settings, watch=(source.changed,))
    emitted, layouts = [], []
    model.changed.connect(lambda: emitted.append(1))
    model.layoutChanged.connect(lambda: layouts.append(1))
    for _ in range(10):                           # e.g. ten TV status updates
        source.changed.emit()
    assert emitted == [] and layouts == []
    assert calls["get"] == 14 + 10 * 14           # one pass per signal, not one per row read
    state[3] = True                               # something a row shows changes...
    source.changed.emit()
    assert emitted == [1] and model.rows["s.3"]["value"] is True and layouts == []
    model.setValue("s.5", True)                   # ...or the user changes one
    assert emitted == [1, 1] and model.rows["s.5"]["value"] is True


def test_smartcast_status_tells_a_refused_key_from_a_silent_tv(monkeypatch):
    import urllib.error
    from vizgui import smartcast

    def answer(result):
        def req(tv, method, path, body=None):
            if isinstance(result, Exception):
                raise result
            return result
        return req
    cases = [
        (urllib.error.HTTPError("https://tv", 403, "Forbidden", {}, None), "auth"),
        (urllib.error.URLError("timed out"), "unreachable"),
        (ConnectionRefusedError(), "unreachable"),
        ({"STATUS": {"RESULT": "INVALID_AUTH_TOKEN"}}, "auth"),
        ({"STATUS": {"RESULT": "SUCCESS"}, "ITEMS": []}, "other"),     # odd answer
    ]
    for result, reason in cases:
        monkeypatch.setattr(smartcast, "_req", answer(result))
        assert smartcast.sc_status({"smartcast_host": "tv"})["reason"] == reason


def test_tv_chip_says_why_it_has_a_problem():
    from vizgui.qmlbridge.app import tv_health
    from vizgui.qmlbridge.status import StatusFeed
    assert tv_health({"tv_keys": True, "tv": "TV: not answering", "tv_problem": True}) == "off"
    assert tv_health({"tv_keys": True, "tv": "TV on · HDMI 2", "tv_problem": False}) == "ok"
    assert tv_health({"tv_keys": False, "tv": ""}) == "none"
    model = StatusFeed()
    model.set_tv("off", "TV: remote keys need pairing again")
    assert model.tvHealth == "off" and model.tvDetail == "TV: remote keys need pairing again"
    model.set_tv("ok")
    assert model.tvDetail == ""


def test_each_computer_pairs_with_the_tv_under_its_own_id(monkeypatch):
    """A SmartCast TV keeps one key per device id: a shared "vizgui" let
    pairing on one computer cancel another's key."""
    from vizgui import smartcast
    assert smartcast.pairing_identity("cachyos") == ("vizgui-cachyos", "VizGui on cachyos")
    assert smartcast.pairing_identity("WinTest.lan") == ("vizgui-wintest", "VizGui on WinTest")
    assert smartcast.pairing_identity("Jo's PC!") == ("vizgui-jo-s-pc", "VizGui on Jo's PC!")
    assert smartcast.pairing_identity("") == ("vizgui", "VizGui")
    sent = []
    monkeypatch.setattr(smartcast, "_sc_put", lambda ip, port, path, body: sent.append(body) or {
        "ITEM": {"PAIRING_REQ_TOKEN": 7, "CHALLENGE_TYPE": 1, "AUTH_TOKEN": "key"}})
    monkeypatch.setattr(smartcast.socket, "gethostname", lambda: "wintest")
    token, challenge = smartcast.sc_pair_start("192.0.2.21")
    assert smartcast.sc_pair_finish("192.0.2.21", "7345", token, "1234", challenge) == "key"
    assert sent[0]["DEVICE_ID"] == sent[1]["DEVICE_ID"] == "vizgui-wintest"
    assert sent[0]["DEVICE_NAME"] == "VizGui on wintest"


# ── the latest choice counts on the desktop too ────────────────────────────

def test_only_the_last_file_asked_for_plays_or_offers_its_place():
    backend = FakeBackend()
    answers = []
    backend.history = answers.append
    model = PlaybackModel(backend)
    offers = []
    model.resumeOffer.connect(lambda path, pos, name: offers.append(path))
    model.requestPlay("/a.mkv")
    model.requestPlay("/b.mkv")
    answers[1]([])
    answers[0]([{"path": "/a.mkv", "pos": 500}])             # A's place comes last
    assert backend.sent == [("cast", {"path": "/b.mkv", "resume": 0})] and offers == []
    model.requestPlay("/c.mkv")
    model.transport("playpause")                             # pausing isn't a new choice
    model.transport("stop")
    answers[2]([])
    assert [k for k, _ in backend.sent] == ["cast", "transport", "transport"]


def test_an_older_library_load_never_undoes_a_newer_one():
    jobs = []
    titles = iter(["Old name", "New name"])

    class Provider:
        def overview(self, refresh=False):
            return {"ok": True, "continue": [], "movies": [], "shows": [
                {"key": "k", "kind": "show", "title": next(titles), "next": None}]}
    model = qlib.LibraryModel(Provider(), run=lambda fn, done: jobs.append((fn(), done)))
    model.reload()
    model.reload()                                           # after a rename
    for result, done in reversed(jobs):
        done(result)
    assert [s["title"] for s in model.shows] == ["New name"] and not model.loading
