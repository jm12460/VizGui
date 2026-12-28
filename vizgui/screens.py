"""The server's screens: an engine for each TV, and one for its own VLC.

Different people can watch different things at once, so nothing that plays on
one screen depends on the others. Each has its own place, its own next episode,
its own recovery after a restart, and its own worker: a TV that doesn't answer
holds up nobody else.

One of them is the current one: what was picked last by a phone or computer
that doesn't say which screen it means. Picking another one doesn't touch what
a TV plays, and it's still followed. VLC here is paused, as the one who sat at
it has gone somewhere else.

An engine is made when its screen is first picked, and at a start for each TV
that was playing. Only those that have something to follow are asked what they
play. Everything here runs on the engines' owner thread (server.py).
"""
import time

from . import config, history
from .engine import Common, Engine
from .helpers import same_file
from .paths import log
from .places import Places, screen_key, screen_of


class ScreenEngine(Engine):
    """An engine that stays on its screen; picking another one is up to
    ``Screens``, and what it needs from the others it gets there."""

    def __init__(self, screens, **options):
        self.screens = screens
        self.asked = float("-inf")       # when it was last polled by the server's timer
        self._left_at = None             # the start that was still being sent when it was left
        self._hid = False                # whether what VLC was paused at wasn't shown even then
        super().__init__(common=screens.common, places=screens.places.beside(), **options)

    def pick(self, i):
        return self.screens.pick(i)

    @property
    def in_use(self):
        """Something plays here, starts, or waits to be played on."""
        return bool(self._now_path or self._casting or self._parked)

    def leave(self):
        """Another screen was picked. A TV plays on (someone may be watching
        it), also when it's only just starting; VLC here is paused."""
        self._still_playing, self._handoff = "", None
        if self.target != "vlc":
            self.remember()
            return
        launching, starting = self._casting, self._cancel_start()
        self._moving = None
        self.remember()
        self._left_at = self._launch_generation if launching else None
        self._leave_vlc(starting, launching)
        self._let_go()
        self._started_by = ()
        if self._parked is not None:             # not shown again unless it's played by hand
            self._hid, self._parked["hidden"] = self._parked["hidden"], True

    def come_back(self, i, tv):
        """It's picked again. ``tv``: the one whose remote works meanwhile."""
        target = config.CFG["targets"][i]
        self.target_index, self._left_at = i, None
        self.use_tv(target if self.target == "cast" else tv)
        if self._parked is not None:
            self._parked["hidden"] = self._hid
        self._back_to_parked()
        self._changed()
        self.poll_cast()

    def _left_launching(self, launch):
        return launch.generation == self._left_at == self._launch_generation

    # ── what's continued from another screen ───────────────────────────────

    def _left_playing(self, path, index):
        there = self.screens.on(index)
        if (there is None or there is self or there.target == "vlc" or not there._now_path
                or not same_file(there._now_path, path)):
            return None
        return there._as_left(config.CFG["targets"][index])

    def _move_here(self, path, resume, move_from, by=(), who=None):
        if (self.screens.on(move_from) is self and self._now_path
                and same_file(self._now_path, path)):
            # Pressed just as someone else picked the screen it came from: it
            # would start again from the place it had when it was offered.
            log.info("continue here: it already plays here")
            if self._np_state == "PAUSED":
                self.transport(self.playpause)
            return True
        return super()._move_here(path, resume, move_from, by, who)

    def _stop_left(self, left, resume, then):
        left["engine"].give_up(left, resume, then)

    def give_up(self, left, resume, then):
        """What plays here goes on on another screen: see Engine._stop_left."""
        asked = self.target == "cast" and self._saw_playing and not self._is_starting()
        at = self.playback_position() or resume
        self._cancel_start()
        stop = self._stopping()
        if asked:                                # the TV says how far it has got by now
            super()._stop_left(left, at, then)
        else:
            log.info("continuing %s on another screen: stopping it on %s", left["title"],
                     self._name_of(left))
            self._run(stop or (lambda: None), lambda _: then(at, ""))
        self.poll_cast()

    def _vlc_left(self):
        vlc = self.screens.vlc
        if vlc is None or vlc is self or vlc._parked is not None or not vlc._now_path:
            return vlc and vlc._parked
        return vlc._ended_at(vlc.playback_position())        # played on there by hand

    def _arrive(self, p):
        player, vlc = self._player_id(p), self.screens.vlc
        if vlc is None or vlc is self or not vlc._now_path or player not in vlc._started_by:
            return super()._arrive(p)
        answer = Engine._arrive(vlc, p)          # played on there by hand
        if "last" in answer:
            answer["last"]["there"] = False      # it isn't the screen that's picked
        return answer

    def _drop_interrupted(self, who, path=None):
        for engine in self.screens.engines:
            Engine._drop_interrupted(engine, who, path)

    def screens_playing(self):
        return [engine._on_screen() for engine in self.screens.engines if engine._now_path]


