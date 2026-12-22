"""Native TV and media-folder setup for QML: find and add TVs, pair a Vizio's
remote keys, rename and remove TVs, add and remove local media folders.

Every change is saved at once (no separate Save step): to config.json in
standalone mode, to the server's settings (setup_save, the same action the
classic Setup window uses) when connected. The rarer flows (Samsung / LG /
Google TV pairing, network shares, the server's folders) stay in the classic
windows, opened from Settings."""
import os
from copy import deepcopy

from PySide6.QtCore import Property, QObject, Signal, Slot

from .. import tvremote
from ..helpers import discovery_plan
from ..qtasync import run_async

KIND_LABELS = {"cast": "Cast", "vlc": "VLC", "dlna": "DLNA/UPnP", "airplay": "AirPlay"}
VIZIO_PORT = "7345"


def target_row(target):
    kind = target.get("type", "?")
    remote = tvremote.paired_label(target)
    parts = [KIND_LABELS.get(kind, kind.upper())]
    if target.get("addr"):
        parts.append(str(target["addr"]))
    parts.append(f"remote keys: {remote}" if remote else
                 "remote keys not paired" if kind == "cast" else "")
    return {"name": target.get("name") or KIND_LABELS.get(kind, kind), "kind": kind,
            "addr": target.get("addr", ""), "detail": " · ".join(p for p in parts if p),
            "paired": bool(remote), "canPair": kind == "cast" and bool(target.get("addr"))}


def source_row(source):
    smb = source.get("smb") if isinstance(source.get("smb"), dict) else None
    if source.get("kind") == "smb" or smb:
        where = "network share" + (f" · {smb.get('host')}/{smb.get('share')}" if smb else "")
    else:
        where = source.get("path", "")
    return {"name": source.get("name") or source.get("path") or "?", "detail": where,
            "network": bool(smb or source.get("kind") == "smb")}


