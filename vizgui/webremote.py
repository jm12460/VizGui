"""Phone remote: a token-gated LAN web server serving the mobile page + a small
JSON API. Reads (status/browse) run on HTTP threads; writes go through
the injected controller dispatch (Qt bridge in GUI, command queue headless).
"""
import ipaddress
import json
import mimetypes
import os
import secrets
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler

from . import config
from .server_identity import server_info, sessions_info
from .paths import VIDEO_GLOBS
from .sources import source_path
from .chromecast import discover as discover_cast_devices
from . import access, artwork, computers, devices, history, profiles, securelink
from .playback import media
from .library import LIBRARY


class ServerStopping(RuntimeError):
    """The headless server is shutting down and can't run engine actions."""


with open(os.path.join(os.path.dirname(__file__), "remote.html"), encoding="utf-8") as _f:
    MOBILE_HTML = _f.read()


MAX_BODY = 64 * 1024           # same limit as the local admin socket


LOCAL_SUFFIXES = (".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain")


def host_allowed(host_header):
    """Requests must name this server by IP address, "localhost", or this
    machine's own name (or a name listed in web.allowed_hosts). A web page
    can point a name it controls at a LAN address (DNS rebinding); refusing
    unknown names keeps such pages from talking to the server."""
    if not host_header:
        return True                      # very old clients; browsers always send it
    host = host_header.strip().lower()
    if host.startswith("["):
        host = host[1:].split("]", 1)[0]
    elif host.count(":") == 1:
        host = host.split(":", 1)[0]
    host = host.rstrip(".")
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    if host == "localhost" or host.endswith(".localhost"):
        return True
    own = socket.gethostname().lower().split(".", 1)[0]
    if own and (host == own or any(host == own + suffix for suffix in LOCAL_SUFFIXES)):
        return True
    extra = (config.CFG.get("web") or {}).get("allowed_hosts") or []
    return isinstance(extra, list) and host in {str(h).lower().rstrip(".") for h in extra}


def origin_allowed(origin, host_header):
    """A browser sends Origin with cross-site requests; it must be this server."""
    if origin is None:
        return True
    parsed = urllib.parse.urlsplit(origin)
    return (parsed.scheme in ("http", "https") and bool(parsed.netloc)
            and parsed.netloc.lower() == (host_header or "").strip().lower())


