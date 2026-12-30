"""Whose place in a file counts.

Several players can have the same file: the TV it plays on, the server's VLC
paused when it was continued elsewhere, "VLC on this PC" of another computer.
Each of them knows a place, and says so when it's paused, closed, resumed or
only looked at. The saved place (history.py) must be the newest one, not the
one that was mentioned last.

So every start gets a name, its *writer*: "server:<run>:<n>" for what this
engine plays, "player:<id>:<n>" for another computer's VLC. A file belongs to
the writer that last started it, or since took it further. Only that one may
move its place back.

Everyone has a place of their own in a file (profiles.py), so a writer's name
also says who started it, unless that's the first person: "server:<run>:<n>:<who>".
Whoever's place it is goes along wherever that name goes: into a paused VLC, a
TV that plays on, the next episode, a restart.

The server has an engine for each screen (screens.py). What's known about the
files is the same for all of them, in one ``Book``; each has its own writer.

A player that was paused doesn't notice when the server restarts, so this is
kept in ``playback_state.json`` beside the history, with the screen that was
picked last. An engine that doesn't own playback keeps its own in memory only.
"""
import json
import os
import secrets

from . import history, profiles
from .helpers import shared
from .history import FIRST
from .paths import log

FILE = "playback_state.json"
MAX = 200                  # files and players remembered


def _key(path, who=FIRST):
    key = os.path.normcase(os.path.normpath(path))
    return key if who == FIRST else f"{who}:{key}"


def name(kind, player, start, who=FIRST):
    """The writer's name for one start."""
    return f"{kind}:{player}:{start}" + ("" if who == FIRST else f":{who}")


def whose(writer):
    """The person a writer's place is for."""
    parts = writer.split(":")
    return parts[3] if len(parts) == 4 and parts[0] in ("server", "player") else FIRST


def put(d, key, value):
    """d[key] = value as the newest entry, with the oldest ones dropped."""
    d.pop(key, None)
    d[key] = value
    while len(d) > MAX:
        d.pop(next(iter(d)))


def screen_of(target):
    return {"type": target.get("type", "cast"), "addr": target.get("addr") or ""}


def screen_key(screen):
    """A target's name in the files kept for each screen."""
    return "{type} {addr}".format(**screen) if screen else ""


class Book:
    """What's known about everyone's places, whichever screen it's from."""
    def __init__(self, keep):
        self.keep = keep
        self.turn, self.turns = 0, {}    # counts what starts to play here: all of it, each person's
        self.owners = {}                 # file (and whose place in it) -> its writer
        self.reached = {}                # writer -> the last place it told
        self.starts = {}                 # other players: (last start's number, file)
        self.played_for = {}             # computer -> last file played here for it
        self.last_who = {}               # screen -> whom something was last started for there
        self.stopped = {}                # what each VLC stopped at (see Engine._play_again):
                                         # "", the one here, or the screen of another computer
        self.writers = {}                # screen -> the writer of what plays there
        self.picked = {}                 # person -> {type, addr} of the screen they picked last


