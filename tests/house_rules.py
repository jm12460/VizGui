"""What must hold in the simulated house (virtual_house.py), whatever people do.

    by itself      nothing starts unless a person asked for it, the episode
                   before it really ended, or a lost stream is picked up again
    after stop     Stop stays stopped
    wrong screen   it plays on the screen that was picked
    wrong place    it starts where it should, and "Continue here" where the
                   other screen had got to
    both           "Continue here" doesn't leave the other screen playing
    unwatched      a VLC that's left for another screen doesn't play on
    went back      a saved place only goes back when a person went back
    place lost     the saved place is where it was watched to
    shown          every window shows what its screen really does, by name
    no answer      play, stop, next and auto-next do happen
    crash          nothing fails inside VizGui

Everyone has places of their own (profiles.py). What plays counts for whoever
picked it, also after Next or a jump by someone else, so all of this is held
against that person's history, and nobody else's may change.

The server follows every TV something was started on, whichever screen is picked.
The desktop app on Windows follows only the one that's picked.

Accepted on purpose, so not reported: a TV left for another screen plays on,
and is only stopped by "Continue here"; a TV stopped with its own remote in
the last 30 seconds counts as an end; places under 20 seconds aren't kept.

An expectation is dropped as soon as someone does something else or the
network or server fails, since either may change what should happen.
"""
import collections
import logging
import sys
import traceback

from vizgui import history
from vizgui.paths import log as app_log

NEAR_END = 30
CALM_S = 20                # nothing pressed or broken for this long: everything should agree


