"""Encrypted link between a desktop and a VizGui server on another computer.

The server has its own certificate and listens with TLS on the web port + 1.
Browsers would warn about that certificate, so phones keep the plain port;
desktops pin it instead.

To pin the right certificate without trusting the network, a desktop pairs
with a short code it already has (the phone PIN, or the admin code shown on the
server machine) using SPAKE2 (RFC 9382) over the RFC 3526 2048-bit group. The
code itself never crosses the network, and the exchange includes the
certificate fingerprint each side sees. So it only succeeds when both sides
know the code AND talk to the same certificate. An impostor in the middle gets
one guess per try, and tries are limited (attempts.py). After pairing, the
desktop trusts exactly that certificate.

TLS supplies the encryption; SPAKE2 only proves who is on the other end.
"""
import datetime
import hashlib
import hmac
import http.client
import os
import secrets
import socket
import ssl
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.request

from .paths import log

SECURE_PORT_OFFSET = 1
CERT_NAME = "server-cert.pem"
KEY_NAME = "server-key.pem"

# RFC 3526 group 14: p = 2^2048 - 2^1984 - 1 + 2^64 * (floor(2^1918 pi) + 124476),
# a safe prime; 2 generates the subgroup of prime order q = (p - 1) / 2.
P = int(
    "FFFFFFFFFFFFFFFFC90FDAA22168C234C4C6628B80DC1CD129024E088A67CC74"
    "020BBEA63B139B22514A08798E3404DDEF9519B3CD3A431B302B0A6DF25F1437"
    "4FE1356D6D51C245E485B576625E7EC6F44C42E9A637ED6B0BFF5CB6F406B7ED"
    "EE386BFB5A899FA5AE9F24117C4B1FE649286651ECE45B3DC2007CB8A163BF05"
    "98DA48361C55D39A69163FA8FD24CF5F83655D23DCA3AD961C62F356208552BB"
    "9ED529077096966D670C354E4ABC9804F1746C08CA18217C32905E462E36CE3B"
    "E39E772C180E86039B2783A2EC07A28FB5C55DF06F4C52C9DE2BCBF695581718"
    "3995497CEA956AE515D2261898FA051015728E5A8AACAA68FFFFFFFFFFFFFFFF", 16)
Q = (P - 1) // 2
G = 2
ELEMENT_BYTES = 256
PROTOCOL = b"VizGui-SPAKE2-MODP14-SHA256-v1"
KINDS = ("pin", "admin")


def _expand(label, nbytes):
    out = b""
    counter = 0
    while len(out) < nbytes:
        out += hashlib.sha512(PROTOCOL + b"|" + label + counter.to_bytes(4, "big")).digest()
        counter += 1
    return int.from_bytes(out[:nbytes], "big")


def _hash_to_group(label):
    # Squaring lands in the order-q subgroup; nobody knows its discrete log.
    return pow(_expand(label, ELEMENT_BYTES + 64) % P, 2, P)


M = _hash_to_group(b"M")
N = _hash_to_group(b"N")


def normalize_code(code):
    """A pairing code as typed: spaces and dashes don't matter, and full-width
    digits are digits. Everything else counts, so a hand-edited code such as
    "secret" is not the same code as an empty one."""
    text = unicodedata.normalize("NFKC", str(code))
    return "".join(c for c in text if not c.isspace() and c != "-")


def _password_scalar(kind, code):
    code = normalize_code(code)
    if not code:
        raise ValueError("Enter the code")
    return _expand(b"w|" + kind.encode() + b"|" + code.encode("utf-8", "surrogatepass"),
                   ELEMENT_BYTES + 64) % Q


def _blinded(e):
    """An exponent equivalent to e for elements of the order-Q subgroup, with a
    random multiple of Q added: pow's running time then no longer depends only
    on the code (RFC 9382 section 7 asks for code-independent timing)."""
    return e % Q + secrets.randbits(64) * Q


def same_secret(a, b):
    """Constant-time equality for secrets that may hold any text: headers and
    JSON can carry non-ASCII, which compare_digest refuses for str."""
    return hmac.compare_digest(str(a).encode("utf-8", "surrogatepass"),
                               str(b).encode("utf-8", "surrogatepass"))


def _element(value):
    """Parse and validate a peer's group element (hex)."""
    try:
        v = int(value, 16)
    except (TypeError, ValueError):
        raise ValueError("bad element") from None
    if not 1 < v < P - 1 or pow(v, Q, P) != 1:
        raise ValueError("bad element")
    return v


def _encode(v):
    return v.to_bytes(ELEMENT_BYTES, "big")


def _lp(data):
    return len(data).to_bytes(8, "little") + data


def _confirmations(kind, fingerprint, t, s, k, w):
    """(client confirmation, server confirmation) for this transcript."""
    transcript = b"".join(_lp(x) for x in (
        PROTOCOL, kind.encode(), fingerprint.encode(), _encode(t), _encode(s), _encode(k),
        w.to_bytes(ELEMENT_BYTES, "big")))
    ka = hashlib.sha256(transcript).digest()[16:]
    keys = hmac.new(ka, b"ConfirmationKeys", hashlib.sha256).digest()
    kc_client, kc_server = keys[:16], keys[16:]
    return (hmac.new(kc_client, transcript, hashlib.sha256).hexdigest(),
            hmac.new(kc_server, transcript, hashlib.sha256).hexdigest())


