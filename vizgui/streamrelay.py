"""A relay on this computer for streams from a VizGui server elsewhere.

"VLC on this PC" plays a file from the server's library. A desktop talks to
a server on another computer over the encrypted, certificate-pinned link
(securelink.py), which VLC can't do itself; handing VLC the server's plain
address would send the video and its link unencrypted. So VLC plays
``http://127.0.0.1:<port>/<id>`` instead, and this relay forwards each request,
seeking (Range) included, to the server's ``/media/<ticket>`` over the
client's own connection.

A stream that breaks off part way (the network dropped for a moment, or the
server closed it during a long pause) is picked up again from the next byte,
so VLC never notices. If the server can't go on with it, VLC's connection is
closed: left open, VLC waits forever.

Only this computer can reach it (bound to 127.0.0.1, and requests must name
127.0.0.1 or localhost, against DNS rebinding), and it only serves the links
it was given, by unguessable ids.
"""
import http.client
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

from .httpbase import QuickBindHTTPServer
from .paths import log

CHUNK = 256 * 1024
TIMEOUT = 30
# How long to keep trying to go on with a stream that broke off.
GIVE_UP_S = 60
EMPTY_ANSWERS = 3
# Response headers VLC needs to seek and know what it's playing.
PASS_HEADERS = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges",
                "Last-Modified")


def _span(response):
    """(first byte, last byte, file size) a response carries, or None."""
    if (getattr(response, "status", None) or response.getcode()) == 206:
        match = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)",
                             (response.headers.get("Content-Range") or "").strip())
        return tuple(map(int, match.groups())) if match else None
    length = response.headers.get("Content-Length") or ""
    return (0, int(length) - 1, int(length)) if length.isdigit() else None


def _copy(upstream, out):
    """Copy until ``upstream`` ends or breaks -> bytes copied. Raises OSError
    only when ``out`` (VLC) is gone."""
    copied = 0
    while True:
        try:
            data = upstream.read(CHUNK)
        except (OSError, http.client.HTTPException):
            return copied
        if not data:
            return copied
        out.write(data)
        copied += len(data)


class StreamRelay:
    def __init__(self, open_url, url_for):
        """``url_for(server_path)`` -> the server's full URL for a path such
        as "/media/<ticket>"; ``open_url(request, timeout)`` opens it over
        the client's connection (ServerClient._open: pinned TLS for a server
        on another computer)."""
        self._open_url, self._url_for = open_url, url_for
        self._links, self._again = {}, {}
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

    def add(self, server_path, again=None):
        """A local URL VLC can play for the server's ``server_path``.
        ``again()`` -> a new one for the same file, or None: a server that was
        started again doesn't know the old one."""
        self.start()
        link = secrets.token_urlsafe(24)
        with self._lock:
            if len(self._links) >= 64:              # old links: drop the oldest
                self._links.pop(next(iter(self._links)))
            self._links[link] = server_path
            if again is not None:
                self._again[link] = again
            for old in [k for k in self._again if k not in self._links]:
                del self._again[old]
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
            link = handler.path.lstrip("/").split("?", 1)[0]
            server_path = self._links.get(link)
        if server_path is None:
            return self._fail(handler, 404)
        try:
            try:
                upstream = self._open(server_path, handler.headers.get("Range"), head)
            except urllib.error.HTTPError as exc:
                server_path = self._renewed(link, server_path) if exc.code == 404 else None
                if server_path is None:
                    return self._fail(handler, exc.code)
                exc.close()
                upstream = self._open(server_path, handler.headers.get("Range"), head)
        except urllib.error.HTTPError as exc:
            return self._fail(handler, exc.code)
        except Exception as exc:                    # noqa: BLE001 - server gone, link lost
            log.info("stream relay: the server didn't answer: %s", exc)
            return self._fail(handler, 502)
        try:
            handler.send_response(getattr(upstream, "status", None) or upstream.getcode())
            for name in PASS_HEADERS:
                value = upstream.headers.get(name)
                if value:
                    handler.send_header(name, value)
            handler.end_headers()
            if head:
                return
            self._stream(handler, upstream, server_path, link)
        except OSError:
            handler.close_connection = True         # VLC seeked or closed: normal
        finally:
            upstream.close()

    def _open(self, server_path, byte_range=None, head=False):
        request = urllib.request.Request(self._url_for(server_path),
                                         headers={"Range": byte_range} if byte_range else {},
                                         method="HEAD" if head else "GET")
        return self._open_url(request, TIMEOUT)

    def _renewed(self, link, server_path):
        """The file's new path on the server, or None."""
        with self._lock:
            again, now = self._again.get(link), self._links.get(link)
        if now != server_path:                      # (another request of VLC's just did)
            return now
        try:
            new = again() if again is not None else None
        except Exception as exc:                    # noqa: BLE001 - unreachable, or not allowed
            log.info("stream relay: no new link from the server: %s", exc)
            return None
        if new:
            log.info("stream relay: the server was started again: going on with a new link")
            with self._lock:
                if link in self._links:
                    self._links[link] = new
        return new or None

    def _stream(self, handler, upstream, server_path, link=None):
        """Send VLC every byte it was promised, going on from the next one
        when the server's stream breaks off. Raises OSError when VLC closes."""
        span = _span(upstream)
        at, empty = span[0] if span else 0, 0
        while upstream is not None:
            with upstream:
                copied = _copy(upstream, handler.wfile)
            at += copied
            if span is not None and at > span[1]:
                return
            # Answers without a single byte: it can't read the file there.
            empty = 0 if copied else empty + 1
            if span is None or empty >= EMPTY_ANSWERS:
                break
            upstream = self._go_on(server_path, at, span, link)
        handler.close_connection = True             # less than was promised: say so

    def _go_on(self, server_path, at, span, link=None):
        """The stream again from byte ``at``, or None if it can't go on."""
        _, last, size = span
        broke, wait, renewed = time.monotonic(), 0.25, False
        with self._lock:
            server_path = self._links.get(link, server_path)
        while self._httpd is not None:
            try:
                upstream = self._open(server_path, f"bytes={at}-{last}")
            except urllib.error.HTTPError as exc:
                exc.close()
                new = self._renewed(link, server_path) if exc.code == 404 and not renewed else None
                if new:
                    server_path, renewed = new, True
                    continue
                if exc.code < 500:                  # the link is no longer good
                    log.warning("stream relay: the stream broke off and the server won't "
                                "go on with it (%s)", exc.code)
                    return None
            except (OSError, http.client.HTTPException):
                pass                                # still unreachable
            else:
                if _span(upstream) == (at, last, size):
                    log.info("stream relay: the stream broke off at byte %s; went on after "
                             "%.1fs", at, time.monotonic() - broke)
                    return upstream
                upstream.close()                    # not the same file any more
                log.warning("stream relay: the stream broke off and the server's file changed")
                return None
            if time.monotonic() - broke + wait > GIVE_UP_S:
                log.warning("stream relay: the stream broke off and the server didn't answer "
                            "for %ss", GIVE_UP_S)
                return None
            time.sleep(wait)
            wait = min(wait * 2, 4)
        return None

    @staticmethod
    def _fail(handler, code):
        handler.send_response(code)
        handler.send_header("Content-Length", "0")
        handler.end_headers()
