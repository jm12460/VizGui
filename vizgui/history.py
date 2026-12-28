"""Local 'continue watching' history: remember where playback stopped, per file.

Stored in ``history.json`` beside the config (never leaves the machine). Keyed by
absolute path — not by device — so resuming uses whatever target is selected now,
not the one it was last played on. Pure logic (path-injectable) so it's testable.

Everyone has a history of their own (``who``, see profiles.py). The first
person's is ``history.json``, as before there were profiles.
"""
import json
import os
import tempfile
import time
import uuid

from .paths import CONFIG_DIR, log

HISTORY_PATH = os.path.join(CONFIG_DIR, "history.json")
CURRENT_PATH = os.path.join(CONFIG_DIR, "current_playback.json")

FIRST = "main"     # the first person: everything watched before there were others
_FINISHED = 0.92   # watched >= 92% -> treat as finished
DAMAGED = []       # set aside but not yet shown to the user
on_damaged = None  # callable(kept_path), set by the window; any thread
_MIN_POS = 20      # ignore the first few seconds (not worth resuming)


def _path(who=FIRST):
    if who == FIRST:
        return HISTORY_PATH
    if not (isinstance(who, str) and who.isascii() and who.isalnum()):
        raise ValueError("not a profile id")         # it becomes part of a file name
    stem, ext = os.path.splitext(HISTORY_PATH)
    return f"{stem}-{who}{ext}"


def _read(who=FIRST):
    """-> (history, writable). A damaged history file is moved aside (kept,
    never overwritten) and reading starts empty; nothing is guessed back. If
    the file exists but can't be read or moved, ``writable`` is False and
    callers must not save over it."""
    path = _path(who)
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except FileNotFoundError:
        return {}, True
    except OSError as exc:
        log.warning("history: can't read %s (%s); not saving over it", path, exc)
        return {}, False
    try:
        d = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        d = None
    if isinstance(d, dict):
        return d, True
    return {}, _preserve_damaged(path)