# On every response: no other site may frame the remote (clickjacking taps on
# power or cast), browsers must not guess content types, and links out of the
# page don't carry its address.
SECURITY_HEADERS = (
    ("X-Frame-Options", "DENY"),
    ("Content-Security-Policy", "frame-ancestors 'none'"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
)


class _WebHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        for name, value in SECURITY_HEADERS:
            self.send_header(name, value)
        super().end_headers()

    def _send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj))

    @property
    def win(self):
        return self.server.win

    def _here(self):
        """Whether this computer itself is asking."""
        peer = self.client_address[0].removeprefix("::ffff:")
        return peer in ("127.0.0.1", "::1") or peer == self.connection.getsockname()[0].removeprefix("::ffff:")

    def _who(self, said=None):
        """Whose device asks, else the person picked on it (profiles.py).
        Call it after _authed."""
        return self.asking["who"] or profiles.resolve(said or self.headers.get("X-Viz-Profile"))

    def _authed(self):
        # header only - never accept the token in the URL (keeps it out of
        # logs/bookmarks); the page sends X-Viz-Token on every request.
        self.asking = access.asker(self.headers.get("X-Viz-Token", ""), self._here())
        return self.asking is not None

    def _theirs(self, answer):
        """Send what ``answer()`` finds for whose device this is. That can take
        a while: when it's someone else's by then, it's looked up for them."""
        for _ in range(3):
            asking, found = self.asking, answer()
            if not self._authed():
                return self._unauthorized()
            if self.asking == asking:
                return self._json(found)
        return self._json({"ok": False, "error": "This device was just changed. Try again"}, 503)

    def _unauthorized(self):
        again = access.pair_again(self.headers.get("X-Viz-Token", ""))
        return self._json({"ok": False, "error": "unauthorized",
                           **({"reason": "pair_again"} if again else {})}, 401)

    def _body(self):
        """The JSON request body. Raises ValueError for a missing, negative or
        oversized length so nobody can make the server buffer huge requests."""
        n = int(self.headers.get("Content-Length", 0))
        if not 0 <= n <= MAX_BODY:
            raise ValueError("bad length")
        return json.loads(self.rfile.read(n) or b"{}")

    def _refused(self, post=False):
        """Send 403 for requests from other web sites; True if refused."""
        if not host_allowed(self.headers.get("Host")):
            self._json({"ok": False, "error": "Open the remote using the server's IP address"}, 403)
            return True
        if post:
            ctype = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            # application/json can't be sent cross-site without a CORS check this
            # server never approves, so other pages can't post here at all.
            if (ctype != "application/json"
                    or not origin_allowed(self.headers.get("Origin"), self.headers.get("Host"))):
                self._json({"ok": False, "error": "forbidden"}, 403)
                return True
        return False

    def do_GET(self):
        self._guarded(self._get)

    def do_POST(self):
        self._guarded(self._post)

    def _guarded(self, handle):
        """Answer requests that race a server shutdown with 503, not a traceback."""
        try:
            handle()
        except ServerStopping:
            try:
                self._json({"ok": False, "error": "The server is restarting. "
                            "Try again in a moment."}, 503)
            except OSError:
                pass

    def _get(self):
        if self._refused():
            return
        u = urllib.parse.urlparse(self.path)
        if u.path in ("/", "/index.html"):
            return self._send(200, MOBILE_HTML, "text/html; charset=utf-8")
        if u.path.startswith("/media/"):
            return self._media(u.path[7:])
        if not self._authed():
            return self._unauthorized()
        if u.path == "/api/server":
            return self._json(server_info())
        if u.path == "/api/sessions":
            return self._json(sessions_info())
        if u.path in ("/api/status", "/api/sessions/default/status"):
            def status():
                who = self._who()
                return {**access.shown(self.win.web_status(who), who, self.asking), "server": server_info()}
            return self._theirs(status)
        if u.path == "/api/browse":
            q = urllib.parse.parse_qs(u.query)
            return self._json(web_browse(int(q.get("src", ["0"])[0]), q.get("sub", [""])[0]))
        if u.path == "/api/search":
            q = urllib.parse.parse_qs(u.query)
            return self._json(web_search(int(q.get("src", ["0"])[0]), q.get("q", [""])[0]))
        if u.path == "/api/scan":
            scan, who = discover_cast_devices(), self._who()
            # error/message say why nothing came back (not installed, timed out...)
            return self._json({"ok": True, **scan, "devices": [
                d for d in scan.get("devices") or [] if not access.hides(d, who, self.asking["sure"])]})
        if u.path == "/api/library":
            q = urllib.parse.parse_qs(u.query)
            return self._theirs(lambda: web_library(q.get("refresh", ["0"])[0] == "1", self._who()))
        if u.path == "/api/library/show":
            q = urllib.parse.parse_qs(u.query)
            return self._theirs(lambda: web_library_show(q.get("key", [""])[0], self._who()))
        if u.path == "/api/library/next":
            path = urllib.parse.parse_qs(u.query).get("path", [""])[0]
            if not web_path_ok(path):
                return self._json({"ok": False, "error": "File is not available"})
            return self._theirs(lambda: web_up_next(path, allowed=web_path_ok, who=self._who()))
        if u.path == "/api/library/movie":
            q = urllib.parse.parse_qs(u.query)
            return self._theirs(lambda: web_library_movie(q.get("key", [""])[0], self._who()))
        if u.path == "/api/tracks":
            return self._json(web_tracks(urllib.parse.parse_qs(u.query).get("path", [""])[0]))
        if u.path == "/api/art":
            q = urllib.parse.parse_qs(u.query)
            return self._art(q.get("key", [""])[0])
        if u.path == "/api/still":
            q = urllib.parse.parse_qs(u.query)
            return self._still(q.get("path", [""])[0])
        if u.path in ("/api/history", "/api/sessions/default/history"):
            def watched():
                items = self.win.web_history(self._who(), self.asking["sure"])
                return {"ok": True, "items": [i for i in items if not i.get("playing")],
                        "playing": next((i for i in items if i.get("playing")), None)}
            return self._theirs(watched)
        return self._send(404, "not found", "text/plain")

    def _post(self):
        if self._refused(post=True):
            return
        u = urllib.parse.urlparse(self.path)
        if u.path == "/api/secure/pair":
            return self._secure_pair()
        if u.path == "/api/admin":
            return self._admin()
        if u.path == "/api/pair":
            try:
                pin = str(self._body().get("pin", ""))
            except Exception:
                return self._json({"ok": False}, 400)
            return self._json(self.win.web_pair(
                pin, devices.describe(self.headers.get("User-Agent"))))
        if u.path == "/api/media":
            if not self._authed():
                return self._unauthorized()
            try:
                body = self._body()
                if not self._authed():           # (it can take a while to arrive)
                    return self._unauthorized()
                path = body.get("path") if isinstance(body, dict) else None
                if not isinstance(path, str) or not web_path_ok(path):
                    return self._json({"ok": False, "error": "File is not available"}, 400)
                # A phone's browser plays MP4/M4V/MOV; VLC on a desktop
                # (player "vlc") plays every video type the library lists.
                ext = os.path.splitext(path)[1].lower()
                allowed = (tuple(g[1:] for g in VIDEO_GLOBS) if body.get("player") == "vlc"
                           else (".mp4", ".m4v", ".mov"))
                if ext not in allowed:
                    return self._json({"ok": False, "error": "Phone playback currently supports MP4, M4V and MOV files only."}, 400)
                if body.get("subtitle") is not None:
                    path = subtitle_file(path, body["subtitle"])
                    if path is None:
                        return self._json({"ok": False, "error": "Subtitles are not available"}, 400)
                ticket = secrets.token_urlsafe(32)
                with self.server.media_lock:
                    now = time.monotonic()
                    self.server.media_tickets = {k: v for k, v in self.server.media_tickets.items() if v[1] > now}
                    if len(self.server.media_tickets) >= 128:
                        return self._json({"ok": False, "error": "Too many active media links"}, 429)
                    self.server.media_tickets[ticket] = (
                        os.path.realpath(path), now + 6 * 3600, self._link_owner())
                # Resume: where they are with it now (Engine.saved_place).
                place = ({"pos": self.win.web_place(path, self._who(), self.asking["sure"])}
                         if body.get("saved") is True else {})
                asking = self.asking
                if place and (not self._authed() or self.asking != asking):
                    return self._unauthorized()      # someone else's by now: that isn't their place
                return self._json({"ok": True, "url": "/media/" + ticket, **place})
            except (ValueError, OSError, TypeError):
                return self._json({"ok": False, "error": "Could not open file"}, 400)
        if u.path == "/api/computer":
            return self._computer()
        if u.path not in ("/api/cmd", "/api/sessions/default/cmd"):
            return self._send(404, "not found", "text/plain")
        if not self._authed():
            return self._unauthorized()
        expected_id = self.headers.get("X-Viz-Server-Id")
        expected_instance = self.headers.get("X-Viz-Instance-Id")
        if expected_id is not None or expected_instance is not None:
            info = server_info()
            if ((expected_id is not None and expected_id != info["id"])
                    or (expected_instance is not None
                        and expected_instance != info["instance_id"])):
                return self._json(
                    {"ok": False, "error": "Server connection changed"}, 409)
        try:
            body = self._body()
        except Exception:
            return self._json({"ok": False, "error": "bad body"}, 400)
        if not isinstance(body, dict):
            return self._json({"ok": False, "error": "bad body"}, 400)
        if not self._authed():                   # signed out, or someone else's, while it arrived
            return self._unauthorized()
        if str(body.get("kind", "")).startswith("source_"):
            return self._json({"ok": False, "error": "Source management requires local administration"}, 403)
        # A computer's report says who pressed Play there: someone else may have
        # been picked on it since. What's known of the device itself comes last,
        # whatever the request says.
        said, owner = body.get("who"), self.asking["who"]
        if owner or said or self.headers.get("X-Viz-Profile"):
            body["who"] = self._who(said)
        token, here, asking = self.headers.get("X-Viz-Token", ""), self._here(), self.asking
        body.update(sure=asking["sure"], locked=bool(owner),
                    still=lambda: access.asker(token, here) == asking)     # (when it's its turn)
        body.pop("other", None)
        if said and isinstance(said, str) and (not profiles.known(said) or owner and said != owner):
            body["other"] = True                 # it was someone else's, or for someone who's removed
        dispatch = getattr(self.win, "web_dispatch", None)
        if dispatch is not None:
            result = dispatch(body.get("kind", ""), body)
            if isinstance(result, dict):
                return self._json(result, 200 if result.get("ok") else 409)
        else:
            refused = getattr(self.win, "web_refused", None)
            refused = refused and refused(body.get("kind", ""), body)
            if refused:
                return self._json(refused, 409)
            self.win.web_bridge.do.emit(body.get("kind", ""), body)
        return self._json({"ok": True})

    def _json_body(self):
        try:
            body = self._body()
        except (ValueError, OSError):
            return None
        return body if isinstance(body, dict) else None

    def _secure_pair(self):
        """Pair a desktop over the encrypted port with the phone PIN or the
        admin code, without the code crossing the network (securelink.py)."""
        srv = self.server
        pairing = getattr(self.win, "pairing_secret", None)
        if not getattr(srv, "secure", False) or not callable(pairing):
            return self._send(404, "not found", "text/plain")
        body = self._json_body()
        if body is None:
            return self._json({"ok": False, "error": "bad body"}, 400)
        if body.get("step") == "start":
            kind = body.get("kind")
            if kind not in securelink.KINDS:
                return self._json({"ok": False, "error": "bad body"}, 400)
            # Read before the code: a rotation in between makes the exchange
            # stale (refused), never the other way round.
            generation = devices.generation(kind)
            whose = getattr(self.win, "pairing_refused", None)
            if callable(whose) and whose(kind):
                return self._json({"ok": False, "error": whose(kind)})
            found = pairing(kind)
            if found is None:
                return self._json({"ok": False, "error": (
                    "This server has no admin code yet. Open Settings → Server and phone → "
                    "Admin code on the server machine to see it." if kind == "admin"
                    else "Phone pairing is not set up on this server.")})
            code, secret, limiter = found
            refused = limiter.begin()
            if refused:
                return self._json(refused)
            try:
                reply, expected = securelink.server_reply(kind, code, srv.fingerprint,
                                                          body.get("t"))
            except ValueError:
                return self._json({"ok": False, "error": "bad body"}, 400)
            ident = srv.exchanges.add(kind, expected, secret, generation)
            if ident is None:
                return self._json({"ok": False, "error": "Too many pairings at once"}, 429)
            return self._json({"ok": True, "id": ident, **reply})
        if body.get("step") == "finish":
            taken = srv.exchanges.take_with_generation(body.get("id"))
            if taken is None or not securelink.same_secret(body.get("confirm", ""), taken[1]):
                return self._json({"ok": False, "error": "Pairing failed"})
            kind, _, secret, generation = taken
            revoked = {"ok": False, "error": (
                "The pairing code changed while pairing. Pair again with the new code.")}
            if devices.generation(kind) != generation:
                return self._json(revoked)
            issued = None
            if callable(secret):          # a token made for this device
                try:
                    secret = issued = secret(str(body.get("name") or "Desktop"))
                except devices.CodeChanged:
                    return self._json(revoked)
                except Exception:
                    return self._json({"ok": False, "error": "Could not save the pairing"})
            found = pairing(kind)
            # New PIN & QR or a new admin code may have run while the token was
            # being made: then take any new device back out and refuse.
            if (devices.generation(kind) != generation or found is None
                    or (issued is None and not securelink.same_secret(found[1], secret))):
                if issued is not None:
                    devices.forget_token(issued)
                return self._json(revoked)
            found[2].reset()
            return self._json({"ok": True, "secret": secret})
        return self._json({"ok": False, "error": "bad body"}, 400)

    def _admin(self):
        """Server administration from another computer: headless server, the
        encrypted port, and the admin token only."""
        controller = self.win
        if not callable(getattr(controller, "admin_request", None)):
            return self._send(404, "not found", "text/plain")
        if not getattr(self.server, "secure", False):
            return self._json({"ok": False, "error": "Use the encrypted connection"}, 403)
        body = self._json_body()
        if body is None:
            return self._json({"ok": False, "error": "bad body"}, 400)
        if not controller.admin_authed(self.headers.get("X-Viz-Admin", "")):
            return self._json({"ok": False, "error": "unauthorized"}, 401)
        return self._json(controller.admin_request(body))

    def _computer(self):
        """The app on another computer offers its VLC as a screen, and asks
        what to do with it (computers.py): the headless server's encrypted port
        only, with the token of that one device."""
        offers = getattr(self.win, "computer_offers", None)
        if not callable(offers):
            return self._send(404, "not found", "text/plain")
        if not getattr(self.server, "secure", False):
            return self._json({"ok": False, "error": "Use the encrypted connection"}, 403)
        token, body = self.headers.get("X-Viz-Token", ""), self._json_body()
        if not self._authed():
            return self._unauthorized()
        device = devices.find(token)             # (the shared token is no device's)
        if device is None:
            return self._json({"ok": False, "error": "Pair this computer again"}, 401)
        session = body.get("session") if body else None
        if not isinstance(session, str) or not 8 <= len(session) <= 64:
            return self._json({"ok": False, "error": "bad body"}, 400)
        action, links = body.get("action"), computers.LINKS
        if action == "offer":
            return self._json(offers(device, str(body.get("name") or ""), session))
        if action == "withdraw":
            self.win.computer_withdraws(device, session)
            return self._json({"ok": True})
        if action == "leave":
            links.leave(device["id"], session)
            return self._json({"ok": True})
        if action == "wanted":                   # (asked just before VLC is opened)
            return self._json({"ok": links.wanted(device["id"], session, body.get("id"))})
        if action != "next":
            return self._json({"ok": False, "error": "bad body"}, 400)
        command = links.exchange(device["id"], session, body.get("answer"), still=self._authed)
        if command is None:
            return self._json({"ok": False, "reason": "replaced" if links.replaced(device["id"], session)
                               else "join"})
        return self._json({"ok": True, "command": command})

    def _art(self, key):
        """Poster image for a library item (fetched by the page with its token
        header, so <img> tags use blob URLs). Created lazily and cached."""
        if not artwork.valid_key(key):
            return self._send(404, b"", "text/plain")
        item = LIBRARY.item(key)
        path = artwork.poster_path(item) if item else None
        return self._jpeg(path)

    def _still(self, media):
        """One episode's picture, for the desktop's episode rows. Only
        files inside the configured sources, like casting (web_path_ok)."""
        if not media or not web_path_ok(media):
            return self._send(404, b"", "text/plain")
        return self._jpeg(episode_picture(media))

    def _jpeg(self, path):
        if not path:
            return self._send(404, b"", "text/plain")
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return self._send(404, b"", "text/plain")
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "private, max-age=86400")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def do_HEAD(self):
        if self._refused():
            return
        u = urllib.parse.urlparse(self.path)
        if u.path.startswith("/media/"):
            return self._media(u.path[7:], head=True)
        self._send(404, b"", "text/plain")

    def _link_owner(self):
        """The token a video link stands or falls with: removing the device
        that asked for it ends its links too. "" for the desktop app on this
        computer, so New PIN & QR doesn't stop what it's playing."""
        token = self.headers.get("X-Viz-Token", "")
        shared = (config.CFG.get("web") or {}).get("token", "")
        return "" if self._here() and shared and securelink.same_secret(token, shared) else token

    @staticmethod
    def _link_good(entry):
        return not entry[2] or access.asker(entry[2], here=False) is not None

    def _media(self, ticket, head=False):
        with self.server.media_lock:
            entry = self.server.media_tickets.get(ticket)
            if entry and entry[1] <= time.monotonic():
                del self.server.media_tickets[ticket]
                entry = None
        if not entry or not self._link_good(entry) or not web_path_ok(entry[0]):
            return self._send(404, b"", "text/plain")
        limit = self.connection.gettimeout()
        try:
            with open(entry[0], "rb") as f:
                size = os.fstat(f.fileno()).st_size
                start, end = 0, size - 1
                requested = self.headers.get("Range")
                if requested:
                    try:
                        unit, value = requested.split("=", 1)
                        first, last = value.split("-", 1)
                        if unit != "bytes" or "," in value or size == 0:
                            raise ValueError()
                        if first:
                            start = int(first)
                            end = min(int(last), end) if last else end
                        else:
                            suffix = int(last)
                            if suffix <= 0:
                                raise ValueError()
                            start = max(0, size - suffix)
                        if start < 0 or start >= size or end < start:
                            raise ValueError()
                    except ValueError:
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{size}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                length = end - start + 1
                self.send_response(206 if requested else 200)
                self.send_header("Content-Type", mimetypes.guess_type(entry[0])[0] or "video/mp4")
                self.send_header("Content-Length", str(length))
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Cache-Control", "no-store")
                if requested:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.end_headers()
                if not head:
                    # A paused player reads nothing, for hours perhaps. One
                    # that's gone is noticed by TCP itself.
                    self.connection.settimeout(None)
                    f.seek(start)
                    checked = time.monotonic()
                    while length:
                        data = f.read(min(length, 256 * 1024))
                        if time.monotonic() - checked >= 1:
                            checked = time.monotonic()
                            if not self._link_good(entry):
                                data = b""          # its device was removed
                        if not data:
                            self.close_connection = True    # less than was promised
                            break
                        self.wfile.write(data)
                        length -= len(data)
                    self.connection.settimeout(limit)
        except OSError:
            self.close_connection = True


