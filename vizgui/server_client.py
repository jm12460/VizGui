"""Authenticated, Qt-free client for the VizGui headless server."""

import http.client
import json
import socket
import urllib.error
import urllib.request
import urllib.parse

from . import config, securelink


WRONG_NAME = ("The server refused this address. Connect using its IP address, or add "
              "this name to \"allowed_hosts\" in the web section of the server's config.json.")

class ServerConnectionError(RuntimeError):
    """The VizGui server could not be reached."""


class ServerRefused(ServerConnectionError):
    """It was reached, and didn't do it. The text says why."""


IDENTITY_CHANGED = ("This server's identity changed (it was reinstalled, or another device "
                    "is answering at its address). Forget it in Settings → Server and phone → "
                    "Server on another computer, and connect again.")


class AdminPairingRequired(RuntimeError):
    """Managing a server on another computer needs its admin code first."""


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")

# Plain HTTP (the local server, or a first contact before pairing). Like the
# encrypted link, it never follows a redirect: urllib would forward the token.
_PLAIN = urllib.request.build_opener(securelink.RefuseRedirects())


def _refusal(response):
    """The server's answer when it refused, {} if it can't be read."""
    try:
        found = json.load(response)
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


class ServerClient:
    def __init__(self, host="127.0.0.1", port=None, token=None,
                 timeout=3, session_id="default", admin_token=None, cert=None,
                 secure_port=None):
        web = config.CFG.get("web", {})
        self.host = host
        self.admin_token = admin_token     # for a server on another computer
        # Pinned certificate fingerprint of a server on another computer: when
        # set, everything goes over its encrypted port (securelink.py).
        self.cert = cert or None
        self._secure_port = int(secure_port) if secure_port else None
        self.port = int(port if port is not None else web.get("port", 8950))
        self.token = token if token is not None else web.get("token", "")
        self.timeout = timeout
        if not session_id or not all(
            c.isalnum() or c in "-_" for c in session_id
        ):
            raise ValueError("Invalid session ID")
        self.session_id = session_id
        # Who's watching on this computer (profiles.py): sent with every request.
        self.profile = config.CFG.get("profile") if self.local else None
        self.shares_vlc = False          # this computer's VLC is a screen of that server (computers.py)
        self.owned = False               # ``profile`` is whose this computer is, not a choice here

    def _request(self, path, payload=None, expected_server=None, timeout=None):
        url = self._url(path)
        headers = {"X-Viz-Token": self.token}
        if isinstance(self.profile, str) and self.profile.isascii() and self.profile.isalnum():
            headers["X-Viz-Profile"] = self.profile
        if expected_server:
            headers["X-Viz-Server-Id"] = expected_server["id"]
            if expected_server.get("instance_id"):
                headers["X-Viz-Instance-Id"] = expected_server["instance_id"]
        data = None

        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode("utf-8")

        request = urllib.request.Request(
            url, data=data, headers=headers
        )

        try:
            with self._open(request, timeout or self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 403:
                raise ServerConnectionError(WRONG_NAME) from exc
            if exc.code == 409:              # it was refused, and the answer says why
                refused = _refusal(exc)
                if refused.get("reason"):        # something can be done about it: see web_do
                    return refused
                if refused.get("error"):
                    raise ServerRefused(str(refused["error"])) from exc
            raise ServerConnectionError(
                f"Cannot communicate with VizGui at {self.host}:{self.port}: {exc}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError,
                http.client.HTTPException) as exc:           # (it broke off halfway)
            raise self._connection_error(exc) from exc

    @property
    def secure_port(self):
        return self._secure_port or self.port + securelink.SECURE_PORT_OFFSET

    def _url(self, path, pinned=None):
        if pinned or self.cert:
            return f"https://{self._netloc()}:{self.secure_port}{path}"
        return f"http://{self._netloc()}:{self.port}{path}"

    def _netloc(self):
        return f"[{self.host}]" if ":" in self.host else self.host

    def _open(self, request, timeout, pinned=None):
        pinned = pinned or self.cert
        if pinned:
            return securelink.opener(pinned).open(request, timeout=timeout)
        return _PLAIN.open(request, timeout=timeout)

    def _connection_error(self, exc):
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, securelink.CertificateChanged) or isinstance(
                exc, securelink.CertificateChanged):
            return ServerConnectionError(IDENTITY_CHANGED)
        return ServerConnectionError(
            f"Cannot communicate with VizGui at {self.host}:{self.port}: {exc}")

    def server_info(self):
        return self._request("/api/server")

    def sessions(self):
        return self._request("/api/sessions")

    def status(self):
        return self._request(
            f"/api/sessions/{self.session_id}/status"
        )

    def command(self, kind, **payload):
        return self._request(
            f"/api/sessions/{self.session_id}/cmd",
            {**payload, "kind": kind},
        )

    def computer(self, action, session, timeout, **what):
        """This computer's VLC as a screen of the server: see computer_link.py."""
        return self._request("/api/computer", {"action": action, "session": session, **what},
                             timeout=timeout)

    TAKE_S = 15

    def take(self, path, index, screen=""):
        """Stop ``path`` on the TV at ``index``, left playing there, to go on
        with it here. -> {"ok", "pos": the place it had reached, if known}"""
        return self._request(
            f"/api/sessions/{self.session_id}/cmd",
            {"kind": "take", "path": path, "index": index, **({"screen": screen} if screen else {})},
            timeout=self.TAKE_S,
        )

    def connection_status(self):
        """Read identity with state; older servers expose identity separately."""
        status = self.status()
        if isinstance(status, dict) and status.get("ok") is True:
            if "server" not in status:
                status = {**status, "server": self.server_info()}
        return status

    def command_for_server(self, server, kind, **payload):
        return self._request(
            f"/api/sessions/{self.session_id}/cmd",
            {**payload, "kind": kind}, expected_server=server,
        )

    @property
    def local(self):
        return self.host in LOCAL_HOSTS

    @property
    def needs_admin(self):
        """True when managing this server needs its admin code first."""
        return not self.local and not (self.admin_token and self.cert)

    def manage_sources(self, server, action, **payload):
        """Server administration: the private local socket on the server
        machine, otherwise authenticated HTTP with the admin token."""
        if self.local:
            from .source_admin import request
            return request(self.host, server, action, **payload)
        if not self.admin_token or not self.cert:
            raise AdminPairingRequired("Enter this server's admin code to manage it")
        if not server or not server.get("id") or not server.get("instance_id"):
            raise RuntimeError("Connect to an updated server before managing it")
        body = {"action": action, "server_id": server["id"],
                "instance_id": server["instance_id"], **payload}
        try:
            return self._post("/api/admin", body, {"X-Viz-Admin": self.admin_token},
                              timeout=15)
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                self.admin_token = None
                raise AdminPairingRequired(
                    "The server's admin code changed; enter the new one") from exc
            raise ServerConnectionError(f"Server refused the request ({exc.code})") from exc

    def secure_pair(self, kind, code):
        """Pair with a server on another computer over its encrypted port:
        kind "pin" (phone PIN -> playback token) or "admin" (admin code ->
        admin token). The code never crosses the network; on success the
        server's certificate is pinned. Returns {"ok": True} or the refusal
        ({"ok": False, "locked"/"retry_after"/"error"})."""
        pinned = self.cert
        if not pinned:
            try:
                pinned = securelink.peer_fingerprint(self.host, self.secure_port,
                                                     timeout=self.timeout)
            except (OSError, ValueError) as exc:
                raise ServerConnectionError(
                    f"Cannot reach the encrypted port {self.secure_port} on {self.host}. "
                    f"Update VizGui on the server, and allow ports {self.port} and "
                    f"{self.secure_port} through its firewall.") from exc
        exchange = securelink.ClientExchange(kind, code, pinned)
        try:
            started = self._post("/api/secure/pair", {"step": "start", **exchange.start()},
                                 {}, timeout=max(self.timeout, 10), pinned=pinned)
            if started.get("ok") is not True:
                return started
            confirm = exchange.finish(started)
            if confirm is None:
                return {"ok": False}        # wrong code (or not the real server)
            done = self._post("/api/secure/pair", {"step": "finish", "id": started.get("id"),
                                                   "confirm": confirm,
                                                   "name": f"Desktop · {socket.gethostname()}"},
                              {}, timeout=max(self.timeout, 10), pinned=pinned)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {"ok": False, "error": "Update VizGui on the server to connect from "
                        "another computer"}
            raise ServerConnectionError(f"Server refused the request ({exc.code})") from exc
        secret = done.get("secret")
        if done.get("ok") is not True or not isinstance(secret, str) or not secret:
            return {"ok": False}
        self.cert = pinned
        if kind == "pin":
            self.token = secret
        else:
            self.admin_token = secret
        return {"ok": True}

    def _post(self, path, body, headers, timeout=None, pinned=None):
        """JSON POST; HTTP errors are raised for the caller to interpret."""
        request = urllib.request.Request(
            self._url(path, pinned), data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **headers})
        try:
            with self._open(request, timeout or self.timeout, pinned) as response:
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 403:
                raise ServerConnectionError(WRONG_NAME) from exc
            raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise self._connection_error(exc) from exc
        if not isinstance(result, dict):
            raise ServerConnectionError("Invalid response from the VizGui server")
        return result

    def media_tracks(self, path):
        """The audio tracks and subtitles of one file: {"ok", "audio", "subs"}."""
        return self._request("/api/tracks?" + urllib.parse.urlencode({"path": path}))

    def request_media(self, path, player="vlc", subtitle=None, saved=False):
        """A link to stream one file from the server's library, valid for
        hours: {"ok": True, "url": "/media/<ticket>"}. ``player`` "vlc": any
        video type (phones' browsers get MP4/M4V/MOV only). ``subtitle``: the
        subtitle file next to it with this name, instead of the video.
        ``saved``: also "pos", the place to go on from (not on older servers)."""
        body = {"path": path, "player": player}
        if saved:
            body["saved"] = True
        if subtitle is not None:
            body["subtitle"] = subtitle
        return self._request("/api/media", body)

    def stream_url(self, server_path):
        """The full URL of a server path, over the encrypted port when this
        server is pinned (streamrelay.py fetches it for VLC)."""
        return self._url(server_path)

    def open_stream(self, request, timeout):
        """Open a request to this server over the same connection as
        everything else (pinned TLS for a server on another computer)."""
        return self._open(request, timeout)

    def history(self):
        return self._request(
            f"/api/sessions/{self.session_id}/history"
        )

    def browse(self, source_index=0, sub=""):
        query = urllib.parse.urlencode({
            "src": int(source_index), "sub": sub,
        })
        return self._request(f"/api/browse?{query}")

    def search(self, source_index, query):
        params = urllib.parse.urlencode({
            "src": int(source_index), "q": query,
        })
        return self._request(f"/api/search?{params}")

    def library(self, refresh=False):
        return self._request("/api/library" + ("?refresh=1" if refresh else ""))

    def library_show(self, key):
        query = urllib.parse.urlencode({"key": key})
        return self._request(f"/api/library/show?{query}")

    def up_next(self, path):
        """What the server's Next would play after ``path``."""
        query = urllib.parse.urlencode({"path": path})
        return self._request(f"/api/library/next?{query}")

    def library_movie(self, key):
        query = urllib.parse.urlencode({"key": key})
        return self._request(f"/api/library/movie?{query}")

    def art(self, key):
        """Raw poster bytes, or None when the item has no artwork."""
        return self._image("/api/art?" + urllib.parse.urlencode({"key": key}))

    def still(self, path):
        """Raw bytes of a frame from one episode file on the server, or None."""
        return self._image("/api/still?" + urllib.parse.urlencode({"path": path}))

    def _image(self, path):
        url = self._url(path)
        request = urllib.request.Request(url, headers={"X-Viz-Token": self.token})
        try:
            with self._open(request, max(self.timeout, 30)) as response:
                return response.read()
        except urllib.error.HTTPError:
            return None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise self._connection_error(exc) from exc

    def available(self):
        try:
            return self.status().get("ok") is True
        except ServerConnectionError:
            return False


