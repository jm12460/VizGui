"""A tiny websocket server for tests (loopback, threads, stdlib only)."""
import base64
import hashlib
import socket
import struct
import threading

_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


class Peer:
    def __init__(self, conn, path):
        self.conn, self.path, self._buf = conn, path, b""

    def _exact(self, n):
        while len(self._buf) < n:
            chunk = self.conn.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self._buf += chunk
        data, self._buf = self._buf[:n], self._buf[n:]
        return data

    def send(self, text, opcode=0x1, fin=True):
        data = text.encode() if isinstance(text, str) else text
        head = bytes([(0x80 if fin else 0) | opcode])
        n = len(data)
        if n < 126:
            head += bytes([n])
        elif n < 65536:
            head += bytes([126]) + struct.pack("!H", n)
        else:
            head += bytes([127]) + struct.pack("!Q", n)
        self.conn.sendall(head + data)

    def recv(self):
        while True:
            b1, b2 = self._exact(2)
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack("!H", self._exact(2))[0]
            elif n == 127:
                n = struct.unpack("!Q", self._exact(8))[0]
            mask = self._exact(4)
            data = bytes(b ^ mask[i % 4] for i, b in enumerate(self._exact(n)))
            opcode = b1 & 0x0F
            if opcode == 0x8:
                raise ConnectionError("closed")
            if opcode in (0x9, 0xA):
                self.last_control = (opcode, data)
                continue
            return data.decode()


class FakeServer:
    """Calls ``handler(peer)`` for each websocket connection."""
    def __init__(self, handler, tls=None):
        self.handler = handler
        self.tls = tls
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        self.paths = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn):
        try:
            if self.tls is not None:
                conn = self.tls.wrap_socket(conn, server_side=True)
            data = b""
            while b"\r\n\r\n" not in data:
                data += conn.recv(4096)
            head = data.split(b"\r\n\r\n", 1)[0].decode()
            path = head.split(" ")[1]
            key = next(l.split(":", 1)[1].strip() for l in head.split("\r\n")
                       if l.lower().startswith("sec-websocket-key"))
            accept = base64.b64encode(hashlib.sha1(key.encode() + _GUID).digest()).decode()
            conn.sendall(("HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n"
                          f"Connection: Upgrade\r\nSec-WebSocket-Accept: {accept}\r\n\r\n").encode())
            self.paths.append(path)
            self.handler(Peer(conn, path))
        except (ConnectionError, OSError, StopIteration):
            pass
        finally:
            conn.close()

    def close(self):
        self.sock.close()