class Rules(logging.Handler):
    def __init__(self, house):
        super().__init__(logging.WARNING)
        self.house = house
        self.asks = []                                   # what people asked to play
        self.touched = (None, -1e9)                      # the player last used by hand, and when
        self.stops = {}                                  # screen -> when a person stopped it
        self.puts = collections.defaultdict(list)        # (whose, path) -> where a person put it
        self.peak = {}                                   # (whose, path) -> (saved place, since when)
        self.whose, self.decided = {}, {}                # screen -> who picked what it plays, when
        self.started_for = collections.defaultdict(set)  # (whose, path) really played for them
        self.truth = {}                                  # path -> (place, when, screen, whose)
        self.reach = {}                                  # (screen, path) -> (furthest, when)
        self.plays = collections.defaultdict(list)       # screen -> (when, path)
        self.hands = set()                               # VLCs played by hand while left
        self.server_screen = house.tvs["192.0.2.1"]      # the last one picked for the server
        self.unknown = set()                             # TVs with something on them that's forgotten
        self.picker, self._previous = None, -1e9
        app_log.addHandler(self)

    now = property(lambda self: self.house.clock.now)

    def broken(self, rule, text):
        self.house.log(f"!!! {rule}: {text}")
        self.house.broken.append((rule, text))

    def emit(self, record):
        if sys.exc_info()[0] is not None:                 # logged from an "except"
            where = traceback.extract_tb(sys.exc_info()[2])[-1]
            self.broken("crash", f"{record.getMessage()} {sys.exc_info()[0].__name__} "
                                 f"at {where.name}:{where.lineno}")

    def later(self, seconds, check):
        """Check after ``seconds``, unless something else happens first."""
        happened = self.house.happened

        def due():
            if self.house.happened == happened:
                check()
        self.house.clock.at(seconds, due)

    # ── what people did ────────────────────────────────────────────────────

    def _screen_of(self, computer):
        """The screen a button there is meant for; None if it's not sure:
        someone else has just picked another one for the server."""
        if computer.on_own_vlc:
            return computer.vlc
        if computer is self.picker or computer.screen is self.server_screen:
            return self.server_screen
        return None

    def _put(self, screen, path, pos, who=None):
        """A person put it at ``pos``. Whose is only sure when they picked it:
        else it's whoever's it is there, or is about to be."""
        whose = {who} if who else {self._meant_for(screen, self.asks), self.whose.get(screen)} - {None}
        for one in whose or self.house.people:
            self.puts[one, path].append((self.now, pos))

    def _meant_for(self, screen, asks):
        """Whoever picked something for this screen last. (One that's not sure
        was for some screen of the server's, or its own computer's.)"""
        since = self.decided.get(screen, -1e9)
        found = [a["who"] for a in asks if a["who"] and a["when"] > since
                 and self.now - a["when"] < 120 and (a["screen"] is screen or a["screen"] is None and (
                     a["by"].vlc is screen or all(c.vlc is not screen for c in self.house.computers)))]
        return found[-1] if found else self.whose.get(screen)

    def watcher(self, screen):
        return self.whose.get(screen, history.FIRST)

    def kept(self, screen, path):
        """What's saved in ``path`` for whoever watches on ``screen``."""
        return history.load(self.watcher(screen)).get(path) or {}

    def _ask(self, screen, paths, pos=None, slack=6, source=None, where=(), by=None, put=True):
        who = by.person if by else None                  # (Next and the like: whoever's it is)
        self.asks.append(dict(when=self.now, screen=screen, paths=paths, pos=pos,
                              slack=slack, source=source, where=where, who=who, by=by))
        del self.asks[:-30]
        self.hands.discard(screen)
        self.unknown.discard(screen)
        for other in self.house.tvs.values() if self.house.on_windows else ():
            if screen in self.house.tvs.values() and other is not screen and other.path:
                self.unknown.add(other)                  # one Cast stream at a time: it ends there
                self.truth.pop(other.path, None)
        for path in paths:
            self.truth.pop(path, None)
            if put:
                self._put(screen, path, min([pos or 0, *where]) - slack, who)

    def _expect_play(self, screen, path, computer=None):
        asked = self.now
        if not getattr(screen, "reachable", True) or (computer and not computer.client.online):
            return
        self.later(45 if screen in self.house.tvs.values() else 20, lambda: any(
            when >= asked and played == path for when, played in self.plays[screen]
        ) or self.broken("no answer", f"{screen.name} never played {self.house.label(path)}"))

    def picked(self, computer, target):
        for ask in self.asks:
            if self.now - ask["when"] < 5:
                ask["screen"] = None                     # may well be meant for this one
        was = computer.vlc if computer.on_own_vlc else None
        touched = self.touched                           # by hand, just before: VizGui can't know yet
        if target < 3 and computer.client.online and self.house.server is not None:
            before, self.picker = self.server_screen, computer
            self.server_screen = (self.house.server_vlc if target == 2
                                  else list(self.house.tvs.values())[target])
            if before is self.house.server_vlc and self.server_screen is not before:
                was = was or before
        if was is not None and was.state == "PLAYING" and (was, True) != (touched[0], self.now - touched[1] < 5):
            self.later(12, lambda: was.state == "PLAYING" and self.broken(
                "unwatched", f"{was.name} plays on after another screen was picked"))

    def asked_play(self, computer, path, over):
        saved = history.load(computer.person).get(path) or {}
        pos = 0 if over or saved.get("finished") or saved.get("pos", 0) <= 30 else saved["pos"]
        screen = self._screen_of(computer)
        live = [s.pos for s in self.house.screens if s.path == path]    # or where it is by now
        self._ask(screen, {path}, pos, slack=25 if pos else 1, where=[] if over else live,
                  by=computer)
        if screen is not None:
            self._expect_play(screen, path, computer)

    def pressed(self, computer, button):
        screen = self._screen_of(computer)
        shown = (computer.status.get("now") or {}).get("path")
        if button == "stop":
            if screen is None or not getattr(screen, "reachable", True) or not computer.client.online:
                return
            self.stops[screen] = self.now
            self.later(15, lambda: screen.state == "PLAYING" and screen.path == shown and self.broken(
                "no answer", f"{screen.name} still plays {self.house.label(shown)} after Stop"))
        elif button in ("next", "prev"):
            # Pressed again before the first press shows: any that way is right.
            just = any(a["screen"] is screen and self.now - a["when"] < 15 for a in self.asks)
            if screen is not None and (screen.path != shown or just):
                shown = None                             # this window is behind: it may be any
            files = next((f for f in self.house.order if shown in f), self.house.files)
            i = files.index(shown) if shown else 0
            wanted = files[i + 1:] if button == "next" else files[:i]
            sure = shown and screen is not None
            self._ask(screen, set(wanted if sure else files), 0 if sure else None, slack=1)
            calm = self.now - max(self.house.disturbed, self._previous) > 5
            if screen is not None and shown and wanted and calm and screen.path == shown:
                self._expect_play(screen, wanted[0] if button == "next" else wanted[-1], computer)
        elif button == "playpause":
            # VLC plays a stopped item again; a paused one that was watched
            # on elsewhere goes on from there.
            if screen is None or screen in self.hands:       # (used by hand: VizGui wasn't following)
                return self._ask(screen, set(self.house.files))
            last = screen.last or (None, 0, "")
            for path in {shown, last[0]} - {None, ""}:
                self._ask(screen, {path}, None, put=False)
                if path != screen.path and path == last[0]:      # stopped: on from there, unless watched
                    over = last[2] == "end" or self.kept(screen, path).get("finished")
                    self._put(screen, path, 0 if over else last[1] - 6)
        elif button in ("rewind", "forward") and screen is not None and (shown or screen.path):
            # (a paused VLC can be rewound while the window shows nothing)
            self.moved(computer, shown or screen.path, screen.pos + (30 if button == "forward" else -30))

    def moved(self, computer, path, pos):
        """Rewind, forward or a jump. A converted stream starts again there."""
        screen = self._screen_of(computer)
        ready = screen is not None and screen.path == path and screen.state in ("PLAYING", "PAUSED")
        self._ask(screen, {path}, max(0, pos) if ready else None, slack=12)
        if ready:                                # also if they've got further on another screen
            self._put(screen, path, screen.pos)

    def continued(self, computer, offer):
        path, screen = offer["path"], self._screen_of(computer)
        targets = [*self.house.tvs.values(), self.house.server_vlc, computer.vlc]
        source = targets[offer["from"]] if offer["from"] is not None else None
        last = source.last if source is not None else None
        if source is not None and source.path != path:
            source = None
        # Out of reach, only the place it was last seen at is known.
        real = source is not None and getattr(source, "reachable", True)
        if source is not None and not real:
            self.unknown.add(source)                     # taken from it: no next episode there
        where = [source.pos] if source is not None else []
        # Paused, someone may have moved it since: then it's as the banner says.
        # So it is when someone else starts something at the same moment.
        busy = any(self.now - a["when"] < 5 for a in self.asks)
        where += [offer["pos"]] if not real or busy or source.state != "PLAYING" else []
        where += [last[1]] if last is not None and last[0] == path else []
        if any(s.path == path and s not in (screen, source) for s in self.house.screens):
            where += [(history.load(who).get(path) or {}).get("pos", 0)      # someone else is further
                      for who in self.house.people]
        self._ask(screen, {path}, where[0], slack=15 if real else 25, source=source, where=where[1:],
                  by=computer)
        if screen is None or not computer.client.online:
            return
        self._expect_play(screen, path)
        if real and source is not screen and source not in self.hands:     # (played on by hand)
            self.later(20, lambda: source.state == "PLAYING" and source.path == path and self.broken(
                "both", f"{self.house.label(path)} plays on on {source.name} after Continue here"))

    def by_hand(self, screen, what):
        self.touched = (screen, self.now)
        if screen not in self.house.tvs.values() and not self._followed(screen):
            self.hands.add(screen)
        # (The TV's own remote doesn't call off something else already on its way.)
        coming = any(a["screen"] is screen and self.now - a["when"] < 15
                     and screen.path not in a["paths"] for a in self.asks)
        if what == "play":                               # VLC: from where it was first opened
            self._ask(screen, {screen.last[0]}, None)
        if what in ("stop", "close") and not coming:
            self.stops[screen] = self.now
        if what == "foreign":
            self.truth.pop(screen.path, None)

    def failed(self, screen):
        """A start didn't get to it, so what it still plays isn't followed."""
        if screen.path:
            self.unknown.add(screen)
            self.truth.pop(screen.path, None)

    def restarted(self):
        # The screen it was on, it's on again. A TV the app left playing for that is forgotten.
        self.unknown.update(tv for tv in self.house.tvs.values() if self.house.on_windows
                            and tv.path and tv is not self.server_screen)
        self.picker = None

    # ── what the screens did ───────────────────────────────────────────────

    def started(self, screen, path, pos):
        """Judged when it has lasted: one that's replaced at once was on its
        way already, and no one minds."""
        start = (self.now, path)
        self.plays[screen].append(start)
        self.truth.pop(path, None)
        last, asks = screen.last or (None, 0, "", -1e9), list(self.asks)
        stopped, disturbed = self.stops.get(screen, -1e9), self.house.disturbed
        # For whoever picked something here last, up to what asked for this.
        # Next, a jump and the next episode by itself go on for the same person.
        follows = (last[0] in self.house.files and self.house.next_file(last[0]) == path
                   and pos == 0)
        mine = max((i for i, a in enumerate(asks) if path in a["paths"] and self.now - a["when"] < 120
                    and (a["screen"] is screen or a["screen"] is None and not (
                        follows and last[2] == "end"))), default=-1)
        if mine >= 0:
            self.whose[screen] = self._meant_for(screen, asks[:mine + 1]) or history.FIRST
            self.decided[screen] = asks[mine]["when"]
        self.started_for[self.watcher(screen), path].add(screen)
        if follows:
            self._put(screen, path, 0)                   # auto-next
        self.house.clock.at(3, lambda: screen.path == path and self.plays[screen][-1] is start
                            and self._judge(screen, path, pos, start[0], last, asks, stopped, disturbed))

    def _judge(self, screen, path, pos, now, last, asks, stopped, disturbed):
        house = self.house
        asks = [a for a in asks if path in a["paths"] and now - a["when"] < 120]
        here = [a for a in asks if a["screen"] in (None, screen)]
        if last[0] == path and abs(pos - last[1]) <= 45 and now - max(disturbed, last[3]) < 180 \
                and stopped < last[3]:
            return                                       # the same stream, opened again
        if last[0] in house.files and house.next_file(last[0]) == path and now - last[3] < 90 and (
                last[2] == "end" or last[1] >= house.lengths[last[0]] - NEAR_END) and pos == 0:
            if stopped > last[3] and not here:
                self.broken("after stop", f"{house.label(path)} started on {screen.name} after Stop")
            return                                       # auto-next
        if here:
            ask = here[-1]
            if stopped > ask["when"] and now - stopped > 1:
                return self.broken("after stop", f"{house.label(path)} started on {screen.name} "
                                                 f"{now - stopped:.0f}s after Stop")
            if ask["pos"] is not None:
                source = ask["source"]
                where = [ask["pos"], *ask["where"]]
                if source is not None and source.last and source.last[0] == path:
                    where.append(source.last[1])
                if not any(abs(pos - w) <= ask["slack"] for w in where):
                    self.broken("wrong place", f"{house.label(path)} started at {pos:.0f} on "
                                f"{screen.name}, not at {' or '.join(f'{w:.0f}' for w in where)}")
            return
        if asks:
            return self.broken("wrong screen", f"{house.label(path)} started on {screen.name}, "
                                               f"asked for on {asks[-1]['screen'].name}")
        how = f"after {last[2]} of {house.label(last[0])} at {last[1]:.0f}" if last[0] else "from nothing"
        self.broken("by itself", f"{house.label(path)} started on {screen.name} {how}")

    def ended(self, screen, path):
        """Really ended. The next one is due if VizGui was following it."""
        house, nxt = self.house, self.house.next_file(path) if path in self.house.files else None
        if any(c.vlc is screen and not c.client.online for c in house.computers):
            return                                       # it can't be asked what's next
        if self.now - screen.since < 10:
            return                                       # it began at its very end
        if (nxt and house.server and house.server.engine.auto_next and self._followed(screen)
                and self.now - max(house.acted, house.disturbed) > 10):
            self._expect_play(screen, nxt)

    def _followed(self, screen):
        """VizGui is meant to follow this screen: it's one that's picked, or a
        TV that a server had something play on."""
        house = self.house
        if getattr(screen, "foreign", False):
            return False
        if any(c.vlc is screen for c in house.computers):
            return next(c for c in house.computers if c.vlc is screen).on_own_vlc
        if house.server is None or screen in self.unknown:
            return False
        return self.server_screen is screen or (
            not house.on_windows and screen in house.tvs.values() and bool(self.plays[screen]))

    def saved(self, path, before, after, who=history.FIRST):
        if (before != after and len(self.house.people) > 1 and not self.started_for[who, path]
                and not any(path in a["paths"] and who == (a["who"] or self.whose.get(a["screen"], who))
                            for a in self.asks)):            # (asked for, but it never began)
            self.broken("someone else's", f"{self.house.label(path)} is in {who}'s history, "
                                          "who never played it")
        old, new = (before or {}).get("pos", 0), (after or {}).get("pos", 0)
        if new < old - 10:
            since = self.peak.get((who, path), (0, -1e9))[1]
            if not any(when >= since - 60 and pos <= new + 15 for when, pos in self.puts[who, path]):
                self.broken("went back", f"the place in {self.house.label(path)} went from "
                                         f"{old} back to {new}")
        if new >= old or new < old - 10:
            self.peak[who, path] = (new, self.now)

    # ── everything together, once a second ─────────────────────────────────

    def watch(self):
        house = self.house
        playing = collections.Counter(s.path for s in house.screens if s.state == "PLAYING")
        for s in house.screens:
            if s.state == "PLAYING":
                self.reach[s, s.path] = (s.pos, self.now)
            if playing[s.path] > 1:
                self.truth.pop(s.path, None)             # two viewers: either place is fine
            if s.state == "PLAYING" and (self.now - s.since <= 30 or not getattr(s, "reachable", True)):
                self.truth.pop(s.path, None)
            if (s.state == "PLAYING" and playing[s.path] == 1 and self._followed(s) and s not in self.hands
                    and getattr(s, "reachable", True)
                    and self.now - s.since > 30 and self._last_asked(s.path) > 30):
                self.truth[s.path] = (s.pos, self.now, s, self.watcher(s))
        if self.now - max(house.acted, house.disturbed) < CALM_S or house.server is None:
            return
        for path, (pos, when, screen, who) in list(self.truth.items()):
            if self.now - when > 400:
                del self.truth[path]
                continue
            if not getattr(screen, "reachable", True) or any(
                    c.vlc is screen and not c.client.online for c in house.computers):
                continue
            if screen.path == path and screen.state == "PAUSED":
                continue                                 # saved when it plays on, or stops
            kept = (history.load(who).get(path) or {}).get("pos", 0)
            began = next((at for at, p in reversed(self.plays[screen]) if p == path), 0)
            further = any(p == path and other is not screen and at > began and to > kept - 30
                          for (other, p), (to, at) in self.reach.items()) or any(
                              at > began and to > kept - 30
                              for at, to in self.puts[who, path])
            if (pos > 50 and abs(kept - pos) > 25 and not (kept > pos and further)
                    and not self._length_reached(path, kept)):
                self.broken("place lost", f"{house.label(path)} was watched to {pos:.0f} on "
                                          f"{screen.name}, but {kept} is saved")
                del self.truth[path]
        for c in house.computers:
            self._shown(c)

    def _last_asked(self, path):
        return self.now - max((a["when"] for a in self.asks if path in a["paths"]), default=-1e9)

    def _length_reached(self, path, kept):
        return kept >= self.house.lengths[path] - NEAR_END

    def _shown(self, c):
        s = c.screen
        if not c.link.connected or s is None or not c.client.online or getattr(s, "foreign", False):
            return
        if self.now - s.since < CALM_S or (s.last and self.now - s.last[3] < CALM_S) \
                or not getattr(s, "reachable", True) or s in self.hands or s in self.unknown:
            return
        if s is not c.vlc and s is not self.server_screen:
            return self.broken("shown", f"{c.name} shows {s.name}, but {self.server_screen.name} "
                                        "was picked")
        now, house = c.status.get("now") or {}, self.house
        shown = f"{c.name} shows {house.label(now.get('path'))} {now.get('state') or 'idle'} at {now.get('pos')}"
        if s.state == "PLAYING":
            if now.get("path") != s.path or now.get("state") != "PLAYING" or abs(now["pos"] - s.pos) > 7:
                self.broken("shown", f"{shown}, but {s.name} plays {house.label(s.path)} at {s.pos:.0f}")
        elif s.path is None and now.get("state") in ("PLAYING", "PAUSED"):
            self.broken("shown", f"{shown}, but {s.name} is idle")
        if s.path and now.get("path") == s.path and not c.window.hasMedia:
            self.broken("shown", f"{shown}, but without its title: \"Nothing playing\", and Stop is off")
