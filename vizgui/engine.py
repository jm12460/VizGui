"""The playback engine: all cast/VLC control + state, with no Qt and no widgets.

A view (the desktop ``MainWindow``) or a headless server owns an ``Engine``,
drives its ``poll_cast``/``poll_tv``/``tick`` on a timer, forwards user actions
to its methods, and renders its state. The engine never touches a widget:

* it offloads blocking device I/O through the injected ``run_async`` (Qt's thread
  pool in the GUI, a worker thread headless), whose callbacks run back where the
  caller put them;
* after any state change it calls ``on_change()`` so the view can re-render;
* one-off messages (an error, a launch result) go through ``on_status(msg)``.

The web-remote API (``web_status``/``web_history``/``web_pair``/``web_do``) lives
here too, so the phone works identically with or without the desktop window.
"""
import os
from copy import deepcopy
from dataclasses import asdict
import math
import secrets
import stat
import time
from urllib.parse import urlsplit

from . import config
from . import chromecast
from . import devices
from . import tvremote
from . import cast_compatibility
from . import history
from . import probe
from .config import save_config
from .attempts import AttemptLimiter
from .helpers import fmt_time
from .paths import VIDEO_GLOBS, log
from .securelink import same_secret
from .smartcast import sc_key, sc_status, KEYS
from .webremote import web_path_ok
from .playback import (TARGET_FACTORIES, CastTarget, VlcTarget, PlaybackTarget,
                       TargetCapabilities, UnavailableTarget)
from .playback import media
from .playback.targets import pause_opening, seek_parked
from .places import Places
from .seeklog import SeekLog


def _sender(content):
    """The address a stream comes from, for the log."""
    try:
        return urlsplit(content or "").netloc or "an unknown address"
    except ValueError:
        return "an unknown address"


def run_sync(fn, on_done=None):
    """Default runner: execute inline. Fine for tests and simple drivers; the GUI
    injects Qt's thread pool so device I/O doesn't block the UI."""
    try:
        res = fn()
    except Exception as e:
        res = {"error": str(e)}
    if on_done is not None:
        on_done(res)


def unreadable_media(path):
    """A friendly reason a local media file can't be played, else None.
    Paths that aren't local regular files (URLs, vanished files) are left
    to the normal launch handling."""
    try:
        info = os.stat(path)
    except (OSError, TypeError, ValueError):
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    if info.st_size == 0:
        return "This file is empty. It may be damaged or still downloading."
    try:
        with open(path, "rb") as f:
            f.read(1)
    except OSError:
        return "This file can't be read. Check that its drive or share is available."
    return None


def _same_file(a, b):
    """Two paths to the same file, however a player writes them (VLC may
    differ from the path VizGui gave it in separators or, on Windows, case)."""
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _display(file_name):
    if not file_name:
        return ""
    from .qmlbridge.names import display_name
    return display_name(file_name)["line"] or file_name


