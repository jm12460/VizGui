"""One playback backend for the QML interface, whichever mode VizGui runs in.

Both modes report the same status snapshot (``Engine.web_status()``, which the
server also returns) and accept the same commands (``Engine.web_do`` kinds,
which ``RemoteController.command`` forwards to the server). These adapters
hide which one is underneath.
"""
import time

from PySide6.QtCore import QObject, QTimer, Signal

from .. import access, config, history, profiles
from ..helpers import screen_id
from ..qtasync import run_async

_PROBLEM_WORDS = ("fail", "error", "couldn", "can't", "cannot", "unreachable",
                  "unavailable", "refused", "not found", "missing", "lost")


def tone_of(text):
    """Rough tone of an engine status message, for the status card."""
    low = (text or "").lower()
    return "warn" if any(w in low for w in _PROBLEM_WORDS) else "info"


class Backend(QObject):
    """Interface the bridge objects use. ``status`` is the latest snapshot."""
    statusChanged = Signal(dict)
    connectionChanged = Signal(bool)
    message = Signal(str, str)          # tone ("info" | "warn" | "error" | "ok"), text

    # A play that was refused, with its "reason" (see Engine.web_do), so the
    # window can offer what to do instead.
    refused = Signal(dict)

    mode = ""                            # "standalone" | "connected"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.status = {}
        self.connected = False

    def start(self):
        raise NotImplementedError

    def command(self, kind, **payload):
        raise NotImplementedError

    def refresh(self):
        """Read the status again now."""

    def provider(self):
        """Library data source (overview, show, art) for this mode."""
        raise NotImplementedError

    def history(self, done):
        """Recent viewing ({path, title, pos, dur, ...} newest first) to ``done``;
        an empty list when it can't be read."""
        done([])

    def picked(self):
        """Who's watching on this computer (profiles.py), or None."""
        return None

    def pick(self, who):
        """Remember that ``who`` watches here from now on."""

    def close(self):
        pass

    def _set_status(self, status):
        self.status = dict(status or {})
        self.statusChanged.emit(self.status)