# ── a server on another computer (saved in this computer's config) ─────────

def parse_address(text, default_port=8950):
    """'host', 'host:port' or '[v6]:port' -> (host, port); ValueError if bad."""
    text = (text or "").strip()
    if text.startswith("http://"):
        text = text[7:]
    text = text.split("/", 1)[0]
    if not text:
        raise ValueError("Enter the server's address")
    parsed = urllib.parse.urlsplit("//" + text)
    try:
        host, port = parsed.hostname, parsed.port or default_port
    except ValueError as exc:
        raise ValueError("Invalid port") from exc
    if not host or any(c.isspace() for c in host):
        raise ValueError("Invalid address")
    return host, port


def saved_remote(timeout=1.5):
    """A client for the saved remote server, or None."""
    entry = config.CFG.get("remote_server")
    if (not isinstance(entry, dict) or not entry.get("host") or not entry.get("token")
            or not isinstance(entry.get("cert"), str) or not entry.get("cert")):
        return None          # saved before the encrypted link: connect again
    try:
        client = ServerClient(host=str(entry["host"]), port=int(entry.get("port", 8950)),
                              token=str(entry["token"]), timeout=timeout,
                              admin_token=entry.get("admin_token") or None,
                              cert=entry["cert"])
    except (TypeError, ValueError):
        return None
    client.profile, client.owned = entry.get("profile"), entry.get("owned") is True
    client.shares_vlc = entry.get("shares_vlc") is True
    return client


