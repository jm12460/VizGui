"""Google TV / Android TV (Sony, TCL, Hisense, Philips, Chromecast with Google
TV…): the Android TV Remote protocol, via the optional ``androidtvremote2``
package (the library Home Assistant uses).

Pairing: the TV shows a 6-character code to type into VizGui. The client
certificate made for the pairing is stored with the target (so a server on
another machine can use a pairing done on a desktop), and written to private
files when connecting.
"""
import asyncio
import base64
import hashlib
import os
import tempfile
import threading

from .. import config
from .base import MissingLibrary, PairingNeeded, TvRemote, Unreachable

INSTALL_HINT = ("Google TV / Android TV remote keys need the androidtvremote2 package: "
                "on Arch install python-androidtvremote2 (AUR); otherwise "
                "`pip install androidtvremote2` (or `pipx inject vizgui androidtvremote2`).")
CLIENT_NAME = "VizGui"
KEYS = {"power": "KEYCODE_POWER", "input": "KEYCODE_TV_INPUT", "up": "KEYCODE_DPAD_UP",
        "down": "KEYCODE_DPAD_DOWN", "left": "KEYCODE_DPAD_LEFT",
        "right": "KEYCODE_DPAD_RIGHT", "ok": "KEYCODE_DPAD_CENTER", "back": "KEYCODE_BACK",
        "home": "KEYCODE_HOME", "menu": "KEYCODE_MENU", "exit": "KEYCODE_BACK",
        "volup": "KEYCODE_VOLUME_UP", "voldown": "KEYCODE_VOLUME_DOWN",
        "mute": "KEYCODE_VOLUME_MUTE", "info": "KEYCODE_INFO"}


def _library():
    try:
        import androidtvremote2
    except ImportError as exc:
        raise MissingLibrary(INSTALL_HINT) from exc
    return androidtvremote2


def available():
    try:
        _library()
        return True
    except MissingLibrary:
        return False


class _Loop:
    """One background asyncio loop for all Android TV connections."""
    _instance = None
    _guard = threading.Lock()

    @classmethod
    def get(cls):
        with cls._guard:
            if cls._instance is None:
                cls._instance = cls()
            return cls._instance

    def __init__(self):
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, name="androidtv-remote",
                         daemon=True).start()

    def run(self, coro, timeout=15):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)


def _key_files(cert_b64, key_b64):
    """Private files for the stored certificate (the library reads files)."""
    directory = os.path.join(config.CONFIG_DIR, "tvremote")
    os.makedirs(directory, mode=0o700, exist_ok=True)
    tag = hashlib.sha256((cert_b64 or "").encode()).hexdigest()[:12]
    paths = (os.path.join(directory, f"androidtv-{tag}.crt"),
             os.path.join(directory, f"androidtv-{tag}.key"))
    for path, data in zip(paths, (cert_b64, key_b64)):
        if not os.path.exists(path):
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(base64.b64decode(data))
    return paths


class PairingSession:
    """Two steps: start() makes the TV show a code; finish(code) completes
    and returns the target fields to save."""

    def __init__(self, host):
        lib = _library()
        self.host = host
        self._dir = tempfile.mkdtemp(prefix="vizgui-atv-")
        self._cert = os.path.join(self._dir, "cert.pem")
        self._key = os.path.join(self._dir, "key.pem")
        self._loop = _Loop.get()

        async def make():
            return lib.AndroidTVRemote(CLIENT_NAME, self._cert, self._key, host)
        self._remote = self._loop.run(make())

    def start(self):
        lib = _library()

        async def begin():
            await self._remote.async_generate_cert_if_missing()
            await self._remote.async_start_pairing()
        try:
            self._loop.run(begin(), timeout=20)
        except lib.CannotConnect as exc:
            raise Unreachable(f"Can't reach a Google TV / Android TV at {self.host}") from exc

    def finish(self, code):
        lib = _library()
        try:
            self._loop.run(self._remote.async_finish_pairing(str(code).strip()), timeout=20)
        except lib.InvalidAuth as exc:
            raise PairingNeeded("That code isn't right") from exc
        except lib.ConnectionClosed as exc:
            raise PairingNeeded("Pairing was cancelled on the TV") from exc
        with open(self._cert, "rb") as f:
            cert = base64.b64encode(f.read()).decode()
        with open(self._key, "rb") as f:
            key = base64.b64encode(f.read()).decode()
        self.close()
        return {"tv_brand": "androidtv", "tv_host": self.host, "tv_cert": cert,
                "tv_certkey": key, "tv_mac": ""}

    def close(self):
        try:
            self._remote.disconnect()
        except Exception:
            pass
        for path in (self._cert, self._key):
            try:
                os.unlink(path)
            except OSError:
                pass
        try:
            os.rmdir(self._dir)
        except OSError:
            pass


class AndroidTvRemote(TvRemote):
    brand = "androidtv"
    label = "Google TV"
    keys = KEYS

    def __init__(self, target):
        super().__init__(target)
        self._cert = target.get("tv_cert") or ""
        self._certkey = target.get("tv_certkey") or ""
        self._remote = None
        self._lock = threading.Lock()

    def _ensure(self):
        lib = _library()
        if self._remote is not None:
            return
        if not self._cert or not self._certkey:
            raise PairingNeeded("Pair the Google TV in Setup first")
        certfile, keyfile = _key_files(self._cert, self._certkey)
        loop = _Loop.get()

        async def connect():
            remote = lib.AndroidTVRemote(CLIENT_NAME, certfile, keyfile, self.host)
            await remote.async_connect()
            remote.keep_reconnecting()
            return remote
        try:
            self._remote = loop.run(connect(), timeout=15)
        except lib.InvalidAuth as exc:
            raise PairingNeeded("The TV no longer accepts VizGui; pair it again") from exc
        except (lib.CannotConnect, lib.ConnectionClosed, TimeoutError) as exc:
            raise Unreachable(f"Can't reach the Google TV at {self.host}") from exc

    def send(self, cmd):
        key = self.keys.get(cmd)
        if key is None:
            raise ValueError(cmd)
        with self._lock:
            self._ensure()
            remote = self._remote

            async def press():
                remote.send_key_command(key)
            try:
                _Loop.get().run(press(), timeout=5)
            except Exception as exc:
                self._close_locked()
                raise Unreachable(f"Can't reach the Google TV at {self.host}") from exc

    def _close_locked(self):
        if self._remote is not None:
            remote, self._remote = self._remote, None
            try:
                _Loop.get().loop.call_soon_threadsafe(remote.disconnect)
            except RuntimeError:
                pass

    def close(self):
        with self._lock:
            self._close_locked()
