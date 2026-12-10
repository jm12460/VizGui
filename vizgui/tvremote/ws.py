"""A small blocking websocket client (RFC 6455), standard library only.

Enough for TV remote protocols: text messages, ping/pong, close, and ws:// or
wss:// (TVs use self-signed certificates, so wss:// isn't verified; the
pairing token/key is what authorizes us, and these are LAN-only devices).
"""
import base64
import hashlib
import os
import socket
import ssl
import struct
import urllib.parse

_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MAX_MESSAGE = 4 * 1024 * 1024


class WebSocketError(OSError):
    pass


class WebSocket:
    def __init__(self, url, timeout=10, headers=None):
        parts = urllib.parse.urlsplit(url)
        if parts.scheme not in ("ws", "wss") or not parts.hostname:
            raise ValueError(f"Not a websocket URL: {url}")
        secure = parts.scheme == "wss"
        port = parts.port or (443 if secure else 80)
        raw = socket.create_connection((parts.hostname, port), timeout=timeout)
        try:
            if secure:
                ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
                raw = ctx.wrap_socket(raw, server_hostname=parts.hostname)
            self.sock = raw
            self._buffer = b""
            path = parts.path or "/"
            if parts.query:
                path += "?" + parts.query
            key = base64.b64encode(os.urandom(16)).decode()
            host = parts.hostname if parts.port is None else f"{parts.hostname}:{port}"
            lines = [f"GET {path} HTTP/1.1", f"Host: {host}", "Upgrade: websocket",
                     "Connection: Upgrade", f"Sec-WebSocket-Key: {key}",
                     "Sec-WebSocket-Version: 13"]
            lines += [f"{k}: {v}" for k, v in (headers or {}).items()]
            self.sock.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            head = self._read_until(b"\r\n\r\n", 16384).decode("latin-1")
            status = head.split("\r\n", 1)[0]
            if " 101 " not in status + " ":
                raise WebSocketError(f"Handshake refused: {status}")
            accept = base64.b64encode(hashlib.sha1(key.encode() + _GUID).digest()).decode()
            fields = {line.split(":", 1)[0].strip().lower(): line.split(":", 1)[1].strip()
                      for line in head.split("\r\n")[1:] if ":" in line}
            if fields.get("sec-websocket-accept") != accept:
                raise WebSocketError("Handshake failed")
        except BaseException:
            raw.close()
            raise

    # ── low level ──
    def _recv_exact(self, n):
        while len(self._buffer) < n:
            chunk = self.sock.recv(max(4096, n - len(self._buffer)))
            if not chunk:
                raise WebSocketError("Connection closed")
            self._buffer += chunk
        data, self._buffer = self._buffer[:n], self._buffer[n:]
        return data

    def _read_until(self, marker, limit):
        while marker not in self._buffer:
            if len(self._buffer) > limit:
                raise WebSocketError("Handshake too long")
            chunk = self.sock.recv(4096)
            if not chunk:
                raise WebSocketError("Connection closed during handshake")
            self._buffer += chunk
        head, self._buffer = self._buffer.split(marker, 1)
        return head

    def _send_frame(self, opcode, payload):
        header = bytes([0x80 | opcode])
        n = len(payload)
        if n < 126:
            header += bytes([0x80 | n])
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack("!H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack("!Q", n)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(header + mask + masked)

    def _recv_frame(self):
        b1, b2 = self._recv_exact(2)
        fin, opcode, n = b1 & 0x80, b1 & 0x0F, b2 & 0x7F
        if n == 126:
            n = struct.unpack("!H", self._recv_exact(2))[0]
        elif n == 127:
            n = struct.unpack("!Q", self._recv_exact(8))[0]
        if n > MAX_MESSAGE:
            raise WebSocketError("Message too large")
        mask = self._recv_exact(4) if b2 & 0x80 else None
        payload = self._recv_exact(n)
        if mask:
            payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        return bool(fin), opcode, payload

    # ── public ──
    def send(self, text):
        self._send_frame(0x1, text.encode("utf-8"))

    def recv(self, timeout=None):
        """The next text message (pings are answered on the way)."""
        if timeout is not None:
            self.sock.settimeout(timeout)
        parts = []
        while True:
            fin, opcode, payload = self._recv_frame()
            if opcode == 0x9:                       # ping
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:                       # pong
                continue
            if opcode == 0x8:                       # close
                raise WebSocketError("Connection closed by the TV")
            parts.append(payload)
            if sum(len(p) for p in parts) > MAX_MESSAGE:
                raise WebSocketError("Message too large")
            if fin:
                return b"".join(parts).decode("utf-8", "replace")

    def close(self):
        try:
            self._send_frame(0x8, b"")
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
