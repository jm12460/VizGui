"""The playback engine: all cast/VLC control + state, with no Qt and no widgets.

A view (the desktop ``MainWindow``) or a headless server owns an ``Engine``,
drives its ``poll_cast``/``poll_tv``/``tick`` on a timer, forwards user actions
to its methods, and renders its state. The engine never touches a widget:

* it offloads blocking device I/O through the injected ``run_async`` (Qt's thread
  pool in the GUI, a worker thread headless), whose callbacks run back where the
  caller put them;
* after any state change it calls ``on_change()`` so the view can re-render;
* one-off messages (an error, a launch result) go through ``on_status(msg)``.

The web-remote API (``web_status``/``web_history``/``web_pair``/``web_do``) is part
of it too, so the phone works identically with or without the desktop window.

Its code is in several files, one for each part that barely touches the rest;
``Engine`` here inherits them:

* ``engine_phone.py``: what phones and connected desktops ask of it;
* ``engine_formats.py``: going to 1080p when a TV can't play a file as it is;
* ``engine_tv.py``: the TV's own remote and what the TV says about itself.

In the desktop app one engine goes from screen to screen. The server has one
for each (``screens.py``), so different things can play at the same time.
"""
import os
import math
import secrets
import stat
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from . import access, computers, config
from . import cast_compatibility
from .chromecast import one_tv
from . import history
from . import probe
from . import profiles
from .config import save_config
from .attempts import AttemptLimiter
from .helpers import fmt_time, display as _display, same_file as _same_file, shared
from .paths import log
from .webremote import web_path_ok
from .playback import (TARGET_FACTORIES, CastTarget, VlcTarget, TargetCapabilities,
                       UnavailableTarget)
from .playback import media
from .playback.targets import pause_opening, seek_opened, seek_parked
from .engine_formats import FormatFallback
from .engine_phone import PhoneCommands
from .engine_tv import TvRemote
from .places import Places, screen_key, screen_of, whose
from .seeklog import SeekLog

ELSEWHERE = "It goes on on another screen"       # (that was asked for since: see _stop_left)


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


_LIVE = object()                # see Engine._press


@dataclass
class _Launch:
    """One start of an item, until the TV or VLC took it or it failed."""
    path: str
    items: list
    resume: int
    audio: object
    sub: object
    compatibility: bool             # at 1080p
    force_original: bool
    stuck: bool
    request_id: str
    generation: int
    active: object
    kind: str
    where: object                   # the screen (Engine.where)
    target: dict
    probe_result: dict = None


class Common:
    """What a server's engines have in common, besides the book of places."""
    def __init__(self):
        self.auto_next = bool(config.CFG.get("auto_next", True))
        self.sources_revision = 0
        self.pair_attempts, self.used_pin = AttemptLimiter(), None
        self.pin_for = ("", None)        # (PIN, whose the device is that pairs with it)
        self.remote_plays = {}           # each desktop player's "VLC on this PC" from here
        self.last_told = {}              # (desktop player, file) -> the number of its last report
        self.taken = {}                  # person -> what someone else took over from them


