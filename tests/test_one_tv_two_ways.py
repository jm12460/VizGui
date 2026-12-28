"""One TV that's in the list twice, as Cast and as AirPlay, is one screen: who
gets to it, whether it's in use, and what's stopped before something starts.
Fake players; no real TV."""
import json

import pytest

from vizgui import access, config, history
from vizgui.playback.airplay_target import AirPlayTarget
from vizgui.qmlbridge import watching
from vizgui.qmlbridge.setup import target_row
from test_access import home  # noqa: F401
from test_changed_meanwhile import Alone
from test_qml_setup import qapp, standalone  # noqa: F401
from test_screens import BED, DEN, VLC, Server, Tv, episodes, place  # noqa: F401

AIR = {"type": "airplay", "name": "Den AirPlay", "addr": DEN["addr"], "identifier": "AA:BB", "airplay_credentials": "x"}
HERS, HIS = "main", "b0b"


class AirTv(Tv):
    name = "AirPlay"
    capabilities = AirPlayTarget.capabilities
    refuses = AirPlayTarget.refuses

    def configure(self, target):
        self.device = dict(target)


class Both(Server):
    """The Den TV is target 0 by Cast and 3 by AirPlay."""
    def __init__(self):
        config.CFG["targets"] = [DEN, BED, VLC, AIR]
        super().__init__()
        self.screens.targets_updated(config.CFG["targets"], [0, 1, 2, 3])

    def _engine(self, screens):
        e = super()._engine(screens)
        e.targets["airplay"] = AirTv(self.said)
        return e

    def air(self):
        return self.screens.on(3).targets["airplay"]


@pytest.fixture
def both(episodes):  # noqa: F811
    """Ann watches the first episode there, by Cast."""
    s = Both()
    s.play(0, episodes[0]); s.tv(0).plays(episodes[0], 300); s.poll()
    s.do("target", index=3, who=HIS)
    s.said.clear()
    return s


def test_the_other_way_is_in_use_too(both, episodes):  # noqa: F811
    answer = both.do("cast", path=episodes[1], who=HIS)
    assert answer["reason"] == "in_use" and answer["screen"]["who"] == HERS and answer["screen"]["i"] == 3
    assert not both.told("start") and not both.told("stop") and both.screens.on(0)._now_path == episodes[0]


def test_taking_over_stops_that_first_and_saves_the_place(both, episodes):  # noqa: F811
    assert both.do("cast", path=episodes[1], who=HIS, take_over=True)["ok"]
    did = [(who, what) for who, what, *_ in both.said if what in ("stop", "start")]
    assert did == [("Den TV", "stop"), ("Den AirPlay", "start")]
    assert place(episodes[0]) == 300 and both.status(HERS)["taken"]["by"] == HIS
    both.poll()
    assert both.screens.on(0)._now_path is None and both.screens.on(3)._now_path == episodes[1]
    assert len(both.told("start")) == 1                  # (and no next episode of hers)


def test_dont_let_others_take_over_counts_there_too(both, episodes):  # noqa: F811
    both.do("profile_edit", id=HERS, no_takeover=True)
    answer = both.do("cast", path=episodes[1], who=HIS, take_over=True)
    assert answer["reason"] == "in_use" and answer["screen"]["protected"] and not both.told("stop")


def test_and_the_other_way_round(both, episodes):  # noqa: F811
    both.do("cast", path=episodes[1], who=HIS, take_over=True)
    both.air().plays(episodes[1], 90); both.poll(); both.said.clear()
    assert both.do("cast", path=episodes[2])["reason"] == "in_use"
    assert both.do("cast", path=episodes[2], take_over=True)["ok"]
    assert [w[:2] for w in both.said if w[1] in ("stop", "start")] == [("Den AirPlay", "stop"), ("Den TV", "start")]
    assert place(episodes[1], HIS) == 90


def test_ones_own_doesnt_ask_but_is_stopped_first(both, episodes):  # noqa: F811
    both.do("target", index=3)
    assert both.do("cast", path=episodes[1])["ok"] and place(episodes[0]) == 300
    assert [w[:2] for w in both.said if w[1] in ("stop", "start")] == [("Den TV", "stop"), ("Den AirPlay", "start")]