class Engine:
    PLAYBACK_CONFIRM_TIMEOUT = 45
    # A TV that got stuck starting something is given this long, stopped,
    # before it's sent the same again.
    STUCK_REST_S = 5
    TV_STUCK = ("The TV got stuck and didn't start this, twice. Turn it off and on "
                "(or unplug it for 30 seconds), then play it again.")
    FALLBACK_BUFFER_WAIT = 8
    FALLBACK_BUFFER_MIN_POLLS = 3
    NETWORK_RECOVERY_WAIT = 10
    def __init__(self, run_async=run_sync, on_change=None, on_status=None,
                 playback_role="owner", target_factories=None):
        if playback_role not in ("owner", "observer"):
            raise ValueError(f"Invalid playback role: {playback_role}")
        self.playback_role = playback_role
        self._run = run_async
        self._on_change = on_change or (lambda: None)
        self._on_status = on_status or (lambda msg: None)

        # Adapters register by stable config type. Tests and future protocol
        # integrations can inject factories without changing engine dispatch.
        factories = dict(TARGET_FACTORIES)
        # Keep the built-in constructor hooks for existing embedders and tests.
        factories.update(cast=CastTarget, vlc=VlcTarget)
        if target_factories:
            factories.update(target_factories)
        self.targets = {kind: factory() for kind, factory in factories.items()}
        self.target = "cast"
        self.active = self.targets[self.target]
        self.target_index = -1           # index into config targets (web_status)
        self.now_title = None            # real filename of what we're casting
        self.now_live = False            # True while live-transcoding (no seek/dur)
        self._casting = False            # True from request until the launch finishes
        self._playback_request = None
        self._launch_started_at = None
        self._request_started_at = None
        self._attempt_number = 0
        self._request_buffering_logged = False
        self._launch_generation = 0
        self._start_waiting = None       # when the TV was last seen still waiting to start
        self._original_forced = False
        self._fallback_buffer = None
        self._fallback_disallowed = False
        self._compatibility_key = None
        self._pending_format_fallback = None
        self._sources_revision = 0
        self._poll_generation = 0
        self._poll_out = self._tv_poll_out = None    # when the poll still out was sent
        self._confirmation_deadline = None
        self.auto_next = bool(config.CFG.get("auto_next", True))
        self._now_path = None            # the file currently cast ("next in folder")
        self._saw_playing = False        # True once this cast reached PLAYING
        self._user_stopped = False       # True when the user hit Stop (no auto-next)
        self._early_stops = []           # monotonic times the receiver quit mid-item
        self._recovered_cast_session = False
        self._startup_recast_attempted = False
        self._interruption_checked = False
        self._interrupted_playback = None
        self._receiver_idle = False
        self._receiver_unreachable = False
        self._receiver_content_id = None
        self._receiver_content_conflict = False
        self._foreign_content = None     # another sender's session on our receiver
        self._suspect_content = None     # not ours, by one answer: see _other_sender
        self._replaced_content = None    # what the TV had when the last start was asked for
        self._receiver_status_content_id = None
        self._receiver_status_file = None
        self._receiver_confirmed_position = None
        self._network_recovery = None
        # last-known playback, advanced locally once a second between polls
        self._np_pos = 0; self._np_dur = 0; self._np_state = ""; self._np_playing = False
        self._resume_base = 0            # where in the file a live stream begins, in secs
        self._began_early = None         # (path, that, the later place that was asked for)
        self._last_save = 0.0            # throttle history writes during playback
        self._seeks = SeekLog()
        self._media = {"audio": [], "subs": [], "chapters": []}   # ffprobe of current
        self._audio = None               # selected audio track (0-based), None=default
        self._sub = None                 # selected subtitle descriptor, None=off
        self._pair_attempts = AttemptLimiter()
        self._tv_text = ""               # SmartCast status line for the pill
        self._message = None             # transient now-playing message (error/result)
        self._display_title = ""         # now-playing title while a file is playing
        self._unknown_stream_logged = False   # "transcode source unknown" said for this stream
        self.headless = False            # the background server: see _why_not_selectable
        self.server_name = ""            # observer: where the server is ("" = on this computer)
        self._left = None                # what still plays on the TV we switched away from
        self._moving = None              # token of a "Continue here" still stopping that TV
        self._still_playing = ""         # the TV that couldn't be stopped for it
        # Whose place in a file counts: whoever last started it or took it further.
        self.places = Places(keep=playback_role == "owner")
        self._turn = 0                   # bumped whenever something else plays here
        self._parked = None              # the item VLC here was paused at when left
        self._gone_since = 0.0           # when the TV was found unreachable
        self._awaiting = None            # [place a start asked for, since when]: see _settled
        self._started_by = ()            # the computers whose session this playback is
        self._handoff = None             # what a computer's own VLC was left at, to go on here
        self._remote_plays = {}          # each desktop player's "VLC on this PC" from here

    def _supports(self, capability):
        caps = getattr(self.active, "capabilities", None)
        # Preserve the pre-capabilities contract for third-party and test targets.
        return (bool(getattr(caps, capability, True))
                if isinstance(caps, TargetCapabilities) else True)

    def _unsupported(self, capability):
        self._status(f"{self.active.name} does not support {capability.replace('_', ' ')}.")
        return False

    def _cast_observer(self):
        """Never operate on a Cast receiver owned by another engine."""
        return self.playback_role == "observer" and self.target == "cast"

    SERVER_TARGETS = ("cast", "airplay")     # an observer leaves these to the server

    def _server_has(self, kind):
        """A VizGui server runs, and this kind of target is its to play on."""
        return self.playback_role == "observer" and kind in self.SERVER_TARGETS

    def _why_not_selectable(self, target):
        """Why ``target`` can't be picked, or "". A headless server may have
        no desktop to show VLC on, so it plays only where it owns the whole
        session; in a desktop app every kind it knows can be picked, by its
        window and by a phone paired with it."""
        kind = target.get("type", "cast")
        adapter = self.targets.get(kind)
        if adapter is None:
            return "This version of VizGui can't play on it"
        caps = getattr(adapter, "capabilities", None)
        owned = (caps.server_owned_session if isinstance(caps, TargetCapabilities)
                 else kind == "cast")
        if not self.headless or owned:
            return ""
        return ("Off: turn on “Play VLC on the server computer” in Settings" if kind == "vlc"
                else "The server can't play on it")

    def server_label(self):
        return f"your VizGui server at {self.server_name}" if self.server_name else (
            "the VizGui server on this computer")

    def _observer_blocked(self, to_cast=False):
        """Refuse, saying why, what only the server may do (see _server_has)."""
        if not self._server_has(self.target):
            return False
        who = self.server_label()
        reason = f"{who[0].upper()}{who[1:]} controls this TV. "
        if not to_cast:
            reason += "Connect to the server to control it."
        elif any(t.get("type") == "vlc" for t in config.CFG.get("targets", [])):
            reason += "Connect to the server to cast, or pick VLC on this PC."
        else:
            reason += "Connect to the server to cast."
        log.info("left to the server (%s): %s", self.active_target_name(), reason)
        self._message = reason
        self._status(reason)
        return True

    # ---- view hooks ----
    def _changed(self):
        self._on_change()

    def _status(self, msg):
        self._on_status(msg)

    # ---- target selection ----
    def init_target(self):
        """Point the engine at the first configured target that can work here
        (so a VLC-only setup doesn't leave 'cast' active and poll go-chromecast
        with no device, and a TV added after "VLC (this PC)" becomes active
        when VLC isn't installed). None can: the first, as before, so it says
        what's missing."""
        targets = config.CFG.get("targets", [])
        if not targets:
            self.target_index = -1
            return
        usable = [i for i, t in enumerate(targets) if self._usable(t)]
        # With a server running, start on what this app can play on itself.
        own = [i for i in usable if not self._server_has(targets[i].get("type", "cast"))]
        self.target_index = (own or usable or [0])[0]
        self._apply_target(targets[self.target_index])
        if self.target != "cast":
            # The TV's remote keys and status still use the first TV: read its
            # address and key again, so a TV paired while VLC is active isn't
            # checked with the key it had before.
            config.apply_active_cast(config.CFG)

    def _usable(self, target):
        """The target's kind is installed here (go-chromecast for Cast, VLC
        for VLC…). Cheap: no network."""
        impl = self.targets.get(target.get("type", "cast")) if isinstance(target, dict) else None
        if impl is None or not hasattr(impl, "available"):
            return False
        try:
            ok, _ = impl.available()
        except Exception:                       # noqa: BLE001 - a broken check isn't usable
            return False
        return bool(ok)

    def _apply_target(self, t):
        self._receiver_unreachable = False
        self._receiver_content_id = None
        self._receiver_content_conflict = False
        self._foreign_content = None     # another sender's session on our receiver
        self._receiver_status_content_id = None
        self._receiver_status_file = None
        self._receiver_confirmed_position = None
        self._network_recovery = None
        self._suspect_content = self._replaced_content = None
        self.places.on(t)
        self.target = t.get("type", "cast")
        self.active = self.targets.get(self.target) or UnavailableTarget(self.target)
        if self.target == "cast":
            config.set_active_cast(t)
        elif self.target == "airplay":
            self.active.configure(t)

    def set_target_index(self, i):
        targets = config.CFG.get("targets", [])
        if not (0 <= i < len(targets)):
            return
        if (i == self.target_index and self.places.is_on(targets[i])
                and (self._now_path or self._is_starting())):
            # Picked again, as when a computer comes back from its own VLC:
            # what plays here goes on, and everything known about it stays.
            log.info("target %s picked again: it goes on", targets[i].get("name"))
            if self.target == "cast":
                config.set_active_cast(targets[i])       # (paired again in Setup)
            self._changed()
            self.poll_cast()
            return
        if i != self.target_index:
            left = targets[self.target_index] if 0 <= self.target_index < len(targets) else {}
            launching, starting = self._casting, self._is_starting()
            self._cancel_playback_request("Playback start cancelled: target changed")
            if starting:                         # on purpose: no error to show on the new one
                self._playback_request.update(state="stopped", error=None, error_code=None)
            self._moving, self._still_playing, self._handoff = None, "", None
            self.remember()
            if self.target == "airplay":
                self.active.shutdown()
            elif starting and self._now_path:
                # Nobody watches it yet: it's cancelled, or it would begin
                # later with no one following it. A start that's still being
                # sent to the player is dealt with once it's there (see cast).
                if self.target == "vlc":
                    self._park()
                if not launching:
                    self._abandon(self.active, self.target, left,
                                  getattr(self.active, "handle", None))
            elif self.target == "cast" and self._now_path and self._saw_playing:
                # A TV plays on: someone may be watching it. Keep what it takes
                # to stop it if this is continued elsewhere (_move_here), or to
                # track it again when it's picked again (_readopt).
                self._left = {"index": self.target_index, "target": dict(left),
                              "content_id": self._receiver_content_id,
                              "handle": getattr(self.active, "handle", None),
                              "writer": self.places.writer, "by": self._started_by,
                              "path": self._now_path, "title": self.now_title or "",
                              "base": self._resume_base, "live": self.now_live,
                              "dur": self.source_duration() or (0 if self.now_live else self._np_dur),
                              "media": self._media, "audio": self._audio, "sub": self._sub}
            elif self.target == "vlc":
                # VLC stays open when another target is picked; pause it at the
                # saved place so it doesn't play on unwatched (and untracked).
                self._park()
                pause = getattr(self.active, "pause_only", None)
                if pause is not None and self._np_state == "PLAYING":
                    log.info("target changed: pausing VLC at %ss", self.playback_position())
                    self._run(pause, lambda _: None)
            self._let_go()
            self._started_by = ()
        self.target_index = i
        self._apply_target(targets[i])
        log.info("target -> %s (%s)", self.target, targets[i].get("name"))
        self._back_to_parked()
        self.now_title = None
        self._changed()
        self.poll_cast()

    def start_on(self, indexes):
        """The server starts on the screen it was on last, if that's still one
        of ``indexes``: what plays there is followed again. Else the first."""
        self.set_target_index(self.places.last_on(config.CFG.get("targets", []), indexes))

    def _is_starting(self):
        """A start that was asked for hasn't been seen playing yet."""
        request = self._playback_request or {}
        return (request.get("state") in ("accepted", "starting")
                or (request.get("error_code") == "confirmation_timeout"
                    and not self._saw_playing and not self._user_stopped))

    def _abandon(self, player, kind, target, handle):
        """Another screen was picked before this start played: undo it there."""
        if kind == "cast" and hasattr(player, "end_start"):
            target = dict(target)
            log.info("left while it was starting: ending it on %s", target.get("name"))
            self._run(lambda: player.end_start(target, handle), lambda _: None)
        elif kind == "vlc" and hasattr(player, "pause_only"):
            log.info("left while it was opening: pausing VLC")
            self._run(lambda: pause_opening(player), lambda _: None)

    def _let_go(self):
        """Forget the item of the target being left (its place is saved). The
        next target's first answer is about that target: taken for this item,
        "idle" meant it had stopped early, or had ended and the next episode
        was due."""
        if self.target == "cast" and self._now_path and not self._cast_observer():
            history.clear_current()      # nothing known yet (startup): recovery needs it
        self._settle_playback_request("stopped")
        self._now_path = None
        self.now_title = None
        self.now_live = False
        self._resume_base = 0
        self._recovered_cast_session = False
        self._saw_playing = False
        self._np_playing = False
        self._np_pos = 0; self._np_dur = 0; self._np_state = ""
        self._media = {"audio": [], "subs": [], "chapters": []}
        self._audio = None
        self._sub = None
        self._message = None
        self._awaiting = None

    def _new_turn(self, path):
        self._turn += 1
        self.places.new_turn(path, self._started_by)

    # ── VLC here, paused when another screen was picked ────────────────────

    def _park(self):
        if self._now_path:
            self._parked = dict(self._ended_at(self.playback_position()),
                                by=self._started_by, turn=self._turn, hidden=False,
                                opening=self._awaiting is not None)

    def _back_to_parked(self):
        """VLC is picked again. If anything played since, what it was paused
        at isn't where things are: it's not shown as current (going on from
        the last screen is offered instead), and the same file is moved on to
        its newest place, for whoever presses Play in VLC itself."""
        parked = self._parked
        if self.target != "vlc" or parked is None:
            return
        parked["hidden"] = parked["hidden"] or parked["turn"] != self._turn
        self._move_parked_on()

    def _move_parked_on(self, pos=None):
        parked = self._parked
        if pos is None:
            pos = self.places.moved_on(parked["path"], parked["pos"], parked["writer"])
        if pos is not None and abs(pos - parked["pos"]) > 3:
            parked["opening"] = False
            vlc, path = self.active, parked["path"]
            self._run(lambda: seek_parked(vlc, path, pos), lambda _: None)

    def _still_parked(self, st):
        """VLC's answer is about an item kept hidden (see _back_to_parked)."""
        parked = self._parked
        if self.target != "vlc" or parked is None or self._now_path:
            return False
        same = not st.get("path") or _same_file(st["path"], parked["path"])
        if parked["hidden"] and same and st.get("state") == "PAUSED":
            return True
        self._parked = None
        if same:                                 # shown again, or played on in VLC
            self.places.writer, self._started_by = parked["writer"], parked["by"]
            if parked["opening"]:                # paused before it got to its place: it says 0:00
                self._awaiting = [parked["pos"], None]
        return False

    # ── a computer's own VLC ("VLC on this PC") ────────────────────────────

    @staticmethod
    def _player_id(p):
        player = p.get("player") if isinstance(p, dict) else None
        ok = (isinstance(player, str) and 0 < len(player) <= 64
              and all(c.isalnum() or c in "-_" for c in player))
        return player if ok else ""

    def _arrive(self, p):
        """A computer picked its own VLC. What it had this server play is
        paused if that's VLC (a TV plays on: someone may be watching it).
        Says what that was, and the newest place in the file the computer's
        VLC was left at (``path``), so it doesn't go on from an old one."""
        out, player = {"ok": True}, self._player_id(p)
        if not player or self.playback_role == "observer":
            return out
        ours = bool(self._now_path) and player in self._started_by
        opening = self._is_starting()
        pause = getattr(self.active, "pause_only", None)
        if (ours and self.target == "vlc" and pause is not None
                and (opening or self._np_state == "PLAYING")):
            log.info("a computer went on to its own VLC: pausing VLC at %ss",
                     self.playback_position())
            self.remember()
            if opening:                          # paused as soon as it's open
                vlc = self.active
                pause = lambda: pause_opening(vlc)       # noqa: E731
                self._playback_request.update(state="playing", error=None, error_code=None)
                self._casting, self._confirmation_deadline = False, None
            self._poll_generation += 1           # a poll already out still says PLAYING
            self._np_state, self._np_playing = "PAUSED", False
            self._run(pause, lambda _: self.poll_cast())
            self._changed()
        last = self.places.played_for.get(player)
        if last:
            out["last"] = {"path": last, "there": ours}
        path = p.get("path")
        if isinstance(path, str) and path and web_path_ok(path):
            newest = history.place(path)
            if newest is not None:
                owner = self.places.owner(path) or ""
                out["place"] = dict(newest, yours=owner.startswith(f"player:{player}:"))
        return out

    def _starters(self, p, path):
        """The computers this start is for: the one that asked, and the one
        whose place is being continued."""
        by, offer = {self._player_id(p)}, self._handoff
        if offer is not None and _same_file(offer["path"], path):
            by.add(offer["player"])
        return tuple(sorted(by - {""}))

    def _cast_for(self, by, path, resume):
        before, self._started_by = self._started_by, by
        if self.cast(path, resume):
            return True
        self._started_by = before
        return False

    def _readopt(self, st):
        """Back on a TV that still plays what we left on it: track it again."""
        left = self._left
        if left is None or left["index"] != self.target_index:
            return
        self._left = None
        if not left["content_id"] or st.get("content_id") != left["content_id"]:
            return
        self._now_path, self.now_title = left["path"], left["title"]
        self._resume_base = left["base"]
        self.places.writer, self._started_by = left["writer"], left["by"]
        self._turn += 1                          # this counts as playing since VLC was left
        self._media, self._audio, self._sub = left["media"], left["audio"], left["sub"]
        self._user_stopped, self._saw_playing = False, True
        history.set_current(left["path"], left["title"], left["base"])
        log.info("back on a TV still playing %s", left["title"])

    def _left_playing(self, path, index):
        """The TV at ``index`` that we left playing ``path``, or None."""
        left = self._left
        if (left is None or type(index) is not int or left["index"] != index
                or not _same_file(left["path"], path)
                or not hasattr(self.targets.get("cast"), "stop_left")):
            return None
        return left

    def _stop_left(self, left, resume, then):
        """Stop it there, and save its place. then(place reached by now, or
        ``resume`` when it couldn't say; what went wrong, or "")."""
        self._left = None
        stop_left, name = self.targets["cast"].stop_left, self._name_of(left)
        log.info("continuing %s on another screen: stopping it on %s", left["title"], name)

        def done(st):
            st = st if isinstance(st, dict) else {}
            pos = resume
            if st.get("stopped") and st.get("pos"):
                pos = st["pos"] + (left["base"] if left["live"] or st.get("live") else 0)
                self.places.record(left["path"], pos, left["dur"], left["title"], left["writer"])
            if st.get("error"):
                log.warning("couldn't stop %s: %s", name, st["error"])
            then(pos, st.get("error") or "")
        self._run(lambda: stop_left(left["target"], left["content_id"], left["handle"]), done)

    @staticmethod
    def _name_of(left):
        return left["target"].get("name") or "The TV"

    def _may_still_play(self, left):
        name = self._still_playing = self._name_of(left)
        self._status(f"{name} didn't answer, so it may still be playing")
        self._changed()

    def _place_left(self, path, resume, move_from):
        """Where "Continue here" goes on from the VLC here that was paused when
        it was left. The offer (``resume``) is what a window saw last, which
        may be from just before a jump."""
        targets, parked = config.CFG.get("targets", []), self._parked
        if (parked is None or type(move_from) is not int or not 0 <= move_from < len(targets)
                or targets[move_from].get("type") != "vlc"
                or not _same_file(parked["path"], path)):
            return resume
        newest = self.places.moved_on(path, parked["pos"], parked["writer"])
        return parked["pos"] if newest is None else newest

    def _move_here(self, path, resume, move_from, by=()):
        """"Continue here": stop the TV we left playing ``path`` and play on
        from the place it has reached by now. False when there is no such TV,
        or this target couldn't play it (then the TV isn't touched)."""
        left = self._left_playing(path, move_from)
        if (left is None or self._observer_blocked() or unreadable_media(path)
                or not self.active.available()[0]):
            return False
        token = self._moving = object()

        def then(pos, error):
            if self._moving is not token:
                return                           # Stop, or something else picked, since
            self._moving = None
            if self._cast_for(by, path, pos) and error:
                self._may_still_play(left)
        self._stop_left(left, resume, then)
        return True

    def take_left(self, p, reply):
        """The same for a computer that continues it in its own VLC: stop the
        TV, and reply({"ok", "pos"}) with the place it had reached."""
        path = p.get("path")
        left = self._left_playing(path, p.get("index")) if isinstance(path, str) else None
        if left is None:
            # No TV plays it. A VLC paused here may have got further since.
            pos = self._place_left(path, None, p.get("index")) if isinstance(path, str) else None
            return reply({"ok": True} if pos is None else {"ok": True, "pos": pos})

        def then(pos, error):
            if error:
                self._may_still_play(left)
            reply({"ok": True} if pos is None else {"ok": True, "pos": pos})
        self._stop_left(left, None, then)

    HANDOFF_TTL = 600         # an offer to go on here is forgotten after this long

    def _take_handoff(self, left):
        """A computer switched here from its own VLC ("VLC on this PC"), which
        this server only hears about: keep its place, so every window can
        offer to go on from there."""
        if not isinstance(left, dict) or self.playback_role == "observer":
            return
        path, pos = left.get("path"), left.get("pos")
        if not isinstance(path, str) or type(pos) is not int or pos < 0 or not web_path_ok(path):
            return
        if self.target == "vlc" and self._now_path and self._np_state == "PAUSED":
            self._park()                         # VLC here was left behind
            self._let_go()
        if self._now_path:
            return                               # something plays here
        if self.target == "vlc" and self._parked is not None:
            self._parked["hidden"] = True
            self._move_parked_on(pos if _same_file(path, self._parked["path"]) else None)
        self._handoff = {"id": secrets.token_hex(8), "path": path, "pos": pos,
                         "player": self._player_id(left),
                         "title": os.path.basename(path), "at": time.monotonic()}
        self._changed()

    def handoff(self):
        """{id, path, pos, title, name} to offer on the current target, or None."""
        offer = self._handoff
        if (offer is None or self._now_path
                or time.monotonic() - offer["at"] > self.HANDOFF_TTL):
            return None
        return {**{k: offer[k] for k in ("id", "path", "pos", "title")},
                "name": _display(offer["title"])}

    def active_target_name(self):
        targets = config.CFG.get("targets", [])
        if 0 <= self.target_index < len(targets):
            return targets[self.target_index].get("name") or self.target
        return self.target

    # ---- continue-watching + cast recovery ----
    def playback_position(self):
        """The episode position, not the elapsed time of a live stream. Until
        a start gets to the place it was asked for, that place."""
        if self._awaiting is not None and self._now_path:
            return max(self._awaiting[0], self._reported_position())
        return self._reported_position()

    def _reported_position(self):
        base = self._resume_base if self.now_live and not self._cast_observer() else 0
        pos, length = self._np_pos + base, self.source_duration()
        return min(pos, length) if length else pos

    def remember(self):
        """Record where the current file stopped. For a live stream the reported
        pos is relative to the resume point, so add the base."""
        if self._cast_observer() or self._awaiting is not None:
            return                       # (still opening at the place asked for)
        # Some receivers report position before duration. A known position is
        # sufficient for history, which supports an unknown duration (zero).
        if self._now_path and (self._np_dur > 0 or self.now_live or self._np_pos > 0):
            # A transcoded stream's duration can describe only the portion
            # after the seek, while its saved position is an absolute offset.
            # Those values must not be used together to decide it finished;
            # the source file's probed length is absolute, so prefer it.
            duration = self.source_duration() or (0 if self.now_live else self._np_dur)
            self.places.record(self._now_path, self._reported_position(), duration,
                               self.now_title or "")
            self._last_save = time.time()

    SETTLE_S = 20             # a start is given this long to reach the place asked for

    def _settled(self):
        """A player asked to start at 5:30 says 0:00 until it gets there.
        Saving that would erase the place (see history.record)."""
        if self._awaiting is None:
            return
        want, since = self._awaiting
        if since is None and self._np_state == "PLAYING":
            since = self._awaiting[1] = time.monotonic()
        if (self._reported_position() >= want - 15
                or (since is not None and time.monotonic() - since > self.SETTLE_S)):
            self._awaiting = None

    EARLY_STOP_WINDOW = 30 * 60      # seconds
    EARLY_STOP_HINT = 2              # early stops within the window before the hint

    def _note_early_stop(self):
        """Record an early stop; True when they are repeating (a stuck receiver)."""
        now = time.monotonic()
        self._early_stops = [t for t in self._early_stops
                             if now - t < self.EARLY_STOP_WINDOW] + [now]
        return len(self._early_stops) >= self.EARLY_STOP_HINT

    def source_duration(self):
        """Length of the current file from ffprobe (seconds), or 0 if unknown."""
        d = self._media.get("duration") if isinstance(self._media, dict) else 0
        return d if type(d) is int and d > 0 else 0

    def _stopped_early(self):
        """True when the receiver went idle well before the end of the file
        (e.g. the TV showed an error): that is not the episode finishing."""
        duration = self.source_duration() or (0 if self.now_live else self._np_dur)
        if duration <= 0 or self._user_stopped:
            return False
        return self.playback_position() < duration * history._FINISHED

    def _reached_end(self):
        """True when the item ended at its end (or its length is unknown).
        Watched is not enough to play the next one: a TV stopped with its own
        remote during the credits only says that it's idle."""
        duration = self.source_duration() or (0 if self.now_live else self._np_dur)
        return duration <= 0 or self.playback_position() >= duration - min(30, max(4, duration // 10))

    def _other_sender(self, st):
        """Whether the receiver plays another sender's session (another
        computer or phone cast to the TV): True, False, or None while that
        isn't certain. The first time, our item is released with its place
        saved, so we never record its progress, auto-advance past it, or adopt
        it as our own. Letting go of our own would lose its place and its next
        episode, so it takes the same clear answer twice."""
        content = st.get("content_id")
        if not content:
            return False
        if content == self._foreign_content:
            return True
        if not self._now_path or not self._certainly_theirs(content, st.get("state")):
            self._suspect_content = None
            return False
        if self._suspect_content != content:
            self._suspect_content = content
            log.info("the TV plays something from %s, not ours at %s: looking again before letting go",
                     _sender(content), _sender(self._receiver_content_id))
            return None
        self._taken_over(content, st.get("file"))
        return True

    def _certainly_theirs(self, content, state):
        if self._receiver_content_id is None:        # ours never got to play
            lost_to = getattr(type(self.active), "lost_to", None)
            return callable(lost_to) and self.active.lost_to(content) is True
        if content == self._receiver_content_id or state not in ("PLAYING", "PAUSED", "BUFFERING"):
            return False
        not_ours = getattr(self.active, "not_ours", None)
        if callable(not_ours) and not_ours(content) is True:
            return True
        self._receiver_content_id = content          # our own sender, as far as can be told
        return False

    def _taken_over(self, content, file=None):
        title = self.now_title or os.path.basename(self._now_path)
        self.remember()                  # our last position, before adopting theirs
        log.warning("another sender took over the receiver (%s plays %s, ours was at %s); releasing %s",
                    _sender(content), file or "something", _sender(self._receiver_content_id),
                    os.path.basename(self._now_path))
        self._foreign_content, self._suspect_content = content, None
        self._now_path = None
        self.now_title = None
        self._resume_base = 0
        self._awaiting = None
        self._recovered_cast_session = False
        self._saw_playing = False
        self._receiver_content_id = None
        self._receiver_confirmed_position = None
        self._network_recovery = None
        self._media = {"audio": [], "subs": [], "chapters": []}
        self._audio = None
        self._sub = None
        history.clear_current()
        self._message = (f"Another device started casting to the TV. "
                         f"Your place in {title} was saved.")
        # A start still waiting mustn't go on doing so, or take theirs for it.
        self._cancel_playback_request(self._message)
        self._status(self._message)

    def other_sender_plays(self):
        return self.target == "cast" and self._foreign_content is not None

    def _is_our_stream(self, content):
        owns = getattr(type(self.active), "owns_buffering_content", None)
        return callable(owns) and self.active.owns_buffering_content(content) is True

    def _show_other_sender(self, st):
        """Display (never control or record) another sender's session."""
        self._np_pos = st.get("pos", 0)
        self._np_dur = st.get("dur", 0)
        self._np_state = st.get("state", "")
        self._np_playing = self._np_state in ("PLAYING", "")
        self.now_live = bool(st.get("live", False))
        filename = st.get("file") or "Another device"
        self._display_title = "Live cast" if filename == "pipe_output" else filename
        self._changed()

    def recover_cast_item(self, st):
        """After an app restart, reconnect to the active Cast item. The
        direct-vs-transcode matching rules live in history.recover_match."""
        if self._cast_observer():
            return
        media_file = st.get("file", "")
        m = history.recover_match(media_file, history.current(), history.recent())
        if not m:
            # Polled every few seconds: say it once per stream (reset when the
            # receiver goes idle), not on every poll.
            if media_file == "pipe_output" and not self._unknown_stream_logged:
                self._unknown_stream_logged = True
                log.warning("active transcode source unknown; refusing to guess from history")
            return
        self._unknown_stream_logged = False
        self._now_path = m["path"]
        self.now_title = m["title"]
        self._resume_base = m["resume_base"]
        self._recovered_cast_session = m["reattach"]
        if media_file != "pipe_output" and (history.current() or {}).get("path") != m["path"]:
            history.set_current(m["path"], m["title"], 0)
        self._saw_playing = st.get("state") in ("PLAYING", "PAUSED")
        log.info("recovered active Cast item: %s", self.now_title)

    # ---- casting ----
    def set_autonext(self, on):
        if self._observer_blocked():
            return
        self.auto_next = bool(on)
        config.CFG["auto_next"] = self.auto_next
        try:
            save_config(config.CFG)
        except Exception:
            pass
        self._changed()

    def cast(self, path, resume=0, audio=None, sub=None, *, _compatibility=False,
             _request_id=None, _compatibility_origin=None, _force_original=False,
             _picked_up=False, _stuck=False):
        """``_picked_up``: nobody asked, a stream that was lost goes on.
        ``_stuck``: the TV got stuck on this same request; it's tried again."""
        if self._observer_blocked(to_cast=True):
            log.warning("cast refused (%s): %s", self._message, path)
            return False
        problem = unreadable_media(path)
        if problem:
            # Refuse before touching the current show: an empty or unreadable
            # file would otherwise stop the TV and then fail.
            log.warning("cast refused (%s): %s", problem, path)
            self._message = problem
            self._status(problem)
            self._changed()
            return False
        self._moving, self._still_playing, self._handoff = None, "", None
        if self.target == "cast":
            self._left = None            # one Cast stream at a time: this one replaces it
        self._network_recovery = None
        self._replaced_content = (self._receiver_status_content_id or self._receiver_content_id
                                  or self._replaced_content)
        self._suspect_content = None
        self._receiver_content_id = None
        self._receiver_content_conflict = False
        self._foreign_content = None     # another sender's session on our receiver
        self._receiver_status_content_id = None
        self._receiver_status_file = None
        self._receiver_confirmed_position = None
        targets = config.CFG.get("targets", [])
        target = targets[self.target_index] if 0 <= self.target_index < len(targets) else None
        self._compatibility_key = cast_compatibility.media_key(target, path) if self.target == "cast" else None
        request_id = _request_id or secrets.token_hex(8)
        same_request = bool(self._playback_request
                            and self._playback_request.get("id") == request_id)
        _compatibility = (_compatibility or
                          (not _force_original
                           and cast_compatibility.remembered(self._compatibility_key)))
        if not self._playback_request or self._playback_request.get("id") != request_id:
            self._request_started_at = time.monotonic()
            self._pending_format_fallback = None
            self._attempt_number = 0
        self._attempt_number += 1
        self._request_buffering_logged = False
        title = os.path.basename(path.rstrip(os.sep)) or path
        self._playback_request = {"id": request_id, "state": "accepted",
                                  "title": title, "error": None, "error_code": None,
                                  "requested_position": max(0, int(resume or 0))}
        if _compatibility:
            self._playback_request["compatibility_mode"] = "1080p"
            self._playback_request["compatibility_origin"] = _compatibility_origin or "per_file"
        if _stuck:
            self._playback_request["restarted"] = True
        self._start_waiting = None
        self._fallback_buffer = None
        self._fallback_disallowed = False
        self._launch_generation += 1
        launch_generation = self._launch_generation
        self._launch_started_at = time.monotonic()
        self._confirmation_deadline = None
        self._poll_generation += 1
        self._casting = False
        if resume or not _stuck:         # (from the start, but it never played: its place stays)
            self.remember()              # save position of the file we're leaving
        self._seeks.drop()
        self._now_path = path
        self._resume_base = resume
        if self.target == "vlc":
            self._parked = self.places.stopped = None    # replaced there by this
        self._awaiting = [int(resume), None] if resume else None
        if not _picked_up or (self.places.owner(path) or "server:").startswith("server:"):
            self._new_turn(path)         # (else a computer has got further since: that stays)
        # A new cast supersedes a session recovered at startup: don't later
        # "reattach" to it (that restarted this cast from its first seconds).
        self._recovered_cast_session = False
        self._audio = audio
        self._sub = sub
        self._last_save = time.time()
        self._saw_playing = False
        self._user_stopped = False
        ok, msg = self.active.available()
        if not ok:
            msg = msg or f"{self.active_target_name()} can't be used right now"
            log.warning("cast refused (%s): %s", msg, path)
            self._playback_request.update(state="failed", error=str(msg))
            self._message = msg
            self._changed()
            self._status(msg)
            return False
        if not same_request and not _force_original:
            _force_original = cast_compatibility.consume_original_retry(self._compatibility_key)
            if _force_original:
                _compatibility = False
                self._playback_request.pop("compatibility_mode", None)
                self._playback_request.pop("compatibility_origin", None)
                log.info("Cast one-time original-resolution override applied")
        self._original_forced = _force_original
        self._message = None
        self.now_title = os.path.basename(path.rstrip(os.sep)) or path
        if self.target == "cast":
            history.set_current(path, self.now_title, resume)
        self._casting = True
        self._playback_request["state"] = "starting"
        self._receiver_idle = False
        self._np_pos = 0
        self._np_dur = 0
        self.now_live = False
        self._np_playing = False
        self._media = {"audio": [], "subs": [], "chapters": []}
        self._changed()                  # render "Preparing…", disable cast, hide tracks
        items = media.folder_queue(path) if (self.auto_next and os.sep in path) else [path]
        log.info("Cast playback request started request=%s attempt=%s monotonic=%.6f",
                 request_id, self._attempt_number, self._request_started_at or time.monotonic())
        log.info("CAST requested request=%s attempt=%s: %s -> %s",
                 request_id, self._attempt_number, path, self.active.name)
        active, kind = self.active, self.target
        target_index = self.target_index
        probe_result_holder = {}

        def current():
            return (self._playback_request["id"] == request_id
                    and self._launch_generation == launch_generation
                    and self._playback_request["state"] == "starting"
                    and self.active is active and self.target_index == target_index)

        def start():
            if not current():
                return {"error": "Playback request superseded"}
            probe_result = None
            if callable(getattr(type(active), "start_guarded", None)):
                options = {"current": current}
                if _compatibility:
                    options["max_height"] = 1080
                if _stuck:
                    options["rest"] = self.STUCK_REST_S
                if getattr(active, "supports_compatibility_learning", False) is True:
                    options.update(request_id=request_id, generation=launch_generation)
                    probe_result = probe.probe_with_profile(path)
                    probe_result_holder["result"] = probe_result
                    options["source_profile"] = probe_result.get("profile")
                    options["probe_elapsed"] = probe_result.get("elapsed")
                    options["profile_probe_completed"] = True
                    if (not _compatibility and not _force_original
                            and cast_compatibility.cross_file_learning_enabled()
                            and self.target == "cast" and target is not None):
                        file_key = self._compatibility_key

                        def compatibility_lookup(profile, pipeline):
                            if not profile or not profile.output:
                                return None
                            key = cast_compatibility.cross_file_key(
                                target, profile.output, profile.delivery, pipeline)
                            match = cast_compatibility.cross_file_preference(key, file_key)
                            if not match:
                                return None
                            expected = media.cast_format_profile(
                                profile.source, profile.delivery, max_height=1080,
                                tone_mapped=bool((pipeline or {}).get("tone_mapped")))
                            alternative_key = cast_compatibility.cross_file_key(
                                target, expected.output, expected.delivery, pipeline)
                            if alternative_key != match.get("alternative"):
                                return None
                            return {"key": key, "alternative": alternative_key}

                        options["compatibility_lookup"] = compatibility_lookup
                result = active.start_guarded(path, items, self.auto_next, resume, audio, sub,
                                              **options)
                return result
            return active.start(path, items, self.auto_next, resume, audio, sub)

        def done(res):
            if not current():
                if self.target_index != target_index:
                    # Its stream, unless a newer start has replaced that by now.
                    handle = (res.get("handle") if isinstance(res, dict) else None) or (
                        getattr(active, "handle", None)
                        if self._launch_generation == launch_generation else None)
                    self._abandon(active, kind, target or {}, handle)
                return
            probe_result = probe_result_holder.get("result")
            if isinstance(probe_result, dict):
                self._probe_done(path, probe_result.get("tracks", {}))
            self._casting = False
            self._poll_generation += 1
            if res != "playing":
                self._record_format_observation("ambiguous", reason="launch_failed")
                self._pending_format_fallback = None
                if self.target == "cast":
                    history.clear_current()
                    self._let_go()               # whatever the TV shows now, it isn't this
                message = str(res.get("error", res)) if isinstance(res, dict) else str(res)
                if _stuck:                       # it's the TV, not the file
                    log.warning("the second try failed: %s", message)
                    message = self.TV_STUCK
                self._playback_request.update(state="failed", error=message)
                self._message = message
                self._status(message)
            else:
                if self.target == "cast" and not _compatibility:
                    self._playback_request["compatibility_available"] = bool(
                        getattr(active, "_can_fallback_1080", False))
                self._stream_begins(path, int(resume or 0), getattr(active, "began_at", None))
                note = getattr(active, "start_note", None)
                if isinstance(note, str) and note:       # it plays, but not as asked
                    self._playback_request["note"] = note
                    self._status(note)
                learned = getattr(active, "_learned_compatibility", None)
                if self.target == "cast" and isinstance(learned, dict) and learned.get("key"):
                    self._playback_request.update(
                        compatibility_mode="1080p", compatibility_origin="learned_device_format",
                        compatibility_learned=True, compatibility_saved=True,
                        compatibility_preference_key=learned["key"],
                        compatibility_available=bool(getattr(active, "_can_fallback_1080", False)))
                # AirPlay TVs can spend longer waking and negotiating than Cast.
                confirmation_wait = 90 if self.target == "airplay" else self.PLAYBACK_CONFIRM_TIMEOUT
                self._confirmation_deadline = time.monotonic() + confirmation_wait
            self._changed()
            self.poll_cast()
        self._run(start, done)
        if getattr(active, "supports_compatibility_learning", False) is not True:
            self._run(lambda: probe.probe(path),
                      lambda r: self._probe_done(path, r)
                      if (self._playback_request["id"] == request_id
                          and self._launch_generation == launch_generation) else None)
        return True

    def _stream_begins(self, path, asked, began):
        """A stream whose video is only repackaged begins at a keyframe, up to
        several seconds before the place asked for. Counting from that place
        ran ahead, and went past the end (2026-12-27: 21:56 of 21:52)."""
        if not isinstance(began, (int, float)) or self._now_path != path:
            return
        self._resume_base = base = min(asked, math.ceil(began))    # (up: starting there again
        self._began_early = (path, base, asked)                    # begins at the same keyframe)
        if self._awaiting is not None:
            self._awaiting[0] = base
        if self.target == "cast":
            history.set_current(path, self.now_title, base)

    def _format_observation_context(self):
        if (self.target != "cast" or self._cast_observer()
                or self.playback_role != "owner"
                or getattr(self.active, "_format_request_id", None)
                != (self._playback_request or {}).get("id")
                or getattr(self.active, "_format_generation", None) != self._launch_generation):
            return None
        targets = config.CFG.get("targets", [])
        if not (0 <= self.target_index < len(targets)):
            return None
        profile = getattr(self.active, "_format_profile", None)
        if not profile or not profile.output:
            return None
        key_builder = (cast_compatibility.cross_file_key
                       if cast_compatibility.cross_file_learning_enabled()
                       else cast_compatibility.format_key)
        key = key_builder(targets[self.target_index], profile.output, profile.delivery,
                          getattr(self.active, "_format_pipeline", None))
        file_key = cast_compatibility.media_key(targets[self.target_index], self._now_path)
        return (key, file_key) if key else None

    def _record_format_observation(self, kind, *, reason=None):
        context = self._format_observation_context()
        if context is None:
            return False
        key, file_key = context
        return cast_compatibility.record_observation(
            key, kind, file_key=file_key, reason=reason)

    def _capture_format_fallback(self, evidence):
        """Snapshot a verified owned 4K attempt before reopening at 1080p."""
        context = self._format_observation_context()
        if context is None:
            return False
        key, file_key = context
        if evidence == "user_requested_retry":
            content_id = self._receiver_content_id
            owns = getattr(type(self.active), "owns_buffering_content", None)
            if (not content_id or not callable(owns)
                    or not self.active.owns_buffering_content(content_id)):
                return False
        self._pending_format_fallback = {
            "request_id": (self._playback_request or {}).get("id"),
            "target_index": self.target_index,
            "path": self._now_path,
            "format": key,
            "file": file_key,
            "evidence": evidence,
        }
        return True

    def _record_format_fallback_success(self):
        pending = self._pending_format_fallback
        if (not pending or pending.get("request_id") != (self._playback_request or {}).get("id")
                or pending.get("target_index") != self.target_index
                or pending.get("path") != self._now_path):
            self._pending_format_fallback = None
            return False
        context = self._format_observation_context()
        if context is None:
            self._pending_format_fallback = None
            return False
        alternative, file_key = context
        if not alternative or not pending.get("format"):
            self._pending_format_fallback = None
            return False
        ok = cast_compatibility.record_observation(
            pending["format"], "lower_resolution_fallback_success",
            file_key=pending.get("file") or file_key,
            alternative_key=alternative, evidence=pending["evidence"])
        self._pending_format_fallback = None
        return ok

    def _cancel_playback_request(self, message):
        self._poll_generation += 1
        self._confirmation_deadline = None
        if self._playback_request and self._playback_request["state"] in ("accepted", "starting"):
            self._playback_request.update(state="failed", error=message)
            self._casting = False

    def _settle_playback_request(self, state, message=None):
        """Playback that was running has ended: stop reporting it as playing."""
        request = self._playback_request
        if request and request.get("state") in ("playing", "ended"):
            request.update(state=state, error=message)

    def _playback_accepted(self):
        request = self._playback_request
        if request is None:
            return {"ok": False, "error": "No playback request accepted"}
        if request and request["state"] == "failed":
            return {"ok": False, "request_id": request["id"], "state": "failed",
                    "error": request["error"]}
        return {"ok": True, "request_id": request["id"], "state": "accepted"}

    def _probe_done(self, path, res):
        if path != self._now_path:       # cast failed or moved on -> no stale controls
            return
        self._media = res if isinstance(res, dict) and "chapters" in res else \
            {"audio": [], "subs": [], "chapters": []}
        self._changed()

    def select_sub(self, sub):
        """Turn subtitles on/off by re-casting at the current position (keeps audio)."""
        if self._observer_blocked():
            return
        if not self._supports("subtitle_selection"):
            return self._unsupported("subtitle_selection")
        if not self._now_path:
            return
        cur = self._sub.get("i") if self._sub else None
        new = sub.get("i") if sub else None
        if cur == new:
            return
        self.cast(self._now_path, self.playback_position(), audio=self._audio, sub=sub)

    def select_audio(self, i):
        """Switch audio track by re-casting the current file at its position."""
        if self._observer_blocked():
            return
        if not self._supports("audio_selection"):
            return self._unsupported("audio_selection")
        if not self._now_path or i == self._audio:
            return
        self.cast(self._now_path, self.playback_position(), audio=i, sub=self._sub)

    def jump_to(self, secs):
        """Jump to an absolute time (chapter). A live stream can't seek, so restart
        it at the offset; direct cast and VLC seek in place."""
        if self._observer_blocked():
            return
        if not self._supports("seek"):
            return self._unsupported("seek")
        self._fallback_disallowed = True
        self._awaiting = None
        secs = int(secs)
        if self.now_live and self._now_path:
            at = self.playback_position()
            length = self.source_duration()
            if length:                       # past its end there's nothing to convert, and
                secs = min(secs, max(0, int(length) - 5))    # the TV waits on an empty stream
            log.info("seek %s from %ss to %ss: restarting the converted stream there",
                     "back" if secs < at else "ahead", at, secs)
            self.cast(self._now_path, secs, audio=self._audio, sub=self._sub)
        else:
            self._seeks.asked(self.active_target_name(), f"seek to {secs}s",
                              self.playback_position())
            if self._now_path:
                self.places.moved_by_hand(self._now_path, secs)
            self._run(lambda: self.active.seek_to(secs), lambda _: self.poll_cast())

    # Next/Previous pick the file themselves (the show's order in the library,
    # else the folder's) rather than stepping the player's playlist: that holds
    # only what was queued, which can be just this episode when each episode
    # has its own folder, and stepping past it restarts it. The player's own
    # skip is only for something VizGui didn't start.
    def go_next(self):
        if self._observer_blocked():
            return
        self._fallback_disallowed = True
        if self._now_path:
            nxt = media.next_file(self._now_path)
            if nxt:
                self.cast(nxt)
        elif self.active.native_skip():
            self._run(lambda: self.active.skip(1), lambda _: self.poll_cast())

    def go_prev(self):
        if self._observer_blocked():
            return
        self._fallback_disallowed = True
        if self._now_path:
            prv = media.prev_file(self._now_path)
            if prv:
                self.cast(prv)
        elif self.active.native_skip():
            self._run(lambda: self.active.skip(-1), lambda _: self.poll_cast())

    # ---- transport ----
    def rewind(self):
        if self._observer_blocked():
            return
        if not self._supports("seek"):
            return self._unsupported("seek")
        return self.active.seek(-30)

    def forward(self):
        if self._observer_blocked():
            return
        if not self._supports("seek"):
            return self._unsupported("seek")
        return self.active.seek(30)

    def playpause(self):
        if self._observer_blocked():
            return
        if not self._supports("pause"):
            return self._unsupported("pause")
        return self.active.pause()

    def stop(self):
        job = self._stopping()
        return job() if callable(job) else job

    def _stopping(self):
        """Stop: everything but telling the player, which is what it returns.
        That may have to wait its turn behind a slow device, and by then
        something else may have been started, or another screen picked."""
        if self._observer_blocked():
            return None
        if not self._supports("stop"):
            return self._unsupported("stop")
        self._cancel_playback_request("Playback start cancelled by Stop")
        self._settle_playback_request("stopped")
        self._user_stopped = True
        self.remember()
        player, index, launch = self.active, self.target_index, self._launch_generation
        if self.target == "vlc":
            self.now_title = None
            self._np_state, self._np_playing = "", False
        if self.target != "cast":
            return player.stop
        self._interrupted_playback = None
        history.clear_interrupted()
        history.clear_current()
        targets, handle = config.CFG.get("targets", []), getattr(player, "handle", None)
        tv = dict(targets[index]) if 0 <= index < len(targets) else {}

        def job():
            if self.target_index != index and hasattr(player, "end_start"):
                return player.end_start(tv, handle)      # that TV, not the one picked since
            if self._launch_generation != launch and (
                    self._playback_request or {}).get("state") != "failed":
                return None                      # the start asked for since stops it itself
            return player.stop()
        return job

    def _play_again(self):
        """Play, when VLC has stopped: left to itself it starts its item where
        that was first opened, and that place would be saved over the one it
        was stopped at. -> True when it's being opened at its place instead."""
        if self.target != "vlc" or self._np_state or self._is_starting():
            return False
        item = (self.places.stopped if not self._now_path
                else self._ended_at(self.playback_position()))
        if item is None or unreadable_media(item["path"]):
            return False
        pos = self.places.go_on_from(item["path"], item["pos"], item["writer"])
        log.info("playing %s again from %ss", os.path.basename(item["path"]), pos)
        return self.cast(item["path"], pos, audio=item["audio"], sub=item["sub"])

    def _ended_at(self, pos):
        return {"path": self._now_path, "pos": pos, "writer": self.places.writer,
                "audio": self._audio, "sub": self._sub}

    def transport(self, fn):
        """Run a transport action off-thread, then poll to refresh state."""
        if self._observer_blocked():
            return
        self._network_recovery = None
        self._fallback_disallowed = True
        if fn in (self.stop, self.playpause):       # (skips: see SeekLog)
            log.info("%s: %s asked at %ss", self.active_target_name(),
                     "stop" if fn == self.stop else "play/pause", int(self.playback_position()))
        if fn == self.stop:
            self._moving = None
            job = self._stopping()
            if callable(job):
                self._run(job, lambda _: self.poll_cast())
            return
        at = self.playback_position()
        if (fn == self.forward and self.now_live and self._began_early
                and self._began_early[:2] == (self._now_path, self._resume_base)):
            at = max(at, self._began_early[2])      # pressed twice, it goes on 60 s
        if fn in (self.rewind, self.forward):
            self._awaiting = None
            if self._now_path:
                self.places.moved_by_hand(self._now_path, at + (30 if fn == self.forward else -30))
        if fn == self.playpause and self._play_again():
            return
        if fn == self.playpause and self._np_state == "PAUSED" and self._now_path:
            newest = self.places.moved_on(self._now_path, at)
            if newest is not None:
                log.info("watched to %ss elsewhere since: going on from there", newest)
                self.cast(self._now_path, newest, audio=self._audio, sub=self._sub)
                return
        if self.now_live and self._now_path and fn in (self.rewind, self.forward):
            offset = -30 if fn == self.rewind else 30
            self.jump_to(max(0, at + offset))
            return
        if fn in (self.rewind, self.forward):
            self._seeks.asked(self.active_target_name(),
                              "skip back 30s" if fn == self.rewind else "skip ahead 30s", at)
        if fn == self.playpause and self._play_parked(fn):
            return
        self._press(fn)

    def _press(self, fn):
        index = self.target_index            # not for a screen picked since
        self._run(lambda: fn() if self.target_index == index else None,
                  lambda _: self.poll_cast())

    def _play_parked(self, fn):
        """Play, back at a VLC that was paused when left. If it was stopped or
        closed by hand meanwhile, Play would start its item over (see
        _play_again), so look first. -> True when that's being done."""
        parked, vlc, turn = self._parked, self.active, self._turn
        if self.target != "vlc" or parked is None or self._now_path:
            return False

        def looked(st):
            if self._parked is not parked or self.active is not vlc or self._turn != turn:
                return                           # something else was asked for since
            if isinstance(st, dict) and st.get("idle") and not st.get("busy"):
                self._parked, self.places.stopped = None, parked
                if self._play_again():
                    return
            self._press(fn)
        self._run(vlc.status, looked)
        return True

    VOLUME_KEYS = {"volup": "up", "voldown": "down", "mute": "mute"}

    def _target_has_volume(self):
        volume = getattr(self.active, "volume", None)
        return callable(volume) and getattr(volume, "__func__", None) is not PlaybackTarget.volume

    def volume_via_target(self):
        """Volume keys drive the playback target itself: always for VLC (it
        plays here, not on the TV), and for a Cast device when there's no TV
        remote to send them to."""
        if not self._target_has_volume():
            return False
        return self.target != "cast" or not self.has_tv_keys()

    def _tv_remote(self):
        """The paired non-Vizio TV remote for the active cast target, or None."""
        return tvremote.active()

    def has_tv_keys(self):
        """A TV remote is paired: Vizio SmartCast, or another brand."""
        return bool(config.HOST) or self._tv_remote() is not None

    def send_key(self, cmd):
        """Volume keys go to the playback target when it has its own volume
        (see volume_via_target); everything else is a TV remote key."""
        if cmd in self.VOLUME_KEYS and self.volume_via_target():
            target = self.active
            self._run(lambda: target.volume(self.VOLUME_KEYS[cmd]), self._volume_done)
            return
        if not config.HOST:
            remote = self._tv_remote()
            if remote is None:
                self._status("TV remote keys need a paired TV (Settings → TVs → Pair remote).")
                return

            def press():
                try:
                    remote.send(cmd)
                    return {}
                except tvremote.PairingNeeded as exc:
                    log.warning("key %s: %s", cmd, exc)
                    return {"error": f"{exc}. Pair the TV again in Settings → TVs."}
                except (tvremote.Unreachable, tvremote.MissingLibrary, OSError) as exc:
                    log.warning("key %s FAILED: %s", cmd, exc)
                    return {"error": str(exc)}
            self._run(press, self._remote_key_sent)
            return
        def fire():
            try:
                r = sc_key(*KEYS[cmd])
                res = r.get("STATUS", {}).get("RESULT", r) if isinstance(r, dict) else r
                log.info("key %s %s -> %s", cmd, KEYS[cmd], res)
                return r
            except Exception as e:
                log.warning("key %s %s FAILED: %s", cmd, KEYS[cmd], e)
                return {"error": str(e)}
        self._run(fire, self._key_sent)

    def _volume_done(self, res):
        if not isinstance(res, dict):
            self._status(f"{self.active.name} didn't respond to the volume change.")
        elif res.get("muted"):
            self._status("Muted")
        elif res.get("volume") is not None:
            self._status(f"Volume {round(res['volume'] * 100)}%")

    def _remote_key_sent(self, res):
        if isinstance(res, dict) and res.get("error"):
            self._status(res["error"])

    def _key_sent(self, res):
        if isinstance(res, dict) and "error" in res:
            self._status("TV didn't respond — is it on and on the same Wi-Fi?")

    def on_ended(self, allow_auto_next=True, finished=True):
        """Current item finished. Auto-advance if the target needs us to, else clear."""
        if self._cast_observer():
            return
        old_path = self._now_path
        unknown_duration_live_end = finished and self.now_live and self._np_dur <= 0
        if not unknown_duration_live_end:
            self.remember()
        nxt = (media.next_file(self._now_path)
               if allow_auto_next and self.auto_next and not self._user_stopped
               and self._now_path and self.active.needs_advance_on_end() else None)
        if nxt:
            log.info("auto-next -> %s", os.path.basename(nxt))
            self.cast(nxt)
            if unknown_duration_live_end:
                history.mark_finished(old_path)
            return
        if finished and old_path and not self._user_stopped:
            log.info("finished %s; %s", os.path.basename(old_path),
                     "auto-next is off" if not self.auto_next else
                     "the next one isn't started" if not allow_auto_next else
                     "VLC goes on by itself" if not self.active.needs_advance_on_end() else
                     "no next file")
        history.clear_current()
        if unknown_duration_live_end:
            history.mark_finished(old_path)
        if self.target == "vlc" and old_path:
            over = finished and not self._user_stopped and self._reached_end()
            self.places.stopped = self._ended_at(0 if over else self.playback_position())
            self.places.save()
        self._settle_playback_request("ended")
        self.active.shutdown()
        self.now_title = None
        self.now_live = False
        self._saw_playing = False
        self._now_path = None
        self._np_playing = False
        self._np_pos = 0; self._np_dur = 0; self._np_state = ""
        self._media = {"audio": [], "subs": [], "chapters": []}
        self._audio = None
        self._sub = None
        self._message = None
        self._changed()

    def shutdown(self):
        self._cancel_playback_request("Playback start cancelled: controller closed")
        self.remember()
        self.places.save()
        for t in self.targets.values():
            t.shutdown()                 # cast: kill the server; vlc: leave it running

    # ---- polling ----
    NEXT_LATE = 60            # after a TV was gone for longer, no next episode by itself
    POLL_PATIENCE = 30        # seconds until an unanswered poll no longer holds up the next

    def _still_out(self, sent):
        return sent is not None and time.monotonic() - sent < self.POLL_PATIENCE

    def poll_cast(self, routine=False):
        """Ask the player what it does. ``routine``: from a timer, so not while
        the last answer is still awaited. A TV that's gone takes as long to
        fail as the time between two polls: they'd pile up on the server's one
        worker, and everything else would wait behind them."""
        if routine and self._still_out(self._poll_out):
            return
        generation, self._poll_out = self._poll_generation, time.monotonic()
        sent = self._poll_out

        def done(result):
            if self._poll_out == sent:
                self._poll_out = None
            if generation == self._poll_generation:
                self._poll_done(result)
        self._run(self.active.status, done)

    def _poll_done(self, st):
        if not isinstance(st, dict):
            return
        if self.target == "airplay" and st.get("error") and not st.get("busy"):
            if self._playback_request:
                self._playback_request.update(state="failed", error=st["error"])
            self._message = st["error"]
            self._status(st["error"])
            self._changed()
            return
        if self.target == "cast" and st.get("error") and self._casting:
            # Between two sessions (a seek restarts a converted stream) the TV
            # may not answer. That's our doing, not the network's or the
            # format's; a TV that is really gone fails the start or a later poll.
            log.info("Cast status unavailable while starting: ignored")
            return
        if self.target == "cast" and st.get("error"):
            self._receiver_status_content_id = None
            self._receiver_status_file = None
            self._fallback_buffer = False
            if (not self._receiver_unreachable and self._playback_request
                    and self._playback_request.get("state") == "starting"):
                self._record_format_observation("ambiguous", reason="network_unreachable")
            if (not self._receiver_unreachable and not self._cast_observer()
                    and self._np_state == "PLAYING" and self._now_path
                    and not self._casting and self._receiver_content_id
                    and self._receiver_confirmed_position is not None):
                self._network_recovery = {"content_id": self._receiver_content_id,
                                          "path": self._now_path,
                                          "target": self.target_index,
                                          "generation": self._poll_generation,
                                          "minimum": self._receiver_confirmed_position,
                                          "buffering_since": None}
                log.info("Cast network recovery armed at last confirmed position %ss",
                         self._receiver_confirmed_position)
            elif not self._receiver_unreachable and not self._cast_observer():
                log.info("Cast network recovery not armed: no confirmed playing stream and position")
            if not self._receiver_unreachable:
                self._gone_since = time.monotonic()
            self._receiver_unreachable = True
            self._receiver_idle = False
            self._changed()
            return
        self._receiver_status_content_id = st.get("content_id")
        self._receiver_status_file = st.get("file")
        gone = time.monotonic() - self._gone_since if self._receiver_unreachable else 0
        self._receiver_unreachable = False
        request = self._playback_request or {}
        if (not self._casting and self.target == "cast" and st.get("state") == "PLAYING"
                and (request.get("state") == "starting"
                     or request.get("error_code") == "confirmation_timeout")
                and st.get("content_id")
                and callable(getattr(type(self.active), "sender_matches_content", None))
                and self.active.sender_matches_content(st["content_id"]) is False):
            # A fresh poll may still describe a different receiver session.
            return
        if (not self._casting and self.target == "cast" and request.get("state") == "starting"
                and st.get("content_id") and st["content_id"] == self._replaced_content
                and not self._is_our_stream(st["content_id"])):
            return                               # still what played before this start
        if (not self._casting and request.get("compatibility_mode") == "1080p"
                and (request.get("state") == "starting"
                     or request.get("error_code") == "confirmation_timeout")
                and st.get("state") == "PLAYING"):
            content = st.get("content_id")
            if (st.get("file") != "pipe_output" or not isinstance(content, str) or not content
                    or not callable(getattr(type(self.active), "owns_buffering_content", None))
                    or not self.active.owns_buffering_content(content)):
                # A receiver can report another app's media after we launch.
                # Never confirm this retry or discard its checkpoint on that basis.
                return
        if request.get("state") == "starting" and not self._casting:
            content = st.get("content_id")
            self._start_waiting = ((time.monotonic(), st.get("state") or "nothing yet")
                                   if self._waits_to_start(st) else None)
            if (st.get("state") == "BUFFERING" and st.get("file") == "pipe_output"
                    and isinstance(content, str) and content
                    and callable(getattr(type(self.active), "owns_buffering_content", None))
                    and self.active.owns_buffering_content(content)):
                if self._fallback_buffer is None:
                    now = time.monotonic()
                    self._fallback_buffer = {"content": content, "count": 1,
                                            "since": now, "at": now}
                    if not self._request_buffering_logged:
                        elapsed = (now - self._request_started_at
                                   if self._request_started_at is not None else 0)
                        caster_launched = getattr(self.active, "_caster_launched_at", None)
                        if not isinstance(caster_launched, (int, float)):
                            caster_launched = None
                        launch_elapsed = (now - caster_launched
                                          if caster_launched is not None else None)
                        log.info("Cast first buffering observed request=%s attempt=%s "
                                 "elapsed=%.2fs after request/%s after caster launch; "
                                 "buffering is not evidence of codec incompatibility",
                                 request.get("id", "unknown"), self._attempt_number,
                                 elapsed, (f"{launch_elapsed:.2f}s"
                                           if launch_elapsed is not None else "unknown"))
                        self._request_buffering_logged = True
                elif self._fallback_buffer and self._fallback_buffer["content"] == content:
                    self._fallback_buffer["count"] += 1
                    self._fallback_buffer["at"] = time.monotonic()
                else:
                    self._fallback_buffer = False
            elif not (self._fallback_buffer is None and st.get("idle") and st.get("busy")):
                self._fallback_buffer = False
        recovery = self._network_recovery
        if recovery:
            if (st.get("idle") or st.get("content_id") != recovery["content_id"]
                    or self._now_path != recovery["path"]
                    or self.target_index != recovery["target"]
                    or self._poll_generation != recovery["generation"]
                    or st.get("state") != "BUFFERING"):
                log.info("Cast network recovery cancelled: receiver state=%s, same content=%s, idle=%s",
                         st.get("state") or "unknown",
                         st.get("content_id") == recovery["content_id"], bool(st.get("idle")))
                self._network_recovery = None
            elif recovery["buffering_since"] is None:
                recovery["buffering_since"] = time.monotonic()
                log.info("Cast network recovery waiting for buffering to settle")
        if self._cast_observer():
            idle = bool(st.get("idle"))
            self._now_path = None
            self.now_title = None
            self._recovered_cast_session = False
            self._saw_playing = False
            self._np_pos = st.get("pos", 0) if not idle else 0
            self._np_dur = st.get("dur", 0) if not idle else 0
            self._np_state = st.get("state", "") if not idle else ""
            self._np_playing = not idle and self._np_state in ("PLAYING", "")
            self.now_live = not idle and bool(st.get("live", False))
            filename = st.get("file") or "Playing"
            self._display_title = ("Nothing casting" if idle else
                                   "Live cast" if filename == "pipe_output" else filename)
            self._changed()
            return
        if st.get("idle"):
            self._unknown_stream_logged = False   # the next unknown stream is a new one
            # our process still starting, or mid-launch -> transient, keep state
            if self._casting or st.get("busy"):
                self._receiver_idle = False
                return
            self._receiver_idle = True
            if self._saw_playing:
                # Cast receivers can drop a paused session and report Idle. That is
                # not evidence the episode finished, so don't auto-next if our last
                # confirmed playback state was PAUSED.
                paused = self._np_state == "PAUSED"
                if paused:
                    log.info("playback went idle while paused; suppressing auto-next")
                early = not paused and self._stopped_early()
                if early:
                    at = self.playback_position()
                    log.warning("receiver went idle at %ss of %ss (before the end); "
                                "treating as interrupted, not finished: %s", at,
                                self.source_duration() or self._np_dur,
                                os.path.basename(self._now_path or ""))
                ended = self._reached_end() and not st.get("closed")
                if ended and gone > self.NEXT_LATE:
                    # Switched off during the credits, perhaps: the next one
                    # mustn't start by itself when it's switched on again.
                    log.info("ended while the TV was gone for %ds: the next one isn't started", gone)
                    ended = False
                elif not (paused or early or ended or self._user_stopped):
                    log.info("stopped at %ss of %ss: watched, but not played to its end, so the "
                             "next one isn't started", self.playback_position(),
                             self.source_duration() or self._np_dur)
                self.on_ended(allow_auto_next=ended and not (paused or early),
                              finished=not (paused or early))
                if early:
                    message = (f"The TV stopped playback at {fmt_time(at)}, before the "
                               "end. Your place was saved — play it again to resume.")
                    if self._note_early_stop():
                        message += (" This keeps happening: unplug the TV for 30 "
                                    "seconds — some TVs get stuck after an "
                                    "interrupted stream.")
                    # The request outlives the idle polls that clear _message,
                    # so every client keeps showing why playback ended.
                    self._settle_playback_request("interrupted", message)
                    self._message = message
                    self._status(message)
                    self._changed()
                elif not paused:
                    self._early_stops.clear()    # an item reached its end normally
                    self._status(self._message)
                    self._changed()
                return
            self.now_title = None
            self.now_live = False
            self._np_playing = False
            # The receiver is idle: a stale "PLAYING 3:18" must not linger.
            self._np_pos = 0; self._np_dur = 0; self._np_state = ""
            self._now_path = None
            self._media = {"audio": [], "subs": [], "chapters": []}
            self._audio = None
            self._sub = None
            self._message = None
            self._foreign_content = None
            if self.target == "cast":
                if not self._interruption_checked:
                    self._interruption_checked = True
                    self._interrupted_playback = history.capture_interrupted()
                history.clear_current()
            self._changed()
            return
        self._receiver_idle = False
        if self._still_parked(st):
            return
        if self.target == "cast" and self._casting:
            # The stream this start replaces, or the new one: they can't be told
            # apart yet. Taken for ours, the old one made the new one look like
            # another sender's (a desktop polls while a start is under way).
            return
        if self.target == "cast":
            theirs = self._other_sender(st)
            if theirs:
                self._show_other_sender(st)
            if theirs is not False:
                return
        self._message = None
        if self.target == "cast" and not self._now_path:
            self._readopt(st)
        if self.target == "cast" and not self._now_path:
            self.recover_cast_item(st)
        self.now_live = st.get("live", False)
        reported_path = st.get("path")
        if reported_path and not (self._now_path and _same_file(reported_path, self._now_path)):
            if self._now_path:
                # Native VLC playlist changes do not pass through cast(). Save
                # the item we're leaving before adopting the receiver's new
                # path and position.
                self.remember()
                self._seeks.drop()
                log.info("%s moved on from %s at %ss of %ss to %s", self.active_target_name(),
                         os.path.basename(self._now_path), self.playback_position(),
                         self.source_duration() or self._np_dur, os.path.basename(reported_path))
                self._resume_base = 0
                self._awaiting = None
                self._new_turn(reported_path)
                # Its own length, chapters and tracks, not the last one's.
                self._media = {"audio": [], "subs": [], "chapters": []}
                self._audio = self._sub = None
                self._run(lambda: probe.probe(reported_path) if os.path.isfile(reported_path)
                          else None, lambda res: self._probe_done(reported_path, res))
            self._now_path = reported_path
            # Also for one VizGui didn't start (Play in VLC itself, or it played
            # on while the server restarted): without a title nothing seems to
            # play, and Stop is off.
            self.now_title = os.path.basename(reported_path.rstrip(os.sep)) or reported_path
        if self.target == "vlc":
            title = st.get("file") or self.now_title or "VLC"
        else:
            status_title = st.get("file") or "Playing"
            if status_title == "pipe_output":
                status_title = "Live cast"
            title = self.now_title or status_title
        self._display_title = title
        paused_now = self._np_state == "PLAYING" and st.get("state") == "PAUSED"
        self._np_pos = st.get("pos", 0)
        self._np_dur = st.get("dur", 0)
        self._np_state = st.get("state", "")
        self._np_playing = self._np_state in ("PLAYING", "")
        self._settled()
        self._seeks.reported(self.active_target_name(), self._np_state, self.playback_position())
        if type(st.get("pos")) is int and st["pos"] >= 0:
            self._receiver_confirmed_position = self.playback_position()
        if st.get("content_id") and self._np_state == "PLAYING" and not self._receiver_content_conflict:
            if self._receiver_content_id is None:
                self._receiver_content_id = st["content_id"]
            elif self._receiver_content_id != st["content_id"]:
                # Do not adopt an unrelated receiver session as our own.
                self._receiver_content_id = None
                self._receiver_content_conflict = True
                self._network_recovery = None
        recovery = self._network_recovery
        if (recovery and recovery["buffering_since"] is not None
                and time.monotonic() - recovery["buffering_since"] >= self.NETWORK_RECOVERY_WAIT
                and type(st.get("pos")) is int and st["pos"] >= 0):
            position = self.playback_position()
            self._network_recovery = None
            if position >= recovery["minimum"]:
                log.info("Cast network recovery reopening stream at receiver position %ss", position)
                self.cast(self._now_path, position, audio=self._audio, sub=self._sub,
                          _picked_up=True)
                return
            log.info("Cast network recovery cancelled: receiver position predates last confirmed position")
        if self._np_state == "PLAYING":
            self._saw_playing = True
            if (not self._casting and self._playback_request
                    and (self._playback_request["state"] == "starting"
                         or self._playback_request.get("error_code") == "confirmation_timeout")):
                self._playback_request.update(state="playing", error=None, error_code=None)
                content_id = st.get("content_id")
                content_file = st.get("file")
                path_match = (self._now_path and
                              (content_file == os.path.basename(self._now_path)
                               or st.get("path") == self._now_path))
                pipe_owned = (content_file == "pipe_output" and content_id
                              and callable(getattr(type(self.active),
                                                   "owns_buffering_content", None))
                              and self.active.owns_buffering_content(content_id))
                if (self.target == "cast" and content_id == self._receiver_content_id
                        and (path_match or pipe_owned)):
                    self._record_format_observation("confirmed_playing")
                if (self._playback_request.get("compatibility_mode") == "1080p"
                        and st.get("file") == "pipe_output" and st.get("content_id")
                        and callable(getattr(type(self.active), "owns_buffering_content", None))
                        and self.active.owns_buffering_content(st["content_id"])):
                    self._playback_request["compatibility_saved"] = bool(
                        cast_compatibility.remember(self._compatibility_key))
                    self._record_format_fallback_success()
                caster_launched = getattr(self.active, "_caster_launched_at", None)
                if not isinstance(caster_launched, (int, float)):
                    caster_launched = None
                if self._launch_started_at is not None:
                    now = time.monotonic()
                    request_elapsed = (now - self._request_started_at
                                       if self._request_started_at is not None else 0)
                    launch_elapsed = (now - caster_launched if caster_launched is not None
                                      else None)
                    log.info("Cast engine-confirmed PLAYING request=%s attempt=%s "
                             "elapsed=%s after caster launch/%.2fs after request; "
                             "physical first visible frame is not observable by Cast status",
                             self._playback_request.get("id", "unknown"),
                             self._attempt_number,
                             f"{launch_elapsed:.2f}s" if launch_elapsed is not None else "unknown",
                             request_elapsed)
                self._confirmation_deadline = None
                if self.target == "cast":
                    self._interrupted_playback = None
                    history.clear_interrupted()
        if (self._recovered_cast_session and not self._startup_recast_attempted
                and self._np_state == "PLAYING" and self._now_path):
            # The previous app owned the local HTTP stream. Re-open it from the
            # receiver's current position before its remaining buffer runs out.
            resume = self._np_pos + (self._resume_base if self.now_live else 0)
            self._startup_recast_attempted = True
            self._recovered_cast_session = False
            log.info("reattaching to Cast stream at %ss: %s", resume, self.now_title)
            # Preserve a manual recovery option if this automatic reattachment
            # fails after the receiver's remaining buffer has expired.
            self.remember()
            self._interrupted_playback = history.capture_interrupted(replace=True)
            self._interruption_checked = True
            self.cast(self._now_path, resume, _picked_up=True)
            return
        if paused_now or (self._np_playing and time.time() - self._last_save > 12):
            self.remember()              # periodic save so a crash loses little
        self._changed()

    def tick(self):
        """Advance the displayed position one second between polls (smooth clock)."""
        now = time.monotonic()
        if (self._confirmation_deadline is not None
                and self._try_early_compatibility_fallback(now)):
            return
        if self._confirmation_deadline is not None and self._try_stuck_start(now):
            return
        if (self._confirmation_deadline is not None
                and now >= self._confirmation_deadline):
            self._confirmation_deadline = None
            request = self._playback_request or {}
            candidate = self._fallback_buffer
            if (request.get("state") == "starting" and not request.get("compatibility_mode")
                    and self.target == "cast" and not self._cast_observer()
                    and not self._casting and not self._receiver_unreachable
                    and not self._fallback_disallowed and self._now_path
                    and getattr(self.active, "_can_fallback_1080", False) is True
                    and isinstance(candidate, dict) and candidate["count"] >= 2
                    and time.monotonic() - candidate["at"] <= 10
                    and self._np_state == "BUFFERING"):
                log.info("Cast automatic 1080p retry after %.2fs; verified buffering lasted %.2fs "
                         "across %d polls", time.monotonic() - (self._request_started_at or now),
                         time.monotonic() - candidate["since"], candidate["count"])
                log.info("Cast compatibility retry request=%s attempt=%s elapsed=%.2fs",
                         request.get("id", "unknown"), self._attempt_number + 1,
                         time.monotonic() - (self._request_started_at or now))
                self._capture_format_fallback("automatic_verified_buffering")
                self._status("4K playback did not start; trying 1080p compatibility")
                self.cast(self._now_path, self._resume_base, audio=self._audio, sub=self._sub,
                          _compatibility=True, _request_id=request["id"],
                          _compatibility_origin="automatic_fallback")
                return
            self._record_format_observation("ambiguous", reason="confirmation_timeout")
            self._pending_format_fallback = None
            message = (self.TV_STUCK if request.get("restarted")
                       else "Playback was not confirmed by the receiver in time")
            self._playback_request.update(state="failed", error=message,
                                          error_code="confirmation_timeout")
            self._status(message)
            self._changed()
        if not self._receiver_unreachable and self._np_playing and (self.now_live or self._np_dur > 0):
            if not self.now_live and self._np_dur:
                self._np_pos = min(self._np_pos + 1, self._np_dur)
            else:
                self._np_pos += 1
            self._changed()

    def _waits_to_start(self, st):
        """The TV was given our stream and either buffers it or shows nothing
        yet. False when it might be someone else's."""
        if self.target != "cast":
            return False
        if st.get("idle"):
            return bool(st.get("busy"))                  # our caster still runs
        matches = getattr(type(self.active), "sender_matches_content", None)
        return (st.get("state") == "BUFFERING" and bool(st.get("content_id"))
                and callable(matches)
                and self.active.sender_matches_content(st["content_id"]) is not False)

    def _try_stuck_start(self, now):
        """Some TVs take a stream and never start it, mostly one that comes
        right after another (2026-12-27: subtitles turned on, then a black
        screen for minutes). Once per request, when a start takes longer than
        any normal one, stop it and send it again from the same place."""
        request = self._playback_request or {}
        launched = getattr(self.active, "_caster_launched_at", None)
        patience = getattr(self.active, "start_patience", None)
        if (request.get("state") != "starting" or request.get("restarted")
                or self.target != "cast" or self._cast_observer() or self._casting
                or self._receiver_unreachable or not self._now_path
                or not isinstance(launched, (int, float)) or not isinstance(patience, (int, float))
                or now - launched < patience
                or self._start_waiting is None or now - self._start_waiting[0] > 10):
            return False
        log.warning("Cast start stuck request=%s attempt=%s: not playing %.1fs after launch "
                    "(the TV says %s); trying once more", request.get("id", "unknown"),
                    self._attempt_number, now - launched, self._start_waiting[1])
        self._record_format_observation("ambiguous", reason="stuck_start")
        self._status("The TV got stuck starting this; trying once more")
        self.cast(self._now_path, self._resume_base, audio=self._audio, sub=self._sub,
                  _compatibility=bool(request.get("compatibility_mode")),
                  _compatibility_origin=request.get("compatibility_origin"),
                  _request_id=request["id"], _force_original=self._original_forced,
                  _picked_up=True, _stuck=True)
        return True

    def _try_early_compatibility_fallback(self, now):
        """Retry a 4K cast sooner only after sustained, verified sender buffering."""
        request = self._playback_request or {}
        candidate = self._fallback_buffer
        if (request.get("state") != "starting" or request.get("compatibility_mode")
                or self.target != "cast" or self._cast_observer() or self._casting
                or self._receiver_unreachable or self._fallback_disallowed or not self._now_path
                or getattr(self.active, "_can_fallback_1080", False) is not True
                or self._np_state != "BUFFERING" or not isinstance(candidate, dict)
                or candidate.get("count", 0) < self.FALLBACK_BUFFER_MIN_POLLS
                or now - candidate.get("since", now) < self.FALLBACK_BUFFER_WAIT
                or now - candidate.get("at", 0) > 10):
            return False
        log.info("Cast early 1080p retry after %.2fs; verified buffering lasted %.2fs across %d polls",
                 now - (self._request_started_at or now), now - candidate["since"],
                 candidate["count"])
        log.info("Cast compatibility retry request=%s attempt=%s elapsed=%.2fs",
                 request.get("id", "unknown"), self._attempt_number + 1,
                 now - (self._request_started_at or now))
        self._capture_format_fallback("automatic_verified_buffering")
        self._status("4K stream is still buffering; trying 1080p compatibility")
        self.cast(self._now_path, self._resume_base, audio=self._audio, sub=self._sub,
                  _compatibility=True, _request_id=request["id"],
                  _compatibility_origin="automatic_fallback")
        return True

    def poll_tv(self):
        if not config.HOST:
            remote = self._tv_remote()
            text = remote.status_text() if remote is not None else ""
            if text != self._tv_text:
                self._tv_text = text
                self._changed()
            return
        if self._still_out(self._tv_poll_out):
            return
        self._tv_poll_out = time.monotonic()
        self._run(sc_status, self._tv_done)

    TV_PROBLEMS = {"auth": "TV: remote keys need pairing again",
                   "unreachable": "TV: not answering"}

    def _tv_done(self, s):
        self._tv_poll_out = None
        if "error" in s:
            text = self.TV_PROBLEMS.get(s.get("reason"), "TV: answered with an error")
            if text != self._tv_text and s.get("reason") != "unreachable":
                log.info("SmartCast status: %s", s["error"])   # once per change, not every poll
            self._tv_text = text
        else:
            m = "  muted" if s["mute"] == "On" else ""
            self._tv_text = f"TV {s['power']}  ·  {s['input']}  ·  vol {s['vol']}{m}"
        self._changed()

    # ---- phone remote / web API ----
    NEW_PAIRING_NOT_SAVED = (
        "The new PIN and QR are active now, but couldn't be saved. If VizGui "
        "restarts before they're saved, the old PIN, QR and phones will work "
        "again. Free up disk space, then press New PIN & QR again.")

    def new_pairing(self):
        """Rotate BOTH the auth token (= the QR) and the PIN. Every paired phone
        is un-paired and must scan/enter the new credentials.

        The revocation takes effect at once even if it can't be saved (fail
        closed), but a failed save is raised, never swallowed: on restart the
        old config would bring every revoked credential back."""
        devices.revoke("pin")           # first: pairings in progress can't finish
        self._pair_attempts.reset()
        with devices.locked():
            updated = deepcopy(config.CFG)
            w = updated.setdefault("web", {})
            w["token"] = secrets.token_urlsafe(24)
            w["pin"] = f"{secrets.randbelow(1000000):06d}"
            devices.forget_all(updated)
            try:
                save_config(updated)
            finally:
                config.CFG = updated

    def web_pair(self, pin, name="Phone"):
        """Validate a pairing PIN and give this device its own token.
        Repeated wrong PINs make the next try wait (see attempts.py)."""
        want = str(config.CFG.get("web", {}).get("pin", ""))
        used = getattr(self, "_used_pin", None)
        if pin and used and same_secret(pin, used) and str(pin) != want:
            # A stale QR or PIN, not a guess: say so without counting a try.
            return {"ok": False, "used": True, "error": (
                "That PIN was already used to pair a phone. Use the new PIN or QR "
                "shown in Settings → Server and phone → Pair a phone.")}
        refused = self._pair_attempts.check(
            lambda: bool(pin and want and same_secret(pin, want)))
        if refused:
            return refused
        # The phone sent the PIN over plain HTTP, so someone watching the
        # Wi-Fi may have seen it: once used it pairs nothing else. Revoke
        # first so encrypted pairings in progress with it can't finish.
        devices.revoke("pin")
        self._used_pin = want
        new = want
        while new == want:
            new = f"{secrets.randbelow(1000000):06d}"
        try:
            # One save holds the new device AND the new PIN (devices.issue).
            token = devices.issue(name, pin=new)
        except (OSError, ValueError, TypeError) as exc:
            # No token without a durable PIN rotation. The PIN was still
            # exposed, so stop accepting it in this process (fail closed).
            log.warning("pairing not saved; no token issued: %s", exc)
            with devices.locked():
                config.CFG.setdefault("web", {})["pin"] = new
            self._changed()
            return {"ok": False, "error": "Could not save the pairing. Check the "
                    "server's free disk space, then pair with the new PIN."}
        self._changed()
        return {"ok": True, "token": token}

    def web_history(self):
        """Recent viewing. What plays right now is marked "playing", with its
        place by now: lists leave it out, but playing it again asks first."""
        cur = self._now_path if self._np_playing else None
        return [dict(it, playing=True, pos=self.playback_position(), finished=False)
                if cur and it.get("path") == cur else it for it in history.watch_recent()]

    REMOTE_PLAY_TTL = 60      # a desktop that stopped reporting this long ago isn't playing
    REMOTE_PLAY_KEEP = 600    # how long a player's last report is remembered (order check)
    REMOTE_PLAYERS_MAX = 64

    def remote_playing(self, now=None):
        """{title, pos, dur} of the desktop that last reported playing from
        this server ("VLC on this PC" elsewhere), or None. Every player is
        tracked on its own, so one stopping never hides another."""
        now = time.monotonic() if now is None else now
        active = [r for r in self._remote_plays.values()
                  if r["playing"] and now - r["at"] <= self.REMOTE_PLAY_TTL]
        if not active:
            return None
        play = max(active, key=lambda r: r["at"])
        return {k: play[k] for k in ("title", "pos", "dur")}

    @staticmethod
    def _remote_player_key(p, path):
        """Who is reporting: the player's own random id (VizGui 0.10 on), or
        for older desktops the file they play."""
        player = p.get("player")
        if (isinstance(player, str) and 0 < len(player) <= 64
                and all(c.isalnum() or c in "-_" for c in player)):
            return "player:" + player
        return "file:" + path

    def _note_remote_play(self, p, path, title, pos, dur):
        """Record a desktop player's report. False: it's older than one
        already seen from that player (reports can arrive out of order)."""
        now = time.monotonic()
        plays = self._remote_plays
        for key in [k for k, r in plays.items() if now - r["at"] > self.REMOTE_PLAY_KEEP]:
            del plays[key]
        key, player = self._remote_player_key(p, path), self._player_id(p)
        seq = p.get("seq")
        seq = seq if isinstance(seq, int) and not isinstance(seq, bool) and seq >= 0 else None
        last = plays.get(key)
        if seq is not None and last is not None and last["seq"] is not None and seq <= last["seq"]:
            return False
        # A new start on that computer (each has a number; older versions: a
        # file it wasn't on before) makes it the one whose place counts.
        session = p.get("session")
        session = session if type(session) is int and session >= 0 else None
        writer = f"player:{player}:{session or 0}" if player else key
        if self.places.new_start(key, path, session):
            self.places.played_for.pop(player, None)
            self.places.claim(path, writer)
        plays.pop(key, None)
        plays[key] = {"title": title or os.path.basename(path), "path": path, "pos": pos,
                      "writer": writer,
                      "dur": dur, "at": now, "seq": seq, "playing": bool(p.get("playing"))}
        while len(plays) > self.REMOTE_PLAYERS_MAX:
            plays.pop(next(iter(plays)))
        return True

    def web_status(self):
        """Snapshot for the phone UI - reads cached state only (HTTP-thread safe)."""
        def tname(t):
            kind = t.get("type", "?")
            base = t.get("name") or kind
            label = {"cast": "Cast", "vlc": "VLC", "dlna": "DLNA/UPnP"}.get(
                kind, kind.upper() if kind != "?" else "Unknown")
            if label.lower() not in base.lower():
                base += f" ({label})"
            if kind not in self.targets:
                base += " (unavailable)"
            return base
        targets = []
        for i, target in enumerate(config.CFG.get("targets", [])):
            why_not = self._why_not_selectable(target)
            targets.append({"i": i, "name": tname(target), "type": target.get("type", "cast"),
                            "addr": str(target.get("addr") or ""),
                            "note": why_not or (
                                "Controlled by the server"
                                if self._server_has(target.get("type", "cast")) else ""),
                            "selectable": not why_not})
        sources = [{"i": i, "name": s.get("name") or s.get("path", "?")}
                   for i, s in enumerate(config.CFG.get("sources", []))]
        capabilities = getattr(self.active, "capabilities", None)
        if not isinstance(capabilities, TargetCapabilities):
            # Legacy target implementations predate capability declarations.
            capabilities = TargetCapabilities(
                audio_selection=True, subtitle_selection=True, chapters=True,
                native_playlist=True)
        return {
            "ok": True,
            "target_index": self.target_index,
            "targets": targets,
            "capabilities": asdict(capabilities),
            "sources": sources,
            "sources_revision": self._sources_revision,
            "auto_next": self.auto_next,
            "playback_request": dict(self._playback_request) if self._playback_request else None,
            "receiver_unreachable": self._receiver_unreachable,
            "other_sender": self.other_sender_plays(),
            "interrupted": (self._interrupted_playback
                            if self.target == "cast" and self._receiver_idle
                            and not self._casting and not self._cast_observer() else None),
            "tv": self._tv_text if self.has_tv_keys() else "",
            "tv_keys": self.has_tv_keys(),
            "tv_problem": self._tv_text.startswith("TV: ") and self.has_tv_keys(),
            "remote_playing": self.remote_playing(),
            "still_playing": self._still_playing,
            "handoff": self.handoff(),
            "started_by": list(self._started_by),
            "tvs_at": self.server_label() if self.playback_role == "observer" else "",
            "volume": self.has_tv_keys() or self.volume_via_target(),
            # source_dur: the file's own length. A live (converted) stream's
            # receiver reports only what it has buffered as "dur".
            # name: the title people read ("King of the Hill · S5 E5"), not the file's.
            "now": {"title": self.now_title or "", "name": _display(self.now_title),
                    "path": self._now_path or "",
                    "pos": self.playback_position(),
                    "dur": self._np_dur, "state": self._np_state, "live": self.now_live,
                    "source_dur": self.source_duration()},
            "chapters": self._media.get("chapters", []),
            "audio": {"tracks": self._media.get("audio", []), "current": self._audio},
            "subs": {"tracks": self._media.get("subs", []),
                     "current": self._sub.get("i") if self._sub else None},
        }

    def web_add_cast(self, dev):
        """Add a Cast device discovered from the phone, then switch to it."""
        if self.playback_role == "observer":
            return
        addr = dev.get("addr")
        if not addr:
            return
        targets = config.CFG.setdefault("targets", [])
        if not any(t.get("type") == "cast" and t.get("addr") == addr for t in targets):
            # Only a device this server's own recent scan found; its address,
            # port and id come from the scan, not from the phone.
            found = chromecast.discovered(addr)
            if found is None:
                log.warning("web add-cast refused (not found by a recent scan): %s", addr)
                self._status("Rescan for TVs, then pick the TV from the list")
                return {"ok": False, "error": "Rescan for TVs, then pick the TV from the list"}
            target = {"type": "cast", "name": found.get("name") or addr,
                      "addr": found["addr"], "cast_port": found.get("cast_port") or "8009"}
            if isinstance(found.get("uuid"), str) and found["uuid"]:
                target["uuid"] = found["uuid"]
            targets.append(target)
            try:
                save_config(config.CFG)
            except Exception as e:
                log.warning("save after web add-cast failed: %s", e)
        for i, t in enumerate(config.CFG.get("targets", [])):
            if t.get("type") == "cast" and t.get("addr") == addr:
                self.set_target_index(i)
                break
        self._status(f"Added {dev.get('name') or addr}")
        self._changed()                  # target list grew -> view rebuilds the picker

    def _remote_player(self, kind, p):
        """For a desktop playing a stream from this server in its own VLC
        ("VLC on this PC"): ``progress`` records its place in this server's
        history (Continue watching, next-up); ``neighbor`` names the next
        (step 1) or previous (step -1) file. Only files inside this
        server's sources, as for casting."""
        path = p.get("path")
        if not isinstance(path, str) or not web_path_ok(path):
            return {"ok": False, "error": "File is not available"}
        if kind == "progress":
            if self.playback_role == "observer":
                return {"ok": False, "error": "This VizGui doesn't keep the history"}
            title = str(p.get("title") or "")[:200]
            try:
                pos, dur = max(0, int(p.get("pos") or 0)), max(0, int(p.get("dur") or 0))
            except (TypeError, ValueError):
                return {"ok": False, "error": "Invalid position"}
            # A desktop is playing from this server: its status says so (for
            # a minute after the last report), so an update doesn't restart
            # the server under it, though no cast of its own is running.
            if not self._note_remote_play(p, path, title, pos, dur):
                return {"ok": True, "stale": True}     # a newer report came first
            if pos < history._MIN_POS:
                return {"ok": True}      # just opened: not a place, and saving it erases one
            writer = self._remote_plays[self._remote_player_key(p, path)]["writer"]
            if not self.places.record(path, pos, dur, title, writer):
                log.info("place %ss from another computer is older than the newest: not saved", pos)
                return {"ok": True, "stale": True}
            return {"ok": True}
        found = media.next_file(path) if int(p.get("step") or 1) > 0 else media.prev_file(path)
        return {"ok": True, "path": found if found and web_path_ok(found) else ""}

    def web_do(self, kind, p):
        """Apply a remote action on the GUI thread or headless owner queue."""
        if kind == "resume_interrupted":
            return self.resume_interrupted(p.get("id"), p.get("target_index"))
        if kind == "dismiss_interrupted":
            return self.dismiss_interrupted(p.get("id"), p.get("target_index"))
        if kind == "compatibility_reset":
            return self.reset_cast_compatibility(p.get("request_id"))
        if kind == "compatibility_retry":
            return self.retry_cast_compatibility(p.get("request_id"))
        if kind in ("progress", "neighbor"):
            return self._remote_player(kind, p)
        if kind == "arrive":
            return self._arrive(p)
        if self.playback_role == "observer" and kind in ("forget", "clear"):
            return
        try:
            if kind == "key":
                self.send_key(p["cmd"])
            elif kind == "transport":
                act = p.get("action")
                if act == "next":
                    self.go_next()
                elif act == "prev":
                    self.go_prev()
                elif (act == "stop" and p.get("path")
                      and not (self._now_path and _same_file(p["path"], self._now_path))):
                    log.info("stop ignored: something else is playing now")
                else:
                    fn = {"rewind": self.rewind, "playpause": self.playpause,
                          "forward": self.forward, "stop": self.stop}.get(act)
                    if fn:
                        self.transport(fn)
            elif kind == "target":
                self.set_target_index(int(p["index"]))
                self._take_handoff(p.get("left"))
            elif kind == "addcast":
                refused = self.web_add_cast(p)
                if refused:
                    return refused
            elif kind == "autonext":
                self.set_autonext(bool(p.get("on")))
            elif kind == "cast":
                path = p.get("path", "")
                if (path.lower().endswith(tuple(g[1:] for g in VIDEO_GLOBS))
                        and web_path_ok(path)):
                    by, resume = self._starters(p, path), int(p.get("resume", 0) or 0)
                    resume = self._place_left(path, resume, p.get("move_from"))
                    if self._move_here(path, resume, p.get("move_from"), by):
                        return {"ok": True, "state": "accepted"}
                    if not self._cast_for(by, path, resume):
                        answer = {"ok": False, "error": self._message or (
                            "VizGui couldn't start this, and doesn't know why. Diagnostics "
                            "has the log")}
                        if self._server_has(self.target):
                            answer.update(reason="server_tv", path=path, resume=resume)
                        elif not self._message:
                            log.error("cast refused without a reason: %s", path)
                        return answer
                    return self._playback_accepted()
                else:
                    log.warning("web cast refused (outside sources): %s", path)
                    return {"ok": False, "error": "Media is unavailable or outside configured sources"}
            elif kind == "forget":
                history.forget(p.get("path", ""))
                self.places.forget(p.get("path", ""))
                if (self._interrupted_playback
                        and p.get("path") == self._interrupted_playback["path"]):
                    self._interrupted_playback = None
                    history.clear_interrupted()
            elif kind == "clear":
                history.clear()
                self.places.clear()
                self._interrupted_playback = None
                history.clear_interrupted()
            elif kind == "jump":
                self.jump_to(int(p.get("secs", 0) or 0))
            elif kind == "audio":
                self.select_audio(int(p.get("i", 0) or 0))
            elif kind == "sub":
                i = p.get("i")
                s = None if i is None else next(
                    (x for x in self._media.get("subs", []) if x.get("i") == int(i)), None)
                self.select_sub(s)
        except Exception as e:
            log.warning("web action %s failed: %s", kind, e)

    def reset_cast_compatibility(self, request_id):
        """Clear compatibility memory, retrying original quality for learned choices."""
        request = self._playback_request or {}
        if (self.playback_role != "owner" or self.target != "cast"
                or request.get("id") != request_id or request.get("state") != "playing"
                or request.get("compatibility_mode") != "1080p"
                or (request.get("compatibility_saved") is not True
                    and request.get("compatibility_learned") is not True)
                or request.get("compatibility_reset")):
            return {"ok": False, "error": "No current saved 1080p choice to reset"}
        targets = config.CFG.get("targets", [])
        if not (0 <= self.target_index < len(targets)
                and targets[self.target_index].get("type") == "cast"):
            return {"ok": False, "error": "Current Cast target changed"}
        key = cast_compatibility.media_key(targets[self.target_index], self._now_path)
        if not key or key != self._compatibility_key:
            return {"ok": False, "error": "Current media or Cast target changed"}
        if request.get("compatibility_learned") is True:
            if (self._np_state != "PLAYING" or self._receiver_unreachable
                    or self._receiver_idle or self._cast_observer()):
                return {"ok": False, "error": "Playback is not in a safe state to retry"}
            learned_key = request.get("compatibility_preference_key")
            cleared = cast_compatibility.forget_cross_file_preference(learned_key)
            if cast_compatibility.remembered(key):
                cleared = cast_compatibility.forget(key) or cleared
            if not cleared:
                return {"ok": False, "error": "Could not clear the learned compatibility choice"}
            path, position, audio, sub = (self._now_path, self.playback_position(),
                                          self._audio, self._sub)
            if not self.cast(path, position, audio=audio, sub=sub,
                             _request_id=request_id, _force_original=True,
                             _compatibility_origin="user_original_retry"):
                return {"ok": False, "error": self._message or "Could not retry source resolution"}
            message = "Retrying this media at its original resolution; learned preference cleared"
            self._status(message)
            return {"ok": True, "request_id": request_id, "state": "accepted",
                    "message": message}
        if not cast_compatibility.prepare_original_retry(key):
            return {"ok": False, "error": "Could not queue the original-resolution retry"}
        request["compatibility_saved"] = False
        request["compatibility_reset"] = True
        message = "1080p choice cleared; next playback of this file will try the source resolution"
        self._status(message)
        self._changed()
        return {"ok": True, "message": message}

    def retry_cast_compatibility(self, request_id):
        """Reopen current high-resolution Cast media at 1080p on user request."""
        request = self._playback_request or {}
        receiver_ready = self._np_state == "PLAYING"
        if self._np_state == "BUFFERING":
            content_id = self._receiver_status_content_id
            owns = getattr(type(self.active), "owns_buffering_content", None)
            receiver_ready = bool(
                content_id and self._receiver_status_file == "pipe_output"
                and content_id == self._receiver_content_id
                and callable(owns) and self.active.owns_buffering_content(content_id))
        if (self.playback_role != "owner" or self.target != "cast"
                or request.get("id") != request_id or request.get("state") != "playing"
                or request.get("compatibility_mode")
                or request.get("compatibility_available") is not True
                or not self._now_path or not receiver_ready
                or self._receiver_unreachable or self._receiver_idle
                or self._cast_observer()
                or getattr(self.active, "_can_fallback_1080", False) is not True):
            return {"ok": False, "error": "Current playback cannot be retried at 1080p"}
        path = self._now_path
        # Replaying from the point this cast request began recovers video that
        # may have been missed while the receiver played audio against a black screen.
        position = request.get("requested_position", self.playback_position())
        audio, sub = self._audio, self._sub
        self._capture_format_fallback("user_requested_retry")
        if not self.cast(path, position, audio=audio, sub=sub,
                         _compatibility=True, _request_id=request_id,
                         _compatibility_origin="user_requested_retry"):
            return {"ok": False, "error": "Could not start the 1080p retry"}
        message = "Retrying current playback at 1080p compatibility"
        self._status(message)
        return {"ok": True, "request_id": request_id, "state": "accepted",
                "message": message}

    def _valid_interrupted_choice(self, checkpoint_id, target_index):
        entry = self._interrupted_playback
        return not (self.playback_role != "owner" or self.target != "cast"
                or not self._receiver_idle or self._casting
                or not entry or checkpoint_id != entry["id"]
                or type(target_index) is not int or target_index != self.target_index)

    def dismiss_interrupted(self, checkpoint_id, target_index):
        """Dismiss the shared offer without changing playback or watch history."""
        if not self._valid_interrupted_choice(checkpoint_id, target_index):
            return {"ok": False, "error": "Interrupted playback is no longer available"}
        self._interrupted_playback = None
        history.clear_interrupted()
        self._changed()
        return {"ok": True}

    def resume_interrupted(self, checkpoint_id, target_index):
        """Validate a user-confirmed checkpoint on the playback owner thread."""
        if not self._valid_interrupted_choice(checkpoint_id, target_index):
            return {"ok": False, "error": "Interrupted playback is no longer available"}
        entry = self._interrupted_playback
        if not web_path_ok(entry["path"]):
            return {"ok": False, "error": "Interrupted media is missing or outside configured sources"}
        if not self.cast(entry["path"], entry["pos"]):
            return {"ok": False, "error": self._message or "Could not resume playback"}
        return self._playback_accepted()