def _preserve_damaged(path):
    """Rename a damaged history file to history.json.damaged-<time>[-n]."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for n in range(100):
        kept = f"{path}.damaged-{stamp}" + (f"-{n}" if n else "")
        if os.path.lexists(kept):
            continue
        try:
            os.rename(path, kept)
        except FileNotFoundError:
            return True       # another VizGui process moved it aside first
        except OSError as exc:
            log.warning("history: %s is damaged and couldn't be moved aside (%s); "
                        "not saving over it", path, exc)
            return False
        log.warning("history: %s was damaged; kept it as %s and started a new "
                    "history (earlier resume points are in that file)", path, kept)
        if on_damaged is None:
            DAMAGED.append(kept)             # told when a window opens
        else:
            try:
                on_damaged(kept)
            except Exception:                # e.g. that window is gone
                DAMAGED.append(kept)
        return True
    return False


def take_damaged():
    """Files set aside so far that nobody has been told about yet."""
    out = list(DAMAGED)
    DAMAGED.clear()
    return out


def load(who=FIRST):
    return _read(who)[0]


def write_json(path, data):
    """Atomically replace ``path`` with ``data`` as JSON: a unique temporary
    file in the same folder, flushed to disk, then renamed over the old file.
    A crash or error at any point leaves the previous file intact. Raises."""
    directory = os.path.dirname(path) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + os.path.basename(path) + ".",
                               suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=0)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(directory)


def _fsync_dir(directory):
    """Make the rename itself durable (POSIX; not possible on Windows)."""
    if os.name == "nt":
        return
    try:
        fd = os.open(directory, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def _save(d, who=FIRST):
    try:
        write_json(_path(who), d)
    except (OSError, TypeError, ValueError) as exc:
        log.warning("history: couldn't save %s (%s); the previous file is unchanged",
                    _path(who), exc)


def record(path, pos, dur, title="", now=None, who=FIRST):
    """Remember progress, including finished files, after 20 seconds of playback."""
    if not path:
        return
    key = os.path.abspath(path)
    pos, dur = int(pos or 0), int(dur or 0)
    if dur > 0:
        pos = min(pos, dur)      # a converted stream's clock can run a little past the end
    d, writable = _read(who)
    if not writable:
        return
    finished = dur > 0 and pos >= dur * _FINISHED
    if pos < _MIN_POS:
        d.pop(key, None)
    else:
        d[key] = {"pos": pos, "dur": dur,
                  "title": title or os.path.basename(key),
                  "ts": time.time() if now is None else now,
                  "finished": finished}
    _save(d, who)


def place(path, who=FIRST):
    """The newest recorded {pos, dur, finished} of ``path``, or None."""
    e = load(who).get(os.path.abspath(path or ""))
    if not isinstance(e, dict):
        return None
    return {"pos": int(e.get("pos") or 0), "dur": int(e.get("dur") or 0),
            "finished": bool(e.get("finished"))}


def resume_pos(path, who=FIRST):
    """Seconds to resume `path` from, or 0 if nothing worth resuming."""
    e = load(who).get(os.path.abspath(path or ""))
    return int(e.get("pos", 0)) if e and not e.get("finished") else 0


def recent(limit=24, exists=os.path.isfile, who=FIRST):
    """Most-recent-first list of {path,pos,dur,title,ts} for files that still
    exist. `exists` is injectable for testing."""
    items = [dict(path=k, **v) for k, v in load(who).items() if not v.get("finished")]
    items.sort(key=lambda x: x.get("ts", 0), reverse=True)
    return [x for x in items if exists(x["path"])][:limit]


def watch_recent(limit=24, exists=os.path.isfile, who=FIRST):
    """Recent unfinished and finished files, newest first."""
    items = [dict(path=k, **v) for k, v in load(who).items()]
    items.sort(key=lambda x: x.get("ts", 0), reverse=True)
    return [x for x in items if exists(x["path"])][:limit]


def mark_finished(path, who=FIRST):
    """Keep a recorded item after a confirmed end with unknown duration."""
    d, writable = _read(who)
    if not writable:
        return
    entry = d.get(os.path.abspath(path or ""))
    if entry:
        entry["finished"] = True
        _save(d, who)


def forget(path, who=FIRST):
    d, writable = _read(who)
    if writable and d.pop(os.path.abspath(path or ""), None) is not None:
        _save(d, who)


def clear(who=FIRST):
    _, writable = _read(who)       # a damaged file is kept aside first
    if writable:
        _save({}, who)


def delete(who):
    """A person was removed: their history goes too. (Never the first one's.)"""
    if who == FIRST:
        return
    try:
        os.remove(_path(who))
    except FileNotFoundError:
        pass
    except OSError as exc:
        log.warning("history: couldn't delete %s (%s)", _path(who), exc)


# ── notes for each screen: what was cast there, and what was interrupted ────
# {"screens": {screen: entry}} in a file of its own. In a file from before
# 0.11 the entry is the whole file: it counts for a screen without its own.

def _notes(file):
    try:
        with open(file, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    screens = d["screens"] if isinstance(d.get("screens"), dict) else {"": d}
    return {k: v for k, v in screens.items() if isinstance(v, dict) and v.get("path")}


def _note(file, screen):
    """The note for ``screen`` (None: the newest one), or None."""
    notes = _notes(file)
    if screen is None:
        return list(notes.values())[-1] if notes else None
    return notes.get(screen) or notes.get("")


def _put_note(file, screen, entry):
    kept = {k: v for k, v in _notes(file).items() if k not in ("", screen)}
    write_json(file, {"screens": {**kept, screen: entry}})       # private (0600)


def _drop_notes(file, drop):
    notes = _notes(file)
    kept = {k: v for k, v in notes.items() if not drop(k, v)}
    try:
        if not kept:
            os.remove(file)
        elif kept != notes:
            write_json(file, {"screens": kept})
    except OSError:
        pass


def set_current(path, title="", resume_base=0, who=FIRST, screen=""):
    """Persist the source identity for reconnecting the UI to an active Cast."""
    if not path:
        return
    try:
        _put_note(CURRENT_PATH, screen, {"path": os.path.abspath(path), "title": title,
                                         "resume_base": int(resume_base or 0), "who": who})
    except OSError as exc:
        log.warning("history: couldn't save the current cast (%s)", exc)


def current(screen=None):
    """Return the last Cast source identity, if it was persisted."""
    return _note(CURRENT_PATH, screen)


def was_playing(screen):
    """Whether there's a note for this very screen."""
    return screen in _notes(CURRENT_PATH)


def whose(entry):
    """The person a saved playback is for (older versions didn't say)."""
    who = entry.get("who")
    return who if isinstance(who, str) and who.isascii() and who.isalnum() else FIRST


def clear_current(screen=None):
    """Nothing we cast plays on ``screen`` any more (None: on any)."""
    _drop_notes(CURRENT_PATH, lambda key, _: screen is None or key in ("", screen))


def _interrupted_path():
    return os.path.join(os.path.dirname(CURRENT_PATH), "interrupted_playback.json")


def interrupted(screen=None):
    """Read an explicit interrupted-session checkpoint, never guess from history."""
    entry = _note(_interrupted_path(), screen)
    if (entry and isinstance(entry.get("id"), str) and entry["id"]
            and isinstance(entry["path"], str) and type(entry.get("pos")) is int
            and entry["pos"] > 0):
        return entry
    return None


def capture_interrupted(screen=None, *, replace=False):
    """Preserve the known current file at its last recorded position."""
    previous = interrupted(screen)
    if previous is not None and not replace:
        return previous
    saved = current(screen)
    if not saved:
        return None
    path = saved["path"]
    if not isinstance(path, str) or not os.path.isabs(path):
        return None
    who = whose(saved)
    record = load(who).get(path)
    if (not isinstance(record, dict) or type(record.get("pos")) is not int
            or record["pos"] < _MIN_POS or not os.path.isfile(path)):
        return None
    entry = {"id": str(uuid.uuid4()), "path": path,
             "title": record.get("title") or saved.get("title") or os.path.basename(path),
             "pos": record["pos"], "who": who}
    try:
        _put_note(_interrupted_path(), screen or "", entry)
    except OSError as exc:
        log.warning("history: couldn't save the interrupted-playback note (%s)", exc)
    return entry


def clear_interrupted(screen=None):
    _drop_notes(_interrupted_path(), lambda key, _: screen is None or key in ("", screen))


def forget_interrupted(who, path=None):
    """The same on every screen, for what ``who`` took out of their history."""
    _drop_notes(_interrupted_path(), lambda _, entry: (
        whose(entry) == who and path in (None, entry["path"])))


def recover_match(media_file, saved, recent, safe=None, exists=os.path.isfile):
    """Identify which local file a Cast receiver is playing after an app restart,
    and whether we can reattach (re-cast) to it.

    `media_file` is the receiver's reported name: the sanitized filename for a
    direct cast, or ``pipe_output`` for a live transcode/remux. A transcode
    carries no filename, so it can ONLY be recovered from our own ``saved``
    current cast — never guessed from history (that would launch the wrong
    episode). ``safe`` / ``exists`` are injectable for testing.

    -> {path, title, resume_base, reattach, who} or None.
    """
    if safe is None:
        from .playback.media import safe_name as safe
    is_pipe = media_file == "pipe_output"
    if saved and exists(saved.get("path", "")):
        sp = saved["path"]
        from .playback.prepared import prepared_name
        if is_pipe or media_file in (os.path.basename(sp), safe(sp), prepared_name(sp)):
            return {"path": sp, "title": saved.get("title") or os.path.basename(sp),
                    "resume_base": int(saved.get("resume_base", 0)), "reattach": True,
                    "who": whose(saved)}
    if not is_pipe:                      # a direct cast we can name from history
        for e in recent:
            p = e.get("path", "")
            if media_file in (os.path.basename(p), safe(p)) or e.get("title") == media_file:
                return {"path": p, "title": e.get("title") or os.path.basename(p),
                        "resume_base": 0, "reattach": True, "who": whose(e)}
    return None                          # live stream we didn't save -> don't guess
