"""Local same-user source administration; the phone HTTP API cannot access it."""
import copy
import errno
import json
import os
import re
import secrets
import socket
import socketserver
import stat
import struct
import threading
import time

try:
    import fcntl
except ImportError:  # Windows has no local Linux peer-credential channel.
    fcntl = None

from . import access, chromecast, computers, config, devices, library, sandbox, server_identity, smb
from .source_management import keep_smb_credentials, public_sources, validate_new_source

MAX_REQUEST = 65536
SOCKET_NAME = "vizgui-source-admin.sock"
SOCKET_SUFFIX_ENV = "VIZGUI_SOURCE_ADMIN_SUFFIX"


def _socket_name():
    """Keep production's fixed name unless an instance explicitly opts in."""
    suffix = os.environ.get(SOCKET_SUFFIX_ENV, "")
    if not suffix:
        return SOCKET_NAME
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", suffix):
        raise RuntimeError("Invalid source administration socket suffix")
    return f"vizgui-source-admin-{suffix}.sock"


def socket_path():
    if fcntl is None or not hasattr(socket, "SO_PEERCRED") or not hasattr(os, "getuid"):
        raise RuntimeError("Local source administration requires Linux")
    runtime = sandbox.runtime_dir() or f"/run/user/{os.getuid()}"
    info = os.lstat(runtime)
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or info.st_mode & 0o077):
        raise RuntimeError("User runtime directory is not private")
    return os.path.join(runtime, _socket_name())


CHANGED = "Sources changed; refresh and try again"