def remember_remote(client):
    """Save (or update) the remote server and its tokens in this config."""
    entry = {"host": client.host, "port": client.port, "token": client.token,
             "cert": client.cert}
    if client.admin_token:
        entry["admin_token"] = client.admin_token
    if client.profile:
        entry["profile"] = client.profile
    if client.owned:
        entry["owned"] = True
    if client.shares_vlc:
        entry["shares_vlc"] = True
    config.CFG["remote_server"] = entry
    config.save_config(config.CFG)


def pick_profile(client, who, owned=False):
    """Someone was picked in the app here: remember it for this server.
    ``owned``: by the server, as this computer is theirs. None: nobody is."""
    client.profile, client.owned = who, owned
    entry = config.CFG.get("remote_server")
    if client.local:
        config.CFG["profile"] = who
    elif isinstance(entry, dict) and entry.get("host") == client.host:
        entry.update(profile=who, owned=owned)
    else:
        return
    config.save_config(config.CFG)


def share_vlc(client, on):
    """Whether this computer's VLC is a screen of that server from now on."""
    entry = config.CFG.get("remote_server")
    if client.local or not isinstance(entry, dict) or entry.get("host") != client.host:
        raise ValueError("Connect to a server on another computer first")
    before = dict(entry)
    entry.pop("shares_vlc", None)
    if on:
        entry["shares_vlc"] = True
    try:
        config.save_config(config.CFG)
    except Exception:
        config.CFG["remote_server"] = before
        raise
    client.shares_vlc = bool(on)


def forget_remote():
    if config.CFG.pop("remote_server", None) is not None:
        config.save_config(config.CFG)
