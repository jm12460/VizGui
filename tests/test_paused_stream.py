"""A film paused in "VLC on this PC" goes on afterwards, however long it was
paused and whatever the connection did meanwhile (2026-12-27: the encrypted
server dropped a stream nobody had read for 15 s, and VLC waited forever).
The real encrypted server and relay on loopback; the last test has real VLC."""
import base64
import hashlib
import http.client
import re
import shutil
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler

import pytest

from vizgui import config, securelink, streamrelay, webremote
from vizgui.httpbase import QuickBindHTTPServer
from vizgui.streamrelay import StreamRelay

MB = 1024 * 1024
LIMIT = 0.5                     # the server's 15 s limit, shortened


def film(path, size=48 * MB):
    """More than the sockets on the way hold, no two parts of it the same."""
    with open(path, "wb") as f:
        for i in range(size // 1024):
            f.write(i.to_bytes(8, "big") * 128)
    return path


def digest(chunks):
    h = hashlib.sha256()
    for chunk in chunks:
        h.update(chunk)
    return h.hexdigest()


def rest(response):
    return iter(lambda: response.read(MB), b"")


@pytest.fixture
def server(tmp_path, monkeypatch):
    """VizGui's own encrypted server, sharing ``tmp_path / "media"``."""
    media = tmp_path / "media"
    media.mkdir()
    monkeypatch.setattr(securelink, "REQUEST_TIMEOUT", LIMIT)
    monkeypatch.setattr(config, "CFG", {"web": {"token": "secret"},
                                        "sources": [{"kind": "local", "path": str(media)}]})
    httpd = webremote.start_secure_web_server(object(), 0, str(tmp_path / "tls"), bind="127.0.0.1")

    def link(path):
        httpd.media_tickets["ticket"] = (str(path), time.monotonic() + 600, "")
        return "/media/ticket"

    def opened(request, timeout):
        return securelink.opener(httpd.fingerprint).open(request, timeout=timeout)
    relay = StreamRelay(opened, lambda p: f"https://127.0.0.1:{httpd.server_port}{p}")
    httpd.media, httpd.link, httpd.relay = media, link, relay
    yield httpd
    relay.stop()
    httpd.shutdown()
    httpd.server_close()


def test_the_encrypted_server_waits_for_a_paused_player(server):
    """On its own, so an older VizGui on the other computer gains too."""
    path = film(server.media / "film.mkv")
    request = urllib.request.Request(
        f"https://127.0.0.1:{server.server_port}{server.link(path)}")
    with securelink.opener(server.fingerprint).open(request, timeout=10) as response:
        start = response.read(MB)
        time.sleep(LIMIT * 4)
        assert digest([start, *rest(response)]) == digest([path.read_bytes()])


def test_the_limit_still_holds_for_handshakes_and_requests(server):
    began = time.monotonic()
    with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as silent:
        assert silent.recv(1) == b""                         # never says hello
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    raw = socket.create_connection(("127.0.0.1", server.server_port), timeout=5)
    with context.wrap_socket(raw) as half:
        half.sendall(b"GET /media/ticket HTTP/1.1\r\n")      # and never the rest
        try:
            assert half.recv(1) == b""
        except ssl.SSLError:
            pass                                             # closed without a goodbye
    assert time.monotonic() - began < 4


# ── the relay, when a stream breaks off ───────────────────────────────────

DATA = b"".join(i.to_bytes(4, "big") for i in range(500_000))


class Flaky:
    """A server that breaks off each stream after ``cut`` bytes and answers
    ``then(handler)`` instead, for later requests, when that's set."""

    def __init__(self, cut):
        self.cut, self.then, self.asked, self.data = cut, None, [], DATA
        flaky = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                flaky.asked.append(self.headers.get("Range"))
                if flaky.then and len(flaky.asked) > 1 and flaky.then(self):
                    return
                size, start, end = len(flaky.data), 0, len(flaky.data) - 1
                match = re.match(r"bytes=(\d+)-(\d*)", self.headers.get("Range") or "")
                if match:
                    start, end = int(match[1]), int(match[2] or end)
                self.send_response(206 if match else 200)
                if match:
                    self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Length", str(end - start + 1))
                self.end_headers()
                self.wfile.write(flaky.data[start:end + 1][:flaky.cut])

        self.httpd = QuickBindHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.relay = StreamRelay(lambda r, t: urllib.request.urlopen(r, timeout=t),
                                 lambda p: base + p)

    def get(self, byte_range=None):
        headers = {"Range": byte_range} if byte_range else {}
        return urllib.request.urlopen(
            urllib.request.Request(self.relay.add("/media/x"), headers=headers), timeout=5)

    def close(self):
        self.relay.stop()
        self.httpd.shutdown()
        self.httpd.server_close()


@pytest.fixture
def flaky(monkeypatch):
    monkeypatch.setattr(streamrelay, "GIVE_UP_S", 1)
    server = Flaky(cut=300_000)
    yield server
    server.close()


def test_a_broken_stream_goes_on_from_the_next_byte(flaky):
    with flaky.get() as response:
        assert response.read() == DATA
    assert flaky.asked[:3] == [None, f"bytes=300000-{len(DATA) - 1}",
                               f"bytes=600000-{len(DATA) - 1}"]


def test_so_does_the_part_vlc_asked_for_after_a_seek(flaky):
    with flaky.get("bytes=1000000-1700000") as response:
        assert response.headers["Content-Range"] == f"bytes 1000000-1700000/{len(DATA)}"
        assert response.read() == DATA[1000000:1700001]
    assert flaky.asked[1] == "bytes=1300000-1700000"


def test_a_server_that_is_briefly_away_is_waited_for(flaky):
    away = [503, 503]

    def then(handler):
        if away:
            handler.send_error(away.pop())
            return True
    flaky.then = then
    with flaky.get() as response:
        assert response.read() == DATA


@pytest.mark.parametrize("why", ["link no longer good", "file changed", "ranges ignored", "gone",
                                 "can't read on"])
def test_a_stream_that_cant_go_on_is_ended_not_left_hanging(flaky, why):
    def then(handler):
        if why == "link no longer good":
            handler.send_error(404)
        elif why == "gone":
            handler.connection.close()
        elif why == "can't read on":
            handler.send_response(206)
            handler.send_header("Content-Range",
                                f"bytes 300000-{len(DATA) - 1}/{len(DATA)}")
            handler.send_header("Content-Length", str(len(DATA) - 300_000))
            handler.end_headers()
        elif why == "file changed":
            flaky.data = DATA + b"longer"
            return False
        else:
            handler.send_response(200)
            handler.send_header("Content-Length", str(len(DATA)))
            handler.end_headers()
            handler.wfile.write(DATA)
        return True
    flaky.then = then
    link = flaky.relay.add("/media/x")
    # Like VLC, and unlike urllib, this doesn't ask for the connection to be
    # closed afterwards: the relay has to do it.
    player = http.client.HTTPConnection("127.0.0.1", flaky.relay.port, timeout=4)
    player.request("GET", "/" + link.rsplit("/", 1)[1])
    with pytest.raises(http.client.IncompleteRead) as got:
        player.getresponse().read()
    player.close()
    assert got.value.partial == DATA[:300_000]               # and nothing wrong after it
    assert len(flaky.asked) < 10


# ── with real VLC ─────────────────────────────────────────────────────────

class RealVlc:
    def __init__(self, url):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        self.process = subprocess.Popen(
            ["vlc", "-I", "http", "--http-host", "127.0.0.1", "--http-port", str(self.port),
             "--http-password", "test", "--no-one-instance", "--no-dbus", "--vout", "dummy",
             "--aout", "dummy", url],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def __call__(self, command=None):
        """Send ``command``; -> (state, seconds)."""
        query = f"?command={command}" if command else ""
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/requests/status.xml{query}",
            headers={"Authorization": "Basic " + base64.b64encode(b":test").decode()})
        with urllib.request.urlopen(request, timeout=4) as response:
            xml = response.read().decode()
        return re.search("<state>(.*?)<", xml)[1], int(re.search("<time>(.*?)<", xml)[1])

    def reaches(self, second, within):
        until = time.monotonic() + within
        while time.monotonic() < until:
            try:
                if self()[1] >= second:
                    return True
            except (OSError, TypeError):
                pass                                         # still starting
            time.sleep(0.1)
        return False


@pytest.mark.skipif(not (shutil.which("vlc") and shutil.which("ffmpeg")),
                    reason="needs VLC and ffmpeg")
def test_real_vlc_plays_on_after_a_long_pause(server):
    path = server.media / "film.mkv"                         # 2 MB a second, 80 MB
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:r=24:d=40",
                    "-c:v", "rawvideo", "-pix_fmt", "yuv420p", str(path)], check=True, timeout=60)
    vlc = RealVlc(server.relay.add(server.link(path)))
    try:
        assert vlc.reaches(2, within=20), "VLC didn't start playing"
        assert vlc("pl_pause")[0] in ("paused", "playing")
        time.sleep(LIMIT * 5)
        paused = vlc()
        assert paused[0] == "paused" and paused[1] < 10
        vlc("pl_pause")
        vlc("rate&val=8")
        assert vlc.reaches(35, within=20), f"stuck at {vlc()}"
    finally:
        vlc.process.kill()
        vlc.process.wait(5)