class SourceManager:
    """All access is serialized on the headless controller's owner thread."""
    def __init__(self, controller=None):
        self.revision = 0
        self.controller = controller
        self._screens = None             # the list that goes with this revision

    def _look_again(self):
        """The list of screens also changes elsewhere: a phone adds a TV, or it's
        said who can use one. An older copy of it, in a window that was open
        meanwhile, must not be saved over that."""
        screens = config.CFG.get("targets", [])
        if self._screens is not None and screens != self._screens:
            self._new_revision()
        self._screens = copy.deepcopy(screens)

    def _new_revision(self):
        self.revision += 1
        self._screens = copy.deepcopy(config.CFG.get("targets", []))
        if self.controller is not None:
            self.controller.engine._sources_revision = self.revision

    @staticmethod
    def _changed_on_disk():
        """Why the settings can't be saved now, or "". A desktop app on this
        computer may have changed the rest (who's watching on it, say). That
        isn't edited here, and save_config keeps it."""
        try:
            with open(config.CONFIG_PATH, encoding="utf-8") as f:
                disk = json.load(f)
        except (OSError, ValueError):
            disk = None
        if not isinstance(disk, dict):
            return "Server configuration cannot be verified"
        if any(disk.get(key, empty) != config.CFG.get(key, empty) for key, empty in (
                ("sources", []), ("targets", []), ("library", {}), ("server", {}))):
            return "Server configuration changed on disk; no changes were saved"
        return ""

    def _is_newest(self, request):
        return type(request.get("revision")) is int and request["revision"] == self.revision

    def handle(self, request, source=None, deadline=None, local=True):
        if not isinstance(request, dict):
            return {"ok": False, "error": "Invalid request"}
        if deadline is not None and time.monotonic() >= deadline:
            return {"ok": False, "error": "Source request expired"}
        identity = server_identity.server_info()
        if request.get("server_id") != identity["id"] or request.get("instance_id") != identity["instance_id"]:
            return {"ok": False, "error": "Server connection changed"}
        self._look_again()
        action = request.get("action")
        if action == "list":
            return {"ok": True, "sources": public_sources(config.CFG["sources"]),
                    "revision": self.revision, "server": identity}
        if action == "setup_get":
            return {"ok": True, "targets": copy.deepcopy(config.CFG.get("targets", [])),
                    "owners": computers.owners(),      # (of the VLC on other computers)
                    "tmdb_key": str((config.CFG.get("library") or {}).get("tmdb_key", "")),
                    "server_vlc": (config.CFG.get("server") or {}).get("vlc") is True,
                    "revision": self.revision, "server": identity}
        if action in ("admin_code_get", "admin_code_new"):
            # The admin code is shown only on the server machine: never over
            # the network, where it would let anyone who sees it pair.
            if not local:
                return {"ok": False, "error": "Available only on the server machine"}
            web = config.CFG.get("web") or {}
            if action == "admin_code_new" or not web.get("admin_code") or not web.get("admin_token"):
                # Created the first time someone looks, never at startup.
                updated = copy.deepcopy(config.CFG)
                updated.setdefault("web", {})
                if action == "admin_code_new":
                    # Pairings in progress with the old code must not finish.
                    devices.revoke("admin")
                    updated["web"]["admin_code"] = config.new_admin_code()
                    updated["web"]["admin_token"] = secrets.token_urlsafe(32)  # un-pairs admins
                else:
                    config.ensure_admin_secrets(updated)
                try:
                    config.save_config(updated)
                except (OSError, ValueError, TypeError):
                    return {"ok": False, "error": "Could not save server configuration"}
                config.CFG = updated
                web = updated["web"]
                if self.controller is not None:
                    self.controller.reset_admin_lockout()
            return {"ok": True, "code": str(web.get("admin_code", "")), "server": identity}
        if action in ("pairing_get", "pairing_new"):
            not_saved = None
            if action == "pairing_new":
                if self.controller is None:
                    return {"ok": False, "error": "Pairing is unavailable"}
                try:
                    self.controller.engine.new_pairing()   # rotates token + PIN, saves
                except (OSError, ValueError, TypeError):
                    # Revoked live but not on disk: report it, never success.
                    # The new pairing still goes back so this desktop can
                    # switch to the token the server now accepts.
                    not_saved = self.controller.engine.NEW_PAIRING_NOT_SAVED
            from .net import local_ip
            web = config.CFG.get("web") or {}
            reply = {"ok": not_saved is None, "pin": str(web.get("pin", "")),
                     "token": str(web.get("token", "")),
                     "port": int(web.get("port", 8950) or 8950), "host": local_ip(),
                     "whose": self.controller.engine.pairing_for() if self.controller else "",
                     "server": identity}
            if not_saved:
                reply["error"] = not_saved
            return reply
        if action == "devices_list":
            return {"ok": True, "devices": devices.listing(), "server": identity}
        if action == "device_remove":
            try:
                removed = devices.remove(str(request.get("id", "")))
            except (OSError, ValueError, TypeError):
                return {"ok": False, "error": "Could not save server configuration"}
            if not removed:
                return {"ok": False, "error": "That device is no longer paired"}
            return {"ok": True, "devices": devices.listing(), "server": identity}
        if action in ("pairing_for", "device_owner", "screen_people"):
            try:
                if action == "pairing_for" and self.controller is not None:
                    self.controller.engine.pair_for(str(request.get("who") or ""))
                elif action == "device_owner" and not access.set_owner(
                        str(request.get("id", "")), str(request.get("who") or "")):
                    return {"ok": False, "error": "That device is no longer paired"}
                elif action == "screen_people":
                    if not self._is_newest(request):   # (else its number may be another screen's)
                        return {"ok": False, "error": CHANGED}
                    if not_ours := self._changed_on_disk():
                        return {"ok": False, "error": not_ours}
                    if ("owner" in request          # (given to someone else since it was read)
                            and request["owner"] != computers.owners().get(request.get("addr"))):
                        return {"ok": False, "error": CHANGED}
                    access.set_people(request.get("index"), request.get("people"))
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            except (OSError, TypeError):
                return {"ok": False, "error": "Could not save server configuration"}
            if action == "pairing_for":
                return self.handle({**request, "action": "pairing_get"}, local=local)
            return {"ok": True, "devices": devices.listing(), "server": identity,
                    "targets": copy.deepcopy(config.CFG.get("targets", []))}
        if action == "library_rename":
            try:
                rename = library.validate_override(
                    request.get("oids"), request.get("title"), request.get("year"))
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        elif not self._is_newest(request):
            return {"ok": False, "error": CHANGED}
        if not_ours := self._changed_on_disk():
            return {"ok": False, "error": not_ours}
        updated = copy.deepcopy(config.CFG)
        if action == "add" and source is not None:
            updated["sources"].append(source)
        elif action == "remove":
            index = request.get("index")
            if type(index) is not int or not 0 <= index < len(updated["sources"]):
                return {"ok": False, "error": "Invalid source selection"}
            del updated["sources"][index]
        elif action == "edit" and source is not None:
            index = request.get("index")
            if type(index) is not int or not 0 <= index < len(updated["sources"]):
                return {"ok": False, "error": "Invalid source selection"}
            updated["sources"][index] = keep_smb_credentials(
                source, updated["sources"][index], request.get("keep_credentials") is True)
        elif action == "library_rename":
            library.set_override(updated, *rename)
            renamed = library.LIBRARY.keys_for(rename[0])
        elif action == "setup_save":
            try:
                updated["targets"] = chromecast.as_one(validate_targets(request.get("targets")))
                key = _setup_text(request.get("tmdb_key", ""))
                server_vlc = request.get("server_vlc")
                if server_vlc is not None and type(server_vlc) is not bool:
                    raise ValueError("Invalid setting")
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            if server_vlc is not None:
                server_cfg = updated.get("server")
                updated["server"] = dict(server_cfg) if isinstance(server_cfg, dict) else {}
                updated["server"]["vlc"] = server_vlc     # applies when the server restarts
            lib_cfg = updated.get("library")
            updated["library"] = dict(lib_cfg) if isinstance(lib_cfg, dict) else {}
            key_changed = updated["library"].get("tmdb_key", "") != key.strip()
            updated["library"]["tmdb_key"] = key.strip()
        else:
            return {"ok": False, "error": "Invalid action"}
        if deadline is not None and time.monotonic() >= deadline:
            return {"ok": False, "error": "Source request expired"}
        try:
            config.save_config(updated)
        except (OSError, ValueError, TypeError):
            return {"ok": False, "error": "Could not save server configuration"}
        previous_targets = config.CFG.get("targets", [])
        config.CFG = updated
        if action == "library_rename":
            from . import artwork
            for key in set(renamed + library.LIBRARY.keys_for(rename[0])):
                artwork.forget(key)
            return {"ok": True, "server": identity}
        self._new_revision()
        if self.controller is not None and action == "setup_save":
            self.controller.targets_updated(previous_targets)
        if action == "setup_save":
            if key_changed:
                from . import artwork
                artwork.forget_misses()
            return {"ok": True, "revision": self.revision, "server": identity}
        return {"ok": True, "sources": public_sources(updated["sources"]),
                "revision": self.revision, "server": identity}


