"""Setup flows (vizgui.setupflows) driven without any interface, and the QML
driver (vizgui.qmlbridge.flows) with synchronous work. Fake TVs only."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from vizgui.setupflows import Ask, Done, Failed, Work, run_sync
from vizgui.setupflows import tvpairing

TV = {"type": "cast", "name": "Basement TV", "addr": "192.0.2.10", "cast_port": "8009"}


def calls(**over):
    base = {"vizio_start": lambda addr, port: ("req", 7),
            "vizio_finish": lambda addr, port, token, code, challenge: f"auth-{code}",
            "samsung": lambda host: {"tv_brand": "samsung", "tv_host": host, "tv_token": "s"},
            "lg": lambda host: {"tv_brand": "lg", "tv_host": host, "tv_key": "k"},
            "androidtv_available": lambda: True, "androidtv_hint": "install it",
            "androidtv_session": FakeSession}
    base.update(over)
    return base


class FakeSession:
    def __init__(self, host):
        self.host = host

    def start(self):
        pass

    def finish(self, code):
        if code != "ABC123":
            raise ValueError("wrong code")
        return {"tv_brand": "androidtv", "tv_host": self.host, "tv_cert": "c", "tv_certkey": "k"}


def brand(key):
    return [k for k, _ in tvpairing.BRANDS].index(key)


def test_vizio_asks_the_brand_then_the_code_and_saves_the_token():
    end, asked = run_sync(tvpairing.pair_tv(TV, calls=calls()), [brand("vizio"), "1234"])
    assert isinstance(end, Done) and "Basement TV" in end.text
    assert end.result["auth_token"] == "auth-1234"
    assert end.result["smartcast_host"] == "192.0.2.10:7345"
    assert [a.heading for a in asked] == ["What kind of TV is Basement TV?", "Type the code on the TV"]
    assert asked[0].choices[0] == "Vizio SmartCast"


def test_vizio_tries_the_older_port_and_a_wrong_code_gets_a_new_one():
    tried = []

    def start(addr, port):
        tried.append(port)
        if port == "7345":
            raise ConnectionRefusedError("refused")
        return ("req", 7)
    finish = iter([ValueError("bad code"), "auth-ok"])

    def finish_call(*_):
        value = next(finish)
        if isinstance(value, Exception):
            raise value
        return value
    end, asked = run_sync(tvpairing.pair_tv(TV, "vizio", calls(vizio_start=start, vizio_finish=finish_call)),
                          ["0000", "1111"])
    assert end.result["smartcast_host"] == "192.0.2.10:9000" and end.result["auth_token"] == "auth-ok"
    assert "bad code" in asked[1].error and tried == ["7345", "9000", "7345", "9000"]


def test_vizio_that_never_answers_fails_with_the_reason():
    def start(addr, port):
        raise OSError("no route")
    end, _ = run_sync(tvpairing.pair_tv(TV, "vizio", calls(vizio_start=start)))
    assert isinstance(end, Failed) and "no route" in end.text


def test_samsung_asks_the_address_then_waits_for_allow_and_keeps_the_rest():
    target = dict(TV, smartcast_host="192.0.2.10:7345", auth_token="old")   # paired as a Vizio
    seen = []
    end, asked = run_sync(tvpairing.pair_tv(target, "samsung", calls(
        samsung=lambda host: seen.append(host) or {"tv_brand": "samsung", "tv_host": host, "tv_token": "t"})),
        [" 192.0.2.20 ", None])
    assert seen == ["192.0.2.20"] and asked[0].default == "192.0.2.10"
    assert end.result["tv_brand"] == "samsung" and "auth_token" not in end.result
    assert end.result["name"] == "Basement TV" and end.result["cast_port"] == "8009"


def test_a_refused_lg_pairing_asks_again_with_why():
    results = iter([RuntimeError("the TV said no"), {"tv_brand": "lg", "tv_host": "h", "tv_key": "k"}])

    def lg(host):
        value = next(results)
        if isinstance(value, Exception):
            raise value
        return value
    end, asked = run_sync(tvpairing.pair_tv(TV, "lg", calls(lg=lg)), ["h", None, "h", None])
    assert isinstance(end, Done) and "the TV said no" in asked[2].error


def test_google_tv_needs_its_library_then_pairs_with_a_code():
    end, _ = run_sync(tvpairing.pair_tv(TV, "androidtv", calls(androidtv_available=lambda: False)))
    assert isinstance(end, Failed) and end.text == "install it"
    end, asked = run_sync(tvpairing.pair_tv(TV, "androidtv", calls()), ["192.0.2.30", "nope", "ABC123"])
    assert end.result["tv_cert"] == "c" and "wrong code" in asked[2].error


def test_cancelling_stops_the_flow():
    end, asked = run_sync(tvpairing.pair_tv(TV, calls=calls()), [])
    assert end is None and len(asked) == 1


def test_pairing_fields_are_only_the_remote_keys():
    paired = tvpairing.with_pairing(TV, {"tv_brand": "lg", "tv_host": "h", "tv_key": "k"})
    assert tvpairing.pairing_fields(paired) == {"tv_brand": "lg", "tv_host": "h", "tv_key": "k"}
    assert tvpairing.pairing_fields(TV) == {}


# ── the QML driver ─────────────────────────────────────────────────────────

@pytest.fixture
def model():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from vizgui.qmlbridge.flows import FlowModel
    return FlowModel(run=lambda fn, done: done(fn()))


def test_driver_walks_ask_work_and_done(model):
    def flow():
        name = yield Ask("Name?", field="Name", default="TV")
        got = yield Work("Saving…", lambda: name.upper())
        return Done(f"Saved {got}", got)
    results = []
    model.start("Test", flow(), results.append)
    assert model.active and model.kind == "ask" and model.fieldDefault == "TV" and model.title == "Test"
    step = model.stepId
    model.choose(0)                                   # no choices: ignored
    model.submit("den")
    assert model.kind == "done" and model.text == "Saved DEN" and results == ["DEN"]
    assert model.stepId > step
    model.cancel()
    assert not model.active


def test_driver_throws_work_errors_into_the_flow_and_cancel_closes_it(model):
    closed = []

    def flow():
        try:
            try:
                yield Work("Trying…", lambda: 1 / 0)
            except ZeroDivisionError:
                yield Ask("Pick", choices=("A", "B"))
        finally:
            closed.append(True)
    model.start("Test", flow(), lambda r: pytest.fail("not done"))
    assert model.kind == "ask" and model.choices == ["A", "B"]
    model.cancel()
    assert closed == [True] and not model.active


def test_driver_ignores_work_that_finishes_after_cancel():
    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from vizgui.qmlbridge.flows import FlowModel
    pending = []
    model = FlowModel(run=lambda fn, done: pending.append((fn, done)))

    def flow():
        yield Work("Slow…", lambda: "late")
        pytest.fail("resumed after cancel")
    model.start("Test", flow())
    model.cancel()
    fn, done = pending[0]
    done(fn())
    assert not model.active


def test_a_flow_that_fails_shows_why(model):
    def flow():
        return Failed("No TV there")
        yield
    model.start("Test", flow(), lambda r: pytest.fail("not done"))
    assert model.kind == "failed" and model.text == "No TV there"


# ── AirPlay ────────────────────────────────────────────────────────────────

from vizgui.setupflows import airplay as airplay_flow

DEVICE = {"name": "Bedroom TV", "address": "192.0.2.40", "identifier": "ID-1", "video_v1": True}


def airplay_calls(**over):
    closed = []
    base = {"discover": lambda: {"devices": [DEVICE]},
            "start": lambda device, mode: airplay_flow.Pairing("runner", "session", True),
            "finish": lambda pairing, code: f"creds-{code}",
            "close": closed.append, "error": lambda exc, stage: f"{stage}: {exc}"}
    base.update(over)
    return base, closed


def test_airplay_finds_the_tv_pairs_with_its_code_and_closes_the_session():
    calls_, closed = airplay_calls()
    end, asked = run_sync(airplay_flow.add_airplay("1", calls_), [0, " 4321 "])
    assert end.result == {"type": "airplay", "name": "Bedroom TV", "addr": "192.0.2.40",
                          "identifier": "ID-1", "airplay_credentials": "creds-4321",
                          "airplay_protocol": "1"}
    assert asked[0].choices == ("Bedroom TV  (192.0.2.40)",)
    import time
    for _ in range(50):
        if closed:
            break
        time.sleep(0.01)
    assert len(closed) == 1


def test_airplay_says_why_it_cant():
    calls_, _ = airplay_calls(discover=lambda: {"devices": [], "error": "needs pyatv"})
    assert run_sync(airplay_flow.add_airplay(calls=calls_))[0].text == "needs pyatv"
    calls_, _ = airplay_calls(discover=lambda: {"devices": []})
    assert "No AirPlay TVs" in run_sync(airplay_flow.add_airplay(calls=calls_))[0].text
    calls_, _ = airplay_calls(discover=lambda: {"devices": [dict(DEVICE, video_v1=False)]})
    assert "AirPlay 1" in run_sync(airplay_flow.add_airplay("1", calls_), [0])[0].text
    calls_, _ = airplay_calls(start=lambda d, m: (_ for _ in ()).throw(TimeoutError("asleep")),
                              discover=lambda: {"devices": [dict(DEVICE, video_v1=False)]})
    assert run_sync(airplay_flow.add_airplay(calls=calls_), [0])[0].text == "starting: asleep"
    calls_, closed = airplay_calls(start=lambda d, m: airplay_flow.Pairing("r", "s", False),
                                   discover=lambda: {"devices": [dict(DEVICE, video_v1=False)]})
    assert "doesn't support" in run_sync(airplay_flow.add_airplay(calls=calls_), [0])[0].text


def test_airplay_replaces_an_earlier_pairing_of_the_same_tv():
    old = {"type": "airplay", "identifier": "ID-1", "name": "old"}
    cast = {"type": "cast", "addr": "x"}
    new = airplay_flow.target_for(DEVICE, "c")
    assert airplay_flow.with_target([cast, old], new) == [cast, new]


def test_airplay_offers_airplay_1_for_the_same_tv_when_pairing_fails():
    modes = []

    def start(device, mode):
        modes.append(mode)
        if mode == "auto":
            raise TimeoutError("no answer")
        return airplay_flow.Pairing("r", "s", True)
    calls_, _ = airplay_calls(start=start)
    end, asked = run_sync(airplay_flow.add_airplay(calls=calls_), [0, 0, "1234"])
    assert modes == ["auto", "1"] and end.result["airplay_protocol"] == "1"
    assert asked[1].choices == ("Try AirPlay 1 instead",) and "no answer" in asked[1].text
    end, _ = run_sync(airplay_flow.add_airplay(calls=airplay_calls(start=start)[0]), [0])
    assert end is None                                  # declined: cancelled, nothing added
