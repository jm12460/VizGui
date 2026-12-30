"""What phones and connected desktops ask of the engine: pairing, the status
they show, and their commands. Part of ``Engine`` (engine.py), which holds the
state it works on; no Qt, no widgets."""
import hashlib
import os
import secrets
import time
from copy import deepcopy
from dataclasses import asdict

from . import access, chromecast, computers, config, devices, history, places, profiles
from .config import save_config
from .helpers import display as _display, same_file as _same_file
from .paths import VIDEO_GLOBS, log
from .playback import TargetCapabilities, media
from .playback.pc_target import GONE as NOT_THERE
from .securelink import same_secret
from .webremote import web_path_ok


GONE = "That screen isn't there anymore"


class PhoneCommands:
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

    def pairing_for(self):
        """Whose the next phone or computer that pairs will be: an id, "" for
        anyone's, or None when nobody has said yet."""
        if not profiles.listing():
            return ""
        pin, who = self._pin_for
        said = bool(pin) and pin == (config.CFG.get("web") or {}).get("pin")
        return who if said and (who == "" or profiles.known(who)) else None

    def pair_for(self, who):
        """Whose the next one will be. It gets a PIN of its own: a code that
        was shown for someone else doesn't count for them."""
        if who and not (isinstance(who, str) and profiles.known(who)):
            raise ValueError("That person isn't here anymore")
        if who == self.pairing_for():
            return
        devices.revoke("pin")
        with devices.locked():
            updated = deepcopy(config.CFG)
            web = updated.setdefault("web", {})
            web["pin"] = self._other_pin(str(web.get("pin", "")))
            save_config(updated)
            config.CFG = updated
            self._pin_for = (web["pin"], who)
        self._changed()

    def web_pair(self, pin, name="Phone"):
        """Validate a pairing PIN and give this device its own token.
        Repeated wrong PINs make the next try wait (see attempts.py)."""
        with devices.locked():           # one at a time: a PIN pairs one device
            before = self._pin()
            answer = self._pair(pin, name)
            used = self._pin() != before
        if used:
            self._changed()
        return answer

    @staticmethod
    def _pin():
        return str((config.CFG.get("web") or {}).get("pin", ""))

    @staticmethod
    def _other_pin(pin):
        new = pin
        while new == pin:
            new = f"{secrets.randbelow(1000000):06d}"
        return new

    def pair_desktop(self, name, pin):
        """A computer proved over the encrypted port that it knows ``pin``: its
        own key. That uses the PIN up, like a phone does."""
        with devices.locked():
            owner = self.pairing_for()
            if self._pin() != pin:
                raise devices.CodeChanged
            if owner is None:
                raise ValueError(devices.WHOSE)
            token = devices.issue(name, "desktop", pin=self._other_pin(pin), who=owner)
            self._used_pin = pin
        self._changed()
        return token

    def _pair(self, pin, name):
        want = self._pin()
        used = self._used_pin
        if pin and used and same_secret(pin, used) and str(pin) != want:
            # A stale QR or PIN, not a guess: say so without counting a try.
            return {"ok": False, "used": True, "error": (
                "That PIN was already used to pair a phone. Use the new PIN or QR "
                "shown in Settings → Server and phone → Pair a phone.")}
        refused = self._pair_attempts.check(
            lambda: bool(pin and want and same_secret(pin, want)))
        if refused:
            return refused
        owner = self.pairing_for()
        if owner is None:
            return {"ok": False, "whose": True, "error": devices.WHOSE}
        # The phone sent the PIN over plain HTTP, so someone watching the
        # Wi-Fi may have seen it: once used it pairs nothing else. Revoke
        # first so encrypted pairings in progress with it can't finish.
        devices.revoke("pin")
        self._used_pin = want
        new = self._other_pin(want)
        try:
            # One save holds the new device AND the new PIN (devices.issue).
            token = devices.issue(name, pin=new, who=owner)
        except (OSError, ValueError, TypeError) as exc:
            # No token without a durable PIN rotation. The PIN was still
            # exposed, so stop accepting it in this process (fail closed).
            log.warning("pairing not saved; no token issued: %s", exc)
            with devices.locked():
                config.CFG.setdefault("web", {})["pin"] = new
            return {"ok": False, "error": "Could not save the pairing. Check the "
                    "server's free disk space, then pair with the new PIN."}
        return {"ok": True, "token": token}

    def web_history(self, who=history.FIRST, sure=True):
        """Recent viewing. What plays right now has its place by now. On this
        screen it's marked "playing": lists leave it out, but playing it again
        asks first. (``sure``: see access.asker.)"""
        playing = self._playing_for(who, sure)
        here = (self._now_path if self._np_playing and who == self.places.who
                and self._shows(who, sure) else None)

        def by_now(it):
            path = it.get("path")
            if path in playing:
                it = dict(it, pos=playing[path], finished=False)
            return dict(it, playing=True) if path and path == here else it
        return [by_now(it) for it in history.watch_recent(who=who)]

    def saved_place(self, path, who=history.FIRST, sure=True):
        """Where ``who`` goes on with ``path`` now. A page may have been open
        since before they watched on, here or on another computer."""
        playing = self._playing_for(who, sure).get(path)
        if playing:
            return int(playing)
        place = history.place(path, who)
        return 0 if place is None or place["finished"] else place["pos"]

    def _shows(self, who, sure):
        """Whether they may know what plays here. (One that was removed: whose
        it was isn't known anymore.)"""
        return access.may_use(self.target_index, who, sure) and (sure or self.target_index >= 0)

    def _playing_for(self, who, sure=True):
        """{file: its place by now} of what plays for ``who``, unless they got
        further with it on another screen or computer since."""
        path = self._now_path
        return ({path: self.playback_position()}
                if path and self._np_playing and who == self.places.who and self._shows(who, sure)
                and self.places.owner(path) in (None, self.places.writer) else {})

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

    def _remote_writer(self, p, path, session):
        return places.name("player", self._player_id(p) or "older-" + hashlib.sha256(
            path.encode("utf-8", "surrogatepass")).hexdigest()[:16], session or 0,
            profiles.resolve(p.get("who")))

    def _late_place(self, p, path, title, pos, dur):
        """Where a computer had got to, which it couldn't say then (no
        connection). It counts unless the file was played somewhere else since."""
        session, seq = p.get("session"), p.get("seq")
        writer = self._remote_writer(p, path, session if type(session) is int and session >= 0 else 0)
        key, told = (self._remote_player_key(p, path), path), self._common.last_told
        if type(seq) is not int or seq <= told.get(key, -1):
            return {"ok": True, "stale": True}           # it has said more since
        # (No owner: it was taken out of the history meanwhile.)
        if (pos < history._MIN_POS or self.places.owner(path, places.whose(writer)) != writer
                or not self.places.record(path, pos, dur, title, writer)):
            return {"ok": True, "stale": True}
        places.put(told, key, seq)
        log.info("place %ss from another computer came late, and is saved", pos)
        return {"ok": True}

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
        if seq is not None:
            places.put(self._common.last_told, (key, path), seq)
        # A new start on that computer (each has a number; older versions: a
        # file it wasn't on before) makes it the one whose place counts.
        session = p.get("session")
        session = session if type(session) is int and session >= 0 else None
        writer = self._remote_writer(p, path, session)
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

    def screens_playing(self):
        """What plays on each screen this server follows (see screens.py)."""
        return [self._on_screen()] if self._now_path and self.target_index >= 0 else []

    def _on_screen(self):
        """What plays here, for whom, and how long it's been paused.
        ``protected``: they don't want others to take over. ``also``: the
        numbers of the same TV by another way (AirPlay)."""
        paused_s = (0 if self._paused_at is None or self._np_state != "PAUSED"
                    else int(time.monotonic() - self._paused_at))
        return {"i": self.target_index, "also": self._other_ways(), "who": self.places.who, "path": self._now_path,
                "title": self.now_title or "", "name": _display(self.now_title),
                "state": "LOADING" if self._is_starting() else self._np_state, "pos": self.playback_position(),
                "dur": self.source_duration() or (0 if self.now_live else self._np_dur),
                "paused_s": paused_s, "protected": (
                    paused_s <= self.KEEP_S and profiles.person(self.places.who)["no_takeover"])}

    def _other_ways(self):
        return chromecast.other_ways(config.CFG.get("targets", []), self.target_index)

    # ── someone else is watching here ──────────────────────────────────────

    KEEP_S = 30 * 60         # "Don't let others take over" counts until it's been paused this long

    def _in_the_way(self, who):
        """What someone else is watching here, or has left paused in VLC when
        they went to another screen (``left``), or None."""
        if self._now_path:
            theirs = self.places.who != who and profiles.known(self.places.who)
            return self._on_screen() if theirs else None
        parked = self._parked if self.target == "vlc" else None
        if parked is None or not parked["there"]:
            return None
        writer, path = parked["writer"], parked["path"]
        them = places.whose(writer)
        if (them == who or not profiles.known(them)
                or self.places.owner(path, them) not in (None, writer)):     # watched on elsewhere
            return None
        paused_s = parked["shown"]["paused_s"] + int(time.monotonic() - parked["since"])
        return {**parked["shown"], "i": self.target_index, "also": [], "pos": parked["pos"], "state": "PAUSED",
                "paused_s": paused_s, "protected": False, "left": True}

    def _play_for(self, who, p):
        """Play, asked for by ``who``. Where someone else is watching it's
        refused, with what they watch, until it's asked for as a take-over:
        then their place is saved, and they're told (``taken`` in the status),
        unless they had left it there for another screen. ``saved``: Resume on
        a page, so from where they are with it now, not what the page said."""
        if p.get("saved") is True:
            p = dict(p, resume=self.saved_place(p.get("path", ""), who, access.sure(p)))
        found, taken = self._in_the_way(who), self._common.taken
        refused, screen = self._in_use(who, p, found), self.active_target_name()
        if refused:
            return refused
        answer = self._play(who, p)
        if answer.get("ok"):
            taken.pop(who, None)
            if found and not found.get("left"):
                log.info("taken over at %ss: %s", found["pos"], screen)
                taken[found["who"]] = {"id": secrets.token_hex(8), "by": who, "on": screen,
                                       "screen": self.places.key,
                                       **{k: found[k] for k in ("path", "title", "name", "pos")}}
        return answer

    def _in_use(self, who, p, found):
        """The refusal for what's ``found`` here (_in_the_way), or None."""
        if not found or not found["protected"] and p.get("take_over") is True:
            return None
        screen = self.active_target_name()
        log.info("play refused: someone else is watching on %s", screen)
        return {"ok": False, "reason": "in_use", "screen": found,
                **{k: p.get(k) for k in ("path", "resume", "saved", "move_from")},
                "error": f"{profiles.person(found['who'])['name']} "
                         + (f"left {found['name']} paused on" if found.get("left")
                            else f"is watching {found['name']} on")
                         + f" {screen}. Pick another screen."}

    def _taken_from(self, who):
        """What someone else took over from ``who``, and the number that screen
        has by now (-1: it was removed)."""
        taken = self._common.taken.get(who)
        if not taken:
            return None
        return {**{k: v for k, v in taken.items() if k != "screen"},
                "i": self._number_of(taken["screen"])}

    @staticmethod
    def _number_of(key):
        """The number that the screen ``key`` (places.screen_key) has by now;
        -1: it was removed."""
        return next((n for n, t in enumerate(config.CFG.get("targets", []))
                     if places.screen_key(places.screen_of(t)) == key), -1)

    @staticmethod
    def _unplayable(p):
        path = p.get("path", "")
        if path.lower().endswith(tuple(g[1:] for g in VIDEO_GLOBS)) and web_path_ok(path):
            return None
        log.warning("web cast refused (outside sources): %s", path)
        return {"ok": False, "error": "Media is unavailable or outside configured sources"}

    def _cant_open(self, p):
        """The same, or the file is empty or can't be read."""
        refused = self._unplayable(p)
        problem = None if refused else self._unreadable(p.get("path", ""))
        return refused or (problem and {"ok": False, "error": problem}) or None

    def _not_ready(self, kind):
        player = self.active if kind == self.target else self.targets.get(kind)
        ok, why = player.available() if player is not None else (False, "")
        if ok and not self._server_has(kind):
            return None
        return {"ok": False, "error": why or "This screen can't be used right now"}

    def _refused_there(self, i, who, p):
        """Why it can't be played on target ``i``, or None. Known before that
        is picked: a refusal leaves everything as it is."""
        return self._cant_open(p) or self._not_ready(config.CFG["targets"][i].get("type", "cast"))

    def _play(self, who, p):
        path, refused = p.get("path", ""), self._unplayable(p)
        if refused:
            return refused
        by, resume = self._starters(p, path), int(p.get("resume", 0) or 0)
        resume = self._place_left(path, resume, p.get("move_from"), who, p)
        if self._pressed_twice(path, resume, who):
            log.info("play pressed again while it's starting: it goes on starting")
            return self._playback_accepted()
        if self._move_here(path, resume, p.get("move_from"), by, who, p):
            return {"ok": True, "state": "accepted"}
        if self._cast_for(by, path, resume, who):
            return self._playback_accepted()
        answer = {"ok": False, "error": self._message or (
            "VizGui couldn't start this, and doesn't know why. Diagnostics has the log")}
        if self._server_has(self.target):
            answer.update(reason="server_tv", path=path, resume=resume)
        elif not self._message:
            log.error("cast refused without a reason: %s", path)
        return answer

    TWICE_S = 8

    def _pressed_twice(self, path, resume, who):
        """The same Play once more, before it plays. Started over it would take
        that much longer, a TV can get stuck on it, and a jump made meanwhile
        would be lost."""
        request = self._playback_request or {}
        return (request.get("state") in ("accepted", "starting") and self.places.who == who
                and bool(self._now_path) and _same_file(path, self._now_path)
                and request.get("requested_position") == max(0, resume)
                and abs(self.playback_position() - resume) <= self.TWICE_S
                and self._request_started_at is not None
                and time.monotonic() - self._request_started_at < self.TWICE_S)

    def _listed(self, targets):
        """Whether its number is that of the screen it's on in ``targets``,
        which may have been changed just now, and this engine not told yet."""
        i = self.target_index
        return (self.places.screen is None or i < 0
                or i < len(targets) and self.places.is_on(targets[i]))

    def web_status(self, who=history.FIRST):
        """What ``who``'s devices show - reads cached state only (HTTP-thread
        safe). It's about one list of screens and one that's picked: when
        either changes meanwhile it's read again."""
        def about():
            return (config.CFG.get("targets"), self.target_index, self.places.key, self._now_path)
        for _ in range(5):
            before = about()
            status = self._status_now(who)
            if all(a is b or a == b for a, b in zip(before, about())) and self._listed(before[0] or []):
                return status
        return access.nothing_plays(status)

    def _status_now(self, who):
        def tname(t):
            kind = t.get("type", "?")
            base = t.get("name") or kind
            label = {"cast": "Cast", "vlc": "VLC", "pc": "VLC", "dlna": "DLNA/UPnP"}.get(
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
                            "selectable": not why_not,
                            "people": access.people(target)})        # (see access.shown)
        remote = self._remote(who)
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
            "profiles": profiles.listing(),
            "auto_next": self.auto_next,
            "playback_request": dict(self._playback_request) if self._playback_request else None,
            "receiver_unreachable": self._receiver_unreachable,
            "other_sender": self.other_sender_plays(),
            "interrupted": (self._interrupted_playback
                            if self._interrupted_playback and self.target == "cast"
                            and profiles.resolve(history.whose(self._interrupted_playback)) == who
                            and self._receiver_idle
                            and not self._casting and not self._cast_observer() else None),
            "tv": remote._tv_text if remote.has_tv_keys() else "",
            "tv_keys": remote.has_tv_keys(),
            "tv_index": remote.tv_index() if remote.has_tv_keys() else None,
            "tv_problem": remote._tv_text.startswith("TV: ") and remote.has_tv_keys(),
            "remote_playing": self.remote_playing(),
            "screens": self.screens_playing(),
            "still_playing": self._still_playing,
            "still_on": self._number_of(self._still_on) if self._still_playing else None,
            "handoff": self.handoff(who),
            "taken": self._taken_from(who),
            "started_by": list(self._started_by),
            "tvs_at": self.server_label() if self.playback_role == "observer" else "",
            "volume": remote.has_tv_keys() or self.volume_via_target(),
            "volume_here": self.volume_via_target(),         # (without the TV's remote)
            # source_dur: the file's own length. A live (converted) stream's
            # receiver reports only what it has buffered as "dur".
            # name: the title people read ("King of the Hill · S5 E5"), not the file's.
            "now": {"title": self.now_title or "", "name": _display(self.now_title),
                    "path": self._now_path or "",
                    "pos": self.playback_position(),
                    "dur": self._np_dur, "state": self._np_state, "live": self.now_live,
                    "source_dur": self.source_duration(),
                    "who": self.places.who if self._now_path else ""},
            "chapters": self._media.get("chapters", []),
            "audio": {"tracks": self._media.get("audio", []), "current": self._audio},
            "subs": {"tracks": self._media.get("subs", []),
                     "current": self._sub.get("i") if self._sub else None},
        }

    def web_add_cast(self, dev, who=history.FIRST):
        """Add a Cast device discovered from the phone, then switch to it."""
        if self.playback_role == "observer":
            return
        addr = dev.get("addr")
        if not addr:
            return
        targets = config.CFG.setdefault("targets", [])
        previous = list(targets)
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
            known = next((i for i, t in enumerate(targets)
                          if t.get("type") == "cast" and chromecast.same_tv(t, target)), None)
            if known is None:
                targets.append(target)
            else:                        # the router gave it a new address
                log.info("%s is at a new address", targets[known].get("name"))
                targets[known] = chromecast.moved_to(targets[known], target)
            try:
                save_config(config.CFG)
            except Exception as e:
                log.warning("save after web add-cast failed: %s", e)
            self._targets_changed(previous)
        for i, t in enumerate(config.CFG.get("targets", [])):
            if t.get("type") == "cast" and t.get("addr") == addr:
                self.pick(i, who)
                break
        self._status(f"Added {dev.get('name') or addr}")
        self._changed()                  # target list grew -> view rebuilds the picker

    def _targets_changed(self, previous):
        """A TV was added, or is at a new address."""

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
            if p.get("other") is True:
                # Started for someone else, before this computer was given to
                # its owner of now: it's in neither one's history.
                report = self._remote_plays.get(self._remote_player_key(p, path))
                if report is not None:
                    report.update(at=time.monotonic(), playing=bool(p.get("playing")))
                return {"ok": True, "stale": True}
            title = str(p.get("title") or "")[:200]
            try:
                pos, dur = max(0, int(p.get("pos") or 0)), max(0, int(p.get("dur") or 0))
            except (TypeError, ValueError):
                return {"ok": False, "error": "Invalid position"}
            if type(p.get("late")) is int:
                return self._late_place(p, path, title, pos, dur)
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

    def _drop_interrupted(self, who, path=None):
        """``who`` cleared their history (of ``path``): don't offer to resume it."""
        entry = self._interrupted_playback
        if entry and history.whose(entry) == who and path in (None, entry["path"]):
            self._interrupted_playback = None
        history.forget_interrupted(who, path)

    def _people(self, kind, p):
        """Add, rename or remove someone who watches (profiles.py)."""
        if p.get("locked") and (kind != "profile_edit" or p.get("id") != p.get("who")):
            return {"ok": False, "error": "This phone or computer is "
                    f"{profiles.person(p.get('who'))['name']}'s. Others are changed in VizGui's "
                    "Settings, on the computer it runs on."}
        if self.playback_role == "observer":
            return {"ok": False, "error": "Change this in the VizGui that keeps the history"}
        try:
            if kind == "profile_add":
                return {"ok": True, "id": profiles.add(p.get("name"), p.get("color"),
                                                       p.get("first"))}
            if kind == "profile_edit":
                profiles.edit(p.get("id"), p.get("name"), p.get("color"), p.get("no_takeover"))
            elif kind == "profile_remove":
                profiles.remove(p.get("id"))
                self.places.clear(p.get("id"))
            else:
                return {"ok": False, "error": "Unknown command"}
        except profiles.ProfileError as exc:
            return {"ok": False, "error": str(exc)}
        except OSError as exc:
            log.warning("profiles: couldn't save (%s)", exc)
            return {"ok": False, "error": "Couldn't save this. Diagnostics has the log"}
        return {"ok": True}

    # What isn't about the screen that's picked.
    ANY_SCREEN = ("progress", "neighbor", "arrive", "forget", "clear", "autonext", "taken_ok")

    def _stops_when_left(self):
        """Picking another screen would stop or pause what plays here."""
        return bool(self._now_path) and self.target != "cast" or self._is_starting()

    def _kept_here(self, who, sure):
        """A refusal to pick another screen, when that would pause what plays
        on this one, and it isn't for whoever asks."""
        if access.may_use(self.target_index, who, sure) or not self._stops_when_left():
            return None
        return {"ok": False, "error": "Something is playing on a screen that's only for some "
                                      "people. Stop it there first"}

    @staticmethod
    def named(p):
        """The list of screens may have changed since a page read it. Where a
        command says which one it means (``screen``, ``from_screen``), its
        number is looked up again. -> (the command, what's wrong or "")."""
        targets = config.CFG.get("targets", [])
        for number, name in (("index", "screen"), ("move_from", "from_screen")):
            said, i = p.get(name), p.get(number)
            if not isinstance(said, str) or not said or i is None:
                continue
            found = next((n for n, t in enumerate(targets)
                          if places.screen_key(places.screen_of(t)) == said), None)
            if found is None and number == "index":
                return p, GONE
            p = {**p, number: found}
        return p, ""

    def kept_from(self, kind, p):
        """A refusal when the screen isn't for whoever asks (access.py)."""
        who, sure = profiles.resolve(p.get("who")), p.get("sure") is not False
        if callable(p.get("still")) and not p["still"]():
            return {"ok": False, "error": "This device was just changed. Try again"}
        if kind == "addcast":
            tv = {"addr": p.get("addr")}
            if access.hides(tv, who, sure) or access.hides(
                    chromecast.discovered(tv["addr"]) or tv, who, sure):
                return {"ok": False, "error": access.PRIVATE}
            return self._kept_here(who, sure)
        if kind == "profile_remove" and not sure:
            # (With one person left, nothing would be kept from anyone.)
            return {"ok": False, "error": "People are removed in VizGui's Settings, on the "
                                          "computer it runs on"}
        if kind in self.ANY_SCREEN or kind.startswith("profile_"):
            return None
        if self.target_index < 0 and not self._now_path and kind != "target" and p.get("index") is None:
            return {"ok": False, "error": "There's no screen to play on. Add a TV in Settings"}
        if kind == "target" or kind == "cast" and p.get("index") is not None:
            try:
                index = int(p["index"])          # (read as web_do does)
            except (KeyError, TypeError, ValueError):
                return {"ok": False, "error": "Unknown screen"}
            if not 0 <= index < len(config.CFG.get("targets", [])):
                return {"ok": False, "error": GONE}
            if not access.may_use(index, who, sure):
                return {"ok": False, "error": access.PRIVATE}
            asleep = config.CFG["targets"][index]
            if computers.is_pc(asleep) and not computers.LINKS.there(asleep.get("addr")):
                return {"ok": False, "error": NOT_THERE}      # (what they have now stays)
            return self._kept_here(who, sure) if index != self.target_index else None
        if kind == "take" and not access.may_use(p.get("index"), who, sure):
            return {"ok": False, "error": access.PRIVATE}
        tv_index = self._remote(who).tv_index()
        if access.may_use(self.target_index, who, sure):
            if (kind == "key" and not access.may_use(tv_index, who, sure)
                    and not (p.get("cmd") in self.VOLUME_KEYS and self.volume_via_target())):
                return {"ok": False, "error": access.PRIVATE}
            return None
        if (kind == "key" and p.get("cmd") not in self.VOLUME_KEYS
                and tv_index is not None and access.may_use(tv_index, who, sure)):
            return None                      # the remote of a TV they do get to
        nowhere = {"ok": False, "error": "Pick a screen first"}
        if kind == "cast":                   # they're asked where, and it plays there
            nowhere.update(reason="no_screen",
                           **{k: p.get(k) for k in ("path", "resume", "saved", "move_from")})
        return nowhere

    def _plays(self, p):
        """Whether what they mean (``path``, and the ``screen`` it's on), if
        they say so, is still what plays here."""
        path, screen = p.get("path"), p.get("screen")
        return ((not path or bool(self._now_path) and _same_file(path, self._now_path))
                and (not screen or screen == self.places.key))

    def web_do(self, kind, p):
        """Apply a remote action on the GUI thread or headless owner queue.
        ``who`` asks; ``sure``: that's known, not just what the device says;
        ``locked``: it can't be anyone else (webremote.py sets both)."""
        p, gone = self.named(p)
        kept = {"ok": False, "error": gone} if gone else self.kept_from(kind, p)
        if kept:
            log.info("%s refused: %s", kind, kept["error"])
            return kept
        if not access.may_use(p.get("move_from"), profiles.resolve(p.get("who")),
                              p.get("sure") is not False):
            p = {**p, "move_from": None}
        if (kind in ("resume_interrupted", "dismiss_interrupted") and self._interrupted_playback
                and profiles.resolve(history.whose(self._interrupted_playback))
                != profiles.resolve(p.get("who"))):
            return {"ok": False, "error": "Interrupted playback is no longer available"}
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
        if kind.startswith("profile_"):
            return self._people(kind, p)
        if self.playback_role == "observer" and kind in ("forget", "clear"):
            return
        who = profiles.resolve(p.get("who"))
        try:
            if kind == "key":
                own = p["cmd"] in self.VOLUME_KEYS and self.volume_via_target()
                (self if own else self._remote(who)).send_key(p["cmd"])
            elif kind == "transport":
                act = p.get("action")
                if act == "next":
                    self.go_next()
                elif act == "prev":
                    self.go_prev()
                elif (act == "stop" and p.get("path")
                      and (not (self._now_path and _same_file(p["path"], self._now_path))
                           or (p.get("watcher") or who) != self.places.who)):
                    log.info("stop ignored: something else is playing now, or for someone else")
                else:
                    fn = {"rewind": self.rewind, "playpause": self.playpause,
                          "forward": self.forward, "stop": self.stop}.get(act)
                    if fn:
                        self.transport(fn)
            elif kind == "target":
                self.pick(int(p["index"]), who)._take_handoff(
                    p.get("left"), who, p.get("sure") is not False)
            elif kind == "addcast":
                refused = self.web_add_cast(p, who)
                if refused:
                    return refused
            elif kind == "autonext":
                self.set_autonext(bool(p.get("on")))
            elif kind == "cast":             # ``index``: there, whatever is picked by now
                if p.get("index") is None or int(p["index"]) == self.target_index:
                    return self._play_for(who, p)
                return (self._refused_there(int(p["index"]), who, p)
                        or self.pick(int(p["index"]), who)._play_for(who, p))
            elif kind == "taken_ok":             # they've seen that it was taken over
                self._common.taken.pop(who, None)
            elif kind == "forget":
                history.forget(p.get("path", ""), who)
                self.places.forget(p.get("path", ""), who)
                self._drop_interrupted(who, p.get("path", ""))
            elif kind == "clear":
                history.clear(who)
                self.places.clear(who)
                self._drop_interrupted(who)
            elif kind == "jump" and not self._plays(p):
                log.info("jump ignored: something else is playing now, or on another screen")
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