def _setup_text(value):
    if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise ValueError("Invalid setting")
    return value


def validate_targets(targets):
    """Playback targets as edited by Setup: flat dicts of JSON scalars."""
    if not isinstance(targets, list) or len(targets) > 64:
        raise ValueError("Invalid playback targets")
    result = []
    for target in targets:
        if not isinstance(target, dict) or not isinstance(target.get("type"), str):
            raise ValueError("Invalid playback target")
        clean = {}
        for key, value in target.items():
            if not isinstance(key, str) or len(key) > 64:
                raise ValueError("Invalid playback target")
            if isinstance(value, str):
                value = _setup_text(value)
            elif value is not None and type(value) not in (bool, int, float):
                raise ValueError("Invalid playback target")
            clean[key] = value
        result.append(clean)
    return result


def _same_user(connection):
    credentials = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    _, uid, _ = struct.unpack("3i", credentials)
    return uid == os.getuid()


def dispatch(controller, manager, request, *, local):
    """Validate and run one admin request on the controller's owner thread.
    Shared by the local socket and authenticated network administration."""
    try:
        if not isinstance(request, dict):
            raise ValueError("Invalid request")
        if request.get("action") == "server_stop":
            # Same-user local socket only: how a Flatpak (no systemd) stops it.
            if not local:
                return {"ok": False, "error": "Available only on the server machine"}
            controller.stop()
            return {"ok": True}
        if request.get("action") == "diagnostics":
            # Runs here, not on the playback thread: it can take a few seconds.
            identity = server_identity.server_info()
            if (request.get("server_id") != identity["id"]
                    or request.get("instance_id") != identity["instance_id"]):
                return {"ok": False, "error": "Server connection changed"}
            from . import diagnostics
            return {"ok": True, "report": diagnostics.collect("server"), "server": identity}
        source = (validate_new_source(request.get("source"))
                  if request.get("action") in ("add", "edit") else None)
        deadline = time.monotonic() + 10
        return controller.call(manager.handle, request, source, deadline, local,
                               timeout=12)
    except smb.SmbInputError as exc:
        # Names the field, never its value (smb.py), so the client can say what to fix.
        return {"ok": False, "error": str(exc)}
    except (ValueError, TypeError):
        return {"ok": False, "error": "Invalid source or request"}
    except TimeoutError:
        return {"ok": False, "outcome": "uncertain",
                "error": "Result uncertain; refresh before retrying"}
    except Exception:
        return {"ok": False, "error": "Source administration unavailable"}


