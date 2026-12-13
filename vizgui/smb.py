"""SMB share identifiers and credentials, validated in one place.

Every entry point (Setup, the server's Sources dialog, server administration)
and every platform ``mount_share`` runs these checks, so a value is checked
again at the operating-system boundary even when a caller already did.

Validation is defence in depth: the platform layers must still never build
executable source or command lines from these values. Error messages name
the field, never its value, so they are safe to show and log.
"""
import ipaddress
import threading
import time
import unicodedata

MAX_SERVER = 253          # a DNS name
MAX_SHARE = 255           # Windows allows 80; Samba allows longer names
MAX_USER = 256
MAX_DOMAIN = 255
MAX_PASSWORD = 4096       # the server's existing text limit

# Bidirectional overrides, embeddings and isolates: never part of a real name,
# and they make a value display differently from what it is.
_BIDI = set("‪‫‬‭‮⁦⁧⁨⁩")
_NAME_PUNCT = set("-._")


class SmbInputError(ValueError):
    """An SMB server, share or credential VizGui won't use. The message names
    the field, never its value."""


def _unsafe(text):
    """Control characters (including line breaks and NUL), line/paragraph
    separators, lone surrogates and bidi controls. Letters, marks, digits,
    punctuation, symbols, spaces and joiners (e.g. ZWNJ) are all fine."""
    for c in text:
        cat = unicodedata.category(c)
        if cat in ("Cc", "Zl", "Zp", "Cs") or c in _BIDI:
            return True
    return False


def _require_text(value, label):
    if not isinstance(value, str):
        raise SmbInputError(f"{label} must be text")
    return value


def validate_server(value):
    """Return the server as VizGui stores it: an IPv4 address, an IPv6
    address (canonical, without brackets) or a host/NetBIOS name made of
    letters, digits, '-', '.' and '_' (any script).

    Names are limited to characters that every platform can carry in a URL
    host or a UNC path without escaping; NetBIOS punctuation such as ' or !
    has no portable representation there."""
    text = _require_text(value, "Server").strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1].strip()
    if not text:
        raise SmbInputError("Enter the server's name or address")
    if len(text) > MAX_SERVER:
        raise SmbInputError("Server name is too long")
    if _unsafe(text):
        raise SmbInputError("Server name contains control characters")
    if ":" in text or "%" in text:
        try:
            addr = ipaddress.IPv6Address(text)
        except ValueError:
            raise SmbInputError(
                "Server isn't a valid name or IPv6 address (enter it without a port)") from None
        if addr.scope_id:
            raise SmbInputError(
                "IPv6 addresses with an interface (%) aren't supported; use the "
                "server's name or another address")
        return addr.compressed
    try:
        return str(ipaddress.IPv4Address(text))
    except ValueError:
        pass
    name = text[:-1] if text.endswith(".") else text
    labels = name.split(".")
    if any(not label for label in labels):
        raise SmbInputError("Server name has an empty part between dots")
    for c in name:
        if not (c.isalnum() or c in _NAME_PUNCT
                or unicodedata.category(c).startswith("M")):
            raise SmbInputError(
                "Server name can contain only letters, digits, '-', '.' and '_'")
    return name


def validate_share(value):
    """Return the share name (surrounding spaces removed, as Setup saves it).

    Refused, with the reason:
    - control characters: they corrupt line-based tool input and logs;
    - '/' and '\\': path separators, so the value would name a folder
      inside a share rather than a share;
    - '"': not allowed in Windows share names, and VizGui refuses it as a
      defence in depth against any quoted interpreter context;
    - '.' and '..': path traversal, not share names.
    Everything else (spaces, Unicode, '$' for hidden shares, '&', '#', '%')
    is kept; platforms encode it as their URL or path syntax requires."""
    text = _require_text(value, "Share").strip()
    if not text:
        raise SmbInputError("Enter the share name")
    if len(text) > MAX_SHARE:
        raise SmbInputError("Share name is too long")
    if _unsafe(text):
        raise SmbInputError("Share name contains control characters")
    if "/" in text or "\\" in text:
        raise SmbInputError("Enter only the share name, without '/' or '\\' "
                            "(folders inside the share come later)")
    if '"' in text:
        raise SmbInputError("Share name can't contain '\"'")
    if text in (".", ".."):
        raise SmbInputError("Share name can't be '.' or '..'")
    return text


def validate_target(server, share):
    """(server, share), normalized; raises SmbInputError."""
    return validate_server(server), validate_share(share)


def validate_credentials(user="", domain="", password=""):
    """Check credentials without changing them; raises SmbInputError.
    ``password`` None means "none given".

    User name and domain may be any text except control characters: real
    accounts use spaces, '@' (user@domain), '\\' (DOMAIN\\user) and any
    script. The password may contain anything except NUL and line breaks:
    Linux passes it to gio as one line of input, and the Windows and macOS
    APIs take NUL-terminated strings."""
    user = _require_text(user, "User name")
    domain = _require_text(domain, "Domain")
    password = "" if password is None else _require_text(password, "Password")
    if len(user) > MAX_USER:
        raise SmbInputError("User name is too long")
    if len(domain) > MAX_DOMAIN:
        raise SmbInputError("Domain is too long")
    if len(password) > MAX_PASSWORD:
        raise SmbInputError("Password is too long")
    if _unsafe(user):
        raise SmbInputError("User name contains control characters")
    if _unsafe(domain):
        raise SmbInputError("Domain contains control characters")
    if any(c in password for c in "\x00\r\n"):
        raise SmbInputError("Password can't contain line breaks")
    if any(unicodedata.category(c) == "Cs" for c in password):
        raise SmbInputError("Password contains invalid characters")


