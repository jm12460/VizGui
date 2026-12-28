"""Asynchronous controller for a remote VizGui playback session.

Does not own an Engine, Chromecast connection, or HTTP listener.
All network I/O runs outside the Qt GUI thread.
"""
import collections
import time

from PySide6.QtCore import QObject, Signal, QTimer

from .helpers import screen_id
from .qtasync import run_async


class RemoteController(QObject):
    POLL_INTERVAL = 2000
    MAX_RETRY_INTERVAL = 5000
    TOO_LATE = 3             # seconds a command may wait for the one before it
    status_changed = Signal(dict)
    connection_changed = Signal(bool)
    refused = Signal(dict)           # someone else is watching there: see Engine._play_for
    error = Signal(str)
    server_restarted = Signal()

    def __init__(self, client, parent=None):
        super().__init__(parent)
        self.client = client
        self.snapshot = {}
        self.connected = False
        self._polling = False
        self._closed = False
        self._generation = 0
        self._connection_epoch = 0
        self._server = None
        self._outbox = collections.deque()   # commands, sent one at a time
        self._sending = False

        self.timer = QTimer(self)
        self.timer.setInterval(self.POLL_INTERVAL)
        self.timer.timeout.connect(self.refresh)

    def start(self):
        if self.timer.isActive() and not self._closed:
            return
        self._generation += 1
        self._closed = False
        self._polling = False
        self.connected = False
        self.timer.setInterval(self.POLL_INTERVAL)
        self.timer.start()
        self.refresh()

    def close(self):
        """Disconnect the GUI only. Never stop server playback."""
        self._closed = True
        self._generation += 1
        self._connection_epoch += 1
        self._polling = False
        self.connected = False
        self.timer.stop()

    def refresh(self):
        if self._closed or self._polling:
            return
        self._polling = True
        generation, who = self._generation, self._who()
        run_async(self.client.connection_status,
                  lambda result: self._received(result, generation, who))

    def _who(self):
        return getattr(self.client, "profile", None)

    def _received(self, result, generation, who=None):
        if self._closed or generation != self._generation:
            return
        self._polling = False
        if who != self._who():                   # someone else sits here now: that was the last one's
            return self.refresh()

        ok = isinstance(result, dict) and result.get("ok") is True
        if ok:
            server = result.get("server")
            if (not isinstance(server, dict) or server.get("ok") is not True
                    or not isinstance(server.get("id"), str) or not server["id"]
                    or ("instance_id" in server and (
                        not isinstance(server["instance_id"], str)
                        or not server["instance_id"]))):
                result = {"error": "Server returned invalid connection identity"}
                ok = False
            elif self._server is not None and server["id"] != self._server["id"]:
                result = {"error": "A different VizGui server is at this address; "
                          "close and reopen the desktop to connect to it"}
                ok = False
            else:
                restarted = (self._server is not None
                             and server.get("instance_id")
                             != self._server.get("instance_id"))
                self._server = dict(server)
                if restarted:
                    self._connection_epoch += 1
                    self.server_restarted.emit()

        if ok:
            self.timer.setInterval(self.POLL_INTERVAL)
            self.snapshot = result
            self.status_changed.emit(result)
        else:
            self._connection_epoch += 1
            self.timer.setInterval(min(
                self.timer.interval() * 2, self.MAX_RETRY_INTERVAL))

        if ok != self.connected:
            self.connected = ok
            self.connection_changed.emit(ok)
        if not ok:
            self.error.emit(
                str(result.get("error", "Server unavailable"))
                if isinstance(result, dict)
                else "Server unavailable"
            )

    def command(self, kind, **payload):
        if self._closed:
            return
        if not self.connected:
            self.error.emit("Server unavailable — command not sent")
            return

        generation = self._generation
        epoch = self._connection_epoch
        server = dict(self._server)
        asked = time.monotonic()
        who = self._who()                                # who pressed: someone else may be
        if who:                                          # picked here before it's sent
            payload.setdefault("who", who)
        for number, name in (("index", "screen"), ("move_from", "from_screen")):
            said = screen_id(self.snapshot, payload.get(number))
            if said and kind in ("target", "cast", "take"):      # its list may have changed since
                payload.setdefault(name, said)

        def send():
            # A queued worker may start after a disconnect or window close.
            # Never retain commands for replay when connectivity returns.
            if (self._closed or not self.connected
                    or generation != self._generation
                    or epoch != self._connection_epoch):
                return {"error": "Connection changed — command not sent"}
            if time.monotonic() - asked > self.TOO_LATE:
                return {"error": "The server is slow to answer — command not sent"}
            return self.client.command_for_server(server, kind, **payload)

        def completed(result):
            if (self._closed or generation != self._generation
                    or epoch != self._connection_epoch):
                return
            if isinstance(result, dict) and result.get("reason") in ("in_use", "no_screen"):
                if who == self._who():           # (else it was asked for by the last one)
                    self.refused.emit(result)
            elif not isinstance(result, dict) or not result.get("ok"):
                message = (
                    str(result.get("error", "Command failed"))
                    if isinstance(result, dict)
                    else "Command failed"
                )
                self.error.emit(message)
            # Read fresh state even when delivery was uncertain. Retrying a
            # transport toggle could undo a command the server already applied.
            self.refresh()

        self._outbox.append((send, completed))
        self._send_next()

    def _send_next(self):
        """One at a time, in the order given. Sent together, a slow network can
        turn them around, and an episode starts on the screen picked before."""
        if self._sending or not self._outbox:
            return
        self._sending = True
        send, completed = self._outbox.popleft()

        def done(result):
            self._sending = False
            try:
                completed(result)
            finally:
                self._send_next()
        run_async(send, done)

    def transport(self, action):
        self.command("transport", action=action)

    def send_tv_key(self, key):
        self.command("key", cmd=key)

    def select_target(self, index):
        self.command("target", index=index)

    def cast(self, path, resume=0, saved=False):
        """``saved``: from the place the server has by now, not ``resume``."""
        self.command("cast", path=path, resume=resume, **({"saved": True} if saved else {}))

    def resume_interrupted(self, checkpoint_id, target_index):
        self.command("resume_interrupted", id=checkpoint_id, target_index=target_index)

    def dismiss_interrupted(self, checkpoint_id, target_index):
        self.command("dismiss_interrupted", id=checkpoint_id, target_index=target_index)

    def set_autonext(self, enabled):
        self.command("autonext", on=bool(enabled))

    def jump_to(self, seconds):
        self.command("jump", secs=int(seconds))

    def select_audio(self, index):
        self.command("audio", i=index)

    def forget(self, path):
        self.command("forget", path=path)

    def clear_history(self):
        self.command("clear")

    def select_subtitle(self, index):
        self.command("sub", i=index)