class RemoteBackend(Backend):
    """Connected mode: a VizGui server owns playback.

    With a server on another computer, "VLC on this PC" (localplay.py) is
    added to its targets: picked, it plays here, and this backend answers
    the playback commands itself and shows that VLC in the status, so the
    pages don't know the difference. The server's own VLC is named after
    its computer ("VLC on CachyOS"), since "this PC" would mean the wrong one.

    When this computer's VLC is offered to the server as a screen (share), it's
    one of the server's targets instead, and played on through the server from
    here too: only one of them may tell that VLC what to do."""
    mode = "connected"

    LOCAL_CAPS = {"pause": True, "seek": True, "stop": True, "audio_selection": True,
                  "subtitle_selection": True, "chapters": False}

    _link_told = Signal(object, str, str)        # from the link's own thread: see _linked
    sharingChanged = Signal()

    SWITCH_S = 10             # how long to wait for the server to be on the target picked

    def __init__(self, controller, parent=None, local=None, clock=time.monotonic):
        super().__init__(parent)
        self.controller = controller
        self._server_status = {}
        self._local_on = False
        self._left_paused = False        # the server's VLC pauses, as we left it for ours
        self._switching = None           # (server target just picked, until when): see mixed()
        self._clock = clock
        self.local = local
        client = getattr(controller, "client", None)
        self.link = None                 # computer_link.Link, while this VLC is offered
        self.link_state, self.link_error = "off", ""     # "off", "joining", "on", "lost"
        self._own_screen = ""            # which of the server's screens this VLC is
        self._go_to_own = False          # it was picked before it was the server's
        self._link_told.connect(self._linked)
        from . import localplay
        self._new_link, self._new_local = self._make_link, lambda: localplay.LocalPlayer(client, self)
        self.can_share = localplay.offered(client)
        if self.local is not None:
            self._use_local(self.local)
        elif self.can_share and getattr(client, "shares_vlc", False) is True:
            self._offer()
        elif self.can_share:
            self._use_local(self._new_local())
        self._remote = client is not None and not getattr(client, "local", True)
        controller.status_changed.connect(self._from_server)
        controller.connection_changed.connect(self._connection)
        controller.error.connect(self._error)
        controller.refused.connect(self._refused)
        controller.server_restarted.connect(
            lambda: self.message.emit("info", "Server restarted, playback state refreshed"))

    # ── this computer's VLC, as a screen of the server ─────────────────────

    def _use_local(self, local):
        self.local = local
        local.changed.connect(self._remix)
        local.message.connect(self.message)

    def _make_link(self, told):
        from ..computer_link import Link
        return Link(self.controller.client, told)

    def _offer(self):
        self.link_state, self.link_error = "joining", ""
        # (which link says it: one that was ended may still have something to say)
        self.link = self._new_link(lambda state, text: self._link_told.emit(made, state, text))
        made = self.link
        made.start()

    @property
    def sharing(self):
        return self.link is not None

    def share(self, on):
        """Turn it on or off, and remember it for this server."""
        if not self.can_share or bool(on) == self.sharing:
            return
        from ..server_client import share_vlc
        try:
            share_vlc(self.controller.client, bool(on))
        except (OSError, ValueError, TypeError) as exc:
            self.message.emit("error", f"Couldn't save this: {exc}")
            return self.sharingChanged.emit()
        if on:
            self._go_to_own = self._local_on
            if self._local_on:
                self._local_on = False
            self.local.close()           # (paused, with its place saved)
            self.local.deleteLater()
            self.local = None
            self._offer()
        else:
            self._own_vlc_again(withdraw=True)
        self._remix()
        self.sharingChanged.emit()

    def _own_vlc_again(self, withdraw=False):
        link, self.link = self.link, None
        self.link_state, self._own_screen, self._go_to_own = "off", "", False
        run_async(lambda: link.stop(withdraw), lambda _: None)
        self._use_local(self._new_local())

    def _linked(self, link, state, text):
        if link is not self.link:
            return
        if state == "on":
            self.link_state, self.link_error, self._own_screen = "on", "", text
            if not self._go_to_own:
                self.refresh()
        elif state == "lost":
            self.link_state = "lost"
        else:                            # not this time: it's this app's own again
            self._own_vlc_again()
            self.link_error = text
            self.message.emit("warn", f"This PC's VLC can't be used from other devices: {text}")
        self._remix()
        self.sharingChanged.emit()
        if state == "on" and self._go_to_own:
            self.controller.refresh()    # (picked once it's in the list: see _from_server)

    def _own_index(self, targets):
        return next((i for i, t in enumerate(targets) if self._own_screen and t.get("type") == "pc"
                     and t.get("addr") == self._own_screen), None)

    def _error(self, text):
        self._not_switched()
        self.message.emit("error", text)

    def _refused(self, result):
        if isinstance(result, dict) and result.get("reason") == "no_screen":
            self._not_switched()
        self.refused.emit(result)

    def _not_switched(self):
        """The pick may not have arrived: show what is. Coming from the VLC
        here, that's this one again, paused where it was."""
        waiting, self._switching = self._switching, None
        if waiting is not None and self.local is not None and not self._local_on:
            self._local_on = True
            self.local.enter()
            self._remix()

    def _connection(self, ok):
        self.connected = bool(ok)
        self.connectionChanged.emit(self.connected)
        self.message.emit("ok" if ok else "error",
                          "Connected to the VizGui server" if ok
                          else "Lost the connection to the VizGui server")

    def start(self):
        self.controller.start()

    # ── the server's status, with "VLC on this PC" mixed in ────────────────

    def _from_server(self, status):
        self._server_status = dict(status or {})
        device = self._server_status.get("device")
        if isinstance(device, dict):                 # (an older server doesn't say)
            owner = device.get("who")
            owned = getattr(getattr(self.controller, "client", None), "owned", False) is True
            if owner and (owner != self.picked() or not owned):
                self.pick(owner, owned=True)         # this computer is theirs
            elif not owner and owned:
                self.pick(None)                      # for anyone again: it asks who's there
        own = self._own_index(self._server_status.get("targets") or []) if self._go_to_own else None
        if own is not None:
            self._go_to_own = False
            self.controller.command("target", index=own)
        self._remix()

    def _local_index(self):
        return len(self._server_status.get("targets") or [])

    def _remix(self):
        self._set_status(self.mixed(self._server_status))

    def mixed(self, status):
        out = dict(status or {})
        if not self._remote:
            return out
        host = str((out.get("server") or {}).get("name") or "the server")
        targets, own = [], self._own_index(out.get("targets") or [])
        for i, t in enumerate(out.get("targets") or []):
            t = dict(t)
            if i == own:
                t.update(name="VLC on this PC", own=True)
            elif t.get("type") == "vlc" or str(t.get("name", "")).startswith("VLC (this PC)"):
                t["name"] = f"VLC on {host}"
            targets.append(t)
        out["targets"] = targets
        if self.local is None:
            return out
        from .localplay import NAME
        self.local.auto_next = bool(out.get("auto_next"))
        out["targets"] = targets + [{"name": NAME, "type": "local_vlc", "selectable": True}]
        if self._local_on:
            tracks, sub = self.local.pickable(), self.local.sub
            sub = sub if isinstance(sub, int) else None      # off, or as VLC chose
            out.update(target_index=len(targets), now=dict(self.local.now),
                       playback_request=dict(self.local.request or {}),
                       capabilities=dict(self.LOCAL_CAPS), chapters=[],
                       audio={"tracks": tracks.get("audio") or [], "current": self.local.audio},
                       subs={"tracks": tracks.get("subs") or [],
                             "current": sub},
                       receiver_unreachable=False, volume=True, handoff=None,
                       left_paused=self._left_paused)
        elif self._switching is not None:
            index, until = self._switching
            if out.get("target_index") == index or self._clock() > until:
                self._switching = None
            else:
                # Back from the VLC here to a server target: the server is
                # still on its last one, which was never what we switched from.
                out.update(target_index=index, now={}, playback_request={}, audio={}, subs={},
                           chapters=[], receiver_unreachable=False, interrupted=None, handoff=None)
        return out

    def command(self, kind, **payload):
        left = self._left_here() if kind == "target" else None
        if kind == "cast" and payload.get("index") is not None and self.local is not None:
            there = int(payload["index"])
            if there == self._local_index() and payload.get("screen"):
                # One of the server's that was removed since: the server says so.
                return self.controller.command(kind, **payload)
            if (there == self._local_index()) != self._local_on:
                self.command("target", index=there)      # to the VLC here, or away from it
            if self._local_on:
                payload = {k: v for k, v in payload.items() if k not in ("index", "screen")}
        if self.local is not None and self._local_command(kind, payload):
            return
        if self.local is not None and kind == "cast":
            payload["player"] = self.local.player    # so it's paused if we go on here
        if left:
            payload["left"] = left           # so the server's other windows can go on from it
        if self.local is not None and kind == "cast" and payload.get("move_from") == self._local_index():
            path, resume = payload.get("path"), int(payload.get("resume") or 0)
            return self.local.hand_over(path, resume, lambda pos: self.controller.command(
                kind, **dict(payload, resume=pos)))
        self.controller.command(kind, **payload)

    def _pauses_when_left(self):
        """Whether the server's target is its VLC, playing for this computer:
        the server pauses that when we pick our own (Engine._arrive)."""
        status = self._server_status
        targets, index = status.get("targets") or [], status.get("target_index")
        return (isinstance(index, int) and 0 <= index < len(targets)
                and targets[index].get("type") == "vlc"
                and self.local.player in (status.get("started_by") or []))

    def _left_here(self):
        """{path, pos} of what this computer's VLC has while it's the target."""
        now = self.local.now if self.local is not None and self._local_on else {}
        if not now.get("path") or now.get("state") not in ("PLAYING", "PAUSED"):
            return None
        return {"path": now["path"], "pos": int(now.get("pos") or 0), "player": self.local.player}

    def _local_command(self, kind, payload):
        """Handle a command for "VLC on this PC"; False: send it to the server."""
        if kind == "target":
            picked = int(payload.get("index", -1)) == self._local_index()
            if picked != self._local_on:
                self._switching = None
                if picked:
                    self._left_paused = self._pauses_when_left()
                    self.local.enter()
                else:
                    self.local.leave()
                    self._switching = (int(payload.get("index", -1)), self._clock() + self.SWITCH_S)
                self._local_on = picked
                self._remix()
            return picked
        if not self._local_on:
            return False
        if kind == "cast":
            resume, take = self._take_over(payload)
            self.local.play(payload.get("path"), resume, take, saved=payload.get("saved") is True,
                            on=payload.get("from_screen") or screen_id(self._server_status, take))
        elif kind == "transport":
            self.local.transport(payload.get("action"))
        elif kind == "jump" and payload.get("path") not in (None, "", self.local.path):
            log.info("VLC on this PC: jump ignored, it plays something else by now")
        elif kind == "jump":
            self.local.seek_to(int(payload.get("secs") or 0))
        elif kind == "key":
            return self.local.key(payload.get("cmd"))      # TV keys still go to the server
        elif kind == "audio":
            self.local.select_audio(payload.get("i") or 0)
        elif kind == "sub":
            self.local.select_subtitle(payload.get("i"))
        elif kind in ("compatibility_retry", "compatibility_reset"):
            pass                                           # for TVs only
        else:
            return False
        return True

    def _take_over(self, payload):
        """(where to start, the TV to take it from or None). "Continue here"
        (``move_from``: the server's target it was on) moves playback: the
        server stops it there, and it goes on from the place reached by now.
        Usually the server was never told another target was picked, so its
        target still plays it. If it went on to another one in between, only
        the server knows that TV, and says where it was (Engine.take_left)."""
        resume, path = int(payload.get("resume") or 0), payload.get("path")
        now, index = self._server_status.get("now") or {}, payload.get("move_from")
        if index is None or not path:
            return resume, None
        if index != self._server_status.get("target_index"):
            return resume, index
        me = self.picked() or history.FIRST
        if now.get("path") != path or now.get("who") not in (None, "", me):
            return resume, None                  # (someone else watches it there by now)
        # only if it still plays that, and for us, when the server gets this
        self.controller.command("transport", action="stop", path=path, watcher=me)
        return int(now.get("pos") or 0) or resume, None

    def refresh(self):
        self.controller.refresh()

    def history(self, done):
        client = self.controller.client

        def work():
            try:
                result = client.history()
            except Exception:                    # noqa: BLE001 - offline: no history
                return []
            if not isinstance(result, dict) or not result.get("ok"):
                return []
            playing = result.get("playing")      # apart, as the lists leave it out
            return (result.get("items") or []) + ([playing] if playing else [])
        run_async(work, done)

    def picked(self):
        return getattr(getattr(self.controller, "client", None), "profile", None)

    def pick(self, who, owned=False):
        from ..server_client import pick_profile
        pick_profile(self.controller.client, who, owned)

    def provider(self):
        from ..ui.library import ServerProvider
        controller = self.controller
        return ServerProvider(controller.client,
                              lambda: (controller.snapshot or {}).get("server"))

    def close(self):
        if self.local is not None:
            self.local.close()
        if self.link is not None:
            self.link.stop()
        self.controller.close()


