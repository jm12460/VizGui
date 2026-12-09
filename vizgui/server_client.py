"""Authenticated, Qt-free client for the VizGui headless server."""

import json
import urllib.error
import urllib.request
import urllib.parse

from . import config


WRONG_NAME = ("The server refused this address. Connect using its IP address, or add "
              "this name to \"allowed_hosts\" in the web section of the server's config.json.")

class ServerConnectionError(RuntimeError):
    """The VizGui server could not be reached."""


class AdminPairingRequired(RuntimeError):
    """Managing a server on another computer needs its admin code first."""


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


class ServerClient:
    def __init__(self, host="127.0.0.1", port=None, token=None,
                 timeout=3, session_id="default", admin_token=None):
        web = config.CFG.get("web", {})
        self.host = host
        self.admin_token = admin_token     # for a server on another computer
        self.port = int(port if port is not None else web.get("port", 8950))
        self.token = token if token is not None else web.get("token", "")
        self.timeout = timeout
        if not session_id or not all(
            c.isalnum() or c in "-_" for c in session_id
        ):
            raise ValueError("Invalid session ID")
        self.session_id = session_id

    def _request(self, path, payload=None, expected_server=None):
        url = f"http://{self.host}:{self.port}{path}"
        headers = {"X-Viz-Token": self.token}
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
            with urllib.request.urlopen(
                request, timeout=self.timeout
            ) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 403:
                raise ServerConnectionError(WRONG_NAME) from exc
            raise ServerConnectionError(
                f"Cannot communicate with VizGui at {self.host}:{self.port}: {exc}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise ServerConnectionError(
                f"Cannot communicate with VizGui at "
                f"{self.host}:{self.port}: {exc}"
            ) from exc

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
        return not self.local and not self.admin_token

    def manage_sources(self, server, action, **payload):
        """Server administration: the private local socket on the server
        machine, otherwise authenticated HTTP with the admin token."""
        if self.local:
            from .source_admin import request
            return request(self.host, server, action, **payload)
        if not self.admin_token:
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

    def pair(self, pin):
        """Phone-remote pairing: PIN -> playback token (stored on self)."""
        result = self._post("/api/pair", {"pin": str(pin)}, {})
        if result.get("ok") is True and result.get("token"):
            self.token = result["token"]
        return result

    def admin_pair(self, code):
        """Admin code (shown on the server machine) -> admin token."""
        try:
            result = self._post("/api/admin/pair", {"code": str(code)}, {})
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return {"ok": False, "error": "This server is too old to be managed remotely"}
            raise ServerConnectionError(f"Server refused the request ({exc.code})") from exc
        if result.get("ok") is True and result.get("admin_token"):
            self.admin_token = result["admin_token"]
        return result

    def _post(self, path, body, headers, timeout=None):
        """JSON POST; HTTP errors are raised for the caller to interpret."""
        request = urllib.request.Request(
            f"http://{self.host}:{self.port}{path}", data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(request, timeout=timeout or self.timeout) as response:
                result = json.load(response)
        except urllib.error.HTTPError as exc:
            if exc.code == 403:
                raise ServerConnectionError(WRONG_NAME) from exc
            raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise ServerConnectionError(
                f"Cannot communicate with VizGui at {self.host}:{self.port}: {exc}") from exc
        if not isinstance(result, dict):
            raise ServerConnectionError("Invalid response from the VizGui server")
        return result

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

    def art(self, key):
        """Raw poster bytes, or None when the item has no artwork."""
        url = f"http://{self.host}:{self.port}/api/art?" + urllib.parse.urlencode({"key": key})
        request = urllib.request.Request(url, headers={"X-Viz-Token": self.token})
        try:
            with urllib.request.urlopen(request, timeout=max(self.timeout, 30)) as response:
                return response.read()
        except urllib.error.HTTPError:
            return None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ServerConnectionError(
                f"Cannot communicate with VizGui at {self.host}:{self.port}: {exc}"
            ) from exc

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
    if not isinstance(entry, dict) or not entry.get("host") or not entry.get("token"):
        return None
    try:
        return ServerClient(host=str(entry["host"]), port=int(entry.get("port", 8950)),
                            token=str(entry["token"]), timeout=timeout,
                            admin_token=entry.get("admin_token") or None)
    except (TypeError, ValueError):
        return None


def remember_remote(client):
    """Save (or update) the remote server and its tokens in this config."""
    entry = {"host": client.host, "port": client.port, "token": client.token}
    if client.admin_token:
        entry["admin_token"] = client.admin_token
    config.CFG["remote_server"] = entry
    config.save_config(config.CFG)


def forget_remote():
    if config.CFG.pop("remote_server", None) is not None:
        config.save_config(config.CFG)
