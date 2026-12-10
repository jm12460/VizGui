"""Samsung smart TVs (Tizen, 2016+): the remote-control websocket.

Pairing: the first connection makes the TV ask "Allow VizGui?"; once allowed
it hands back a token for later connections. Older models (port 8001) need no
token. A TV in standby has its websocket off, so Power uses Wake-on-LAN.
"""
import base64
import json
import threading
import urllib.parse

from . import wol
from .base import PairingNeeded, TvRemote, Unreachable
from .ws import WebSocket

APP_NAME = "VizGui"
KEYS = {"power": "KEY_POWER", "input": "KEY_SOURCE", "up": "KEY_UP", "down": "KEY_DOWN",
        "left": "KEY_LEFT", "right": "KEY_RIGHT", "ok": "KEY_ENTER", "back": "KEY_RETURN",
        "home": "KEY_HOME", "menu": "KEY_MENU", "exit": "KEY_EXIT", "volup": "KEY_VOLUP",
        "voldown": "KEY_VOLDOWN", "mute": "KEY_MUTE", "info": "KEY_INFO"}
_IGNORED = {"ed.edenTV.update", "ms.voiceApp.hide", "ms.remote.touchEnable",
            "ms.remote.touchDisable"}


def _url(host, port, token):
    query = {"name": base64.b64encode(APP_NAME.encode()).decode()}
    if token and port == 8002:
        query["token"] = token
    scheme = "wss" if port == 8002 else "ws"
    return (f"{scheme}://{host}:{port}/api/v2/channels/samsung.remote.control?"
            + urllib.parse.urlencode(query))


def _open(host, token, timeout, connect=WebSocket):
    """Connect and wait for the TV to accept. Returns (socket, token)."""
    last = None
    for port in (8002, 8001):
        try:
            sock = connect(_url(host, port, token), timeout=min(timeout, 8))
        except OSError as exc:
            last = exc
            continue
        try:
            while True:
                event = json.loads(sock.recv(timeout=timeout))
                name = event.get("event")
                if name in _IGNORED:
                    continue
                if name == "ms.channel.unauthorized":
                    raise PairingNeeded("The TV didn't allow VizGui")
                if name != "ms.channel.connect":
                    raise Unreachable(f"Unexpected answer from the TV: {name}")
                return sock, (event.get("data") or {}).get("token") or token
        except BaseException:
            sock.close()
            raise
    raise Unreachable(f"Can't reach the Samsung TV at {host}: {last}")


def pair(host, timeout=45, connect=WebSocket):
    """Ask the TV for permission (accept the prompt on the TV). Returns the
    target fields to save."""
    sock, token = _open(host, None, timeout, connect)
    sock.close()
    return {"tv_brand": "samsung", "tv_host": host, "tv_token": token or "",
            "tv_mac": wol.mac_for(host) or ""}


class SamsungRemote(TvRemote):
    brand = "samsung"
    label = "Samsung TV"
    keys = KEYS

    def __init__(self, target, connect=WebSocket):
        super().__init__(target)
        self.token = target.get("tv_token") or None
        self._connect = connect
        self._sock = None
        self._lock = threading.Lock()

    def _send_once(self, key):
        if self._sock is None:
            self._sock, self.token = _open(self.host, self.token, 8, self._connect)
        self._sock.send(json.dumps({"method": "ms.remote.control", "params": {
            "Cmd": "Click", "DataOfCmd": key, "Option": "false",
            "TypeOfRemote": "SendRemoteKey"}}))

    def send(self, cmd):
        key = self.keys.get(cmd)
        if key is None:
            raise ValueError(cmd)
        with self._lock:
            try:
                self._send_once(key)
            except PairingNeeded:
                raise
            except OSError:
                self.close_locked()
                try:
                    self._send_once(key)          # a stale connection: once more
                except OSError as exc:
                    if cmd == "power" and self.wake():
                        return                    # off/standby: wake it instead
                    raise Unreachable(f"Can't reach the Samsung TV at {self.host}") from exc

    def close_locked(self):
        if self._sock is not None:
            self._sock.close()
            self._sock = None

    def close(self):
        with self._lock:
            self.close_locked()
