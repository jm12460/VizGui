"""A relay on this computer for streams from a VizGui server elsewhere.

"VLC on this PC" plays a file from the server's library. A desktop talks to
a server on another computer over the encrypted, certificate-pinned link
(securelink.py), which VLC can't do itself; handing VLC the server's plain
address would send the video and its link unencrypted. So VLC plays
``http://127.0.0.1:<port>/<id>`` instead, and this relay forwards each request,
seeking (Range) included, to the server's ``/media/<ticket>`` over the
client's own connection.

Only this computer can reach it (bound to 127.0.0.1, and requests must name
127.0.0.1 or localhost, against DNS rebinding), and it only serves the links
it was given, by unguessable ids.
"""
import secrets
import shutil
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

from .httpbase import QuickBindHTTPServer
from .paths import log

CHUNK = 256 * 1024
TIMEOUT = 30
# Response headers VLC needs to seek and know what it's playing.
PASS_HEADERS = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges",
                "Last-Modified")


class StreamRelay:
    def __init__(self, open_url, url_for):
        """``url_for(server_path)`` -> the server's full URL for a path such
        as "/media/<ticket>"; ``open_url(request, timeout)`` opens it over
        the client's connection (ServerClient._open: pinned TLS for a server
        on another computer)."""
        self._open_url, self._url_for = open_url, url_for
        self._links = {}
        self._lock = threading.Lock()
        self._httpd = None

    @property
    def port(self):
        return self._httpd.server_address[1] if self._httpd else None

    def start(self):
        if self._httpd is not None:
            return
        relay = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                relay._forward(self, head=False)

            def do_HEAD(self):
                relay._forward(self, head=True)

        self._httpd = QuickBindHTTPServer(("127.0.0.1", 0), Handler)
        self._httpd.daemon_threads = True
        threading.Thread(target=self._httpd.serve_forever, daemon=True,
                         name="stream-relay").start()

    def add(self, server_path):
        """A local URL VLC can play for the server's ``server_path``."""
        self.start()
        link = secrets.token_urlsafe(24)
        with self._lock:
            if len(self._links) >= 64:              # old links: drop the oldest
                self._links.pop(next(iter(self._links)))
            self._links[link] = server_path
        return f"http://127.0.0.1:{self.port}/{link}"

    def stop(self):
        httpd, self._httpd = self._httpd, None
        if httpd is not None:
            httpd.shutdown()
            httpd.server_close()

    def _forward(self, handler, head):
        host = (handler.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in ("127.0.0.1", "localhost", ""):
            return self._fail(handler, 403)
        with self._lock:
            server_path = self._links.get(handler.path.lstrip("/").split("?", 1)[0])
        if server_path is None:
            return self._fail(handler, 404)
        headers = {}
        if handler.headers.get("Range"):
            headers["Range"] = handler.headers["Range"]
        request = urllib.request.Request(self._url_for(server_path), headers=headers,
                                         method="HEAD" if head else "GET")
        try:
            upstream = self._open_url(request, TIMEOUT)
        except urllib.error.HTTPError as exc:
            return self._fail(handler, exc.code)
        except Exception as exc:                    # noqa: BLE001 - server gone, link lost
            log.info("stream relay: the server didn't answer: %s", exc)
            return self._fail(handler, 502)
        with upstream:
            handler.send_response(getattr(upstream, "status", None) or upstream.getcode())
            for name in PASS_HEADERS:
                value = upstream.headers.get(name)
                if value:
                    handler.send_header(name, value)
            handler.end_headers()
            if head:
                return
            try:
                shutil.copyfileobj(upstream, handler.wfile, CHUNK)
            except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError):
                pass                                # VLC seeked or closed: normal

    @staticmethod
    def _fail(handler, code):
        handler.send_response(code)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