def test_what_airplay_cant_play_stops_nothing(both, episodes):  # noqa: F811
    answer = both.do("cast", path=episodes[1], resume=60, who=HIS, take_over=True)
    assert not answer["ok"] and "AirPlay" in answer["error"] and not both.told("stop")
    assert both.screens.on(0)._now_path == episodes[0] and both.screens.on(0).places.who == HERS


def test_a_start_by_the_other_way_is_ended(episodes):  # noqa: F811
    s = Both()
    s.do("target", index=0); s.do("cast", settle=False, path=episodes[0])
    cast = s.screens.on(0)
    s.do("target", settle=False, index=3); s.do("cast", settle=False, path=episodes[1])
    s.settle(s.screens.on(3)); s.settle(); s.poll()
    assert cast._now_path is None and not cast._casting and s.screens.on(3)._now_path == episodes[1]


def test_a_tv_that_doesnt_answer_doesnt_hold_it_up(both, episodes, monkeypatch):  # noqa: F811
    def gone():
        raise OSError("i/o timeout")
    monkeypatch.setattr(both.tv(0), "stop", gone)
    assert both.do("cast", path=episodes[1], who=HIS, take_over=True)["ok"] and both.told("start")


def test_the_app_without_a_server(episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, BED, VLC, AIR]
    s = Alone()
    s.play(0, episodes[0]); s.cast.plays(episodes[0], 300); s.poll()
    s.do("target", index=3); s.said.clear()
    s.do("cast", path=episodes[1])
    assert [w[1] for w in s.said if w[1] in ("stop_left", "start")] == ["stop_left", "start"]


# ── who gets to it ────────────────────────────────────────────────────────

@pytest.mark.parametrize("cast,air,both_for", [
    (None, None, None), (HERS, None, [HERS]), (None, HIS, [HIS]), ("main b0b", HIS, [HIS]),
    ("everyone", HERS, [HERS]), (HERS, HIS, [HERS])])
def test_the_stricter_one_counts(episodes, cast, air, both_for):  # noqa: F811
    config.CFG["targets"] = targets = [dict(DEN, **({"people": cast} if cast else {})),
                                       dict(AIR, **({"people": air} if air else {})), BED]
    assert [access.people(t) for t in targets] == [both_for, both_for, None]


def test_its_one_setting(episodes):  # noqa: F811
    config.CFG["targets"] = [DEN, BED, AIR]
    access.set_people(2, [HIS])
    assert [t.get("people") for t in config.CFG["targets"]] == [HIS, None, HIS]
    access.set_people(0, access.EVERYONE)
    assert [access.people(t) for t in config.CFG["targets"]] == [None] * 3


def test_a_private_tv_isnt_open_by_airplay(home, episodes):  # noqa: F811
    config.CFG["targets"] = [dict(DEN, people=HERS), BED, dict(VLC, people="everyone"), AIR]
    assert not home.ask("bob", "target", index=3)["ok"] and "Den" not in json.dumps(home.ask("bob"))
    assert access.hides({"addr": DEN["addr"]}, HIS) and not access.hides({"addr": BED["addr"]}, HIS)


# ── what the window says ──────────────────────────────────────────────────

def test_it_says_who_watches_there_and_doesnt_call_it_free(both):
    status = both.status(HIS)
    assert watching.on(status, 0) is watching.on(status, 3) is not None and watching.on(status, 1) is None
    model = watching.InUseModel.__new__(watching.InUseModel)
    screen = {**status["screens"][0], "i": 3, "also": [0]}
    model._asked, model._backend = {"screen": screen, "nowhere": False}, type("B", (), {
        "status": status, "picked": lambda self: HIS})()
    assert [t["index"] for t in watching.InUseModel._others(model)] == [1, 2]


def test_settings_say_its_the_same_tv():
    rows = [target_row(t, (), [DEN, BED, AIR]) for t in (DEN, BED, AIR)]
    assert "the same TV as Den AirPlay (AirPlay)" in rows[0]["detail"] and "same TV" not in rows[1]["detail"]
    assert "the same TV as Den TV (Cast)" in rows[2]["detail"]


def test_adding_it_a_second_time_says_so(standalone):  # noqa: F811
    model, _, _, cfg = standalone
    cfg["targets"].append({"type": "airplay", "name": "Den AirPlay", "addr": "192.0.2.11", "people": ["b0b"]})
    model.load()
    model.scan()
    model.addFound(1)
    assert model.status == ("Added Living Room TV. It's the same TV as Den AirPlay (AirPlay), "
                            "so they count as one screen")