class _Handler(socketserver.StreamRequestHandler):
    def handle(self):
        try:
            self.connection.settimeout(3)
            if not _same_user(self.connection):
                return
            line = self.rfile.readline(MAX_REQUEST + 1)
            if len(line) > MAX_REQUEST or not line.endswith(b"\n"):
                return
            request = json.loads(line)
            if not isinstance(request, dict):
                return
        except OSError:
            return
        except (ValueError, TypeError):
            response = {"ok": False, "error": "Invalid source or request"}
        else:
            response = dispatch(self.server.controller, self.server.manager, request, local=True)
        self.wfile.write(json.dumps(response).encode() + b"\n")


class _Server(socketserver.ThreadingMixIn,
              getattr(socketserver, "UnixStreamServer", socketserver.TCPServer)):
    daemon_threads = True
    allow_reuse_address = False


def start(controller):
    path = socket_path()
    lock_fd = os.open(path + ".lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(lock_fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RuntimeError("Unsafe source administration lock")
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            old = os.lstat(path)
        except FileNotFoundError:
            old = None
        if old is not None:
            if not stat.S_ISSOCK(old.st_mode) or old.st_uid != os.getuid():
                raise RuntimeError("Unsafe existing source administration socket")
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(1)
                result = probe.connect_ex(path)
            if result != errno.ECONNREFUSED:
                raise RuntimeError("Source administration socket is already in use")
            os.unlink(path)
        server = _Server(path, _Handler)
        server.controller = controller
        server.manager = getattr(controller, "source_manager", None) or SourceManager(controller)
        os.chmod(path, 0o600)
        identity = os.lstat(path)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
    except Exception:
        if "server" in locals():
            server.server_close()
        os.close(lock_fd)
        raise
    return server, path, (identity.st_dev, identity.st_ino), lock_fd


def close(handle):
    server, path, identity, lock_fd = handle
    server.shutdown()
    server.server_close()
    try:
        current = os.lstat(path)
        if (current.st_dev, current.st_ino) == identity and stat.S_ISSOCK(current.st_mode):
            os.unlink(path)
    except OSError:
        pass
    finally:
        os.close(lock_fd)


def request(host, expected_server, action, **payload):
    if host not in ("127.0.0.1", "localhost", "::1"):
        raise RuntimeError("Source management is available only on the server machine")
    if not expected_server or not expected_server.get("id") or not expected_server.get("instance_id"):
        raise RuntimeError("Connect to an updated server before managing sources")
    data = {"action": action, "server_id": expected_server["id"],
            "instance_id": expected_server["instance_id"], **payload}
    encoded = json.dumps(data).encode() + b"\n"
    if len(encoded) > MAX_REQUEST:
        raise ValueError("Source request is too large")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(15)
        conn.connect(socket_path())
        conn.sendall(encoded)
        with conn.makefile("rb") as stream:
            line = stream.readline(MAX_REQUEST + 1)
        if len(line) > MAX_REQUEST or not line.endswith(b"\n"):
            raise RuntimeError("Invalid source administration response")
        result = json.loads(line)
    if not isinstance(result, dict):
        raise RuntimeError("Invalid source administration response")
    return result


def _connect(timeout):
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    conn.settimeout(timeout)
    try:
        conn.connect(socket_path())
    except Exception:
        conn.close()
        raise
    return conn


def server_running():
    """A headless server on this machine is answering its local socket."""
    try:
        _connect(1).close()
        return True
    except (OSError, RuntimeError):
        return False


def stop_server(wait=10.0):
    """Ask the local headless server to exit; True once it has."""
    try:
        with _connect(5) as conn:
            conn.sendall(json.dumps({"action": "server_stop"}).encode() + b"\n")
            with conn.makefile("rb") as stream:
                stream.readline(MAX_REQUEST + 1)
    except (OSError, RuntimeError):
        return not server_running()
    end = time.monotonic() + wait
    while time.monotonic() < end:
        if not server_running():
            return True
        time.sleep(0.2)
    return False
