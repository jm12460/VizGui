"""The server's screens: an engine for each TV, and one for its own VLC.

Different people can watch different things at once, so nothing that plays on
one screen depends on the others. Each has its own place, its own next episode,
its own recovery after a restart, and its own worker: a TV that doesn't answer
holds up nobody else.

Each person (profiles.py) has a screen picked, the same one on all their phones
and computers, and can control whatever plays there. Picking another one
doesn't touch what a TV plays, and it's still followed. VLC here is paused when
the one it plays for goes somewhere else.

Starting something on a screen that someone else is watching on is refused,
with what they're watching, until it's asked for as a take-over. Their place is
saved, and they're told and can go on on another screen.

An engine is made when its screen is first picked, and at a start for each TV
that was playing. Only those that have something to follow are asked what they
play. Everything here runs on the engines' owner thread (server.py).
"""
import contextvars
import os
import time

from . import access, computers, config, history, profiles
from .chromecast import same_tv
from .engine import ELSEWHERE, Common, Engine
from .helpers import display, same_file
from .history import FIRST
from .paths import log
from .places import Places, screen_key, screen_of, whose


class ScreenEngine(Engine):
    """An engine that stays on its screen; picking another one is up to
    ``Screens``, and what it needs from the others it gets there."""

    def __init__(self, screens, **options):
        self.screens = screens
        self.asked = float("-inf")       # when it was last polled by the server's timer
        self._left_at = None             # the start that was still being sent when it was left,
        self._left_by = None             # and by whom
        self._hid = False                # whether what VLC was paused at wasn't shown even then
        self._heard = False              # whether it ever said what it plays
        self._giving = None              # what goes on on another screen: see give_up,
        self._gave = None                # and what did last: (path, the engine it went to)
        super().__init__(common=screens.common, places=screens.places.beside(), **options)

    def pick(self, i, who=FIRST):
        return self.screens.pick(i, who)

    def _played_since(self, writer):
        return self.places.turns.get(whose(writer), 0)

    def where(self):
        """Always on the same one: its number changes with the list, when a
        screen before it is removed."""
        return self.places.key

    def on_ended(self, allow_auto_next=True, finished=True):
        who = self.places.who

        def may(_device=None):
            return self.target_index >= 0 and access.may_use(self.target_index, who)     # (-1: removed)
        asked = computers.ASKED.set(may)         # also once the next one is ready to be opened
        try:
            super().on_ended(allow_auto_next and may(), finished)
        finally:
            computers.ASKED.reset(asked)

    @property
    def in_use(self):
        """Something plays here, starts, or waits to be played on."""
        return bool(self._now_path or self._casting or self._parked)

    def leave(self, who):
        """``who`` picked another screen. A TV plays on (someone may be
        watching it), also when it's only just starting; VLC here is paused,
        unless it plays, or is about to go on, for someone else."""
        self.remember()
        if self._handoff is not None and self._handoff["who"] == who:
            self._handoff = None
        if (self._now_path and self.places.who != who
                or self._moving is not None and self._moving["who"] != who):
            return
        self._still_playing = ""
        if self.target != "vlc":
            return
        launching, starting = self._casting, self._cancel_start()
        self._moving = None
        if launching:
            self._left_at, self._left_by = self._launch_generation, who
        elif self._left_by == who:               # (else what someone else left still opens)
            self._left_at = None
        self._leave_vlc(starting, launching)
        self._let_go()
        self._started_by = ()
        if self._parked is not None:             # not shown again unless it's played by hand
            self._hid, self._parked["hidden"] = self._parked["hidden"], True

    def removed(self):
        """Its target was taken off the list: nothing starts there anymore.
        What plays, plays to its end."""
        self._moving = None
        launching, handle = self._casting, getattr(self.active, "handle", None)
        if not self._cancel_start() or not self._now_path:
            return
        if launching:
            self._left_at, self._left_by = self._launch_generation, None
        else:
            self._abandon(self.active, self.target, self.tv, handle)
        self.remember()
        self._let_go()

    def come_back(self, i, who):
        """It's picked again."""
        parked, self.target_index = self._parked, i
        if who == self._left_by:                 # (what someone else left is still paused once
            self._left_at = None                 # it's open)
        if self.target == "cast":
            self.use_tv(config.CFG["targets"][i])
        if parked is not None and whose(parked["writer"]) == who:   # (else it stays hidden)
            parked["hidden"] = self._hid
            self._back_to_parked()
        self._changed()
        self.poll_cast()

    def _left_launching(self, launch):
        return launch.generation == self._left_at == self._launch_generation

    def _poll_done(self, st):
        self._heard = self._heard or isinstance(st, dict) and not (st.get("error") or st.get("unheard"))
        super()._poll_done(st)

    # ── for whoever asks ───────────────────────────────────────────────────

    def _remote(self, who):
        """VLC has the remote of the TV that ``who`` had before it. That TV's
        own engine asks and tells it: VLC needn't wait for its answer."""
        return self if self.target == "cast" else self.screens.tv_of(who) or self

    def _stops_when_left(self):
        return self.target != "cast" and super()._stops_when_left()

    def _targets_changed(self, previous):
        self.screens.targets_updated(previous)

    def _in_the_way(self, who):
        """What someone else has here, or on this same TV by another way."""
        found = self._here_for(who)
        for engine in [] if found else self.screens.by_another_way(self):
            theirs = engine._here_for(who)
            found = found or theirs and {**theirs, "i": self.target_index, "also": self._other_ways()}
        return found

    def _make_room(self, target):
        found = [engine.give_way() for engine in self.screens.by_another_way(self)]
        return [job for job in found if callable(job)]

    def give_way(self):
        """Something starts on this TV by another way (Cast, and now AirPlay):
        it replaces what plays here. -> what stops this, off-thread."""
        self._moving = None
        if not self._now_path and not self._is_starting():
            return None
        log.info("%s gets something else by another way: stopping this first", self.active_target_name())
        if self._casting:                        # not even there yet: ended once it is
            self._left_at, self._left_by = self._launch_generation, None
        job = self._stopping()
        self._let_go()
        self._changed()
        return job

    def _here_for(self, who):
        """Just after a restart it isn't known yet what a TV plays, but it is
        what it played before, and for whom."""
        found, moving = super()._in_the_way(who), self._moving
        if not found and moving is not None and moving["who"] != who and profiles.known(moving["who"]):
            return self._theirs(moving["who"], moving["path"], moving["title"], "LOADING",
                                moving["pos"], moving["dur"])
        noted = None if found or self._heard or self._now_path else history.current(self.places.key)
        them = history.whose(noted) if noted else who
        if them == who or not profiles.known(them):
            return found
        place = history.place(noted["path"], them) or {}
        return self._theirs(them, noted["path"], noted.get("title"), "PLAYING",
                            place.get("pos", 0), place.get("dur", 0))

    def _theirs(self, who, path, title, state, pos, dur):
        title = title or os.path.basename(path)
        return {"i": self.target_index, "also": self._other_ways(), "who": who, "path": path, "title": title,
                "name": display(title), "state": state, "pos": pos, "dur": dur, "paused_s": 0,
                "protected": profiles.person(who)["no_takeover"]}

    def _refused_there(self, i, who, p):
        there = self.screens.on(i) or self.screens._start(i)
        return (self._cant_open(p) or there._in_use(who, p, there._in_the_way(who))
                or there._not_ready(there.target))

    def web_do(self, kind, p):
        answer = super().web_do(kind, p)
        if kind == "profile_remove" and isinstance(answer, dict) and answer.get("ok"):
            self.screens.forget(p.get("id"))
        return answer

    def _playing_for(self, who, sure=True):
        found = {}
        for engine in [*self.screens.engines, self]:
            found.update(Engine._playing_for(engine, who, sure))
        return found

    # ── what's continued from another screen ───────────────────────────────

    def _has_by_now(self, path, index, p=None):
        """The engine that ``path`` was left on, at ``index``; or the one it
        went on with from there, when that was already asked for: an offer in
        another window may be from before. None: that's a screen they (``p``)
        don't get to."""
        first = there = self.screens.on(index)
        for _ in self.screens.engines:
            if (there is None or there._giving or there._now_path and same_file(there._now_path, path)
                    or not there._gave or not same_file(there._gave[0], path)):
                break
            there = there._gave[1]
        has = there is not None and there._now_path and same_file(there._now_path, path)
        if has and there is not first and not there._shows(profiles.resolve((p or {}).get("who")), access.sure(p)):
            return None
        return there if has else first

    def _place_left(self, path, resume, move_from, who=FIRST, p=None):
        there = self.screens.on(move_from) if type(move_from) is int and move_from >= 0 else None
        if (there is not None and there._gave and same_file(there._gave[0], path) and not there._giving
                and not (there._now_path and same_file(there._now_path, path))):
            return self.saved_place(path, who, access.sure(p)) or resume     # (it went on since the offer)
        return super()._place_left(path, resume, move_from, who, p)

    def _left_playing(self, path, index, p=None):
        there = self._has_by_now(path, index, p)
        if there is not None and there._giving and same_file(there._giving["left"]["path"], path):
            return there._giving["left"]         # being stopped for this already
        if (there is None or there is self or there.target == "vlc" or not there._now_path
                or not same_file(there._now_path, path)):
            return None
        return there._as_left(there.tv)

    def _move_here(self, path, resume, move_from, by=(), who=None, p=None):
        there = self._has_by_now(path, move_from, p)
        if (self._now_path and same_file(self._now_path, path) and (there is self or
                there is not None and (not there._now_path or there._user_stopped)
                and self.places.who == (who or FIRST))):
            # Pressed just as someone else picked the screen it came from, or
            # pressed twice: it would start again from the place it had when
            # it was offered.
            log.info("continue here: it already plays here")
            if self._np_state == "PAUSED":
                self.transport(self.playpause)
            return True
        if there is not None and there.places.who != (who or FIRST):
            return False                         # someone else watches it there by now
        return super()._move_here(path, resume, move_from, by, who, p)

    def take_left(self, p, reply):
        there = self._has_by_now(p.get("path"), p.get("index"), p)
        if there is not None and there.places.who != profiles.resolve(p.get("who")):
            return reply({"ok": True})
        super().take_left(p, reply)

    def _stop_left(self, left, resume, then, to=None):
        left["engine"].give_up(left, resume, then, to)

    def give_up(self, left, resume, then, to=None):
        """What plays here goes on on another screen: see Engine._stop_left.
        Asked for on several, while this one is still being stopped, it goes on
        on the last of them. Each is told as whoever asked for it."""
        asked_by, go_on = contextvars.copy_context(), then

        def then(*said):
            return asked_by.run(go_on, *said)
        self._gave = (left["path"], to) if to is not None else None
        if self._giving is not None and self._giving["left"] is left:
            before, self._giving["then"] = self._giving["then"], then
            return before(None, ELSEWHERE)
        self._giving = giving = {"left": left, "then": then}

        def given(pos, error):
            self._giving = None
            if pos and not error and self._launch_generation == start and self._now_path:
                # So that it isn't saved over with what was seen before.
                self._np_pos = max(0, int(pos) - (self._resume_base if self.now_live else 0))
            giving["then"](pos, error)
        asked = self.target == "cast" and self._saw_playing and not self._is_starting()
        at, start = self.playback_position() or resume, self._launch_generation
        self._cancel_start()
        stop = self._stopping()
        if asked:                                # the TV says how far it has got by now
            super()._stop_left(left, at, given)
        else:
            log.info("continuing %s on another screen: stopping it on %s", left["title"],
                     self._name_of(left))
            self._run(stop or (lambda: None), lambda _: given(at, ""))
        self.poll_cast()

    def _vlc_left(self, index):
        vlc = self.screens.on(index)
        if vlc is None or vlc is self or vlc._parked is not None or not vlc._now_path:
            return vlc and vlc._parked
        return vlc._ended_at(vlc.playback_position())        # played on there by hand

    def _arrive(self, p):
        player, vlc = self._player_id(p), self.screens.vlc
        if (vlc is None or vlc is self or not vlc._now_path or player not in vlc._started_by
                or not access.may_use(vlc.target_index, profiles.resolve(p.get("who")),
                                      p.get("sure") is not False)):
            return super()._arrive(p)
        answer = Engine._arrive(vlc, p)          # played on there by hand
        if "last" in answer:
            answer["last"]["there"] = False      # it isn't the screen that's picked
        return answer

    def _drop_interrupted(self, who, path=None):
        for engine in self.screens.engines:
            Engine._drop_interrupted(engine, who, path)

    def screens_playing(self):
        """One that was removed plays to its end: whose it was isn't known
        anymore, so only that something plays."""
        return [engine._on_screen() if engine.target_index >= 0
                else {"i": -1, "state": engine._np_state}
                for engine in self.screens.engines if engine._now_path]


