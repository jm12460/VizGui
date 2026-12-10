"""LG smart TVs (webOS): the SSAP websocket.

Pairing: registering makes the TV ask whether to allow VizGui; once allowed it
returns a client key for later connections. Buttons go through a second
"pointer input" socket the TV hands out. A TV in standby has the API off, so
Power uses Wake-on-LAN.
"""
import copy
import json
import threading

from . import wol
from .base import PairingNeeded, TvRemote, Unreachable
from .ws import WebSocket

KEYS = {"power": "POWER", "input": "INPUT_HUB", "up": "UP", "down": "DOWN", "left": "LEFT",
        "right": "RIGHT", "ok": "ENTER", "back": "BACK", "home": "HOME", "menu": "MENU",
        "exit": "EXIT", "volup": "VOLUMEUP", "voldown": "VOLUMEDOWN", "mute": "MUTE",
        "info": "INFO"}

# Registration manifest of LG's own remote app, as published by aiowebostv
# (https://github.com/home-assistant-libs/aiowebostv, Apache-2.0).
SIGNATURE = (
    "eyJhbGdvcml0aG0iOiJSU0EtU0hBMjU2Iiwia2V5SWQiOiJ0ZXN0LXNpZ25pbm"
    "ctY2VydCIsInNpZ25hdHVyZVZlcnNpb24iOjF9.hrVRgjCwXVvE2OOSpDZ58hR"
    "+59aFNwYDyjQgKk3auukd7pcegmE2CzPCa0bJ0ZsRAcKkCTJrWo5iDzNhMBWRy"
    "aMOv5zWSrthlf7G128qvIlpMT0YNY+n/FaOHE73uLrS/g7swl3/qH/BGFG2Hu4"
    "RlL48eb3lLKqTt2xKHdCs6Cd4RMfJPYnzgvI4BNrFUKsjkcu+WD4OO2A27Pq1n"
    "50cMchmcaXadJhGrOqH5YmHdOCj5NSHzJYrsW0HPlpuAx/ECMeIZYDh6RMqaFM"
    "2DXzdKX9NmmyqzJ3o/0lkk/N97gfVRLW5hA29yeAwaCViZNCP8iC9aO0q9fQoj"
    "oa7NQnAtw=="
)

REGISTRATION_PAYLOAD = {
    "forcePairing": False,
    "manifest": {
        "appVersion": "1.1",
        "manifestVersion": 1,
        "permissions": [
            "LAUNCH",
            "LAUNCH_WEBAPP",
            "APP_TO_APP",
            "CLOSE",
            "TEST_OPEN",
            "TEST_PROTECTED",
            "CONTROL_AUDIO",
            "CONTROL_DISPLAY",
            "CONTROL_INPUT_JOYSTICK",
            "CONTROL_INPUT_MEDIA_RECORDING",
            "CONTROL_INPUT_MEDIA_PLAYBACK",
            "CONTROL_INPUT_TV",
            "CONTROL_POWER",
            "CONTROL_TV_SCREEN",
            "READ_APP_STATUS",
            "READ_CURRENT_CHANNEL",
            "READ_INPUT_DEVICE_LIST",
            "READ_NETWORK_STATE",
            "READ_RUNNING_APPS",
            "READ_TV_CHANNEL_LIST",
            "WRITE_NOTIFICATION_TOAST",
            "READ_POWER_STATE",
            "READ_COUNTRY_INFO",
            "CONTROL_INPUT_TEXT",
            "CONTROL_MOUSE_AND_KEYBOARD",
            "READ_INSTALLED_APPS",
            "READ_SETTINGS",
        ],
        "signatures": [{"signature": SIGNATURE, "signatureVersion": 1}],
        "signed": {
            "appId": "com.lge.test",
            "created": "20140509",
            "localizedAppNames": {
                "": "LG Remote App",
                "ko-KR": "리모컨 앱",
                "zxx-XX": "ЛГ Rэмotэ AПП",
            },
            "localizedVendorNames": {"": "LG Electronics"},
            "permissions": [
                "TEST_SECURE",
                "CONTROL_INPUT_TEXT",
                "CONTROL_MOUSE_AND_KEYBOARD",
                "READ_INSTALLED_APPS",
                "READ_LGE_SDX",
                "READ_NOTIFICATIONS",
                "SEARCH",
                "WRITE_SETTINGS",
                "WRITE_NOTIFICATION_ALERT",
                "CONTROL_POWER",
                "READ_CURRENT_CHANNEL",
                "READ_RUNNING_APPS",
                "READ_UPDATE_INFO",
                "UPDATE_FROM_REMOTE_APP",
                "READ_LGE_TV_INPUT_EVENTS",
                "READ_TV_CURRENT_TIME",
            ],
            "serial": "2f930e2d2cfe083771f68e4fe7bb07",
            "vendorId": "com.lge",
        },
    },
    "pairingType": "PROMPT",
}