def path_inside(path, root):
    """True if real path `path` is `root` or inside it. Works for a filesystem
    or drive root ("/", "D:\\") where appending a separator would not."""
    path, root = os.path.normcase(path), os.path.normcase(root)
    try:
        return os.path.commonpath([path, root]) == root
    except ValueError:            # different drives, or relative vs absolute
        return False


def web_browse(src_idx, sub):
    """List a source's subfolder (confined within the source root). Runs on the
    HTTP thread - filesystem only, no Qt."""
    srcs = config.CFG.get("sources", [])
    if not (0 <= src_idx < len(srcs)):
        return {"ok": False, "error": "no such source"}
    try:
        base = source_path(srcs[src_idx])
    except Exception as e:
        return {"ok": False, "error": ("Could not connect to SMB source"
                                      if srcs[src_idx].get("kind") == "smb" else str(e))}
    real_base = os.path.realpath(base)
    tgt = os.path.realpath(os.path.join(real_base, sub))
    if not path_inside(tgt, real_base):
        return {"ok": False, "error": "path outside source"}
    exts = tuple(g[1:] for g in VIDEO_GLOBS)  # (".mp4", ...)
    try:
        names = sorted(os.listdir(tgt), key=str.lower)
    except OSError as e:
        return {"ok": False, "error": str(e)}
    entries = []
    for nm in names:
        if nm.startswith("."):
            continue
        full = os.path.join(tgt, nm)
        rel = os.path.relpath(full, real_base)
        if os.path.isdir(full):
            entries.append({"name": nm, "dir": True, "rel": rel, "path": full})
        elif nm.lower().endswith(exts):
            try:
                size = os.path.getsize(full)
            except OSError:
                size = None
            entries.append({"name": nm, "dir": False, "rel": rel, "path": full, "size": size})
    up = None if tgt == real_base else os.path.relpath(os.path.dirname(tgt), real_base)
    if up == ".":
        up = ""
    return {"ok": True, "src": src_idx, "sub": sub, "up": up, "entries": entries}


