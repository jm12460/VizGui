"""Tokens never follow a redirect (independent security review, 2026-12-11).

urllib's default redirect handler copies every custom header, X-Viz-Token and
X-Viz-Admin included, onto the redirected request: to plain HTTP, to another
host, to anywhere. VizGui servers never redirect, so the client refuses all
redirects instead of deciding which ones are safe.

Everything here is local: loopback mock servers, a throwaway certificate and
synthetic tokens. No real server, TV, config or credential is touched.
"""
import json
import ssl
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from vizgui import securelink
from vizgui.server_client import ServerClient, ServerConnectionError

PLAYBACK = "synthetic-playback-token"
ADMIN = "synthetic-admin-token"
SERVER = {"id": "synthetic-server", "instance_id": "synthetic-instance"}


class _Remote(ServerClient):
    """A client for a server on another computer (the admin path is HTTP
    only there), while every socket stays on loopback."""
    local = False


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _handle(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        srv = self.server
        srv.seen.append((self.command, self.path,
                         {k.lower(): v for k, v in self.headers.items()}))
        if srv.redirect_to:
            self.send_response(srv.status)
            self.send_header("Location", srv.redirect_to + self.path)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        data = json.dumps({"ok": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _handle


def _serve(tls=None):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.daemon_threads = True
    httpd.seen, httpd.redirect_to, httpd.status = [], None, 302
    if tls:
        httpd.socket = securelink.server_context(*tls).wrap_socket(
            httpd.socket, server_side=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def _fingerprint(cert_path):
    with open(cert_path) as f:
        return securelink.fingerprint(ssl.PEM_cert_to_DER_cert(f.read()))


@pytest.fixture(scope="module")
def net(tmp_path_factory):
    base = tmp_path_factory.mktemp("redirect")
    paired = securelink.ensure_certificate(str(base / "paired"))
    other = securelink.ensure_certificate(str(base / "other"))
    servers = {
        "pinned": _serve(paired),           # the paired server (redirects)
        "same_cert": _serve(paired),        # another origin holding the same key
        "other_cert": _serve(other),        # another HTTPS origin
        "plain": _serve(),                  # plain HTTP
        "plain_other": _serve(),            # another plain HTTP origin
    }
    servers["fingerprint"] = _fingerprint(paired[0])
    yield servers
    for name, srv in servers.items():
        if name != "fingerprint":
            srv.shutdown()
            srv.server_close()


@pytest.fixture
def fresh(net):
    for name, srv in net.items():
        if name != "fingerprint":
            srv.seen.clear()
            srv.redirect_to = None
    return net


def _client(net):
    return _Remote(host="127.0.0.1", port=net["plain"].server_port, token=PLAYBACK,
                   admin_token=ADMIN, cert=net["fingerprint"],
                   secure_port=net["pinned"].server_port, timeout=3)


TARGETS = {
    "https-to-http": lambda net: f"http://127.0.0.1:{net['plain'].server_port}",
    "https-to-another-host-same-cert":
        lambda net: f"https://localhost:{net['same_cert'].server_port}",
    "https-to-another-host-other-cert":
        lambda net: f"https://localhost:{net['other_cert'].server_port}",
}

CALLS = {
    "playback-status": (lambda c: c.status(), "x-viz-token"),
    "playback-art": (lambda c: c.art("synthetic-key"), "x-viz-token"),
    "admin": (lambda c: c.manage_sources(SERVER, "list"), "x-viz-admin"),
}


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("target", list(TARGETS))
@pytest.mark.parametrize("call", list(CALLS))
def test_pinned_requests_never_follow_redirects(fresh, status, target, call):
    run, header = CALLS[call]
    fresh["pinned"].redirect_to = TARGETS[target](fresh)
    fresh["pinned"].status = status
    client = _client(fresh)
    try:
        result = run(client)
    except ServerConnectionError:
        result = None
    # The redirect is a failure (art() reports "no artwork" as None) ...
    assert result is None
    # ... the paired server saw the one authenticated request ...
    assert len(fresh["pinned"].seen) == 1
    assert fresh["pinned"].seen[0][2].get(header) in (PLAYBACK, ADMIN)
    # ... and nothing reached the redirect target, token or not.
    for name in ("plain", "plain_other", "same_cert", "other_cert"):
        assert fresh[name].seen == [], f"{call} followed a {status} redirect to {name}"
    # A failed redirect is not a lost admin pairing.
    assert client.admin_token == ADMIN


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_plain_local_requests_never_follow_redirects(fresh, status):
    """The local server's plain port: same rule."""
    fresh["plain"].redirect_to = f"http://localhost:{fresh['plain_other'].server_port}"
    fresh["plain"].status = status
    client = ServerClient(host="127.0.0.1", port=fresh["plain"].server_port,
                          token=PLAYBACK, timeout=3)
    with pytest.raises(ServerConnectionError):
        client.status()
    assert len(fresh["plain"].seen) == 1
    assert fresh["plain_other"].seen == []


def test_pinned_requests_without_redirects_still_work(fresh):
    client = _client(fresh)
    assert client.status() == {"ok": True}
    assert client.manage_sources(SERVER, "list") == {"ok": True}
    seen = fresh["pinned"].seen
    assert [s[2].get("x-viz-token") for s in seen] == [PLAYBACK, None]
    assert [s[2].get("x-viz-admin") for s in seen] == [None, ADMIN]


def test_pinned_requests_refuse_a_different_certificate(fresh):
    client = _client(fresh)
    client._secure_port = fresh["other_cert"].server_port
    with pytest.raises(ServerConnectionError, match="identity changed"):
        client.status()
    assert fresh["other_cert"].seen == []


def test_pinned_opener_never_speaks_plain_http(fresh):
    """Even a caller's own http:// URL can't leave the pinned channel."""
    request = urllib.request.Request(
        f"http://127.0.0.1:{fresh['plain'].server_port}/api/server",
        headers={"X-Viz-Token": PLAYBACK})
    with pytest.raises(urllib.error.URLError):
        securelink.opener(fresh["fingerprint"]).open(request, timeout=3)
    assert fresh["plain"].seen == []
