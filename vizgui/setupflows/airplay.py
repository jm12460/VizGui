"""Adding an AirPlay TV (experimental): find it, start pairing, type the code
it shows. The flow, plus the pairing steps and target shape both interfaces
use. The protocol work is in ``vizgui.airplay`` (pyatv); it's passed in as
``calls`` so tests use fakes.
"""
import threading
from dataclasses import dataclass
from typing import Any

from .flow import Ask, Done, Failed, Work

MODES = {"auto": "AirPlay", "1": "AirPlay 1 (compatibility)"}


@dataclass
class Pairing:
    """A started pairing: its event loop thread, the pyatv session, and
    whether the TV shows a code (the only method VizGui supports)."""
    runner: Any
    session: Any
    provides_pin: bool


def start(device, mode="auto", cancelled=lambda: False):
    """Begin pairing with ``device`` (from airplay.discover). Some TVs wake
    on the first request and only answer the second, so a timeout is
    retried once (unless ``cancelled()``)."""
    from .. import airplay
    runner = airplay.LoopThread()

    async def setup():
        found = await airplay.find_device(device["address"], device["identifier"])
        session = await airplay.PairingSession.create(found, mode)
        try:
            provides_pin = await session.begin()
        except BaseException:
            await session.close()
            raise
        return session, provides_pin
    try:
        try:
            session, provides_pin = runner.call(setup())
        except Exception as first:
            if not airplay.is_timeout(first) or cancelled():
                raise
            session, provides_pin = runner.call(setup())
        return Pairing(runner, session, provides_pin)
    except Exception:
        runner.close()
        raise


def finish(pairing, code):
    """The credentials for the code the TV showed."""
    return pairing.runner.call(pairing.session.finish(code))


def close(pairing):
    try:
        pairing.runner.call(pairing.session.close(), timeout=5)
    finally:
        pairing.runner.close()


def target_for(device, credentials, mode="auto"):
    target = {"type": "airplay", "name": device["name"], "addr": device["address"],
              "identifier": device["identifier"], "airplay_credentials": credentials}
    if mode != "auto":
        target["airplay_protocol"] = mode
    return target


def with_target(targets, target):
    """``targets`` with ``target`` added, replacing an earlier pairing of
    the same TV (which stays for whom it was)."""
    before = [t for t in targets if t.get("type") == "airplay"
              and t.get("identifier") == target["identifier"]]
    kept = {"people": t["people"] for t in before if "people" in t}
    return [t for t in targets if t not in before] + [{**kept, **target}]


def default_calls():
    from .. import airplay
    return {"discover": airplay.discover, "start": start, "finish": finish, "close": close,
            "error": airplay.pairing_error}


def add_airplay(mode="auto", calls=None):
    """The whole flow. Returns Done(result=<the AirPlay target>). If pairing
    with ``mode`` "auto" fails and the TV also offers AirPlay 1, it offers
    AirPlay 1 (compatibility) for the same TV."""
    calls = calls or default_calls()
    found = yield Work("Looking for AirPlay TVs…", calls["discover"])
    if not isinstance(found, dict) or found.get("error"):
        return Failed((found or {}).get("error") if isinstance(found, dict) else "The AirPlay scan failed")
    devices = found.get("devices") or []
    if not devices:
        return Failed("No AirPlay TVs found. Make sure the TV is on and on the same network.")
    chosen = yield Ask("Which TV?", "These TVs answered on your network.",
                       choices=tuple(f"{d['name']}  ({d['address']})" for d in devices))
    device = devices[int(chosen)]
    while True:
        end = yield from _pair(device, mode, calls)
        if isinstance(end, Done) or mode != "auto" or device.get("video_v1") is False:
            return end
        retry = yield Ask("Try AirPlay 1?", end.text + " Some TVs only pair with the older "
                          "AirPlay 1 (compatibility) protocol.", choices=("Try AirPlay 1 instead",))
        if retry is None:
            return end
        mode = "1"


def _pair(device, mode, calls):
    if mode == "1" and device.get("video_v1") is False:
        return Failed("This TV doesn't offer AirPlay 1 video.")
    try:
        pairing = yield Work("Starting pairing with the TV…", lambda: calls["start"](device, mode))
    except Exception as exc:                  # noqa: BLE001 - explained to the person
        return Failed(calls["error"](exc, "starting"))
    try:
        if not pairing.provides_pin:
            return Failed("This TV pairs in a way VizGui doesn't support yet.")
        code = yield Ask("Type the code on the TV", "The TV is showing a code.",
                         field="Code", placeholder="1234", action="Pair")
        try:
            credentials = yield Work("Pairing…", lambda: calls["finish"](pairing, str(code).strip()))
        except Exception as exc:              # noqa: BLE001 - explained to the person
            return Failed(calls["error"](exc, "finishing"))
        if not credentials:
            return Failed("The TV didn't accept the pairing.")
        return Done(f"Added {device['name']}. AirPlay is experimental: pause, seeking and "
                    "subtitles aren't available.", target_for(device, credentials, mode))
    finally:
        # Closing can wait on the TV for a few seconds; never on the UI thread.
        threading.Thread(target=calls["close"], args=(pairing,), daemon=True).start()