def web_search(src_idx, query, limit=300):
    """Recursive media search within one source root (confined to it).

    The query is split into whitespace words; every word must appear (case-
    insensitively) in an item's relative path (AND match), so 'family guy pilot'
    narrows instead of matching a single contiguous substring.

    A matching FOLDER is returned as one navigable entry and its contents are NOT
    descended - so searching a show name collapses to the show folder rather than
    dumping every episode. Loose matching video files are returned too.

    Folders come first, then files; each group sorted by path. Filesystem only
    (no Qt), so it's safe on the HTTP thread or a worker thread."""
    srcs = config.CFG.get("sources", [])
    if not (0 <= src_idx < len(srcs)):
        return {"ok": False, "error": "no such source"}
    tokens = (query or "").lower().split()
    if not tokens:
        return {"ok": True, "src": src_idx, "query": "", "entries": []}
    try:
        base = source_path(srcs[src_idx])
    except Exception as e:
        return {"ok": False, "error": ("Could not connect to SMB source"
                                      if srcs[src_idx].get("kind") == "smb" else str(e))}
    real_base = os.path.realpath(base)
    exts = tuple(g[1:] for g in VIDEO_GLOBS)

    def hit(rel):
        rl = rel.lower()
        return all(t in rl for t in tokens)

    folders, files = [], []
    for root, dirs, names in os.walk(real_base):   # followlinks=False -> no loops
        keep = []
        for dn in sorted((d for d in dirs if not d.startswith(".")), key=str.lower):
            full = os.path.join(root, dn)
            rel = os.path.relpath(full, real_base)
            if hit(rel):
                folders.append({"name": dn, "dir": True, "rel": rel, "path": full,
                                "folder": os.path.dirname(rel)})
            else:
                keep.append(dn)      # only descend into folders we didn't match
        dirs[:] = keep
        for nm in sorted(names, key=str.lower):
            if nm.startswith(".") or not nm.lower().endswith(exts):
                continue
            rel = os.path.relpath(os.path.join(root, nm), real_base)
            if hit(rel):
                files.append({"name": nm, "dir": False, "rel": rel,
                              "path": os.path.join(root, nm),
                              "folder": os.path.dirname(rel)})

    folders.sort(key=lambda e: e["rel"].lower())
    files.sort(key=lambda e: e["rel"].lower())
    entries = folders + files
    truncated = len(entries) > limit
    return {"ok": True, "src": src_idx, "query": query,
            "entries": entries[:limit], "truncated": truncated}