class EngineBackend(Backend):
    """Standalone mode: this process owns playback through an Engine."""
    mode = "standalone"

    TV_POLL_MS = 5000
    CAST_POLL_MS = 3000
    TICK_MS = 1000

    def __init__(self, engine_factory=None, playback_role="owner", parent=None, server_name=""):
        super().__init__(parent)
        if engine_factory is None:
            from ..engine import Engine
            engine_factory = Engine
        self.engine = engine_factory(run_async=run_async, on_change=self._changed,
                                     on_status=self._engine_status,
                                     playback_role=playback_role)
        self.engine.server_name = server_name
        self.connected = True
        self._said = ""                  # the engine's last message, to say it once
        self._timers = []
        self.phone_error = ""
        # The phone web server (webremote) talks to its "window" through these.
        from ..ui.webbridge import WebBridge
        self.web_bridge = WebBridge(self)
        self.web_bridge.do.connect(self._phone_do)      # HTTP thread -> GUI thread
        self.phone = None

    def _changed(self):
        me = profiles.mine()
        self._set_status(access.shown(self.engine.web_status(me), me, {"who": "", "sure": True}))

    def _engine_status(self, text):
        if text:
            self._said = str(text)
            self.message.emit(tone_of(text), str(text))

    def start(self):
        self.engine.init_target()
        for interval, fn in ((self.TV_POLL_MS, self.engine.poll_tv),
                             (self.CAST_POLL_MS, lambda: self.engine.poll_cast(routine=True)),
                             (self.TICK_MS, self.engine.tick)):
            timer = QTimer(self)
            timer.timeout.connect(fn)
            timer.start(interval)
            self._timers.append(timer)
        self._changed()
        self.engine.poll_tv()
        self.engine.poll_cast()
        from .phone import PhoneServer
        self.phone = PhoneServer(self, self)
        self.phone.start()

    # ── the phone remote's view of this app (see webremote) ──
    def web_status(self, who=history.FIRST):
        return self.engine.web_status(who)    # cached state only: HTTP-thread safe

    def web_history(self, who=history.FIRST, sure=True):
        return self.engine.web_history(who, sure)

    def web_place(self, path, who=history.FIRST, sure=True):
        return self.engine.saved_place(path, who, sure)

    def history(self, done):
        done(history.watch_recent(who=profiles.mine()))

    def web_pair(self, pin, name="Phone"):
        return self.engine.web_pair(pin, name)

    def web_refused(self, kind, payload):
        """The phone's answer comes before what it asked for is done; this much
        can be said right away (reads only: HTTP-thread safe)."""
        payload, gone = self.engine.named(payload)
        return {"ok": False, "error": gone} if gone else self.engine.kept_from(kind, payload)

    def _phone_do(self, kind, payload):
        self.engine.web_do(kind, payload)
        self._changed()

    def refresh(self):
        self._changed()

    def command(self, kind, **payload):
        self._said = ""
        payload["who"] = profiles.mine()
        result = self.engine.web_do(kind, payload)
        if isinstance(result, dict) and result.get("ok") is False and result.get("error"):
            if (str(result["error"]) != self._said
                    and result.get("reason") not in ("in_use", "no_screen")):     # (asked instead)
                self.message.emit("error", str(result["error"]))
            if result.get("reason"):
                self.refused.emit(result)
        elif isinstance(result, dict) and result.get("message"):
            self.message.emit("info", str(result["message"]))
        self._changed()

    def picked(self):
        return config.CFG.get("profile")

    def pick(self, who):
        config.CFG["profile"] = who
        config.save_config(config.CFG)

    def provider(self):
        from ..ui.library import LocalProvider
        return LocalProvider()

    def close(self):
        for timer in self._timers:
            timer.stop()
        if self.phone is not None:
            self.phone.stop()
        self.engine.shutdown()
