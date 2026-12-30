"""TVs and this computer's media for QML: find and add TVs, pair their remote
keys (any brand) and add AirPlay TVs in the flow window (vizgui.setupflows),
rename and remove TVs; add and remove local folders, add and edit network
shares; VLC on the server and the TMDB key.

Every change is saved at once (no separate Save step): to config.json in
standalone mode, to the server's settings (setup_save, the same action the
classic Setup window uses) when connected. A connected server's folders are
qmlbridge.server_sources."""
import logging
import os
import re
from copy import deepcopy

from PySide6.QtCore import Property, QObject, Signal, Slot

from .. import access, tvremote
from ..chromecast import moved_to, one_tv, same_tv
from ..helpers import discovery_plan
from ..qtasync import run_async
from ..setupflows import airplay as airplay_flow
from ..setupflows import server as server_flows
from ..setupflows import shares, tvpairing
from .people import rows as people_rows

log = logging.getLogger(__name__)

KIND_LABELS = {"cast": "Cast", "vlc": "VLC", "pc": "VLC on another computer", "dlna": "DLNA/UPnP", "airplay": "AirPlay"}


def target_row(target, everybody=(), targets=(), owners=None):
    """``everybody``: the ids of the people there are, with more than one.
    ``targets``: the list it's from."""
    kind = target.get("type", "?")
    allowed = access.people(target, list(everybody), targets, owners)
    remote = tvremote.paired_label(target)
    parts = [KIND_LABELS.get(kind, kind.upper())]
    if target.get("addr") and kind != "pc":      # (that's only its number here)
        parts.append(str(target["addr"]))
    parts.append(f"remote keys: {remote}" if remote else
                 "remote keys not paired" if kind == "cast" and not target.get("only_listed") else "")
    parts += [f"the same TV as {t.get('name') or 'another one'} ({KIND_LABELS.get(t.get('type'), '?')})"
              for t in targets if one_tv(t, target)]
    return {"name": target.get("name") or KIND_LABELS.get(kind, kind), "kind": kind,
            "hidden": target.get("hidden") is True,
            "people": [] if allowed is None else allowed or [""],     # [] is everyone, [""] nobody
            "addr": target.get("addr", ""), "detail": " · ".join(p for p in parts if p),
            "paired": bool(remote), "canPair": kind == "cast" and bool(target.get("addr"))}


def source_row(source):
    smb = source.get("smb") if isinstance(source.get("smb"), dict) else None
    if source.get("kind") == "smb" or smb:
        host = smb.get("server") or smb.get("host") if smb else ""
        where = "network share" + (f" · {host}/{smb.get('share')}" if smb else "")
    else:
        where = source.get("path", "")
    network = bool(smb or source.get("kind") == "smb")
    return {"name": source.get("name") or source.get("path") or "?", "detail": where,
            "network": network, "editable": network}