def _titled(entry):
    out = dict(entry)
    out["title"] = artwork.display_title(entry)
    out["art_v"] = artwork.art_version(entry["key"])
    return out


def episode_picture(path):
    """An episode's picture: TMDB's, when there's a key and it has one, else a
    frame from the file. Arc seasons (One Pace) are VizGui's own numbering."""
    if artwork.tmdb_key():
        show, ep = LIBRARY.episode_at(path)
        if show and not ep.get("arc"):
            found = artwork.tmdb_still(show, ep.get("season"), ep.get("episode"))
            if found:
                return found
    return artwork.episode_still(path)


def web_library(refresh=False, who=history.FIRST):
    """Library home: continue-watching row, shows and movies, with .nfo or
    TMDB names where known. Filesystem + local history only; artwork is fetched separately."""
    if refresh:
        artwork.forget_misses()
    data = LIBRARY.overview(refresh=refresh, who=who)
    for k in ("continue", "shows", "movies"):
        data[k] = [_titled(e) for e in data[k]]
    data["shows"].sort(key=lambda e: e["title"].lower())
    data["movies"].sort(key=lambda e: e["title"].lower())
    data["sources"] = _source_names()
    return data


def _source_names():
    return [{"i": i, "name": s.get("name") or s.get("path")
             or (s.get("smb") or {}).get("share") or f"Source {i + 1}"}
            for i, s in enumerate(config.CFG.get("sources", []))]


