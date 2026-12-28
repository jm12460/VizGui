"""Banners at the top of the QML window, each with buttons that act on it:
an update (update, then restart now or later), interrupted playback
(resume or not now), missing tools, and a watch history that had to be
reset. The same checks and actions as the classic window."""
import logging

from PySide6.QtCore import Property, QObject, QTimer, Signal, Slot

from . import watching
from ..helpers import fmt_time, screen_id
from ..history import FIRST
from ..qtasync import run_async

log = logging.getLogger(__name__)
UPDATE_CHECK_DELAY_MS = 8000


def _banner(bid, tone, title, body="", actions=()):
    return {"id": bid, "tone": tone, "title": title, "body": body,
            "actions": [{"id": a, "label": label, "primary": primary}
                        for a, label, primary in actions]}


class NoticesModel(QObject):
    changed = Signal()
    restartRequested = Signal()       # the app restarts itself (see app.py)
    connectRequested = Signal()       # ... as a window of the running server

    def __init__(self, backend, playback, parent=None, run=run_async, updates=None,
                 health=None, history_module=None, appearance=None, open_url=None):
        super().__init__(parent)
        self._backend = backend
        self._playback = playback
        self._run = run
        self._updates = updates
        self._health = health
        self._history = history_module
        self._appearance = appearance
        self._open_url = open_url
        self._banners = {}            # id -> banner, shown in insertion order
        self._update = None           # {"version", "url"}
        self._interrupt_seen = set()
        self._confirm_restart = False
        self._playing = None          # what played where, for the handoff offer
        self._handoff = None          # the offer shown: {path, pos, to, from}
        self._offered = None          # (path, target) this window offered by itself
        self._given = None            # id of the server's last offer handled
        self._still = ""              # the TV reported as possibly still playing
        self._taken_ok = None         # id of the take-over that OK was pressed for
        self._refusal = None          # the play a server's TV was refused for: {path, resume}
        backend.statusChanged.connect(self._status)
        backend.refused.connect(self._refused)

    banners = Property("QVariantList", lambda self: list(self._banners.values()), notify=changed)

    def _set(self, banner):
        self._banners[banner["id"]] = banner
        self.changed.emit()

    def _drop(self, bid):
        if self._banners.pop(bid, None) is not None:
            self.changed.emit()

    # ── startup checks ─────────────────────────────────────────────────────

    def start(self):
        if self._backend.mode != "connected":
            self.check_tools()
            self._watch_history()
        QTimer.singleShot(UPDATE_CHECK_DELAY_MS, self.check_update)

    def check_tools(self):
        health = self._health
        if health is None:
            from .. import health
        from .. import config
        missing = health.missing(config.CFG)
        if missing:
            names = ", ".join(m[0] for m in missing)
            self._tools_report = health.report(missing)
            self._set(_banner("tools", "warn", f"Missing: {names}",
                              "; ".join(f"{t}: {why}" for t, why in missing),
                              (("tools_help", "How to fix", True), ("dismiss", "Dismiss", False))))
            log.warning("health: missing tools: %s", missing)
        else:
            self._drop("tools")

    def _watch_history(self):
        history = self._history
        if history is None:
            from .. import history
        history.on_damaged = self.history_damaged
        for kept in history.take_damaged():
            self.history_damaged(kept)

    def history_damaged(self, kept):
        self._set(_banner("history", "warn", "Watch history was reset",
                          "The watch history file was damaged, so VizGui started a new one. "
                          f"Resume points saved before now are in the old file, kept at {kept}.",
                          (("dismiss", "OK", False),)))

    # ── interrupted playback ───────────────────────────────────────────────

    def _status(self, status):
        self._offer_handoff(status or {})
        self._note_taken(status or {})
        self._note_still_playing((status or {}).get("still_playing") or "")
        entry = (status or {}).get("interrupted")
        server = (status or {}).get("server") or {}
        if (not isinstance(entry, dict) or not isinstance(entry.get("id"), str)
                or type(entry.get("pos")) is not int or entry["pos"] <= 0):
            self._drop("interrupted")
            return
        seen = (server.get("id"), entry["id"])
        if seen in self._interrupt_seen:
            return
        self._interrupt = (entry["id"], status.get("target_index"), seen)
        title = entry.get("title") or "the interrupted episode"
        from .names import display_name
        name = display_name(title)["line"] or title
        self._set(_banner("interrupted", "info", "Playback was interrupted",
                          f"Resume {name} from {fmt_time(entry['pos'])}?",
                          (("resume", "Resume", True), ("not_now", "Not now", False))))

    # ── continue on the newly picked target ────────────────────────────────

    def _offer_handoff(self, status):
        """Another target was picked while something played: offer to continue
        it there. VLC was paused at its place; a TV plays on (someone may be
        watching), and is stopped only if it's continued on the new target.
        Only what plays for whoever is picked here counts."""
        index = status.get("target_index")
        index = index if isinstance(index, int) else -1
        targets = status.get("targets") or []
        now = status.get("now") or {}
        state = str(now.get("state") or "").upper()
        busy = bool(now.get("title")) and state in ("PLAYING", "PAUSED", "BUFFERING", "LOADING")
        request = status.get("playback_request") or {}
        starting = request.get("state") in ("accepted", "starting")
        offer = self._handoff
        if offer is not None and (index != offer["to"] or busy or starting):
            self._handoff = None              # moved on: another switch, or it's playing here
            self._drop("handoff")
            if index != offer["to"] and not busy and not starting and offer["played"]:
                # Neither taken up nor turned down: it's as good on this one.
                # A TV still plays. The first switch paused a VLC, and
                # cancelled a start, unless that was to this computer's own.
                played, to = offer["played"], offer["to"]
                told = to < len(targets) and targets[to].get("type") != "local_vlc"
                self._playing = dict(played, loading=False, running=(
                    played["running"] and played["type"] == "cast" and not (played["loading"] and told)))
        if self._offered is not None and (busy or index != self._offered[1]):
            self._offered = None
        played = self._playing
        if played is not None and index == played["index"] and not busy and not starting:
            # It ended or was stopped there. Its place goes stale (it may be
            # watched further elsewhere), so a later switch offers nothing.
            self._playing = played = None
        given = status.get("handoff")
        if (isinstance(given, dict) and given.get("id") != self._given and index >= 0
                and not busy and not starting):
            # Another computer switched here from its own VLC.
            self._given, self._playing = given.get("id"), None
            path, pos = str(given.get("path") or ""), int(given.get("pos") or 0)
            if path and self._offered != (path, index):
                self._show_handoff(path, given.get("title") or path, pos, index, targets, None,
                                   f"From {fmt_time(pos)}, where it was on "
                                   f"{given.get('on') or 'another computer'}.")
            return
        if (played is not None and index >= 0 and index != played["index"] and not busy and not starting
                and not (index < len(targets) and targets[index].get("note"))):   # the server's TV
            self._playing = None
            self._offered = (played["path"], index)
            picked = targets[index].get("type") if index < len(targets) else ""
            still = (played["running"] and not status.get("left_paused")
                     and (played["type"] == "cast" or picked == "local_vlc")
                     # A start that's left is cancelled. The server isn't told
                     # when this computer's own VLC is picked: there it goes on.
                     and (not played["loading"] or picked == "local_vlc"))
            there = watching.on(status, played["index"])     # a server's TVs play on, starts too
            starting = (there is not None and there["path"] == played["path"]
                        and there.get("state") == "LOADING")
            self._show_handoff(played["path"], played["title"], played["pos"], index, targets,
                               played["index"],
                               f"It's starting on {played['on']}. Continuing here stops it there."
                               if starting else
                               f"It's still playing on {played['on']}. Continuing here stops it "
                               "there and carries on from the same place." if still else
                               f"It was still loading on {played['on']}." if played["loading"] else
                               f"From {fmt_time(played['pos'])}, where it was on {played['on']}.",
                               played)
            return
        item = now if now.get("path") else request if starting else {}
        mine = now.get("who") in (None, "", self._backend.picked() or FIRST)
        if (busy or starting) and not mine:
            self._playing = None
        elif (busy or starting) and item.get("path") and index >= 0:
            self._playing = {"index": index, "screen": screen_id(status, index), "path": item["path"],
                             "title": item.get("title") or item["path"],
                             "running": state != "PAUSED" or starting, "loading": starting,
                             "type": targets[index].get("type") if index < len(targets) else "",
                             "pos": int(item.get("pos") or 0),
                             "on": str(targets[index].get("name", "")) if index < len(targets)
                             else "the other target"}

    def someone_else(self):
        """Another person sits here now: what was offered was the last one's."""
        self._playing = self._handoff = self._offered = None
        for bid in ("handoff", "taken", "interrupted"):
            self._drop(bid)

    def _show_handoff(self, path, title, pos, index, targets, move_from, body, played=None):
        from .names import display_name
        name = str(targets[index].get("name", "")) if index < len(targets) else ""
        line = display_name(title)["line"] or title
        self._handoff = {"path": path, "pos": pos, "to": index, "from": move_from, "played": played}
        self._set(_banner("handoff", "info", f"Continue {line}" + (f" on {name}?" if name else "?"),
                          body, (("continue", "Continue here", True), ("dismiss", "Not now", False))))

    def _note_taken(self, status):
        """Someone else took over the screen that was watched on from here."""
        told = watching.taken_banner(status)
        if told is None or status["taken"]["id"] == self._taken_ok:
            self._drop("taken")
        elif self._banners.get("taken", {}).get("body") != told[1]:
            self._taken, (title, body, here) = dict(status["taken"]), told
            go_on = (("continue", "Continue here", True),) if here else ()
            self._set(_banner("taken", "info", title, body, (*go_on, ("ok", "OK", False))))

    # ── a TV that's the server's ───────────────────────────────────────────

    def _vlc_index(self):
        targets = (self._backend.status or {}).get("targets") or []
        return next((i for i, t in enumerate(targets) if t.get("type") == "vlc"), None)

    def _refused(self, result):
        if result.get("reason") != "server_tv":
            return
        status = self._backend.status or {}
        index, targets = status.get("target_index"), status.get("targets") or []
        tv = targets[index]["name"] if isinstance(index, int) and 0 <= index < len(targets) else "This TV"
        self._refusal = {"path": result.get("path"), "resume": int(result.get("resume") or 0)}
        actions = [("connect", "Connect to the server", True)]
        if self._vlc_index() is not None:
            actions.append(("vlc", "Play on VLC here", False))
        self._set(_banner("server_tv", "warn", f"{tv} is controlled by the server",
                          str(result.get("error") or ""), (*actions, ("dismiss", "Dismiss", False))))

    def _note_still_playing(self, name):
        """The server couldn't stop the TV something was moved from."""
        if name == self._still:
            return
        self._still = name
        if name:
            self._set(_banner("still_playing", "warn", f"{name} may still be playing",
                              "It didn't answer when VizGui tried to stop it. "
                              "Stop it with its own remote.", (("dismiss", "OK", False),)))
        else:
            self._drop("still_playing")

    # ── updates ────────────────────────────────────────────────────────────

    def _mods(self):
        updates, appearance = self._updates, self._appearance
        if updates is None:
            from .. import updates
        if appearance is None:
            from .. import appearance
        return updates, appearance

    @Slot()
    def check_update(self):
        updates, appearance = self._mods()
        if not appearance.update_check_enabled():
            return

        def done(found):
            if not isinstance(found, dict) or found.get("version") == appearance.dismissed_update():
                return
            self._update = found
            self._offer_update()
        self._run(updates.latest, done)

    def _offer_update(self):
        updates, _ = self._mods()
        from .. import __version__
        info = self._update
        if updates.can_update_itself():
            body = f"You have {__version__}. Updating takes a moment; VizGui then asks before restarting."
            actions = (("update", "Update", True), ("notes", "What's new", False), ("skip", "Skip this version", False))
        else:
            body = f"You have {__version__}. {updates.how_to_update()}"
            actions = (("notes", "What's new", True), ("skip", "Skip this version", False))
        self._set(_banner("update", "info", f"VizGui {info['version']} is available", body, actions))

    def _apply_update(self):
        updates, _ = self._mods()
        self._set(_banner("update", "info", f"Updating to VizGui {self._update['version']}…"))

        def work():
            result = updates.apply_update()
            if result.get("ok") and result.get("changed"):
                result["server"] = updates.restart_server_if_idle()
            return result

        def done(result):
            if not isinstance(result, dict) or not result.get("ok"):
                self._set(_banner("update", "error", "The update didn't work",
                                  (result or {}).get("message", "The update failed.")
                                  if isinstance(result, dict) else "The update failed.",
                                  (("update", "Try again", True), ("dismiss", "Dismiss", False))))
                return
            if not result.get("changed"):
                self._set(_banner("update", "ok", "VizGui is up to date",
                                  result.get("message", ""), (("dismiss", "OK", False),)))
                return
            note = result.get("server") or ""
            self._set(self._restart_banner(note))
        self._run(work, done)

    def _restart_banner(self, note=""):
        playing = self._backend.mode != "connected" and self._playback.playing
        if self._confirm_restart:
            return _banner("update", "warn", "Restart now? What's playing here stops.",
                           "Playback on this PC stops when VizGui restarts.",
                           (("restart_confirmed", "Restart now", True), ("later", "Later", False)))
        body = "VizGui needs to restart to use the new version."
        if playing:
            body += " Restarting stops what's playing here."
        if note:
            body += " " + note
        return _banner("update", "ok", f"Updated to VizGui {self._update['version']}", body,
                       (("restart", "Restart now", True), ("later", "Later", False)))

    # ── buttons ────────────────────────────────────────────────────────────

    @Slot(str, str)
    def act(self, bid, action):
        if action == "dismiss":
            if bid == "handoff":
                self._handoff = None
            self._drop(bid)
        elif bid == "taken":
            self._taken_ok = self._taken["id"]
            self._drop(bid)
            if action == "continue":
                self._backend.command("cast", path=self._taken["path"], resume=self._taken["pos"],
                                      saved=True)
            else:
                self._backend.command("taken_ok")
        elif bid == "tools" and action == "tools_help":
            self._set(dict(self._banners["tools"], body=getattr(self, "_tools_report", ""),
                           actions=[{"id": "dismiss", "label": "Dismiss", "primary": False}]))
        elif bid == "interrupted" and action in ("resume", "not_now"):
            entry_id, target, seen = self._interrupt
            self._interrupt_seen.add(seen)
            self._backend.command("resume_interrupted" if action == "resume" else "dismiss_interrupted",
                                  id=entry_id, target_index=target)
            self._drop("interrupted")
        elif bid == "handoff" and action == "continue" and self._handoff:
            offer, self._handoff = self._handoff, None
            self._drop("handoff")
            was = (offer["played"] or {}).get("screen")      # (its number may have changed)
            self._backend.command("cast", path=offer["path"], resume=offer["pos"],
                                  move_from=offer["from"], **({"from_screen": was} if was else {}))
        elif bid == "server_tv" and self._refusal:
            refusal, self._refusal = self._refusal, None
            self._drop(bid)
            if action == "connect":
                self.connectRequested.emit()
            elif action == "vlc" and self._vlc_index() is not None:
                self._backend.command("target", index=self._vlc_index())
                self._backend.command("cast", path=refusal["path"], resume=refusal["resume"])
        elif bid == "update":
            self._update_action(action)

    def _update_action(self, action):
        _, appearance = self._mods()
        if action == "update" and self._update:
            self._apply_update()
        elif action == "notes" and self._update:
            opener = self._open_url
            if opener is None:
                from PySide6.QtCore import QUrl
                from PySide6.QtGui import QDesktopServices
                opener = lambda url: QDesktopServices.openUrl(QUrl(url))   # noqa: E731
            opener(self._update["url"])
        elif action == "skip" and self._update:
            appearance.dismiss_update(self._update["version"])
            self._drop("update")
        elif action == "restart":
            if self._backend.mode != "connected" and self._playback.playing:
                self._confirm_restart = True
                self._set(self._restart_banner())
            else:
                self.restartRequested.emit()
        elif action == "restart_confirmed":
            self.restartRequested.emit()
        elif action == "later":
            # Stays out of the way; the next start uses the new version.
            self._confirm_restart = False
            self._drop("update")