class Engine(PhoneCommands, FormatFallback, TvRemote):
    auto_next = shared("_common", "auto_next")
    _sources_revision = shared("_common", "sources_revision")
    _pair_attempts = shared("_common", "pair_attempts")
    _used_pin = shared("_common", "used_pin")
    _pin_for = shared("_common", "pin_for")
    _remote_plays = shared("_common", "remote_plays")

    PLAYBACK_CONFIRM_TIMEOUT = 45
    # A TV that got stuck starting something is given this long, stopped,
    # before it's sent the same again.
    STUCK_REST_S = 5
    TV_STUCK = ("The TV got stuck and didn't start this, twice. Turn it off and on "
                "(or unplug it for 30 seconds), then play it again.")
    NETWORK_RECOVERY_WAIT = 10

    def __init__(self, run_async=run_sync, on_change=None, on_status=None,
                 playback_role="owner", target_factories=None, common=None, places=None):
        if playback_role not in ("owner", "observer"):
            raise ValueError(f"Invalid playback role: {playback_role}")
        self.playback_role = playback_role
        self._common = common or Common()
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
        self.use_tv(config.active_cast() or {})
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
        self._poll_generation = 0
        self._poll_out = self._tv_poll_out = None    # when the poll still out was sent
        self._confirmation_deadline = None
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
        self._saved_pos = None           # the place that was saved then
        self._seeks = SeekLog()
        self._media = {"audio": [], "subs": [], "chapters": []}   # ffprobe of current
        self._audio = None               # selected audio track (0-based), None=default
        self._sub = None                 # selected subtitle descriptor; None: none picked, False: off (VLC)
        self._tv_text = ""               # SmartCast status line for the pill
        self._message = None             # transient now-playing message (error/result)
        self._display_title = ""         # now-playing title while a file is playing
        self._unknown_stream_logged = False   # "transcode source unknown" said for this stream
        self.headless = False            # the background server: see _why_not_selectable
        self.server_name = ""            # observer: where the server is ("" = on this computer)
        self._left = None                # what still plays on the TV we switched away from
        self._moving = None              # token of a "Continue here" still stopping that TV
        self._still_playing = ""         # the TV that couldn't be stopped for it,
        self._still_on = ""              # and which one that is (places.screen_key)
        # Whose place in a file counts: whoever last started it or took it further.
        self.places = places or Places(keep=playback_role == "owner")
        self._parked = None              # the item VLC here was paused at when left
        self._gone_since = 0.0           # when the TV was found unreachable
        self._told_pos = None            # what the player last said itself: _np_pos counts on
        self._replacing = None           # what VLC had before the start under way: see _put_back
        self._paused_at = None           # when it was paused, while it is
        self._pause_opened = None        # the start that's paused once VLC is open: see _arrive
        self._awaiting = None            # [place a start asked for, since when]: see _settled
        self._skip_to = None             # (request, place, asked): where to go once that plays, and
                                         # whether whoever asked still may (see _press)
        self._started_by = ()            # the computers whose session this playback is
        self._handoff = None             # what a computer's own VLC was left at, to go on here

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
        if kind == computers.KIND and not computers.LINKS.there(target.get("addr")):
            return "Not there now: VizGui isn't open on it"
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
    def _targets_edited(self):
        """The list was changed while something plays or starts: it stays with
        its screen, whose number may be another one now. On one that was removed
        nothing is followed anymore. -> whether it's still there."""
        targets = config.CFG.get("targets", [])
        i = next((n for n, t in enumerate(targets) if self.places.is_on(t)), None)
        if i is not None:
            self.target_index = i
            self.use_tv(targets[i] if self.target == "cast" else config.active_cast() or {})
            return True
        log.info("the screen that was playing was removed")
        self._leave({})
        return False

    def init_target(self):
        """Point the engine at the first configured target that can work here
        (so a VLC-only setup doesn't leave 'cast' active and poll go-chromecast
        with no device, and a TV added after "VLC (this PC)" becomes active
        when VLC isn't installed). None can: the first, as before, so it says
        what's missing."""
        targets = config.CFG.get("targets", [])
        if (self._now_path or self._is_starting()) and self._targets_edited():
            return
        if not targets:
            self.target_index, self._parked = -1, None
            self.target, self.active = "cast", self.targets["cast"]     # (as at the start, not the VLC it had)
            self.use_tv({})
            self._other_screen()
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
            self.use_tv(config.active_cast() or {})

    @staticmethod
    def _unreadable(path):
        return unreadable_media(path)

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

    def use_tv(self, target):
        """The TV this engine casts to, and whose remote it uses. While
        something else plays (VLC), the remote stays the last TV's."""
        self.tv = dict(target)
        if "cast" in self.targets:
            self.targets["cast"].device = self.tv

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
        if self.places.screen is not None and not self.places.is_on(t):
            self._other_screen()
        self.places.on(t)
        kind = t.get("type", "cast")
        self.active = self.targets.get(kind) or UnavailableTarget(kind)
        # The VLC on another computer is one like the VLC here: paused when it's
        # left, followed when it's used by hand. ``active`` says which it is.
        self.target = "vlc" if kind == computers.KIND else kind
        if kind == computers.KIND and hasattr(self.active, "configure"):
            self.active.configure(t)
        if self.target == "cast":
            self.use_tv(t)
        elif self.target == "airplay":
            self.active.configure(t)

    def pick(self, i, who=history.FIRST):
        """``who`` picked this target. -> the engine it plays with."""
        self.set_target_index(i)
        return self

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
                self.use_tv(targets[i])                  # (paired again in Setup)
            self._changed()
            self.poll_cast()
            return
        if i != self.target_index:
            self._leave(targets[self.target_index] if 0 <= self.target_index < len(targets) else {})
        self.target_index = i
        self._apply_target(targets[i])
        log.info("target -> %s (%s)", self.target, targets[i].get("name"))
        self._back_to_parked()
        self.now_title = None
        self._changed()
        self.poll_cast()

    def _leave(self, left):
        """Another screen than ``left`` was picked."""
        launching, starting = self._casting, self._cancel_start()
        self._moving, self._still_playing, self._handoff = None, "", None
        self.remember()
        if self.target == "airplay":
            self.active.shutdown()
        elif self.target == "vlc":
            self._leave_vlc(starting, launching)
        elif starting and self._now_path:
            # Nobody watches it yet: it's cancelled, or it would begin
            # later with no one following it. A start that's still being
            # sent to the player is dealt with once it's there (see cast).
            if not launching:
                self._abandon(self.active, self.target, left or self.tv,
                              getattr(self.active, "handle", None))
        elif left and self.target == "cast" and self._now_path and self._saw_playing:
            # A TV plays on: someone may be watching it. Keep what it takes
            # to stop it if this is continued elsewhere (_move_here), or to
            # track it again when it's picked again (_readopt).
            self._left = self._as_left(left)
        self._let_go()
        self._started_by = ()
        self._other_screen()

    def _other_screen(self):
        """What was asked for on the last one is nobody's business on the next one."""
        request = self._playback_request
        if request:
            self._playback_request = {"title": "", "requested_position": 0, **{
                k: request.get(k) for k in ("id", "state", "error", "error_code")}}
        self._interrupted_playback, self._interruption_checked = None, False

    def where(self):
        """The screen it's on, to tell later whether another one was picked.
        (Its number changes when one before it is removed.)"""
        return self.places.key if self.target_index >= 0 else None

    def start_on(self, indexes):
        """The server starts on the screen it was on last, if that's still one
        of ``indexes``: what plays there is followed again. Else the first."""
        self.set_target_index(self.places.last_on(config.CFG.get("targets", []), indexes))

    def _as_left(self, target):
        """What this TV plays on with, and how to stop it."""
        return {"index": self.target_index, "target": dict(target), "engine": self,
                "content_id": self._receiver_content_id,
                "handle": getattr(self.active, "handle", None),
                "writer": self.places.writer, "by": self._started_by,
                "path": self._now_path, "title": self.now_title or "",
                "base": self._resume_base, "live": self.now_live,
                "dur": self.source_duration() or (0 if self.now_live else self._np_dur),
                "media": self._media, "audio": self._audio, "sub": self._sub}

    def _leave_vlc(self, starting, launching):
        """VLC stays open when another screen is picked: pause it at the saved
        place, so it doesn't play on unwatched. One that's still being opened
        is paused once it has (see _launched)."""
        self._park()
        pause = getattr(self.active, "pause_only", None)
        if starting and self._now_path:
            if not launching:
                self._abandon(self.active, "vlc", {}, None)
        elif pause is not None and self._np_state == "PLAYING":
            log.info("target changed: pausing VLC at %ss", self.playback_position())
            self._run(pause, lambda _: None)

    def _cancel_start(self):
        """Another screen was picked, or what was starting here goes on there.
        -> whether something was starting."""
        starting = self._is_starting()
        self._cancel_playback_request("Playback start cancelled: target changed")
        if starting:                             # on purpose: no error to show for it
            self._playback_request.update(state="stopped", error=None, error_code=None)
        return starting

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
            history.clear_current(self.places.key)   # (startup: nothing known yet, recovery needs it)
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

    def _new_turn(self, path, who=None):
        self.places.new_turn(path, self._started_by, who)

    # ── VLC here, paused when another screen was picked ────────────────────

    def _park(self):
        if self._now_path:
            self._parked = dict(self._ended_at(self.playback_position()),
                                by=self._started_by, turn=self._played_since(self.places.writer),
                                hidden=False,
                                opening=self._awaiting is not None,
                                there=True, shown=self._on_screen(), since=time.monotonic())

    def _played_since(self, writer):
        """A number that's another one once something else has played (for an
        engine that has its screen to itself: for the same person)."""
        return self.places.turn

    def _back_to_parked(self):
        """VLC is picked again. If anything played since, what it was paused
        at isn't where things are: it's not shown as current (going on from
        the last screen is offered instead), and the same file is moved on to
        its newest place, for whoever presses Play in VLC itself."""
        parked = self._parked
        if self.target != "vlc" or parked is None:
            return
        parked["hidden"] = parked["hidden"] or parked["turn"] != self._played_since(parked["writer"])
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
        who = profiles.resolve(p.get("who"))
        ours = (bool(self._now_path) and player in self._started_by
                and access.may_use(self.target_index, who, p.get("sure") is not False))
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
                self._pause_opened = self._launch_generation     # (it may take longer to open)
            self._poll_generation += 1           # a poll already out still says PLAYING
            self._np_state, self._np_playing = "PAUSED", False
            self._run(pause, lambda _: self.poll_cast())
            self._changed()
        last = self.places.played_for.get(player)
        if last and (ours or self.places.owner(last, who)):      # (else it was for someone else)
            out["last"] = {"path": last, "there": ours}
        path = p.get("path")
        if isinstance(path, str) and path and web_path_ok(path):
            newest = history.place(path, who)
            if newest is not None:
                owner = self.places.owner(path, who) or ""
                out["place"] = dict(newest, yours=owner.startswith(f"player:{player}:"))
        return out

    def _starters(self, p, path):
        """The computers this start is for: the one that asked, and the one
        whose place is being continued."""
        by, offer = {self._player_id(p)}, self._handoff
        if offer is not None and _same_file(offer["path"], path):
            by.add(offer["player"])
        return tuple(sorted(by - {""}))

    def _cast_for(self, by, path, resume, who=None):
        before, self._started_by = self._started_by, by
        if self.cast(path, resume, who=who):
            return True
        self._started_by = before
        return False

    def _readopt(self, st):
        """Back on a TV that still plays what we left on it: track it again."""
        left = self._left
        if left is None or self._left_at(left) != self.target_index:
            return
        self._left = None
        if not left["content_id"] or st.get("content_id") != left["content_id"]:
            return
        self._now_path, self.now_title = left["path"], left["title"]
        self._resume_base = left["base"]
        self.places.writer, self._started_by = left["writer"], left["by"]
        self.places.turn += 1                    # this counts as playing since VLC was left
        self._media, self._audio, self._sub = left["media"], left["audio"], left["sub"]
        self._user_stopped, self._saw_playing = False, True
        self._note_current(left["path"], left["title"], left["base"])
        log.info("back on a TV still playing %s", left["title"])

    def _left_at(self, left):
        """The number that TV has by now; -1: it was removed."""
        return self._number_of(screen_key(screen_of(left["target"])))

    def _left_playing(self, path, index, p=None):
        """The TV at ``index`` that we left playing ``path``, or None. (Its
        number may be another one since, and that one another TV's.) ``p``:
        what was asked, for whether they get to see that."""
        left = self._left
        if (left is None or type(index) is not int or index < 0
                or self._left_at(left) != index
                or not _same_file(left["path"], path)
                or not hasattr(self.targets.get("cast"), "stop_left")):
            return None
        return left

    def _stop_left(self, left, resume, then, to=None):
        """Stop it there, and save its place. then(place reached by now, or
        ``resume`` when it couldn't say; what went wrong, or ""). ``to``: the
        engine it goes on with (None: a computer's own VLC)."""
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
        self._still_on = screen_key(screen_of(left["target"]))
        self._status(f"{name} didn't answer, so it may still be playing")
        self._changed()

    def _vlc_left(self, index):
        """What the VLC at ``index`` was paused at when another screen was picked."""
        return self._parked

    def _place_left(self, path, resume, move_from, who=history.FIRST, p=None):
        """Where "Continue here" goes on from the VLC here that was paused when
        it was left. The offer (``resume``) is what a window saw last, which
        may be from just before a jump. It stands when someone else has watched
        it there since: that's their place."""
        targets = config.CFG.get("targets", [])
        if (type(move_from) is not int or not 0 <= move_from < len(targets)
                or targets[move_from].get("type") not in ("vlc", computers.KIND)):
            return resume
        parked = self._vlc_left(move_from)
        if (parked is None or whose(parked["writer"]) != who
                or not _same_file(parked["path"], path)):
            return resume
        newest = self.places.moved_on(path, parked["pos"], parked["writer"])
        return parked["pos"] if newest is None else newest

    def _move_here(self, path, resume, move_from, by=(), who=None, p=None):
        """"Continue here": stop the TV we left playing ``path`` and play on
        from the place it has reached by now. False when there is no such TV,
        or this target couldn't play it (then the TV isn't touched)."""
        left = self._left_playing(path, move_from, p)
        if (left is None or self._observer_blocked() or unreadable_media(path)
                or not self.active.available()[0]):
            return False
        token = self._moving = {"who": who or history.FIRST, "path": path, "pos": resume,
                                "title": left["title"], "dur": left["dur"]}

        def then(pos, error):
            if self._moving is not token:
                return                           # Stop, or something else picked, since
            self._moving = None
            if error == ELSEWHERE:
                return self._changed()
            if not (access.may_use(self.target_index, token["who"], access.sure(p)) and access.still(p)):
                log.info("continue here: this screen isn't for them anymore")
                self._status(access.PRIVATE)
                return self._changed()
            if self._cast_for(by, path, pos, who) and error:
                self._may_still_play(left)
        self._stop_left(left, resume, then, self)
        return True

    def take_left(self, p, reply):
        """The same for a computer that continues it in its own VLC: stop the
        TV, and reply({"ok", "pos"}) with the place it had reached."""
        path = p.get("path")
        left = self._left_playing(path, p.get("index"), p) if isinstance(path, str) else None
        if left is None:
            # No TV plays it. A VLC paused here may have got further since.
            pos = (self._place_left(path, None, p.get("index"), profiles.resolve(p.get("who")), p)
                   if isinstance(path, str) else None)
            return reply({"ok": True} if pos is None else {"ok": True, "pos": pos})

        def then(pos, error):
            if error == ELSEWHERE:
                return reply({"ok": False, "reason": "elsewhere", "error": ELSEWHERE})
            if error:
                self._may_still_play(left)
            if not access.still(p):                 # (its place is saved; it's for who they are now to ask)
                return reply({"ok": False, "error": "This device was just changed. Try again"})
            reply({"ok": True} if pos is None else {"ok": True, "pos": pos})
        self._stop_left(left, None, then)

    HANDOFF_TTL = 600         # an offer to go on here is forgotten after this long

    def _take_handoff(self, left, who=history.FIRST, sure=True):
        """A computer switched here from its own VLC ("VLC on this PC"), which
        this server only hears about: keep its place, so every window can
        offer to go on from there. So does what someone else took over from
        ``who``: they can go on with it here."""
        taken = self._common.taken.get(who)
        if taken and not self._now_path:
            i = self._number_of(taken["screen"])
            if access.may_use(i, who, sure) and (sure or i >= 0):      # (else it isn't shown to them)
                self._offer_taken(self._common.taken.pop(who), who)
        if not isinstance(left, dict) or self.playback_role == "observer":
            return
        path, pos = left.get("path"), left.get("pos")
        if not isinstance(path, str) or type(pos) is not int or pos < 0 or not web_path_ok(path):
            return
        if (self.target == "vlc" and self._now_path and self._np_state == "PAUSED"
                and self.places.who == who):
            self._park()                         # VLC here was left behind
            self._let_go()
        if self._now_path:
            return                               # something plays here
        if self.target == "vlc" and self._parked is not None and whose(self._parked["writer"]) == who:
            self._parked["hidden"] = True
            self._move_parked_on(pos if _same_file(path, self._parked["path"]) else None)
        self._handoff = {"id": secrets.token_hex(8), "path": path, "pos": pos,
                         "player": self._player_id(left), "who": who,
                         "title": os.path.basename(path), "at": time.monotonic()}
        self._changed()

    def _offer_taken(self, taken, who):
        newest = history.place(taken["path"], who)
        self._handoff = {**{k: taken[k] for k in ("id", "path", "title", "on", "screen")}, "who": who,
                         "pos": newest["pos"] if newest else taken["pos"], "player": "",
                         "at": time.monotonic()}
        self._changed()

    def handoff(self, who=history.FIRST):
        """{id, path, pos, title, name} to offer ``who`` on this target, or
        None. ``on``: the screen it was on, unless that was a computer's VLC."""
        offer = self._handoff
        if (offer is None or self._now_path or offer["who"] != who
                or time.monotonic() - offer["at"] > self.HANDOFF_TTL):
            return None
        return {**{k: offer.get(k, "") for k in ("id", "path", "pos", "title", "on")},
                "name": _display(offer["title"]),
                "i": self._number_of(offer["screen"]) if offer.get("screen") else None}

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
            want, back = self._awaiting[0], len(self._awaiting) > 2 and self._awaiting[2]
            return want if back else max(want, self._reported_position())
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
        if not self._saw_playing and self._reported_position() <= 0:
            return                       # started from the beginning, but it never played: its place stays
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
            self._last_save, self._saved_pos = time.time(), self._reported_position()

    SETTLE_S = 20             # a start is given this long to reach the place asked for

    def _settled(self):
        """A player asked to start at 5:30 says 0:00 until it gets there.
        Saving that would erase the place (see history.record)."""
        if self._awaiting is None:
            return
        want, since, back = [*self._awaiting, False][:3]
        if since is None and self._np_state == "PLAYING":
            since = self._awaiting[1] = time.monotonic()
        at = self._reported_position()
        if ((at <= want + 15 if back else at >= want - 15)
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
        history.clear_current(self.places.key)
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
        seen = [dict(it, who=who) for who in profiles.ids() for it in history.recent(who=who)]
        seen.sort(key=lambda it: it.get("ts", 0), reverse=True)
        noted = history.current(self.places.key)
        m = history.recover_match(media_file, noted, seen)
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
        self.places.is_for(profiles.resolve(m["who"]))
        if media_file != "pipe_output" and (noted or {}).get("path") != m["path"]:
            self._note_current(m["path"], m["title"], 0)
        self._saw_playing = st.get("state") in ("PLAYING", "PAUSED")
        log.info("recovered active Cast item: %s", self.now_title)

    def _note_current(self, path, title, base):
        """This TV plays ``path`` now: a restart goes on from there."""
        history.set_current(path, title, base, self.places.who, self.places.key)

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
             _picked_up=False, _stuck=False, who=None):
        """``who``: the person it's for (default: whoever the last one was for).
        ``_picked_up``: nobody asked, a stream that was lost goes on.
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
        if not sub:                          # (only VLC tells "off" from "whatever it shows")
            sub = False if sub is False and self.target == "vlc" else None
        ok, msg = self.active.available()
        if ok and callable(getattr(type(self.active), "refuses", None)):
            msg = self.active.refuses(path, resume, audio, sub)
            ok = not msg
        if not ok:
            msg = msg or f"{self.active_target_name()} can't be used right now"
            log.warning("cast refused (%s): %s", msg, path)
            self._message = msg
        if not ok and self._now_path:
            # Said once: what it had until now plays (or starts) on, untouched.
            # (Unless that's what can't be sent again.)
            if (_request_id or _picked_up) and self._playback_request:
                self._playback_request.update(state="failed", error=str(msg))
            self._status(msg)
            self._changed()
            return False
        self._forget_receiver()
        targets = config.CFG.get("targets", [])
        target = targets[self.target_index] if 0 <= self.target_index < len(targets) else None
        self._compatibility_key = cast_compatibility.media_key(target, path) if self.target == "cast" else None
        request_id = _request_id or secrets.token_hex(8)
        same_request = bool(self._playback_request
                            and self._playback_request.get("id") == request_id)
        _compatibility = (_compatibility or
                          (not _force_original
                           and cast_compatibility.remembered(self._compatibility_key)))
        self._note_request(request_id, path, resume, _compatibility, _compatibility_origin, _stuck)
        self._launch_generation += 1
        generation = self._launch_generation
        self._switch_to(path, resume, audio, sub, _picked_up, _stuck, who)
        if not ok:
            self._playback_request.update(state="failed", error=str(msg))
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
            self._note_current(path, self.now_title, resume)
        self._casting = True
        self._playback_request["state"] = "starting"
        self._receiver_idle = False
        self._np_pos, self._told_pos = 0, None
        self._np_dur = 0
        self.now_live = False
        self._np_playing = False
        self._media = {"audio": [], "subs": [], "chapters": []}
        self._changed()                  # render "Preparing…", disable cast, hide tracks
        items = media.folder_queue(path) if (self.auto_next and os.sep in path) else [path]
        log.info("Cast playback request started request=%s attempt=%s monotonic=%.6f",
                 request_id, self._attempt_number, self._request_started_at or time.monotonic())
        log.info("CAST requested request=%s attempt=%s from %ss: %s -> %s",
                 request_id, self._attempt_number, int(resume or 0), path, self.active.name)
        launch = _Launch(path, items, resume, audio, sub, compatibility=_compatibility,
                         force_original=_force_original, stuck=_stuck, request_id=request_id,
                         generation=generation, active=self.active, kind=self.target,
                         where=self.where(), target=target)
        first = self._make_room(target or {})
        self._run(lambda: self._launch(launch, first), lambda res: self._launched(launch, res))
        if getattr(launch.active, "supports_compatibility_learning", False) is not True:
            self._run(lambda: probe.probe(path),
                      lambda r: self._probe_done(path, r)
                      if (self._playback_request["id"] == request_id
                          and self._launch_generation == generation) else None)
        return True

    def _forget_receiver(self):
        """What the TV played until now doesn't count for what's cast next."""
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

    def _note_request(self, request_id, path, resume, compatibility, origin, stuck):
        """What's asked for, as every phone and window sees it. The same request
        is tried again when the TV gets stuck or can't play the format."""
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
        if compatibility:
            self._playback_request["compatibility_mode"] = "1080p"
            self._playback_request["compatibility_origin"] = origin or "per_file"
        if stuck:
            self._playback_request["restarted"] = True

    def _switch_to(self, path, resume, audio, sub, picked_up, stuck, who=None):
        """Leave what plays, with its place saved, for ``path``."""
        self._start_waiting = None
        self._fallback_buffer = None
        self._fallback_disallowed = False
        self._launch_started_at = time.monotonic()
        self._confirmation_deadline = None
        self._poll_generation += 1
        self._casting = False
        if resume or not stuck:          # (from the start, but it never played: its place stays)
            self.remember()              # save position of the file we're leaving
        self._seeks.drop()
        if self.target == "vlc":
            self._replacing = {
                "playing": self._ended_at(self.playback_position()) if self._now_path else None,
                "parked": self._parked, "tracks": self._media}
            had = self._replacing["playing"] or self._parked
            self._replacing["owner"] = had and self.places.owner(had["path"], whose(had["writer"]))
        self._now_path = path
        self._resume_base = resume
        if self.target == "vlc":
            self._parked = self.places.stopped = None    # replaced there by this
        self._awaiting = [int(resume), None] if resume else None
        if not picked_up or not self.places.is_elsewhere(path):      # (it has got further there)
            self._new_turn(path, who)
        # A new cast supersedes a session recovered at startup: don't later
        # "reattach" to it (that restarted this cast from its first seconds).
        self._recovered_cast_session = False
        self._audio = audio
        self._sub = sub
        self._last_save, self._saved_pos = time.time(), None
        self._saw_playing = False
        self._user_stopped = False
        self._paused_at = None

    def _is_current(self, launch):
        """Whether it's still wanted: nothing else was started, stopped or picked."""
        return (self._playback_request["id"] == launch.request_id
                and self._launch_generation == launch.generation
                and self._playback_request["state"] == "starting"
                and self.active is launch.active and self.where() == launch.where)

    def _make_room(self, target):
        """The same TV may be playing something by another way (Cast, and now
        AirPlay). -> what stops that, to be done before this starts."""
        left = self._left
        if left is None or not one_tv(left["target"], target):
            return []
        self._left, stop_left = None, self.targets["cast"].stop_left
        log.info("%s plays something else by another way: stopping that first", target.get("name"))
        return [lambda: stop_left(left["target"], left["content_id"], left["handle"])]

    def _launch(self, launch, first=()):
        """Start it on the TV or in VLC. Blocking: runs on a worker thread.
        ``first``: see _make_room. Done also when this isn't wanted anymore:
        nobody would stop that otherwise."""
        for job in first:
            try:
                job()
            except Exception as exc:         # noqa: BLE001 - the TV may still take this one
                log.warning("couldn't stop what the TV had by another way: %s", exc)
        if not self._is_current(launch):
            return {"error": "Playback request superseded"}
        if callable(getattr(type(launch.active), "start_guarded", None)):
            options = {"current": lambda: self._is_current(launch)}
            if launch.compatibility:
                options["max_height"] = 1080
            if launch.stuck:
                options["rest"] = self.STUCK_REST_S
            if getattr(launch.active, "supports_compatibility_learning", False) is True:
                options.update(request_id=launch.request_id, generation=launch.generation)
                probe_result = probe.probe_with_profile(launch.path)
                launch.probe_result = probe_result
                options["source_profile"] = probe_result.get("profile")
                options["probe_elapsed"] = probe_result.get("elapsed")
                options["profile_probe_completed"] = True
                if (not launch.compatibility and not launch.force_original
                        and cast_compatibility.cross_file_learning_enabled()
                        and self.target == "cast" and launch.target is not None):
                    file_key = self._compatibility_key

                    def compatibility_lookup(profile, pipeline):
                        if not profile or not profile.output:
                            return None
                        key = cast_compatibility.cross_file_key(
                            launch.target, profile.output, profile.delivery, pipeline)
                        match = cast_compatibility.cross_file_preference(key, file_key)
                        if not match:
                            return None
                        expected = media.cast_format_profile(
                            profile.source, profile.delivery, max_height=1080,
                            tone_mapped=bool((pipeline or {}).get("tone_mapped")))
                        alternative_key = cast_compatibility.cross_file_key(
                            launch.target, expected.output, expected.delivery, pipeline)
                        if alternative_key != match.get("alternative"):
                            return None
                        return {"key": key, "alternative": alternative_key}

                    options["compatibility_lookup"] = compatibility_lookup
            return launch.active.start_guarded(launch.path, launch.items, self.auto_next,
                                               launch.resume, launch.audio, launch.sub, **options)
        return launch.active.start(launch.path, launch.items, self.auto_next, launch.resume,
                                   launch.audio, launch.sub)

    def _put_back(self):
        """The start failed, so VLC still has what it had: that's still whoever
        watched it's, and nothing was taken over from them. When it's gone too,
        the next answer says so."""
        before, self._replacing = self._replacing, None
        item, parked = (before or {}).get("playing"), (before or {}).get("parked")
        if item is None and parked is None:
            return
        who, whos = self.places.who, whose((item or parked)["writer"])
        taken = self._common.taken.get(whos)
        if taken and taken.get("by") == who and taken.get("screen") == self.places.key:
            del self._common.taken[whos]
        failed, path = self.places.writer, (item or parked)["path"]
        self.places.writer = (item or parked)["writer"]
        if self.places.owner(path) in (None, failed):    # (else it's watched on elsewhere, or was already)
            self.places.claim(path, before["owner"] or self.places.writer)
        self._awaiting, self._resume_base = None, 0
        if item is None:
            self._parked, self._now_path, self.now_title = parked, None, None
            return
        self._now_path = item["path"]
        self.now_title = os.path.basename(item["path"].rstrip(os.sep)) or item["path"]
        self._np_pos = self._told_pos = item["pos"]
        self._audio, self._sub, self._media = item["audio"], item["sub"], before["tracks"]

    def _left_launching(self, launch):
        """Another screen was picked while this was still being sent (only an
        engine that stays on its screen can't tell by that: screens.py)."""
        return False

    def _launched(self, launch, res):
        """``res`` is "playing", or what went wrong."""
        if not self._is_current(launch):
            pause = self._pause_opened == launch.generation == self._launch_generation
            if self.where() != launch.where or self._left_launching(launch):
                # Its stream, unless a newer start has replaced that by now.
                handle = (res.get("handle") if isinstance(res, dict) else None) or (
                    getattr(launch.active, "handle", None)
                    if self._launch_generation == launch.generation else None)
                self._abandon(launch.active, launch.kind, launch.target or {}, handle)
            elif (launch.kind == "vlc" and res == "playing" and self._user_stopped
                    and self._launch_generation == launch.generation):
                # Stop, while VLC was still being opened: it can have come first.
                log.info("stopped while VLC was opening: stopping it now it's there")
                now = self._until_something_else()
                self._run(lambda: launch.active.stop() if now() else None, lambda _: self.poll_cast())
            elif pause and res == "playing":
                log.info("a computer went on to its own VLC: pausing this one, now it's open")
                now = self._until_something_else()
                self._run(lambda: pause_opening(launch.active, now=now), lambda _: self.poll_cast())
            return
        probe_result = launch.probe_result
        if isinstance(probe_result, dict):
            self._probe_done(launch.path, probe_result.get("tracks", {}))
        self._casting = False
        self._poll_generation += 1
        if res != "playing":
            self._record_format_observation("ambiguous", reason="launch_failed")
            self._pending_format_fallback = None
            if self.target == "cast":
                history.clear_current(self.places.key)
            if self.target == "vlc":         # (it says itself which file it has)
                self._put_back()
            else:
                self._let_go()               # whatever the TV shows now, it isn't this
            if self.target == "airplay":     # what it had until now is nobody's anymore
                self._run(launch.active.shutdown, lambda _: None)
            message = str(res.get("error", res)) if isinstance(res, dict) else str(res)
            if launch.stuck:                 # it's the TV, not the file
                log.warning("the second try failed: %s", message)
                message = self.TV_STUCK
            self._playback_request.update(state="failed", error=message)
            self._message = message
            self._status(message)
        else:
            if self.target == "cast" and not launch.compatibility:
                self._playback_request["compatibility_available"] = bool(
                    getattr(launch.active, "_can_fallback_1080", False))
            self._stream_begins(launch.path, int(launch.resume or 0),
                                getattr(launch.active, "began_at", None))
            note = getattr(launch.active, "start_note", None)
            if isinstance(note, str) and note:       # it plays, but not as asked
                self._playback_request["note"] = note
                self._status(note)
            learned = getattr(launch.active, "_learned_compatibility", None)
            if self.target == "cast" and isinstance(learned, dict) and learned.get("key"):
                self._playback_request.update(
                    compatibility_mode="1080p", compatibility_origin="learned_device_format",
                    compatibility_learned=True, compatibility_saved=True,
                    compatibility_preference_key=learned["key"],
                    compatibility_available=bool(
                        getattr(launch.active, "_can_fallback_1080", False)))
            # AirPlay TVs can spend longer waking and negotiating than Cast.
            confirmation_wait = 90 if self.target == "airplay" else self.PLAYBACK_CONFIRM_TIMEOUT
            self._confirmation_deadline = time.monotonic() + confirmation_wait
        self._changed()
        self.poll_cast()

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
            self._note_current(path, self.now_title, base)

    def _cancel_playback_request(self, message):
        self._poll_generation += 1
        self._confirmation_deadline = None
        if self._playback_request and self._playback_request["state"] in ("accepted", "starting"):
            self._playback_request.update(state="failed", error=message)
            self._casting = False
            if hasattr(self.active, "drop_start"):
                self.active.drop_start()         # another computer may still be fetching it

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
        if not sub and self.target == "vlc":
            sub = False                      # None leaves it to VLC, which may show a default one
        cur = self._sub.get("i") if self._sub else self._sub
        new = sub.get("i") if sub else sub
        if cur == new and type(cur) is type(new):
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
        secs = int(secs)
        self._awaiting = [secs, None, secs < self.playback_position()] if self._skips_later() else None
        if self.now_live and self._now_path:
            at = self.playback_position()
            length = self.source_duration()
            if length:                       # past its end there's nothing to convert, and
                secs = min(secs, max(0, int(length) - 5))    # the TV waits on an empty stream
            log.info("seek %s from %ss to %ss: restarting the converted stream there",
                     "back" if secs < at else "ahead", at, secs)
            if self.cast(self._now_path, secs, audio=self._audio, sub=self._sub) is False:
                self._awaiting = None        # it stays where it is
        else:
            self._seeks.asked(self.active_target_name(), f"seek to {secs}s",
                              self.playback_position())
            if self._now_path:
                self.places.moved_by_hand(self._now_path, secs)
            player = self.active
            self._press(lambda: player.seek_to(secs), secs)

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
        self._skip_to = None
        self.remember()
        player, index, launch = self.active, self.target_index, self._launch_generation
        where = self.where()
        if self.target == "vlc":
            self.now_title = None
            self._np_state, self._np_playing = "", False
        if self.target != "cast":
            return player.stop
        self._interrupted_playback = None
        history.clear_interrupted(self.places.key)
        history.clear_current(self.places.key)
        targets, handle = config.CFG.get("targets", []), getattr(player, "handle", None)
        tv = dict(targets[index]) if 0 <= index < len(targets) else {}

        def job():
            if self.where() != where and hasattr(player, "end_start"):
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
        item = (self._stopped_here() if not self._now_path
                else self._ended_at(self.playback_position()))
        if item is None or unreadable_media(item["path"]):
            return False
        pos = self.places.go_on_from(item["path"], item["pos"], item["writer"])
        log.info("playing %s again from %ss", os.path.basename(item["path"]), pos)
        return self.cast(item["path"], pos, audio=item["audio"], sub=item["sub"],
                         who=whose(item["writer"]))

    def _stopped_here(self):
        """What this VLC stopped at, if whoever watched that may still use it."""
        item = self.places.stopped
        if item is not None and not access.may_use(self.target_index, whose(item["writer"])):
            item = self.places.stopped = None
        return item

    def _on_from_stop(self, st):
        """Play in VLC's own window, after a stop: VLC starts its item where
        that was first opened. It goes on from where it was stopped instead,
        or that place would be saved over."""
        item = self._stopped_here() if self.target == "vlc" else None     # (a TV has none)
        if (self._now_path or item is None or self._is_starting() or st.get("state") != "PLAYING" or not _same_file(st.get("path") or "", item["path"])):
            return
        self.places.stopped = None
        self.places.writer = item["writer"]
        self.places.save()
        at = self.places.go_on_from(item["path"], item["pos"], item["writer"])
        began = st.get("pos") or 0
        if abs(at - began) > 15:
            log.info("played again in VLC itself: going on from %ss, not %ss", at, began)
            self._awaiting = [at, None, at < began]
            vlc, path, now = self.active, item["path"], self._until_something_else()
            self._run(lambda: seek_opened(vlc, path, at, now), lambda _: None)

    def _until_something_else(self):
        """-> whether nothing else was started and no other screen picked
        since. For work that waits its turn, meant for what VLC has now."""
        generation, where = self._launch_generation, self.where()
        return lambda: self._launch_generation == generation and self.where() == where

    def _ended_at(self, pos):
        return {"path": self._now_path, "pos": pos, "writer": self.places.writer,
                "audio": self._audio, "sub": self._sub}

    def transport(self, fn):
        """Run a transport action off-thread, then poll to refresh state."""
        if self._observer_blocked():
            return
        self._network_recovery = None
        self._fallback_disallowed = True
        self._pause_opened = None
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
            to = max(0, at + (30 if fn == self.forward else -30))
            if self._awaiting is not None or self._skips_later():    # not even there yet: it's on its way to this
                back = bool(self._awaiting) and len(self._awaiting) > 2 and self._awaiting[2]
                self._awaiting = [to, None, back] if to or back else None
            if self._now_path:
                self.places.moved_by_hand(self._now_path, to)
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
            self._press(fn, to)
            return
        if fn == self.playpause and self._play_parked(fn):
            return
        self._press(fn)

    def _skips_later(self):
        """Whether a skip or a jump has to wait: a TV ignores it until it plays."""
        return bool(self._now_path) and self._is_starting() and self._supports("seek")

    def _press(self, fn, to=None):
        """``to``: the place that ``fn``, a skip or a jump, goes to. While the
        item is still starting that's kept until it plays; the last one
        counts. A live stream can't skip, so it's started again from there,
        at once: only the player knows it's one before the TV says so."""
        where, player = self.where(), self.active      # (not for a screen picked since)
        later = to is not None and self._skips_later()
        if later:
            self._skip_to = (self._playback_request["id"], int(to), computers.ASKED.get())

        def job():
            if self.where() != where:
                return None
            return fn() if not later else _LIVE if getattr(player, "live", False) is True else None

        def done(result):
            if result is _LIVE and self.where() == where and self._now_path and self._skip_to:
                self.now_live = True
                self._skip_now()
            else:
                self.poll_cast()
        self._run(job, done)

    def _skip_now(self):
        """What was asked for while it was starting. -> True when it starts again for that."""
        (request, to, may), self._skip_to = self._skip_to, None
        if request != self._playback_request.get("id"):
            return False                         # that was in something else
        self._awaiting = None
        if may is not None and (self.places.screen or {}).get("type") == computers.KIND and not may(
                self.places.screen.get("addr")):
            log.info("not going to %ss: this screen isn't for whoever asked anymore", to)
            return False
        asked = computers.ASKED.set(may)
        try:
            return self._skip_to_now(to)
        finally:
            computers.ASKED.reset(asked)

    def _skip_to_now(self, to):
        if self.now_live:
            self.jump_to(to)
            return True
        log.info("it plays now: going to %ss, as asked while it was starting", to)
        player, self._awaiting = self.active, [to, None, to < self.playback_position()]
        self._press(lambda: player.seek_to(to))
        return False

    def _play_parked(self, fn):
        """Play, back at a VLC that was paused when left. If it was stopped or
        closed by hand meanwhile, Play would start its item over (see
        _play_again), so look first. -> True when that's being done."""
        parked, vlc, start = self._parked, self.active, self._launch_generation
        if self.target != "vlc" or parked is None or self._now_path:
            return False

        def looked(st):
            if (self._parked is not parked or self.active is not vlc
                    or self._launch_generation != start):
                return                           # something else was asked for here since
            if isinstance(st, dict) and st.get("idle") and not st.get("busy"):
                self._parked, self.places.stopped = None, parked
                if self._play_again():
                    return
            self._press(fn)
        self._run(vlc.status, looked)
        return True

    def on_ended(self, allow_auto_next=True, finished=True):
        """Current item finished. Auto-advance if the target needs us to, else clear."""
        if self._cast_observer():
            return
        old_path, refused = self._now_path, None
        # (What a TV says is the length of a stream is only what it has of it.)
        unknown_duration_live_end = (finished and self.now_live and not self.source_duration()
                                     and not self._user_stopped)
        if not unknown_duration_live_end:
            self.remember()
        nxt = (media.next_file(self._now_path)
               if allow_auto_next and self.auto_next and not self._user_stopped
               and self._now_path and self.active.needs_advance_on_end() else None)
        if nxt:
            log.info("auto-next -> %s", os.path.basename(nxt))
            if self.cast(nxt) is not False:
                if unknown_duration_live_end:
                    history.mark_finished(old_path, self.places.who)
                return
            refused = str(self._message)
        if finished and old_path and not self._user_stopped:
            log.info("finished %s; %s", os.path.basename(old_path),
                     "auto-next is off" if not self.auto_next else
                     "the next one isn't started" if not allow_auto_next else
                     "VLC goes on by itself" if not self.active.needs_advance_on_end() else
                     "no next file")
        history.clear_current(self.places.key)
        if unknown_duration_live_end:
            history.mark_finished(old_path, self.places.who)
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
        if refused:                          # it stays to be read: nothing plays now
            self._message = f"Couldn't go on with {os.path.basename(nxt)}: {refused}"
            self._note_request(secrets.token_hex(8), nxt, 0, False, None, False)
            self._playback_request.update(state="failed", error=refused)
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
        # (Asked for by the engine itself, also after someone's command: what
        # follows from it, like the next episode, isn't that command's anymore.)
        asked = computers.ASKED.set(None)
        try:
            self._run(self.active.status, done)
        finally:
            computers.ASKED.reset(asked)

    def _poll_done(self, st):
        """Take in what the TV or VLC just answered. The order matters: each
        step relies on what the ones before it ruled out."""
        if not isinstance(st, dict) or self._poll_failed(st):
            return
        self._receiver_status_content_id = st.get("content_id")
        self._receiver_status_file = st.get("file")
        gone = time.monotonic() - self._gone_since if self._receiver_unreachable else 0
        self._receiver_unreachable = False
        if self._before_this_start(st):
            return
        self._watch_start(st)
        self._watch_recovery(st)
        if self._cast_observer():
            self._observed(st)
            return
        if self._parked is not None and self.target == "vlc" and not st.get("busy"):
            self._parked["there"] = not st.get("idle")       # or stopped or closed by hand
        if st.get("idle"):
            self._went_idle(st, gone)
            return
        self._receiver_idle = False
        if self._not_our_item(st):
            return
        self._message = None
        if self.target == "cast" and not self._now_path:
            self._readopt(st)
        if self.target == "cast" and not self._now_path:
            self.recover_cast_item(st)
        self.now_live = st.get("live", False)
        self._on_from_stop(st)
        self._follow_item(st)
        paused_now = self._np_state == "PLAYING" and st.get("state") == "PAUSED"
        self._take_position(st)
        if self._recover_stream(st):
            return
        if self._np_state == "PLAYING":
            self._saw_playing = True
            self._confirm_start(st)
            if self._skip_to and not self._is_starting() and self._skip_now():
                return
        if self._reattach():
            return
        if self._np_state == "PAUSED" and self._saved_pos is None:
            self._saved_pos = self._reported_position()      # (paused since before a restart)
        skipped = (self._np_state == "PAUSED" and self._saved_pos is not None
                   and abs(self._reported_position() - self._saved_pos) > 3)      # (while paused)
        if paused_now or skipped or (self._np_playing and time.time() - self._last_save > 12):
            self.remember()              # periodic save so a crash loses little
        self._changed()

    def _poll_failed(self, st):
        """No answer from the TV. -> True when there's nothing more to take in."""
        if st.get("unheard") and not self._casting:
            # VLC on another computer: it may have stopped (asleep, say) right
            # after it last said where it was, so that's the place that counts.
            if self._told_pos is not None:
                self._np_pos = self._told_pos
            if not st.get("busy"):
                return False                 # gone for good
            if not self._receiver_unreachable:
                self._gone_since, self._receiver_unreachable = time.monotonic(), True
                self._changed()
            return True
        if self.target == "airplay" and st.get("error") and not st.get("busy"):
            if self._playback_request:
                self._playback_request.update(state="failed", error=st["error"])
            self._message = st["error"]
            self._status(st["error"])
            self._changed()
            return True
        if self.target == "cast" and st.get("error") and self._casting:
            # Between two sessions (a seek restarts a converted stream) the TV
            # may not answer. That's our doing, not the network's or the
            # format's; a TV that is really gone fails the start or a later poll.
            log.info("Cast status unavailable while starting: ignored")
            return True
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
                                          "where": self.where(),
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
            return True
        return False

    def _before_this_start(self, st):
        """Whether the TV still shows what it had before the item being started."""
        request = self._playback_request or {}
        if (not self._casting and self.target == "cast" and st.get("state") == "PLAYING"
                and (request.get("state") == "starting"
                     or request.get("error_code") == "confirmation_timeout")
                and st.get("content_id")
                and callable(getattr(type(self.active), "sender_matches_content", None))
                and self.active.sender_matches_content(st["content_id"]) is False):
            # A fresh poll may still describe a different receiver session.
            return True
        if (not self._casting and self.target == "cast" and request.get("state") == "starting"
                and st.get("content_id") and st["content_id"] == self._replaced_content
                and not self._is_our_stream(st["content_id"])):
            return True              # still what played before this start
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
                return True
        return False

    def _watch_start(self, st):
        """While an item starts: is the TV waiting for it, or buffering it?"""
        request = self._playback_request or {}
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

    def _watch_recovery(self, st):
        """After the TV was away: is it stuck buffering what we sent it?"""
        recovery = self._network_recovery
        if recovery:
            if (st.get("idle") or st.get("content_id") != recovery["content_id"]
                    or self._now_path != recovery["path"]
                    or self.where() != recovery["where"]
                    or self._poll_generation != recovery["generation"]
                    or st.get("state") != "BUFFERING"):
                log.info("Cast network recovery cancelled: receiver state=%s, same content=%s, idle=%s",
                         st.get("state") or "unknown",
                         st.get("content_id") == recovery["content_id"], bool(st.get("idle")))
                self._network_recovery = None
            elif recovery["buffering_since"] is None:
                recovery["buffering_since"] = time.monotonic()
                log.info("Cast network recovery waiting for buffering to settle")

    def _observed(self, st):
        """What a TV plays that a server, not we, control."""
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

    def _went_idle(self, st, gone):
        """Nothing plays. ``gone``: how long the TV was away before this."""
        self._unknown_stream_logged = False   # the next unknown stream is a new one
        # our process still starting, or mid-launch -> transient, keep state
        if self._casting or st.get("busy"):
            self._receiver_idle = False
            return
        self._receiver_idle = True
        if self._saw_playing:
            self._stopped_playing(st, gone)
            return
        if self.target == "vlc" and self._now_path and self.playback_position():
            # Only seen paused, since the server restarted: Play goes on from there.
            self.places.stopped = self._ended_at(self.playback_position())
            self.places.save()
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
                self._interrupted_playback = history.capture_interrupted(self.places.key)
            history.clear_current(self.places.key)
        self._changed()

    def _stopped_playing(self, st, gone):
        """What we played is over: at its end, or cut short?"""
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

    def _not_our_item(self, st):
        """Whether what plays isn't what we follow: VLC as it was left, a start
        under way, or another sender's."""
        if self._still_parked(st):
            return True
        if self.target == "cast" and self._casting:
            # The stream this start replaces, or the new one: they can't be told
            # apart yet. Taken for ours, the old one made the new one look like
            # another sender's (a desktop polls while a start is under way).
            return True
        if (self.target == "vlc" and self._casting and st.get("path")
                and not _same_file(st["path"], self._now_path)):
            return True                  # what VLC had until this start: it didn't move on to it
        if self.target == "cast":
            theirs = self._other_sender(st)
            if theirs:
                self._show_other_sender(st)
            if theirs is not False:
                return True
        return False

    def _follow_item(self, st):
        """Which file plays: VLC goes through a list by itself."""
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

    def _take_position(self, st):
        self._np_pos = self._told_pos = st.get("pos", 0)
        self._np_dur = st.get("dur", 0)
        self._np_state = st.get("state", "")
        self._np_playing = self._np_state in ("PLAYING", "")
        self._paused_at = (None if self._np_state != "PAUSED" else
                           time.monotonic() if self._paused_at is None else self._paused_at)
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

    def _recover_stream(self, st):
        """Send the stream again when the TV doesn't get on with it after
        having been away. -> True when it was sent."""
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
                return True
            log.info("Cast network recovery cancelled: receiver position predates last confirmed position")
        return False

    def _confirm_start(self, st):
        """The item that was starting plays."""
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
                history.clear_interrupted(self.places.key)

    def _reattach(self):
        """-> True when an item found playing at start was sent again."""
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
            self._interrupted_playback = history.capture_interrupted(self.places.key, replace=True)
            self._interruption_checked = True
            self.cast(self._now_path, resume, _picked_up=True)
            return True
        return False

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
        history.clear_interrupted(self.places.key)
        self._changed()
        return {"ok": True}

    def resume_interrupted(self, checkpoint_id, target_index):
        """Validate a user-confirmed checkpoint on the playback owner thread."""
        if not self._valid_interrupted_choice(checkpoint_id, target_index):
            return {"ok": False, "error": "Interrupted playback is no longer available"}
        entry = self._interrupted_playback
        if not web_path_ok(entry["path"]):
            return {"ok": False, "error": "Interrupted media is missing or outside configured sources"}
        if not self.cast(entry["path"], entry["pos"], who=profiles.resolve(history.whose(entry))):
            return {"ok": False, "error": self._message or "Could not resume playback"}
        return self._playback_accepted()