def web_library_show(key, who=history.FIRST):
    if not artwork.valid_key(key):
        return {"ok": False, "error": "Show not found"}
    data = LIBRARY.show(key, who)
    if data.get("ok"):
        item = LIBRARY.item(key) or {}
        data["title"] = artwork.display_title(data)
        data["overview"] = _overview(key, item)
        data["art_v"] = artwork.art_version(data["key"])
        names = _source_names()
        src = data.get("src")
        data["source"] = names[src]["name"] if isinstance(src, int) and 0 <= src < len(names) else ""
        data["folder_rel"] = _folder_rel(src, item.get("folder"))
        _episode_names(key, data)
    return data


def web_up_next(path, count=3, allowed=None, who=history.FIRST):
    """What Next would play after ``path``, in order: the library's rows for
    a show's episodes; other files (Next follows their folder) by name."""
    key, rows = LIBRARY.show_key(path), {}
    if key:
        for season in web_library_show(key, who).get("seasons") or []:
            for ep in season["episodes"]:
                rows[os.path.normpath(ep["path"])] = ep
    episodes = []
    for file in media.upcoming(path, count):
        if allowed is not None and not allowed(file):
            break
        episodes.append(rows.get(os.path.normpath(file)) or _loose_row(file, who))
    return {"ok": True, "path": path, "episodes": episodes}