class Screens:
    GONE_S, GONE_POLL_S = 120, 30        # a TV that isn't picked and has been gone for this
                                         # long (switched off?) is only asked this often
    LOST_S = 30 * 60                     # one that was playing before a restart, and doesn't
                                         # answer, is waited for this long

    def __init__(self, new_engine, managed=None, clock=time.monotonic):
        """``new_engine(screens)`` -> a ScreenEngine with a worker of its own.
        ``managed()``: the targets the server can play on."""
        self.common, self.places = Common(), Places()
        self._new, self._clock = new_engine, clock
        self._managed = managed or (lambda: list(range(len(config.CFG.get("targets", [])))))
        self.nowhere = None              # the engine of those with no screen at all
        self._tvs = {}                   # person -> the engine of the TV they had last
        self._lost_until = 0             # see LOST_S
        self._engines = {}               # screen -> its engine
        self._indexes = []               # the targets the server can play on
        self._picked = {}                # person -> the engine of the screen they picked
        self._seen = {}                  # person -> when one of their devices last asked

    @property
    def engines(self):
        return list(self._engines.values())

    @property
    def vlc(self):
        """The engine of the VLC on this computer, if it has been used."""
        return next((e for e in self.engines if e.target == "vlc" and e.active is e.targets.get("vlc")), None)

    def on(self, i):
        """The engine of target ``i``, or None when it hasn't got one."""
        targets = config.CFG.get("targets", [])
        if type(i) is not int or not 0 <= i < len(targets):
            return None
        return self._engines.get(screen_key(screen_of(targets[i])))

    def by_another_way(self, engine):
        """The engines of the same TV as ``engine``'s (AirPlay beside Cast)."""
        return [e for e in map(self.on, engine._other_ways()) if e is not None]

    def _start(self, i):
        engine = self._new(self)
        self._engines[screen_key(screen_of(config.CFG["targets"][i]))] = engine
        engine.set_target_index(i)               # and what does it play?
        if engine.target != "cast":
            engine.use_tv({})                    # (see ScreenEngine._remote)
        return engine

    def _no_screen(self):
        """There isn't a target the server can play on: an engine without one."""
        if self.nowhere is None:
            self.nowhere = self._new(self)
            self.nowhere.use_tv({})
        return self.nowhere

    def tv_of(self, who):
        """The engine of the TV whose remote ``who`` has while VLC is picked:
        the one they had before, else the first."""
        engine = self._tvs.get(who)
        if engine is not None and engine.target_index >= 0:
            return engine
        targets = config.CFG.get("targets", [])
        i = next((i for i in self._indexes if targets[i].get("type") == "cast"), None)
        if i is None:
            return None
        self._tvs[who] = self.on(i) or self._start(i)
        return self._tvs[who]

    def of(self, who=FIRST):
        """The engine of the screen that ``who`` picked. Someone who hasn't
        yet is where the first person is, if that screen is for them too. One
        that isn't anymore is left."""
        self._seen[who] = self._clock()
        engine = self._picked.get(who)
        if engine is None and not self._indexes:
            engine = self._picked[who] = self._no_screen()
        elif engine is None:
            i = self._last_on(self._open_to(who) or self._indexes, who)
            engine = self._picked[who] = self.on(i) or self._start(i)
            engine.places.picked(who)
        elif not access.may_use(engine.target_index, who) and self._open_to(who):
            engine = self._go(engine, self._last_on(self._open_to(who), who), who)
        return engine

    def _open_to(self, who):
        """The targets that are for ``who`` (access.py)."""
        return [i for i in self._indexes if access.may_use(i, who)]

    def _last_on(self, indexes, who):
        return self.places.last_on(config.CFG.get("targets", []), indexes, who)

    def forget(self, who):
        """They were removed."""
        for kept in (self._picked, self._seen, self._tvs, self.common.taken):
            kept.pop(who, None)

    def start(self, indexes):
        """The server starts, with these targets: on the screen that was
        picked last, and on every other one where something was playing. VLC
        may have played on, too."""
        self._indexes, targets = indexes, config.CFG.get("targets", [])
        self._lost_until = self._clock() + self.LOST_S
        self.of()
        for i in indexes:
            if self.on(i) is None and (
                    history.was_playing(screen_key(screen_of(targets[i])))
                    or targets[i].get("type") in ("vlc", "pc") and self.places.has_played_on(targets[i])):
                self._start(i)

    def pick(self, i, who=FIRST):
        """``who`` picked target ``i``. -> its engine (the one they have if
        there's no such target)."""
        left = self.of(who)
        if type(i) is not int or not 0 <= i < len(config.CFG.get("targets", [])):
            return left
        return self._go(left, i, who)

    def _go(self, left, i, who):
        engine = self.on(i)
        if engine is left:
            engine.set_target_index(i)
            return engine
        left.leave(who)
        if left.target == "cast" and left.target_index >= 0:
            self._tvs[who] = left
        if left._now_path and left.places.who == who:
            self.places.has_played(who)          # that plays since VLC was left (_back_to_parked)
        if engine is None:
            engine = self._start(i)
        else:
            log.info("target -> %s (%s)", engine.target, config.CFG["targets"][i].get("name"))
            engine.come_back(i, who)
        self._picked[who] = engine
        engine.places.picked(who)
        return engine

    def targets_updated(self, previous, managed=None):
        """The list of targets was changed from ``previous``; the server can
        play on those in ``managed``. Every screen keeps what it plays."""
        managed, targets = self._managed() if managed is None else managed, config.CFG.get("targets", [])
        self._indexes, went = managed, {}        # engine -> where its TV is by now
        for key, engine in list(self._engines.items()):
            i = next((n for n, t in enumerate(targets) if screen_key(screen_of(t)) == key), -1)
            before = (previous[engine.target_index]
                      if 0 <= engine.target_index < len(previous) else None)
            engine.target_index = i
            if i < 0:
                engine.removed()
                if before is not None and before.get("type") == "cast":
                    went[engine] = next((n for n, t in enumerate(targets) if t.get("type") == "cast"
                                         and same_tv(t, before)), None)
            if i >= 0 and targets[i] != before:  # paired again, or renamed
                if engine.target == "cast":
                    engine.use_tv(targets[i])
                elif engine.target == "airplay":
                    engine.active.configure(targets[i])
        for who, engine in list(self._picked.items()):
            if engine.target_index in managed:
                continue
            if not managed:
                engine.leave(who)
                self._picked[who] = self._no_screen()
            elif went.get(engine) in managed:
                self._go(engine, went[engine], who)
            else:
                self._go(engine, (self._open_to(who) or managed)[0], who)

    def is_back(self, device):
        """The app on that computer is connected again: its VLC may have played on."""
        for engine in self.engines:
            if engine.target == "vlc" and getattr(engine.active, "device", None) == device:
                engine.poll_cast()

    # ── the server's timers ────────────────────────────────────────────────

    LOOKED_AT_S = 30         # a screen is looked at if its person's devices asked this recently

    def _looked_at(self):
        """The engines someone may be looking at, whether or not they play."""
        since = self._clock() - self.LOOKED_AT_S
        return {engine for who, engine in self._picked.items()
                if who == FIRST or self._seen.get(who, 0) >= since}

    def tick(self):
        for engine in self.engines:
            engine.tick()

    def poll(self):
        """Ask each screen in use what it plays."""
        now, looked_at = self._clock(), self._looked_at()
        for key, engine in list(self._engines.items()):
            if engine not in looked_at:
                if not engine.in_use:
                    if engine.target_index < 0 and engine not in self._picked.values():
                        engine.shutdown()        # its target was removed, and it's done
                        del self._engines[key]
                        continue
                    if (engine._heard or now > self._lost_until
                            or now - engine.asked < self.GONE_POLL_S):
                        continue
                elif (engine._receiver_unreachable and now - engine._gone_since > self.GONE_S
                        and now - engine.asked < self.GONE_POLL_S):
                    continue
            engine.asked = now
            engine.poll_cast(routine=True)

    def poll_tv(self):
        since = self._clock() - self.LOOKED_AT_S
        for engine in {self._picked[who]._remote(who) for who in list(self._picked)
                       if who == FIRST or self._seen.get(who, 0) >= since}:
            engine.poll_tv()

    def shutdown(self):
        for engine in self.engines:
            engine.shutdown()