class Screens:
    GONE_S, GONE_POLL_S = 120, 30        # a TV that isn't picked and has been gone for this
                                         # long (switched off?) is only asked this often

    def __init__(self, new_engine, clock=time.monotonic):
        """``new_engine(screens)`` -> a ScreenEngine with a worker of its own."""
        self.common, self.places = Common(), Places()
        self._new, self._clock = new_engine, clock
        self._engines = {}               # screen -> its engine
        self.current = None

    @property
    def engines(self):
        return list(self._engines.values())

    @property
    def vlc(self):
        """The engine of the VLC on this computer, if it has been used."""
        return next((e for e in self.engines if e.target == "vlc"), None)

    def on(self, i):
        """The engine of target ``i``, or None when it hasn't got one."""
        targets = config.CFG.get("targets", [])
        if type(i) is not int or not 0 <= i < len(targets):
            return None
        return self._engines.get(screen_key(screen_of(targets[i])))

    def _start(self, i):
        engine = self._new(self)
        self._engines[screen_key(screen_of(config.CFG["targets"][i]))] = engine
        if self.current is None:
            self.current = engine
        engine.set_target_index(i)               # and what does it play?
        return engine

    def start(self, indexes):
        """The server starts, with these targets: on the screen that was
        picked last, and on every other one where something was playing."""
        targets = config.CFG.get("targets", [])
        first = self.places.last_on(targets, indexes)
        self._start(first).places.picked()
        for i in indexes:
            if self.on(i) is None and history.was_playing(screen_key(screen_of(targets[i]))):
                self._start(i)

    def pick(self, i):
        """Target ``i`` was picked. -> its engine (the current one if there's
        no such target)."""
        if type(i) is not int or not 0 <= i < len(config.CFG.get("targets", [])):
            return self.current
        left, engine = self.current, self.on(i)
        if engine is left:
            engine.set_target_index(i)
            return engine
        left.leave()
        if left._now_path:
            self.places.turn += 1                # that plays since VLC was left (_back_to_parked)
        if engine is None:
            engine = self._start(i)
            if engine.target != "cast":
                engine.use_tv(left.tv)
        else:
            log.info("target -> %s (%s)", engine.target, config.CFG["targets"][i].get("name"))
            engine.come_back(i, left.tv)
        self.current = engine
        engine.places.picked()
        return engine

    def targets_updated(self, previous, managed):
        """Setup changed the list of targets from ``previous``; the server can
        play on those in ``managed``. Every screen keeps what it plays."""
        targets = config.CFG.get("targets", [])
        for key, engine in list(self._engines.items()):
            i = next((n for n, t in enumerate(targets) if screen_key(screen_of(t)) == key), -1)
            before = (previous[engine.target_index]
                      if 0 <= engine.target_index < len(previous) else None)
            engine.target_index = i
            if i >= 0 and targets[i] != before:  # paired again, or renamed
                if engine.target == "cast":
                    engine.use_tv(targets[i])
                elif engine.target == "airplay":
                    engine.active.configure(targets[i])
        if self.current.target_index not in managed and managed:
            self.pick(managed[0])
        self.current._changed()

    # ── the server's timers ────────────────────────────────────────────────

    def tick(self):
        for engine in self.engines:
            engine.tick()

    def poll(self):
        """Ask each screen in use what it plays."""
        now = self._clock()
        for key, engine in list(self._engines.items()):
            if engine is not self.current:
                if not engine.in_use:
                    if engine.target_index < 0:  # its target was removed, and it's done
                        engine.shutdown()
                        del self._engines[key]
                    continue
                if (engine._receiver_unreachable and now - engine._gone_since > self.GONE_S
                        and now - engine.asked < self.GONE_POLL_S):
                    continue
            engine.asked = now
            engine.poll_cast(routine=True)

    def poll_tv(self):
        self.current.poll_tv()

    def shutdown(self):
        for engine in self.engines:
            engine.shutdown()
