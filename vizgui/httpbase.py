"""The HTTP server class VizGui's servers build on."""
import socketserver
from http.server import ThreadingHTTPServer


class QuickBindHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer without the host-name lookup at startup.

    http.server's server_bind() sets ``server_name`` from socket.getfqdn(host),
    a value VizGui never uses. On Windows that lookup for 0.0.0.0 can take 20 s
    or more, and the phone remote starts on the window's thread, so the window
    froze at startup."""

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = port