class ClientExchange:
    """The desktop's side: start() -> message; finish(reply) -> confirmation
    to send back, or None if the server doesn't know the code (or isn't the
    server whose certificate we see)."""
    def __init__(self, kind, code, fingerprint):
        self.kind, self.fingerprint = kind, fingerprint
        self._w = _password_scalar(kind, code)
        self._x = secrets.randbelow(Q - 1) + 1
        self.t = pow(G, self._x, P) * pow(M, _blinded(self._w), P) % P

    def start(self):
        return {"kind": self.kind, "t": format(self.t, "x")}

    def finish(self, reply):
        try:
            s = _element(reply.get("s"))
        except (ValueError, AttributeError):
            return None
        k = pow(s * pow(N, _blinded(-self._w), P) % P, self._x, P)
        mine, theirs = _confirmations(self.kind, self.fingerprint, self.t, s, k, self._w)
        if not same_secret(reply.get("confirm", ""), theirs):
            return None
        return mine


def server_reply(kind, code, fingerprint, t_hex):
    """The server's side of one exchange: (reply for the client, expected
    client confirmation). Raises ValueError for a malformed message."""
    t = _element(t_hex)
    w = _password_scalar(kind, code)
    y = secrets.randbelow(Q - 1) + 1
    s = pow(G, y, P) * pow(N, _blinded(w), P) % P
    k = pow(t * pow(M, _blinded(-w), P) % P, y, P)
    client, server = _confirmations(kind, fingerprint, t, s, k, w)
    return {"s": format(s, "x"), "confirm": server}, client


# ── certificates ────────────────────────────────────────────────────────────

def fingerprint(der):
    return hashlib.sha256(der).hexdigest()


def ensure_certificate(directory):
    """The server's certificate and key paths, created on first use. An
    existing pair is returned untouched. The key is readable by this user
    only (mode 0600; on Windows an explicit ACL, see _restrict_to_this_user).
    Needs the `cryptography` package."""
    cert_path = os.path.join(directory, CERT_NAME)
    key_path = os.path.join(directory, KEY_NAME)
    if os.path.isfile(cert_path) and os.path.isfile(key_path):
        return cert_path, key_path
    # Regenerating: the certificate is written last, so a pair that's
    # complete on disk was always written together. A leftover certificate
    # without its key goes first, so a failure below can't leave it next to
    # a new key it doesn't match.
    if os.path.isfile(cert_path):
        os.unlink(cert_path)
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "VizGui server")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=36500))
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    os.makedirs(directory, mode=0o700, exist_ok=True)
    _write_private(key_path, key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption()))
    _write_private(cert_path, cert.public_bytes(serialization.Encoding.PEM))
    return cert_path, key_path


def _write_private(path, data):
    """Write ``data`` to ``path`` readable by this user only, atomically: a
    temporary file in the same folder, protected before anything is written
    to it, then renamed over ``path``. On any failure the temporary file is
    closed and removed and ``path`` is left as it was."""
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))
    try:
        try:
            f = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            raise
        with f:                          # closes the descriptor on every path
            if os.name == "nt":
                # Windows has no POSIX modes (os.fchmod is missing before
                # Python 3.13 and only sets the read-only flag after it).
                _restrict_to_this_user(tmp)
            else:
                os.fchmod(f.fileno(), 0o600)
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# Windows: the key file gets its own protected DACL, granting full control to
# the user VizGui runs as, SYSTEM and Administrators (the principals a user
# profile grants by default) and nothing inherited from the folder. In a
# normal profile %APPDATA% already allows only those, but VizGui can't rely on
# that: APPDATA may be redirected (folder redirection to a server share), its
# ACL changed, or point elsewhere. Set before any key bytes are written; if it
# can't be set, writing fails rather than leaving the key unprotected.
_SE_FILE_OBJECT = 1
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1


def _current_user_sid():
    """The string SID of the user this process runs as (from its token)."""
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                          ctypes.POINTER(wintypes.HANDLE)]
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                             wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p,
                                                ctypes.POINTER(wintypes.LPWSTR)]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), _TOKEN_QUERY,
                                     ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, _TOKEN_USER, buf, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        sid = ctypes.c_void_p.from_buffer(buf).value      # TOKEN_USER.User.Sid
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return text.value
        finally:
            kernel32.LocalFree(text)
    finally:
        kernel32.CloseHandle(token)