def _registration(client_key, signed=True):
    payload = copy.deepcopy(REGISTRATION_PAYLOAD)
    if not signed:                    # newer firmware rejects the signature
        manifest = payload["manifest"]
        manifest.pop("signatures")
        manifest["permissions"] = sorted(
            {*manifest["permissions"], *manifest.pop("signed")["permissions"]})
    if client_key:
        payload["client-key"] = client_key
    return {"type": "register", "id": "register_0", "payload": payload}


def _connect_main(host, connect):
    last = None
    for url in (f"wss://{host}:3001", f"ws://{host}:3000"):
        try:
            return connect(url, timeout=8)
        except OSError as exc:
            last = exc
    raise Unreachable(f"Can't reach the LG TV at {host}: {last}")


def _register(sock, client_key, prompt_timeout):
    """Register (prompting on the TV when there's no key). Returns the key."""
    for signed in (True, False):
        sock.send(json.dumps(_registration(client_key, signed)))
        answer = json.loads(sock.recv(timeout=10))
        if answer.get("type") == "error" and signed:
            continue                              # retry unsigned
        break
    if (answer.get("type") == "response"
            and (answer.get("payload") or {}).get("pairingType") == "PROMPT"):
        if client_key:
            raise PairingNeeded("The TV no longer accepts VizGui's key")
        answer = json.loads(sock.recv(timeout=prompt_timeout))   # user answers on the TV
    if answer.get("type") != "registered":
        raise PairingNeeded(answer.get("error") or "The TV didn't allow VizGui")
    return (answer.get("payload") or {}).get("client-key") or client_key


def pair(host, timeout=60, connect=WebSocket):
    """Ask the TV for permission (accept the prompt on the TV). Returns the
    target fields to save."""
    sock = _connect_main(host, connect)
    try:
        key = _register(sock, None, timeout)
    finally:
        sock.close()
    return {"tv_brand": "lg", "tv_host": host, "tv_key": key, "tv_mac": wol.mac_for(host) or ""}


class LgRemote(TvRemote):
    brand = "lg"
    label = "LG TV"
    keys = KEYS

    def __init__(self, target, connect=WebSocket):
        super().__init__(target)
        self.client_key = target.get("tv_key") or None
        self._connect = connect
        self._main = self._input = None
        self._ids = 0
        self._lock = threading.Lock()

    def _request(self, uri, payload=None):
        self._ids += 1
        ident = f"vz{self._ids}"
        self._main.send(json.dumps({"id": ident, "type": "request", "uri": f"ssap://{uri}",
                                    "payload": payload or {}}))
        while True:
            answer = json.loads(self._main.recv(timeout=10))
            if answer.get("id") == ident:
                if answer.get("type") == "error":
                    raise Unreachable(answer.get("error") or "The TV refused the command")
                return answer.get("payload") or {}

    def _ensure(self):
        if self._main is None:
            if not self.client_key:
                raise PairingNeeded("Pair the LG TV in Setup first")
            self._main = _connect_main(self.host, self._connect)
            _register(self._main, self.client_key, 10)
        if self._input is None:
            path = self._request("com.webos.service.networkinput/getPointerInputSocket")
            self._input = self._connect(path["socketPath"], timeout=8)

    def _send_once(self, cmd):
        self._ensure()
        if cmd == "power":
            self._request("system/turnOff")      # turning on: Wake-on-LAN
        else:
            self._input.send(f"type:button\nname:{self.keys[cmd]}\n\n")

    def send(self, cmd):
        if cmd not in self.keys:
            raise ValueError(cmd)
        with self._lock:
            try:
                self._send_once(cmd)
            except PairingNeeded:
                raise
            except (OSError, KeyError, ValueError):
                self._close_locked()
                try:
                    self._send_once(cmd)
                except (OSError, KeyError, ValueError) as exc:
                    if cmd == "power" and self.wake():
                        return
                    raise Unreachable(f"Can't reach the LG TV at {self.host}") from exc

    def _close_locked(self):
        for sock in (self._input, self._main):
            if sock is not None:
                sock.close()
        self._main = self._input = None

    def close(self):
        with self._lock:
            self._close_locked()