def _loose_row(file, who):
    from .qmlbridge.names import display_name
    return {"path": file, "label": display_name(os.path.basename(file))["line"]
            or os.path.basename(file), "title": "", "season": None, "episode": None,
            "pos": history.resume_pos(file, who), "dur": 0, "finished": False}


def _overview(key, item, embedded=""):
    """An item's description: its .nfo's, else TMDB's, else the file's own
    description tag."""
    return ((item.get("nfo") or {}).get("plot") or artwork.meta(key).get("overview", "")
            or embedded)


def web_library_movie(key, who=history.FIRST):
    """A movie's page: title and description (.nfo, TMDB or the file's own
    tag, when known), progress, where it is, and what the file is (length,
    picture, audio, subtitles), read with one ffprobe of the file."""
    if not artwork.valid_key(key):
        return {"ok": False, "error": "Movie not found"}
    data = LIBRARY.movie(key, who)
    if not data.get("ok"):
        return data
    data["title"] = artwork.display_title(data)
    data["art_v"] = artwork.art_version(data["key"])
    names = _source_names()
    src = data.get("src")
    data["source"] = names[src]["name"] if isinstance(src, int) and 0 <= src < len(names) else ""
    data["folder_rel"] = _folder_rel(src, data.pop("folder", None))
    path = data.get("path") or ""
    data["file"] = os.path.basename(path)
    try:
        data["size"] = os.path.getsize(path)
    except OSError:
        data["size"] = None
    data["media"] = _media_facts(path)
    data["overview"] = _overview(key, LIBRARY.item(key) or {},
                                 data["media"].pop("plot", ""))
    return data