def _restrict_to_this_user(path):
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.ULONG)]
    advapi32.GetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p, ctypes.POINTER(wintypes.BOOL), ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.BOOL)]
    advapi32.SetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.c_void_p, ctypes.c_void_p]
    advapi32.SetNamedSecurityInfoW.restype = wintypes.DWORD
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    # P = protected (nothing inherited from the folder); FA = full access.
    sddl = f"D:P(A;;FA;;;{_current_user_sid()})(A;;FA;;;SY)(A;;FA;;;BA)"
    sd = ctypes.c_void_p()
    if not advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
            sddl, 1, ctypes.byref(sd), None):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        present, defaulted, dacl = wintypes.BOOL(), wintypes.BOOL(), ctypes.c_void_p()
        if not advapi32.GetSecurityDescriptorDacl(sd, ctypes.byref(present), ctypes.byref(dacl),
                                                  ctypes.byref(defaulted)) or not present:
            raise ctypes.WinError(ctypes.get_last_error())
        error = advapi32.SetNamedSecurityInfoW(
            path, _SE_FILE_OBJECT,
            _DACL_SECURITY_INFORMATION | _PROTECTED_DACL_SECURITY_INFORMATION,
            None, None, dacl, None)
        if error:
            raise ctypes.WinError(error)
    finally:
        kernel32.LocalFree(sd)


def server_context(cert_path, key_path):
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.load_cert_chain(cert_path, key_path)
    return ctx


def _client_context():
    # Trust comes from the pinned fingerprint, not from a certificate authority.
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def peer_fingerprint(host, port, timeout=5):
    """The fingerprint of whatever certificate host:port presents (unverified:
    pairing then proves it belongs to the real server)."""
    with socket.create_connection((host, port), timeout=timeout) as raw:
        with _client_context().wrap_socket(raw) as tls:
            return fingerprint(tls.getpeercert(binary_form=True))


class CertificateChanged(ssl.SSLError):
    """The server presented a different certificate than the paired one."""


class PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """urllib handler that only talks to the server with this certificate."""
    def __init__(self, pinned):
        super().__init__(context=_client_context())
        self.pinned = pinned

    def https_open(self, req):
        pinned = self.pinned

        class Connection(http.client.HTTPSConnection):
            def connect(self):
                super().connect()
                seen = fingerprint(self.sock.getpeercert(binary_form=True))
                if not same_secret(seen, pinned):
                    self.sock.close()
                    raise CertificateChanged("server certificate changed")

        return self.do_open(Connection, req, context=self._context)


class RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Never follow a redirect. urllib would copy every custom header (the
    playback and admin tokens) onto the new request, even to plain HTTP or
    another host. VizGui servers never redirect, so a redirect surfaces as an
    HTTPError instead."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _RefusePlainHTTP(urllib.request.HTTPHandler):
    def http_open(self, req):
        raise urllib.error.URLError("plain HTTP refused on the encrypted link")


def opener(pinned):
    """urllib opener that only talks HTTPS to the server with this
    certificate, and never follows redirects."""
    return urllib.request.build_opener(PinnedHTTPSHandler(pinned), RefuseRedirects(),
                                       _RefusePlainHTTP())


# ── server side: TLS listener and pending exchanges ─────────────────────────

class PendingExchanges:
    """Exchanges started but not finished. Each start counts as one try."""
    MAX = 16
    TTL = 60

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._pending = {}

    def add(self, kind, expected, secret, generation=None):
        """``generation``: the credential generation (devices.generation) read
        before the code was; finish refuses the exchange once it changes."""
        with self._lock:
            now = self._clock()
            self._pending = {k: v for k, v in self._pending.items() if v[2] > now}
            if len(self._pending) >= self.MAX:
                return None
            ident = secrets.token_urlsafe(16)
            self._pending[ident] = (kind, expected, now + self.TTL, secret, generation)
            return ident

    def take(self, ident):
        """(kind, expected, secret) once; see ``take_with_generation``."""
        taken = self.take_with_generation(ident)
        return None if taken is None else taken[:3]

    def take_with_generation(self, ident):
        with self._lock:
            entry = self._pending.pop(str(ident), None)
        if entry is None or entry[2] <= self._clock():
            return None
        return entry[0], entry[1], entry[3], entry[4]


# For the TLS handshake, and for a client to send its request or take a short
# answer. Not for video: a paused player reads nothing for as long as it's
# paused (webremote lifts the limit while it sends a file).
REQUEST_TIMEOUT = 15


def start_secure_server(handler_class, win, port, directory, bind="0.0.0.0"):
    """TLS twin of the phone web server (same handler, marked secure).
    The TLS handshake runs on the request thread, not the accept loop."""
    from .httpbase import QuickBindHTTPServer

    cert_path, key_path = ensure_certificate(directory)
    ctx = server_context(cert_path, key_path)
    with open(cert_path, "rb") as f:
        der = ssl.PEM_cert_to_DER_cert(f.read().decode())

    class SecureServer(QuickBindHTTPServer):
        daemon_threads = True

        def finish_request(self, request, client_address):
            request.settimeout(REQUEST_TIMEOUT)
            try:
                tls = ctx.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError):
                return
            try:
                self.RequestHandlerClass(tls, client_address, self)
            finally:
                try:
                    tls.close()
                except OSError:
                    pass

    httpd = SecureServer((bind, port), handler_class)
    httpd.win = win
    httpd.secure = True
    httpd.fingerprint = fingerprint(der)
    httpd.exchanges = PendingExchanges()
    httpd.media_lock = threading.Lock()
    httpd.media_tickets = {}
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    log.info("encrypted desktop link on port %s", port)
    return httpd
