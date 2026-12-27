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

A player that was paused doesn't notice when the server restarts, so this is
kept in ``playback_state.json`` beside the history, with the screen this engine
is on. An engine that doesn't own playback keeps its own in memory only.
"""
import json
import os
import secrets

from . import history
from .paths import log

FILE = "playback_state.json"
MAX = 200                  # files and players remembered


def _key(path):
    return os.path.normcase(os.path.normpath(path))


def _set(d, key, value):
    """d[key] = value as the newest entry, with the oldest ones dropped."""
    d.pop(key, None)
    d[key] = value
    while len(d) > MAX:
        d.pop(next(iter(d)))


class Places:
    def __init__(self, keep=True):
        self._keep = keep
        self._run, self._turn = secrets.token_hex(4), 0
        self.writer = f"server:{self._run}:0"    # what this engine plays now
        self.owners = {}                 # file -> its writer
        self.reached = {}                # writer -> the last place it told
        self.starts = {}                 # other players: (last start's number, file)
        self.played_for = {}             # computer -> last file played here for it
        self.screen = None               # {type, addr} of the target it's on
        self.stopped = None              # what VLC here stopped at (see Engine._play_again)
        if keep:
            self._load()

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
            writer, screen, stopped = kept["writer"], kept["screen"], kept["stopped"]
            if stopped is not None and not (isinstance(stopped["path"], str)
                                            and type(stopped["pos"]) is int):
                raise ValueError("stopped")
            if stopped is not None:
                stopped = {k: stopped[k] for k in ("path", "pos", "writer", "audio", "sub")}
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            log.warning("places: %s can't be used, starting without it (%s)", self._file(),
                        type(exc).__name__)
            return
        self.owners, self.played_for = texts["owners"], texts["played_for"]
        self.reached, self.starts = reached, starts
        self.screen, self.stopped = screen if isinstance(screen, dict) else None, stopped
        # What a VLC here still plays from before is the same playback, not a new one.
        self.writer = writer if isinstance(writer, str) else self.writer

    def save(self):
        if not self._keep:
            return
        try:
            history.write_json(self._file(), {
                "writer": self.writer, "owners": self.owners, "reached": self.reached,
                "starts": self.starts, "played_for": self.played_for, "screen": self.screen,
                "stopped": self.stopped and {
                    k: self.stopped[k] for k in ("path", "pos", "writer", "audio", "sub")}})
        except OSError as exc:
            log.warning("places: couldn't save %s (%s)", self._file(), exc)

    # ── whose place counts ─────────────────────────────────────────────────

    def owner(self, path):
        return self.owners.get(_key(path))

    def claim(self, path, writer):
        """``writer`` starts this file: from now on its place counts."""
        changed = self.owner(path) != writer
        _set(self.owners, _key(path), writer)
        if changed:
            self.save()

    def new_turn(self, path, computers=()):
        """This engine starts ``path``, for these computers."""
        self._turn += 1
        self.writer = f"server:{self._run}:{self._turn}"
        for player in computers:
            _set(self.played_for, player, path)
        self.claim(path, self.writer)

    def moved_by_hand(self, path, pos):
        """Someone skips or jumps to ``pos`` in what this engine has: that's
        the place that counts, also if it was watched further elsewhere."""
        if self.owner(path) not in (None, self.writer):
            self.new_turn(path)
        _set(self.reached, self.writer, int(pos))    # it didn't play on to there

    def new_start(self, key, path, session):
        """Another player's report: does it say it has started something? (Its
        starts are numbered; older versions only say which file they play.)"""
        last = self.starts.get(key)
        new = last is None or (path != last[1] if session is None else session > (last[0] or 0))
        _set(self.starts, key, (session, path) if new else last)
        return new

    def record(self, path, pos, dur, title, writer=None):
        """Save a place, unless it's an old one. Only the file's owner may
        move it back. Anyone may take it further, and then becomes the owner,
        but only by playing on: a player that's still paused where it was
        (or was moved to by hand) only repeats itself. -> saved?"""
        writer = writer or self.writer
        before = self.reached.get(writer, -1)
        _set(self.reached, writer, int(pos))
        if self.owner(path) not in (None, writer):
            newest = history.place(path)
            if pos <= before + 3 or (newest is not None and pos < newest["pos"]):
                return False
        self.claim(path, writer)
        history.record(path, pos, dur, title)
        return True

    def moved_on(self, path, pos, writer=None):
        """The newest place of ``path`` if it was watched elsewhere since a
        player here was paused at ``pos``, or None."""
        newest = history.place(path)
        if (self.owner(path) in (None, writer or self.writer) or newest is None
                or newest["finished"] or abs(newest["pos"] - pos) <= 3):
            return None
        return newest["pos"]

    def go_on_from(self, path, pos, writer):
        """Where a player that stopped at ``pos`` plays ``path`` again: at the
        newest place if it was watched elsewhere since, at the start if it was
        watched to its end there."""
        newest = history.place(path)
        if newest is None or self.owner(path) in (None, writer):
            return pos
        return 0 if newest["finished"] else newest["pos"]

    # ── the watch history is the user's to clear ───────────────────────────

    def forget(self, path):
        """Keep no trace of a file taken out of the history."""
        key = _key(path)
        self.owners.pop(key, None)
        if self.stopped and _key(self.stopped["path"]) == key:
            self.stopped = None
        self.starts = {k: (n, "" if _key(p) == key else p) for k, (n, p) in self.starts.items()}
        self.played_for = {k: p for k, p in self.played_for.items() if _key(p) != key}
        self.save()

    def clear(self):
        self.owners, self.played_for, self.stopped = {}, {}, None
        self.starts = {k: (n, "") for k, (n, _) in self.starts.items()}
        self.save()

    # ── the screen it plays on ─────────────────────────────────────────────

    @staticmethod
    def _screen(target):
        return {"type": target.get("type", "cast"), "addr": target.get("addr") or ""}

    def is_on(self, target):
        return self._screen(target) == self.screen

    def on(self, target):
        """This engine is on ``target`` now. What it finds playing on another
        screen isn't its last start, unless it knows better (Engine._readopt)."""
        screen = self._screen(target)
        if screen != self.screen:
            self.screen, self.writer = screen, f"server:{self._run}:0"
            self.save()

    def last_on(self, targets, indexes):
        """Of ``indexes``, the target it was on last, else the first."""
        return next((i for i in indexes if self._screen(targets[i]) == self.screen), indexes[0])