class Places:
    """The book as one engine uses it: for what it plays, on the screen it's on."""
    turn = shared("_book", "turn")
    turns = shared("_book", "turns")
    owners = shared("_book", "owners")
    reached = shared("_book", "reached")
    starts = shared("_book", "starts")
    played_for = shared("_book", "played_for")
    last_who = shared("_book", "last_who")

    def __init__(self, keep=True, book=None):
        self._run = secrets.token_hex(4)
        self._moves = book is None       # from screen to screen, or it's one of several
        self._book = book or Book(keep)
        self.screen = None               # {type, addr} of the target it's on
        self._writer = name("server", self._run, 0)
        if keep and book is None:
            self._load()

    def beside(self):
        """The same book, for the engine of another screen."""
        return Places(book=self._book)

    @property
    def key(self):
        return screen_key(self.screen)

    @property
    def stopped(self):
        """What the VLC this engine is on stopped at: never another one's."""
        return self._book.stopped.get(self._stopped_key())

    @stopped.setter
    def stopped(self, item):
        self._book.stopped.pop(self._stopped_key(), None)
        if item is not None:
            put(self._book.stopped, self._stopped_key(), item)

    def _stopped_key(self):
        return self.key if (self.screen or {}).get("type") == "pc" else ""

    @property
    def writer(self):
        """The writer of what this engine plays now."""
        return self._writer

    @writer.setter
    def writer(self, writer):
        self._writer = writer
        if self.screen:
            put(self._book.writers, self.key, writer)

    # ── on disk ────────────────────────────────────────────────────────────

    @staticmethod
    def _file():
        return os.path.join(os.path.dirname(history.CURRENT_PATH), FILE)

    def _load(self):
        try:
            with open(self._file(), encoding="utf-8") as f:
                kept = json.load(f)
            texts = {name: {k: v for k, v in kept[name].items() if isinstance(v, str)}
                     for name in ("owners", "played_for")}
            reached = {k: v for k, v in kept["reached"].items() if type(v) is int}
            starts = {k: (n, path) for k, (n, path) in kept["starts"].items()
                      if (n is None or type(n) is int) and isinstance(path, str)}
            writer, screen, stopped = kept["writer"], kept["screen"], {}
            for key, item in {**(kept.get("stopped_on") or {}), "": kept["stopped"]}.items():
                if item is None:
                    continue
                if not (isinstance(item["path"], str) and type(item["pos"]) is int):
                    raise ValueError("stopped")
                stopped[key] = {k: item[k] for k in ("path", "pos", "writer", "audio", "sub")}
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            log.warning("places: %s can't be used, starting without it (%s)", self._file(),
                        type(exc).__name__)
            return
        for part in ("last_who", "writers"):     # (not there in older files)
            found = kept.get(part)
            setattr(self._book, part, {k: v for k, v in found.items() if isinstance(v, str)}
                    if isinstance(found, dict) else {})
        self.owners, self.played_for = texts["owners"], texts["played_for"]
        self.reached, self.starts = reached, starts
        self._book.stopped = stopped
        picked = kept.get("picked")              # ("screen" is the first person's, as before 0.11)
        for who, where in {**(picked if isinstance(picked, dict) else {}), FIRST: screen}.items():
            if isinstance(where, dict) and isinstance(where.get("type"), str):
                self._book.picked[who] = {"type": where["type"], "addr": str(where.get("addr") or "")}
        self.screen = self._book.picked.get(FIRST)
        # What a VLC here still plays from before is the same playback, not a new one.
        self.writer = writer if isinstance(writer, str) else self.writer

    def save(self):
        book = self._book
        if not book.keep:
            return
        stopped = {key: {k: item[k] for k in ("path", "pos", "writer", "audio", "sub")}
                   for key, item in book.stopped.items()}
        try:
            history.write_json(self._file(), {
                "writer": book.writers.get(screen_key(book.picked.get(FIRST)), self.writer),
                "writers": book.writers, "screen": book.picked.get(FIRST), "picked": book.picked,
                "owners": self.owners, "reached": self.reached,
                "starts": self.starts, "played_for": self.played_for, "last_who": self.last_who,
                "stopped": stopped.pop("", None), "stopped_on": stopped})
        except OSError as exc:
            log.warning("places: couldn't save %s (%s)", self._file(), exc)

    # ── whose place counts ─────────────────────────────────────────────────

    @property
    def who(self):
        """Whose playback this engine's is."""
        return whose(self.writer)

    def is_for(self, who):
        """It turns out that what this engine found playing is ``who``'s."""
        if who != self.who:
            self.writer = name("server", self._run, 0, who)
            self._note_who()
            self.save()

    def owner(self, path, who=None):
        return self.owners.get(_key(path, self.who if who is None else who))

    def is_elsewhere(self, path):
        """The place that counts is what a computer, or another screen of this
        server's, has got to, also if that one plays something else by now."""
        return self.owner(path) not in (None, self.writer)

    def claim(self, path, writer):
        """``writer`` starts this file: from now on its place counts."""
        who = whose(writer)
        changed = self.owner(path, who) != writer
        put(self.owners, _key(path, who), writer)
        if changed:
            self.save()

    def new_turn(self, path, computers=(), who=None):
        """This engine starts ``path``, for these computers and this person
        (the one it played for until now, when it isn't said)."""
        self.turn += 1
        self.writer = name("server", self._run, self.turn, self.who if who is None else who)
        self.has_played(self.who)
        self._note_who()
        for player in computers:
            put(self.played_for, player, path)
        self.claim(path, self.writer)

    def has_played(self, who):
        self.turns[who] = self.turns.get(who, 0) + 1

    def has_played_on(self, target):
        """Whether this server ever had something playing on ``target``."""
        return screen_key(screen_of(target)) in self._book.writers

    def moved_by_hand(self, path, pos):
        """Someone skips or jumps to ``pos`` in what this engine has: that's
        the place that counts, also if it was watched further elsewhere."""
        if self.owner(path) not in (None, self.writer):
            self.new_turn(path)
        put(self.reached, self.writer, int(pos))    # it didn't play on to there

    def new_start(self, key, path, session):
        """Another player's report: does it say it has started something? (Its
        starts are numbered; older versions only say which file they play.)"""
        last = self.starts.get(key)
        new = last is None or (path != last[1] if session is None else session > (last[0] or 0))
        put(self.starts, key, (session, path) if new else last)
        return new

    def record(self, path, pos, dur, title, writer=None):
        """Save a place, unless it's an old one. Only the file's owner may
        move it back. Anyone may take it further, and then becomes the owner,
        but only by playing on: a player that's still paused where it was
        (or was moved to by hand) only repeats itself. -> saved?"""
        writer = writer or self.writer
        who = whose(writer)
        if not profiles.known(who):
            return False                     # removed while it played
        before = self.reached.get(writer, -1)
        put(self.reached, writer, int(pos))
        if self.owner(path, who) not in (None, writer):
            newest = history.place(path, who)
            if pos <= before + 3 or (newest is not None and pos < newest["pos"]):
                return False
        self.claim(path, writer)
        history.record(path, pos, dur, title, who=who)
        return True

    def moved_on(self, path, pos, writer=None):
        """The newest place of ``path`` if it was watched elsewhere since a
        player here was paused at ``pos``, or None."""
        writer = writer or self.writer
        newest = history.place(path, whose(writer))
        if (self.owner(path, whose(writer)) in (None, writer) or newest is None
                or newest["finished"] or abs(newest["pos"] - pos) <= 3):
            return None
        return newest["pos"]

    def go_on_from(self, path, pos, writer):
        """Where a player that stopped at ``pos`` plays ``path`` again: at the
        newest place if it was watched elsewhere since, at the start if it was
        watched to its end there."""
        newest = history.place(path, whose(writer))
        if newest is None or self.owner(path, whose(writer)) in (None, writer):
            return pos
        return 0 if newest["finished"] else newest["pos"]

    # ── the watch history is the user's to clear ───────────────────────────

    def forget(self, path, who=FIRST):
        """Keep no trace of a file taken out of someone's history."""
        key = _key(path)
        self.owners.pop(_key(path, who), None)
        self._drop_stopped(lambda item: whose(str(item["writer"])) == who and _key(item["path"]) == key)
        self.starts = {k: (n, "" if _key(p) == key else p) for k, (n, p) in self.starts.items()}
        self.played_for = {k: p for k, p in self.played_for.items() if _key(p) != key}
        self.save()

    def _drop_stopped(self, which):
        self._book.stopped = {k: item for k, item in self._book.stopped.items() if not which(item)}

    def clear(self, who=FIRST):
        self.owners = {k: w for k, w in self.owners.items() if whose(w) != who}
        if not profiles.known(who):
            self._book.picked.pop(who, None)
        self.played_for = {}
        self._drop_stopped(lambda item: whose(str(item["writer"])) == who)
        self.starts = {k: (n, "") for k, (n, _) in self.starts.items()}
        self.save()

    # ── the screen it plays on ─────────────────────────────────────────────

    def _note_who(self):
        if self.screen:
            put(self.last_who, self.key, self.who)

    def is_on(self, target):
        return screen_of(target) == self.screen

    def on(self, target):
        """This engine is on ``target`` now. What it finds playing on another
        screen isn't its last start, unless it knows better (Engine._readopt),
        but it's for whoever something was last started for there."""
        if self.is_on(target):
            return
        fresh = name("server", self._run, 0, profiles.resolve(
            self.last_who.get(screen_key(screen_of(target)))))
        if self._moves:
            self._book.writers.pop(self.key, None)
            self.screen = self._book.picked[FIRST] = screen_of(target)
            self.writer = fresh
        else:                                    # it stays there: also after a restart
            self.screen = screen_of(target)
            self.writer = self._book.writers.get(self.key, fresh)
        self.save()

    def picked(self, who=FIRST):
        """``who`` picked the screen this engine is on: also after a restart."""
        if self._book.picked.get(who) != self.screen:
            self._book.picked[who] = self.screen
            self.save()

    def last_on(self, targets, indexes, who=FIRST):
        """Of ``indexes``, the target that ``who`` picked last, else the one
        the first person did, else the first."""
        for where in (self._book.picked.get(who), self._book.picked.get(FIRST)):
            for i in indexes:
                if screen_of(targets[i]) == where:
                    return i
        return indexes[0]