class SetupModel(QObject):
    changed = Signal()
    saved = Signal()

    def __init__(self, backend, parent=None, run=run_async, discover=None,
                 pair_start=None, pair_finish=None, save_config=None):
        super().__init__(parent)
        self._backend = backend
        self._run = run
        self._discover = discover
        self._pair_start = pair_start
        self._pair_finish = pair_finish
        self._save_config = save_config
        self._targets = []
        self._sources = []
        self._server = None              # connected: (identity, revision, tmdb_key, server_vlc)
        self._loaded = False
        self._busy = False
        self._status = ""
        self._found = []
        self._scanning = False
        self._pairing = None             # {"index", "addr", "port", "token", "challenge"}

    # ── state for QML ──────────────────────────────────────────────────────

    connected = Property(bool, lambda self: self._backend.mode == "connected", constant=True)
    loaded = Property(bool, lambda self: self._loaded, notify=changed)
    busy = Property(bool, lambda self: self._busy, notify=changed)
    status = Property(str, lambda self: self._status, notify=changed)
    scanning = Property(bool, lambda self: self._scanning, notify=changed)
    targets = Property("QVariantList", lambda self: [target_row(t) for t in self._targets],
                       notify=changed)
    sources = Property("QVariantList", lambda self: [source_row(s) for s in self._sources],
                       notify=changed)
    found = Property("QVariantList", lambda self: list(self._found), notify=changed)
    hasVlc = Property(bool, lambda self: any(t.get("type") == "vlc" for t in self._targets),
                      notify=changed)
    pairingIndex = Property(int, lambda self: self._pairing["index"] if self._pairing else -1,
                            notify=changed)

    def _say(self, text):
        self._status = text
        self.changed.emit()

    # ── load and save ──────────────────────────────────────────────────────

    @Slot()
    def load(self):
        if self._backend.mode != "connected":
            from .. import config
            self._targets = deepcopy(config.CFG.get("targets", []))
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
                self._say("Couldn't load the server's settings: "
                          + str((result or {}).get("error", "no answer")
                                if isinstance(result, dict) else "no answer"))
                return
            self._targets = result["targets"]
            self._server = (result.get("server"), result.get("revision"),
                            str(result.get("tmdb_key", "")), result.get("server_vlc") is True)
            self._loaded = True
            self._say("")
        self._server_call("setup_get", loaded)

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

    def _commit(self, targets, done_text, sources=None):
        """Save ``targets`` (and, standalone, ``sources``); keep them only
        once saved, so a failed save leaves the lists as they were."""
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
            return
        if self._server is None:
            self._say("The server's settings aren't loaded yet")
            return
        server, revision, tmdb_key, server_vlc = self._server
        self._busy = True
        self._say("Saving to the server…")

        def saved(result):
            self._busy = False
            if not isinstance(result, dict) or result.get("ok") is not True:
                self._say("The server didn't save it: "
                          + str((result or {}).get("error", "no answer")
                                if isinstance(result, dict) else "no answer"))
                self.load()                           # show what the server really has
                return
            self._targets = targets
            self._server = (server, result.get("revision", revision), tmdb_key, server_vlc)
            self._backend.refresh()
            self._say(done_text)
            self.saved.emit()
        self._server_call("setup_save", saved, revision=revision, targets=targets,
                          tmdb_key=tmdb_key, server_vlc=server_vlc)

    # ── TVs ────────────────────────────────────────────────────────────────

    @Slot()
    def scan(self):
        if self._scanning:
            return
        self._scanning = True
        self._found = []
        self._say("Looking for TVs on your network…")
        discover = self._discover
        if discover is None:
            from ..chromecast import discover

        def done(scan):
            self._scanning = False
            to_add, message = discovery_plan(scan, [])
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
        self._found[index] = dict(d, added=True)
        self._commit(self._targets + [target], f"Added {d['name']}")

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

    # ── Vizio remote-key pairing: the TV shows a code, you type it here ──

    @Slot(int)
    def startPairing(self, index, port=VIZIO_PORT):
        if not 0 <= index < len(self._targets) or not self._targets[index].get("addr"):
            return
        addr = self._targets[index]["addr"]
        start = self._pair_start
        if start is None:
            from ..smartcast import sc_pair_start as start
        self._pairing = None
        self._say("Asking the TV for a code…")

        def work():
            try:
                return start(addr, port)
            except Exception as exc:                 # noqa: BLE001 - shown to the user
                return exc

        def done(result):
            if isinstance(result, Exception) or not isinstance(result, tuple):
                self._say("Couldn't start pairing. Is it a Vizio SmartCast TV, and is it on? "
                          f"({result})")
                return
            token, challenge = result
            self._pairing = {"index": index, "addr": addr, "port": port,
                             "token": token, "challenge": challenge}
            self._say("Type the code showing on the TV")
        self._run(work, done)

    @Slot(str)
    def finishPairing(self, code):
        pairing = self._pairing
        code = (code or "").strip()
        if not pairing or not code:
            return
        finish = self._pair_finish
        if finish is None:
            from ..smartcast import sc_pair_finish as finish
        self._say("Pairing…")

        def work():
            try:
                return finish(pairing["addr"], pairing["port"], pairing["token"], code,
                              pairing["challenge"])
            except Exception as exc:                 # noqa: BLE001 - shown to the user
                return exc

        def done(result):
            if isinstance(result, Exception) or not result:
                self._say(f"That didn't work: {result}. Check the code and try again.")
                return
            index = pairing["index"]
            if not 0 <= index < len(self._targets) or self._targets[index].get("addr") != pairing["addr"]:
                self._pairing = None
                self._say("The TV list changed; start pairing again")
                return
            targets = deepcopy(self._targets)
            target = tvremote.without_tv(targets[index])      # replaces another brand's pairing
            target["smartcast_host"] = f"{pairing['addr']}:{pairing['port']}"
            target["auth_token"] = result
            targets[index] = target
            self._pairing = None
            self._commit(targets, "Paired: the remote keys now control this TV")
        self._run(work, done)

    @Slot()
    def cancelPairing(self):
        self._pairing = None
        self._say("")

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

    @Slot(int)
    def removeFolder(self, index):
        if self._backend.mode == "connected" or not 0 <= index < len(self._sources):
            return
        name = self._sources[index].get("name") or "the folder"
        self._commit(self._targets, f"Removed {name}",
                     sources=self._sources[:index] + self._sources[index + 1:])
