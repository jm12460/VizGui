"""What every TV remote backend provides."""
from . import wol

# The remote's buttons, as the desktop and phone send them.
KEYS = ("power", "input", "up", "down", "left", "right", "ok", "back", "home", "menu",
        "exit", "volup", "voldown", "mute", "info")


class PairingNeeded(OSError):
    """The TV no longer accepts our pairing (pair again in Setup)."""


class Unreachable(OSError):
    """The TV didn't answer (off, asleep, or a different address)."""


class MissingLibrary(RuntimeError):
    """An optional package this brand needs isn't installed."""


class TvRemote:
    brand = ""
    label = "TV"
    keys = {}

    def __init__(self, target):
        self.host = target.get("tv_host") or target.get("addr") or ""
        self.mac = target.get("tv_mac") or ""

    def send(self, cmd):
        raise NotImplementedError

    def status_text(self):
        return f"{self.label} remote"

    def wake(self):
        return wol.wake(self.mac) if self.mac else False

    def close(self):
        pass