def is_ipv6(server):
    try:
        ipaddress.IPv6Address(server)
        return True
    except ValueError:
        return False


def url_host(server):
    """The host part of an smb:// URL: IPv6 in brackets."""
    return f"[{server}]" if is_ipv6(server) else server


def unc_host(server):
    """The host part of a Windows UNC path. UNC paths can't contain ':', so
    IPv6 uses Windows' ipv6-literal.net transcription."""
    if is_ipv6(server):
        return server.replace(":", "-") + ".ipv6-literal.net"
    return server


def url_share_lenient(share):
    """The share for a URL handed to gio, unchanged except for the three
    characters that would otherwise change the URL's meaning ('%', '#', '?').
    Every share name that worked before is passed exactly as before."""
    return share.replace("%", "%25").replace("#", "%23").replace("?", "%3F")


# ---- one native connection attempt per share at a time ----
# Windows and macOS mount through calls VizGui cannot cancel once started
# (WNetAddConnection2W, NetFSMountURLSync). A caller stops waiting at its
# deadline, but the attempt it started keeps running until the OS gives up.
# Tracking attempts per share means a second caller waits for that attempt
# (bounded by its own deadline) instead of starting another one behind it, so
# an unresponsive server can never pile up blocked attempts. MAX_ATTEMPTS caps
# them across all shares: each outstanding attempt holds a thread (Windows) or
# a helper process (macOS) until the OS returns, so many unreachable shares
# must not add up to unbounded threads or processes.
MAX_ATTEMPTS = 8
_attempts_lock = threading.Condition()
_attempts = {}


class ShareBusy(TimeoutError):
    """An earlier connection attempt to the same share is still running, or
    too many attempts to other shares are."""


class Attempt:
    def __init__(self, key):
        self.key = key
        self._done = threading.Event()

    def finished(self):
        return self._done.is_set()

    def wait(self, timeout):
        return self._done.wait(timeout)

    def finish(self):
        """Mark this attempt over (the native call returned, or the helper
        process it ran in has exited). Safe to call more than once."""
        self._done.set()
        with _attempts_lock:
            if _attempts.get(self.key) is self:
                del _attempts[self.key]
            _attempts_lock.notify_all()


def claim_attempt(server, share, deadline):
    """Become the one attempt for this share, waiting until ``deadline``
    (time.monotonic()) for an earlier attempt to the same share to end, and
    for a free slot when MAX_ATTEMPTS are outstanding. Raises ShareBusy if
    neither happens in time. The caller must call finish() on the result."""
    key = (server.lower(), share.lower())
    with _attempts_lock:
        while True:
            earlier = _attempts.get(key)
            if earlier is None and len(_attempts) < MAX_ATTEMPTS:
                mine = Attempt(key)
                _attempts[key] = mine
                return mine
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if earlier is not None:
                    raise ShareBusy("An earlier attempt to connect to this share is "
                                    "still running. Try again in a moment.")
                raise ShareBusy("Too many network shares are still trying to connect. "
                                "Try again in a moment.")
            _attempts_lock.wait(remaining)


# ---- how a saved share signs in ----
# Password and guest shares are saved exactly as before modes existed (the
# "guest" flag plus user/domain/password). Only the new "use the login this
# computer already has" choice adds a field, "auth": "system", and only when
# the user picks it in the share dialog; loading or saving never adds it.
# "password" and "guest" are also accepted as "auth" values on reading.
AUTH_PASSWORD = "password"   # VizGui stores the login and supplies it
AUTH_GUEST = "guest"         # no login (the server must allow guests)
AUTH_SYSTEM = "system"       # VizGui sends no login; the OS uses one it already has
AUTH_MODES = (AUTH_PASSWORD, AUTH_GUEST, AUTH_SYSTEM)


def effective_mode(entry):
    """How a saved entry signs in: "password", "guest" or "system". Raises
    SmbInputError for an "auth" value this version doesn't know (written by a
    newer VizGui): refusing is safer than guessing which login to send."""
    mode = entry.get("auth")
    if mode is None:
        return AUTH_GUEST if entry.get("guest") else AUTH_PASSWORD
    if mode not in AUTH_MODES:
        raise SmbInputError("This share's sign-in setting isn't recognized; edit the share")
    return mode


def mount_arguments(entry):
    """Keyword arguments for ``platforms.mount_share`` from a saved SMB entry.
    Never changes the entry.

    A blank saved password means "none given" (None), exactly as before:
    Windows and macOS then use the OS default for that user, Linux sends gio
    an empty answer. Accounts with a deliberately empty password aren't
    supported apart from guest (Windows refuses blank-password network
    sign-ins by default)."""
    if not isinstance(entry, dict):
        raise SmbInputError("Invalid share settings")
    args = {"server": entry.get("server", ""), "share": entry.get("share", "")}
    mode = effective_mode(entry)
    if mode == AUTH_GUEST:
        args.update(guest=True)
    elif mode == AUTH_SYSTEM:
        args.update(system_login=True)
    else:
        args.update(user=entry.get("user", ""), domain=entry.get("domain", ""),
                    password=entry.get("password") or None, guest=False)
    return args