class SetupModel(QObject):
    changed = Signal()
    saved = Signal()
    codeEntered = Signal()                # the server's admin code: what else needed it loads too

    def __init__(self, backend, parent=None, run=run_async, discover=None,
                 pair_calls=None, save_config=None, flows=None, airplay_calls=None,
                 test_share=None, probe=None):
        super().__init__(parent)
        self._backend = backend
        self._run = run
        self._discover = discover
        self._pair_calls = pair_calls     # None: the real pairing calls (tvpairing.default_calls)
        self._flows = flows               # FlowModel that shows multi-step flows
        self._airplay_calls = airplay_calls   # None: the real ones (setupflows.airplay)
        self._test_share = test_share         # None: mount it (sources.mount_smb_entry)
        self._save_config = save_config
        self._targets = []
        self._owners = None                   # connected: whose each other computer in it is
        self._sources = []
        self._server = None              # connected: (identity, revision, tmdb_key, server_vlc)
        self._loaded = False
        self._busy = False
        self._status = ""
        self._found = []
        self._scanning = False
        self._probe = probe                   # None: chromecast.probe_tv
        self._checking = False                # checking an address typed in "Add by address"
        self._admin_needed = False            # connected: the server's settings need its admin code
        self._everybody = []                  # the ids of the people there are, with more than one
        backend.statusChanged.connect(self._people_changed)

    # ── state for QML ──────────────────────────────────────────────────────

    connected = Property(bool, lambda self: self._backend.mode == "connected", constant=True)
    loaded = Property(bool, lambda self: self._loaded, notify=changed)
    busy = Property(bool, lambda self: self._busy, notify=changed)
    status = Property(str, lambda self: self._status, notify=changed)
    scanning = Property(bool, lambda self: self._scanning, notify=changed)
    checking = Property(bool, lambda self: self._checking, notify=changed)
    # Connected without the server's settings (no admin code yet): its TVs are
    # shown from its status, to play to, but not changed here.
    readOnly = Property(bool, lambda self: self._backend.mode == "connected" and not self._loaded,
                        notify=changed)
    needsAdmin = Property(bool, lambda self: self._admin_needed, notify=changed)
    targets = Property("QVariantList", lambda self: [target_row(t, self._everybody, self._targets, self._owners) for t in self._targets],
                       notify=changed)
    sources = Property("QVariantList", lambda self: [source_row(s) for s in self._sources],
                       notify=changed)
    found = Property("QVariantList", lambda self: list(self._found), notify=changed)
    hasVlc = Property(bool, lambda self: any(t.get("type") == "vlc" for t in self._targets),
                      notify=changed)

    def _server_vlc(self):
        if self._backend.mode == "connected":
            return bool(self._server and self._server[3])
        from .. import config
        return (config.CFG.get("server") or {}).get("vlc") is True

    serverVlc = Property(bool, _server_vlc, notify=changed)

    def _tmdb_key(self):
        if self._backend.mode == "connected":
            return self._server[2] if self._server else ""
        from .. import config
        return str((config.CFG.get("library") or {}).get("tmdb_key", ""))

    tmdbKey = Property(str, _tmdb_key, notify=changed)

    @Slot(str)
    def setTmdbKey(self, key):
        """The TMDB key for posters and names (this PC's, or the server's)."""
        key = (key or "").strip()
        if key == self._tmdb_key():
            return
        if self._backend.mode == "connected":
            if self._server is None:
                self._say("The server's settings aren't loaded yet")
                return
            server, revision, _, server_vlc = self._server
            self._commit(self._targets, "Saved the TMDB key. Posters fill in as the library rescans.",
                         server=(server, revision, key, server_vlc))
            return
        from .. import artwork, config, devices
        from ..config import save_config
        try:
            with devices.locked():
                updated = deepcopy(config.CFG)
                updated.setdefault("library", {})["tmdb_key"] = key
                (self._save_config or save_config)(updated)
                config.CFG = updated
        except Exception as exc:                     # noqa: BLE001 - shown to the user
            self._say(f"Couldn't save: {exc}")
            return
        artwork.forget_misses()                      # look again with the new key
        self._say("Saved the TMDB key. Posters fill in as the library rescans.")

    @Slot(bool)
    def setServerVlc(self, on):
        """A VLC target on the server's computer (from its next restart)."""
        on = bool(on)
        if self._backend.mode == "connected":
            if self._server is None:
                self._say("The server's settings aren't loaded yet")
                return
            server, revision, tmdb_key, _ = self._server
            self._commit(self._targets, "Saved. It applies when the server restarts.",
                         server=(server, revision, tmdb_key, on))
            return
        from .. import config, devices
        from ..config import save_config
        try:
            with devices.locked():
                updated = deepcopy(config.CFG)
                updated.setdefault("server", {})["vlc"] = on
                (self._save_config or save_config)(updated)
                config.CFG = updated
        except Exception as exc:                     # noqa: BLE001 - shown to the user
            self._say(f"Couldn't save: {exc}")
            return
        self._say("Saved. It applies when the server restarts.")

    def _say(self, text):
        self._status = text
        self.changed.emit()

    # ── load and save ──────────────────────────────────────────────────────

    @Slot()
    def load(self, then=None):
        """``then()``: after the server's settings loaded (connected)."""
        if self._backend.mode != "connected":
            from .. import config
            self._targets, self._owners = deepcopy(config.CFG.get("targets", [])), None
            self._sources = deepcopy(config.CFG.get("sources", []))
            self._loaded = True
            self.changed.emit()
            return
        self._busy = True
        self._say("Loading the server's TVs…")

        def loaded(result):
            self._busy = False
            if not isinstance(result, dict) or result.get("ok") is not True \
                    or not isinstance(result.get("targets"), list):
                error = str((result or {}).get("error", "no answer")
                            if isinstance(result, dict) else "no answer")
                client = getattr(getattr(self._backend, "controller", None), "client", None)
                self._admin_needed = getattr(client, "needs_admin", False) is True
                if self._admin_needed:               # nothing is wrong: most computers have no code
                    log.info("TVs: without the server's admin code they're shown, not changed here")
                else:
                    log.warning("TVs: couldn't load the server's settings: %s", error)
                    if self._loaded:
                        # What was loaded before stays. The status's list says less
                        # about each TV: saved, it would erase the rest. (If the
                        # settings changed since, the server refuses to save them.)
                        self._say(f"Couldn't load the server's settings: {error}")
                        return
                self._loaded, self._server = False, None
                self._targets, self._owners = self._status_targets(), {}
                self._say("To add or change this server's TVs, enter its admin code"
                          if self._admin_needed else f"Couldn't load the server's settings: {error}")
                return
            self._targets, self._owners = result["targets"], result.get("owners") or {}
            self._server = (result.get("server"), result.get("revision"),
                            str(result.get("tmdb_key", "")), result.get("server_vlc") is True)
            self._loaded, self._admin_needed = True, False
            self._say("")
            if then is not None:
                then()
        self._server_call("setup_get", loaded)

    def _status_targets(self):
        """The server's TVs as its status lists them (names, types,
        addresses), for showing and for telling a scanned TV is already
        there, when its settings can't be read."""
        out = []
        for t in (self._backend.status or {}).get("targets") or []:
            if not isinstance(t, dict) or t.get("type") == "local_vlc":
                continue
            name = re.sub(r"( \((Cast|VLC|DLNA/UPnP|AIRPLAY|unavailable)\))+$", "",
                          str(t.get("name") or ""))
            out.append({"type": t.get("type") or "cast", "name": name,
                        "addr": str(t.get("addr") or ""), "hidden": t.get("hidden") is True,
                        "only_listed": True})      # (whether its remote is paired isn't said)
        return out

    def _changed_elsewhere(self):
        """Standalone: whether a phone added a TV, say, since they were read."""
        from .. import config
        return (self._backend.mode != "connected" and self._loaded
                and (config.CFG.get("targets", []), config.CFG.get("sources", []))
                != (self._targets, self._sources))

    def _people_changed(self, status):
        if self._changed_elsewhere():
            self.load()
        everybody = [p["id"] for p in people_rows(status, None)]
        if everybody != self._everybody:
            self._everybody = everybody
            self.changed.emit()

    @Slot(int, str)
    def setWho(self, index, who):                        # noqa: N802 - Qt/QML name
        """Whom a screen is for: "" for everyone, else that person is added, or
        taken off when it's for them already (the last one stays)."""
        if not 0 <= index < len(self._targets):
            return
        target = self._targets[index]
        now = access.people(target, self._everybody, self._targets, self._owners) or []
        said = ([p for p in now if p != who] if who in now else now + [who]) if who else access.EVERYONE
        if not said:
            self._say("Choose someone else first, or everyone")
            return
        if self._backend.mode == "connected":
            if self._server is None:
                self._say("The server's settings aren't loaded yet")
                return

            def saved(result):
                result = result if isinstance(result, dict) else {}
                self._busy = False
                if result.get("ok") is not True:
                    error = "The server didn't save it: " + str(result.get("error", "no answer"))
                    self._say(error)
                    self.load(lambda: self._say(error))     # what the server really has
                    return
                self._backend.refresh()
                self.load()                              # (its settings are at a new revision)
            self._busy = True
            self._say("Saving to the server…")
            whose = ({"addr": target.get("addr"), "owner": self._owners.get(target.get("addr"))}
                     if target.get("type") == "pc" else {})
            self._server_call("screen_people", saved, revision=self._server[1], index=index, people=said,
                              **whose)
            return
        from .. import config
        try:
            access.set_people(index, said)
        except (OSError, ValueError) as exc:
            self._say(f"Couldn't save: {exc}")
            return
        self._targets = deepcopy(config.CFG.get("targets", []))
        self._backend.refresh()
        self._say("")

    @Slot()
    def enterAdminCode(self, then=None):
        """The admin-code step (the same flow as Settings → Server and
        phone), then load the server's settings and run ``then()``."""
        client = getattr(getattr(self._backend, "controller", None), "client", None)
        if self._flows is None or client is None:
            return
        self._flows.start(f"Manage {client.host}", server_flows.admin_flow(client),
                          lambda _: (self.load(then), self.codeEntered.emit()))

    def _managed(self, then):
        """Whether TVs can be added here now. If that needs the server's admin
        code: that step first, then ``then()``. (A search from here shows every
        TV, and some of the server's may be only for others.)"""
        if not self.readOnly:
            return True
        if self._admin_needed:
            self.enterAdminCode(then)
        else:
            self.load(then)
        return False

    def _server_call(self, action, callback, **payload):
        controller = getattr(self._backend, "controller", None)
        if controller is None:
            callback({"ok": False, "error": "Not connected to a VizGui server"})
            return
        server = (self._server[0] if self._server else None) \
            or (controller.snapshot or {}).get("server") or {}

        def work():
            try:
                return controller.client.manage_sources(server, action, **payload)
            except Exception as exc:                 # noqa: BLE001 - shown to the user
                return {"ok": False, "error": str(exc) or "Server setup is unavailable"}
        self._run(work, callback)

    def _commit(self, targets, done_text, sources=None, then=None, server=None):
        """Save ``targets`` (and, standalone, ``sources``); keep them only
        once saved, so a failed save leaves the lists as they were.
        ``then()``: after it saved. ``server``: its other settings, changed."""
        if self._changed_elsewhere():
            self.load()
            self._say("Your TVs or folders were changed meanwhile, so nothing was saved. Try again")
            return
        if self._backend.mode != "connected":
            from .. import config
            from ..config import save_config
            sources = self._sources if sources is None else sources
            cfg = config.CFG
            previous = (deepcopy(cfg.get("targets", [])), deepcopy(cfg.get("sources", [])))
            cfg["targets"], cfg["sources"] = targets, sources
            try:
                (self._save_config or save_config)(cfg)
            except Exception as exc:                 # noqa: BLE001 - shown to the user
                cfg["targets"], cfg["sources"] = previous
                self._say(f"Couldn't save: {exc}")
                return
            self._targets, self._sources = targets, sources
            engine = getattr(self._backend, "engine", None)
            if engine is not None:
                engine.init_target()
            self._backend.refresh()
            self._say(done_text)
            self.saved.emit()
            if then is not None:
                then()
            return
        if self._server is None:
            log.warning("TVs: not saved, the server's settings aren't loaded")
            self._say("The server's settings aren't loaded yet")
            return
        server, revision, tmdb_key, server_vlc = server or self._server
        self._busy = True
        self._say("Saving to the server…")

        def saved(result):
            self._busy = False
            if not isinstance(result, dict) or result.get("ok") is not True:
                error = str((result or {}).get("error", "no answer")
                            if isinstance(result, dict) else "no answer")
                log.warning("TVs: the server didn't save them: %s", error)
                self._say("The server didn't save it: " + error)
                # Show what the server really has, keeping the reason on screen.
                self.load(lambda: self._say("The server didn't save it: " + error))
                return
            self._targets = targets
            self._server = (server, result.get("revision", revision), tmdb_key, server_vlc)
            self._backend.refresh()
            self._say(done_text)
            self.saved.emit()
            if then is not None:
                then()
        self._server_call("setup_save", saved, revision=revision, targets=targets,
                          tmdb_key=tmdb_key, server_vlc=server_vlc)

    # ── TVs ────────────────────────────────────────────────────────────────

    @Slot()
    def scan(self):
        if self._scanning or not self._managed(self.scan):
            return
        self._scanning = True
        self._found = []
        self._say("Looking for TVs on your network…")
        discover = self._discover
        if discover is None:
            from ..chromecast import discover
        def done(scan):
            self._scanning = False
            to_add, message = discovery_plan(
                scan, [], button="Find TVs",
                add_hint="If you know its IP address, add it under “Add by address”.")
            have = {t.get("addr") for t in self._targets if t.get("type") == "cast"}
            devices = (scan or {}).get("devices") if isinstance(scan, dict) else scan
            self._found = [{"name": d.get("name") or d.get("addr"), "addr": d.get("addr", ""),
                            "cast_port": d.get("cast_port", "8009"), "uuid": d.get("uuid") or "",
                            "added": d.get("addr") in have}
                           for d in (devices or []) if isinstance(d, dict) and d.get("addr")]
            if self._found:
                new = sum(1 for d in self._found if not d["added"])
                self._say(f"Found {len(self._found)} TV{'s' if len(self._found) != 1 else ''}"
                          + (f", {new} not added yet" if new and new != len(self._found) else ""))
            else:
                self._say(message or "No TVs found. Make sure the TV is on.")
        self._run(discover, done)

    @Slot(int)
    def addFound(self, index):
        if not 0 <= index < len(self._found) or self._busy:
            return
        d = self._found[index]
        if any(t.get("type") == "cast" and t.get("addr") == d["addr"] for t in self._targets):
            return
        target = {"type": "cast", "name": d["name"], "addr": d["addr"],
                  "cast_port": d.get("cast_port") or "8009"}
        if d.get("uuid"):
            target["uuid"] = d["uuid"]
        self._add_target(target)

    def _add_target(self, target):
        """Add a Cast TV: marked added in the scan only once it's saved, then
        offered remote pairing. Connected without the admin code: that step
        first, then the add."""
        if not self._managed(lambda: self._add_target(target)):
            return
        addr = target["addr"]
        if any(t.get("type") == "cast" and t.get("addr") == addr for t in self._targets):
            self._say(f"{target['name']} is already in your TVs")
            return
        known = next((n for n, t in enumerate(self._targets)
                      if t.get("type") == "cast" and same_tv(t, target)), None)
        if known is not None:                # the router gave it a new address
            targets = deepcopy(self._targets)
            targets[known] = moved_to(targets[known], target)

            def moved():
                self._found = [dict(d, added=True) if d.get("addr") == addr else d for d in self._found]
                self.changed.emit()
            self._commit(targets, f"{targets[known].get('name') or 'The TV'} is at a new address: saved it",
                         then=moved)
            return

        def added():
            self._found = [dict(d, added=True) if d.get("addr") == addr else d for d in self._found]
            self.changed.emit()
            at = next((n for n, t in enumerate(self._targets)
                       if t.get("type") == "cast" and t.get("addr") == addr), -1)
            if at >= 0:
                self.pairRemote(at)          # offered: the window asks what kind of TV it is
        self._commit(self._targets + [target], self._added(target), then=added)

    def _added(self, target):
        """"Added Den TV", and whether that's a TV that was there already."""
        twin = next((t for t in self._targets if one_tv(t, target)), None)
        return f"Added {target['name']}" + ("" if twin is None else (
            f". It's the same TV as {twin.get('name') or 'the one'} "
            f"({KIND_LABELS.get(twin.get('type', 'cast'), '?')}), so they count as one screen"))

    @Slot(str)
    def addByAddress(self, text):
        """Add a Cast TV by its IP address, once it's been checked to answer
        there. Connected: the check runs from this computer, which for a
        server on another computer is only a good guess at what it sees."""
        from ..chromecast import parse_tv_address
        if self._checking or self._busy:
            return
        try:
            ip, _ = parse_tv_address(text)
        except ValueError as exc:
            self._say(str(exc))
            return
        if any(t.get("type") == "cast" and t.get("addr") == ip for t in self._targets):
            self._say(f"{ip} is already in your TVs")
            return
        if not self._managed(lambda: self.addByAddress(text)):
            return
        self._checking = True
        self._say(f"Checking {ip}…")
        probe = self._probe
        if probe is None:
            from ..chromecast import probe_tv as probe

        def checked(result):
            self._checking = False
            if not isinstance(result, dict) or not result.get("ok"):
                self._say((result or {}).get("error") if isinstance(result, dict)
                          else "Couldn't reach that address")
                return
            d = result["device"]
            if any(t.get("type") == "cast" and t.get("addr") == d["addr"] for t in self._targets):
                self._say(f"{d['addr']} is already in your TVs")
                return
            target = {"type": "cast", "name": d["name"], "addr": d["addr"],
                      "cast_port": d.get("cast_port") or "8009"}
            if d.get("uuid"):
                target["uuid"] = d["uuid"]
            self._add_target(target)
        self._run(lambda: probe(text), checked)

    @Slot()
    def addVlc(self):
        if not any(t.get("type") == "vlc" for t in self._targets):
            self._commit(self._targets + [{"type": "vlc", "name": "VLC (this PC)"}],
                         "Added VLC on this PC")

    @Slot(int, str)
    def rename(self, index, name):
        name = " ".join((name or "").split())
        if not 0 <= index < len(self._targets) or not name or len(name) > 80:
            return
        targets = deepcopy(self._targets)
        targets[index]["name"] = name
        self._commit(targets, f"Renamed to {name}")

    @Slot(int)
    def remove(self, index):
        if not 0 <= index < len(self._targets):
            return
        name = self._targets[index].get("name") or "the TV"
        self._commit(self._targets[:index] + self._targets[index + 1:], f"Removed {name}")

    @Slot(int)
    def forgetRemote(self, index):
        if 0 <= index < len(self._targets):
            targets = deepcopy(self._targets)
            targets[index] = tvremote.without_tv(targets[index])
            self._commit(targets, "Remote keys unpaired")

    # ── remote keys: any brand, step by step in the flow window ──────────

    @Slot(int)
    def pairRemote(self, index):
        if self._flows is None or not 0 <= index < len(self._targets) \
                or not self._targets[index].get("addr"):
            return
        target = deepcopy(self._targets[index])
        addr, name = target["addr"], target.get("name") or "the TV"

        def paired(result):
            # Find it again (the list may have changed) and add only the
            # pairing, so a rename meanwhile isn't undone.
            at = next((n for n, t in enumerate(self._targets)
                       if t.get("type") == "cast" and t.get("addr") == addr), -1)
            if at < 0:
                self._say(f"{name} was removed meanwhile; nothing was saved")
                return
            targets = deepcopy(self._targets)
            targets[at] = tvpairing.with_pairing(targets[at], tvpairing.pairing_fields(result))
            self._commit(targets, f"Paired: the remote keys now control {name}")
        self._flows.start(f"Pair {name}'s remote keys",
                          tvpairing.pair_tv(target, calls=self._pair_calls), paired)

    # ── AirPlay (experimental): find the TV, type its code ────────────────

    @Slot(str)
    def addAirplay(self, mode="auto"):
        if (self._flows is None or mode not in airplay_flow.MODES
                or not self._managed(lambda: self.addAirplay(mode))):
            return

        def added(target):
            self._commit(airplay_flow.with_target(self._targets, target), self._added(target))
        self._flows.start(f"Add an {airplay_flow.MODES[mode]} TV",
                          airplay_flow.add_airplay(mode, calls=self._airplay_calls), added)

    # ── media folders (standalone; the server's are managed in its window) ──

    @Slot()
    def chooseFolder(self):
        """The system folder picker (the classic window's), then addFolder."""
        from ..qtpopups import directory_input
        directory_input(None, self.addFolder)

    @Slot(str)
    def addFolder(self, path):
        path = os.path.expanduser((path or "").strip())
        if path.startswith("file://"):
            from urllib.parse import unquote, urlparse
            path = unquote(urlparse(path).path)
        if self._backend.mode == "connected" or not os.path.isdir(path):
            self._say("Choose an existing folder")
            return
        real = os.path.realpath(path)
        if any(os.path.realpath(s.get("path", "")) == real for s in self._sources if s.get("path")):
            self._say("That folder is already a source")
            return
        name = os.path.basename(real.rstrip(os.sep)) or real
        self._commit(self._targets, f"Added {name}", sources=self._sources + [{"name": name, "path": real}])

    # ── network shares on this computer (the flow window's share form) ──

    def _share_test(self):
        if self._test_share is not None:
            return self._test_share
        from ..sources import mount_smb_entry
        return mount_smb_entry

    @Slot()
    def addShare(self):
        if self._flows is None or self._backend.mode == "connected":
            return

        def added(result):
            source = result["source"]
            self._commit(self._targets, f"Added {source['name']}", sources=self._sources + [source])
        self._flows.start("Add a network share", shares.share_flow(test=self._share_test()), added)

    @Slot(int)
    def editShare(self, index):
        if self._flows is None or self._backend.mode == "connected" \
                or not 0 <= index < len(self._sources) or self._sources[index].get("kind") != "smb":
            return
        from ..source_management import keep_smb_credentials
        old = deepcopy(self._sources[index])

        def edited(result):
            at = next((n for n, s in enumerate(self._sources) if s == old), -1)
            if at < 0:
                self._say("The shares changed meanwhile; nothing was saved")
                return
            source = keep_smb_credentials(result["source"], old, result["keep_credentials"])
            self._commit(self._targets, f"Saved {source['name']}",
                         sources=self._sources[:at] + [source] + self._sources[at + 1:])
        self._flows.start(f"Edit {old.get('name') or 'the share'}",
                          shares.share_flow(old, test=self._share_test(),
                                            merge=lambda s: keep_smb_credentials(s, old, True)),
                          edited)

    @Slot(int)
    def removeFolder(self, index):
        if self._backend.mode == "connected" or not 0 <= index < len(self._sources):
            return
        name = self._sources[index].get("name") or "the folder"
        self._commit(self._targets, f"Removed {name}",
                     sources=self._sources[:index] + self._sources[index + 1:])