def _media_facts(path):
    """Length, picture and tracks of a file, for showing (not for playback
    decisions). Empty when ffprobe can't read it."""
    from .probe import probe_with_profile
    try:
        found = probe_with_profile(path)
    except Exception:                          # noqa: BLE001 - details are optional
        return {}
    tracks, profile = found.get("tracks") or {}, found.get("profile")
    facts = {"duration": tracks.get("duration") or 0, "plot": found.get("plot") or "",
             "audio": [a.get("label") or a.get("lang") or "" for a in tracks.get("audio") or []
                       if isinstance(a, dict)],
             "subtitles": len(tracks.get("subs") or [])}
    if profile is not None:
        facts.update(codec=profile.video_codec or "", width=profile.width or 0,
                     height=profile.height or 0, hdr=bool(profile.hdr),
                     audio_codec=profile.audio_codec or "")
    return facts


def _episode_names(key, data):
    """Fill in TMDB episode names (and overviews) where neither the file name
    nor an .nfo gave one, and which picture it has, when a TMDB key is set. Arc seasons (One Pace) are VizGui's own
    numbering, so they're left alone."""
    if not artwork.tmdb_key():
        return
    by_path = {}
    for season in data.get("seasons") or []:
        number = season.get("season")
        episodes = season.get("episodes") or []
        if not isinstance(number, int) or any(e.get("arc") for e in episodes):
            continue
        names = artwork.season_episodes(key, number)
        for ep in episodes:
            info = names.get(str(ep.get("episode")))
            if not info:
                continue
            if info["name"] and (not ep.get("title") or ep.get("title") == ep.get("label")):
                ep["title"] = info["name"]
            if info["overview"] and not ep.get("overview"):
                ep["overview"] = info["overview"]
            if info.get("still"):
                ep["still"] = info["still"]
            by_path[ep.get("path")] = ep
    nxt = data.get("next")
    if isinstance(nxt, dict) and nxt.get("path") in by_path:
        nxt["title"] = by_path[nxt["path"]].get("title") or nxt.get("title")


def _folder_rel(src, folder):
    """The show's folder relative to its source root, for browsing to it
    (web_browse's ``sub``); None when it can't be placed inside the source."""
    srcs = config.CFG.get("sources", [])
    if not folder or not isinstance(src, int) or not 0 <= src < len(srcs):
        return None
    try:
        root = os.path.realpath(source_path(srcs[src]))
    except Exception:
        return None
    real = os.path.realpath(folder)
    if not path_inside(real, root):
        return None
    rel = os.path.relpath(real, root)
    return "" if rel == "." else rel


def web_path_ok(path):
    """True if `path` is a real file inside one of the configured source roots.
    A paired phone can POST any path to the cast action, so confine it the same
    way web_browse confines listing - a client must not cast arbitrary local files.
    SMB roots that can't be resolved (unmounted/offline) simply don't match."""
    if not path:
        return False
    tgt = os.path.realpath(path)
    if not os.path.isfile(tgt):
        return False
    for s in config.CFG.get("sources", []):
        try:
            root = os.path.realpath(source_path(s))
        except Exception:
            continue
        if root and path_inside(tgt, root):
            return True
    return False


def web_tracks(path):
    """A file's audio tracks and subtitles, for a desktop playing it in its
    own VLC. ``external``: a file next to it, had with /api/media."""
    if not web_path_ok(path):
        return {"ok": False, "error": "File is not available"}
    from .probe import probe
    found = probe(path)
    return {"ok": True,
            "audio": [{k: t.get(k) for k in ("i", "label", "default")} for t in found["audio"]],
            "subs": [{**{k: t.get(k) for k in ("i", "si", "label", "kind", "default")},
                      "external": bool(t.get("external"))} for t in found["subs"]]}


def subtitle_file(path, name):
    """The subtitle file called ``name`` that belongs to the video ``path``,
    or None. Only ones VizGui lists for it, so no other file can be asked for."""
    from .probe import external_subs
    found = next((t["external"] for t in external_subs(path) if t["label"] == name), None)
    return found if found and web_path_ok(found) else None


def start_secure_web_server(win, port, directory, bind="0.0.0.0"):
    """The encrypted port for desktops on other computers (web port + 1)."""
    return securelink.start_secure_server(_WebHandler, win, port, directory, bind)


def start_web_server(win, port):
    from .httpbase import QuickBindHTTPServer
    httpd = QuickBindHTTPServer(("0.0.0.0", port), _WebHandler)
    httpd.win = win
    httpd.media_lock = threading.Lock()
    httpd.media_tickets = {}
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd
