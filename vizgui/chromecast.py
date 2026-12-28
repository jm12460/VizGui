"""go-chromecast wrapper: run commands against a Cast device, and scan."""
import re
import subprocess
import threading
import time

from . import platforms
from .paths import GC, log

# Devices this process found by scanning: addr -> (device, monotonic time).
# A phone can add only these as targets (see Engine.web_add_cast), so a paired
# phone can't make the server save an arbitrary address and port.
DISCOVERY_TTL = 600
_discovered = {}
_discovered_lock = threading.Lock()


def remember_discovered(devices, clock=time.monotonic):
    now = clock()
    with _discovered_lock:
        for key in [k for k, (_, seen) in _discovered.items() if now - seen > DISCOVERY_TTL]:
            del _discovered[key]
        for dev in devices:
            _discovered[dev["addr"]] = (dict(dev), now)


def same_tv(a, b):
    """The same Cast device, whatever its address is by now."""
    def number(device):
        return str(device.get("uuid") or "").replace("-", "").lower()
    return bool(number(a)) and number(a) == number(b)


def one_tv(a, b):
    """Whether two entries of the list are the same TV, by two ways to send to
    it (Cast and AirPlay). The address is all that those have in common."""
    return (a is not b and bool(a.get("addr")) and a.get("addr") == b.get("addr")
            and a.get("type", "cast") != b.get("type", "cast"))


def other_ways(targets, i):
    """The numbers of the other entries that are the same TV as number ``i``."""
    if type(i) is not int or not 0 <= i < len(targets):
        return []
    return [n for n, t in enumerate(targets) if one_tv(t, targets[i])]


def moved_to(target, device):
    """``target`` as it is at the address ``device`` was found at: its own
    settings stay (whom it's for, its paired remote)."""
    old, new = str(target.get("addr") or ""), device["addr"]
    out = {k: new + v[len(old):] if old and isinstance(v, str) and (v == old or v.startswith(old + ":"))
           else v for k, v in target.items()}
    return {**out, "addr": new, "cast_port": device.get("cast_port") or out.get("cast_port") or "8009"}


def as_one(targets):
    """``targets`` with a TV that's in there twice, as it was added again at its
    new address (an older app does that), once: there, with its own settings."""
    out = []
    for target in targets:
        known = next((n for n, t in enumerate(out) if t.get("type") == target.get("type") == "cast"
                      and same_tv(t, target)), None)
        if known is None:
            out.append(target)
        else:
            out[known] = moved_to(out[known], target)
    return out


def discovered(addr, clock=time.monotonic):
    """The device a recent scan found at ``addr``, or None."""
    with _discovered_lock:
        found = _discovered.get(str(addr or ""))
    if found is None or clock() - found[1] > DISCOVERY_TTL:
        return None
    return dict(found[0])


CAST_PORT = "8009"        # unless the device says otherwise (a speaker group does)


def gc(*args, timeout=15, device=None):
    """Run go-chromecast against ``device``, a target from the settings;
    return (ok, output)."""
    addr = (device or {}).get("addr")
    if not addr:
        return False, "no cast device configured"
    port = device.get("cast_port") or CAST_PORT
    try:
        p = subprocess.run([GC, "--addr", addr, "--port", str(port), *args],
                           capture_output=True, text=True, timeout=timeout, **platforms.no_window())
        out = (p.stdout + p.stderr).strip()
        if args and args[0] != "status":
            log.info("gc %s -> rc=%s %s", " ".join(args), p.returncode, out)
        return p.returncode == 0, out
    except Exception as e:
        log.warning("gc %s FAILED: %s", " ".join(args), e)
        return False, str(e)


SCAN_TIMEOUT = 8
_ANSI = re.compile(r"\x1b\[[0-9;]*m")

# discover()["error"]: why a scan has no answer (None when it ran fine, even
# if it found nothing).
MISSING, TIMEOUT, FAILED = "missing", "timeout", "failed"


def discover(timeout=SCAN_TIMEOUT, fallback=None):
    """Look for Cast devices with `go-chromecast ls`.

    -> {"devices": [{name, addr, cast_port, uuid}], "error": None | MISSING |
    TIMEOUT | FAILED, "message": plain-English text for the user ("" when the
    scan ran fine)}. "Nothing found" is not an error: go-chromecast exits 0
    then, and only a broken discovery exits non-zero.

    When go-chromecast runs fine but finds nothing, the unicast-reply query in
    mdns.py is tried (``fallback`` replaces it in tests).
    """
    try:
        r = subprocess.run([GC, "ls"], capture_output=True, text=True, timeout=timeout,
                           **platforms.no_window())
    except FileNotFoundError:
        from .health import how_to_fix
        return _scan_error(MISSING, "go-chromecast isn't installed, so VizGui can't look "
                                    "for Cast devices. " + how_to_fix("go-chromecast"))
    except subprocess.TimeoutExpired:
        return _scan_error(TIMEOUT, f"The search for Cast devices didn't finish within "
                                    f"{timeout} seconds. Scan again; if it keeps timing out, "
                                    "use Copy diagnostics… to report it.")
    except OSError as exc:
        return _scan_error(FAILED, f"VizGui couldn't run go-chromecast ({exc}). Reinstall "
                                   "VizGui or go-chromecast, then scan again.")
    out = getattr(r, "stdout", "") or ""
    devices = _parse_devices(out)
    if getattr(r, "returncode", 0) != 0 and not devices:
        detail = _first_line(out + "\n" + (getattr(r, "stderr", "") or ""))
        return _scan_error(FAILED, "The search for Cast devices failed"
                                   + (f" ({detail})" if detail else "") + ". Check that this "
                                   "computer is connected to your home network, then scan again.")
    if not devices:
        devices = _unicast_fallback(fallback)
    remember_discovered(devices)
    return {"devices": devices, "error": None, "message": ""}


def _unicast_fallback(ask=None):
    """go-chromecast found nothing: ask again for unicast replies (mdns.py),
    which get through where multicast replies don't. Never raises."""
    try:
        if ask is None:
            from .mdns import ask
        devices = ask()
    except Exception as exc:                    # noqa: BLE001 - a fallback must not break a scan
        log.warning("cast scan: unicast fallback failed: %s", exc)
        return []
    if devices:
        log.info("cast scan: go-chromecast found nothing; unicast mDNS found %d", len(devices))
    return devices


def _scan_error(kind, message):
    log.warning("cast scan: %s: %s", kind, message)
    return {"devices": [], "error": kind, "message": message}


def _first_line(text):
    for line in _ANSI.sub("", text).splitlines():
        line = line.strip()
        if line.lower().startswith("error:"):
            line = line[6:].strip()
        if line:
            return line[:200]
    return ""


def _parse_devices(out):
    devices = []
    for line in out.splitlines():
        vals = dict(re.findall(r'(\w+)="([^"]*)"', line))
        addr = vals.get("address", "")
        if not addr:
            continue
        ip, _, port = addr.partition(":")
        devices.append({"name": vals.get("device_name") or vals.get("device") or ip,
                        "addr": ip, "cast_port": port or "8009",
                        "uuid": vals.get("uuid", "")})
    return devices


def scan_cast_devices(timeout=SCAN_TIMEOUT):
    """Just the devices of discover() (an empty list when the scan failed)."""
    return discover(timeout)["devices"]


# ── adding a TV by its address ─────────────────────────────────────────────

ADDRESS_HELP = "Enter the TV's IP address, like 192.168.1.20 (or 192.168.1.20:8009)."


def parse_tv_address(text):
    """(ip, port) from "192.168.1.20" or "192.168.1.20:8009", or raise
    ValueError with a message for the user. IPv4 only, as Cast discovery is."""
    import ipaddress
    text = (text or "").strip()
    host, sep, port = text.rpartition(":") if text.count(":") == 1 else (text, "", "")
    try:
        ip = ipaddress.IPv4Address(host)
    except ValueError:
        raise ValueError(ADDRESS_HELP) from None
    if ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        raise ValueError(f"{ip} isn't a TV's address. " + ADDRESS_HELP)
    if sep:
        if not port.isdigit() or not 0 < int(port) < 65536:
            raise ValueError("The port must be a number from 1 to 65535.")
        return str(ip), port
    return str(ip), "8009"


def probe_tv(text, connect=None, ask_host=None, timeout=3):
    """Check that a Cast device answers at a typed address before it's saved.
    -> {"ok": True, "device": {name, addr, cast_port, uuid}} or
    {"ok": False, "error": text}. The name and id come from the device itself
    (a direct mDNS query) when it says; otherwise "TV at <address>".
    Blocking: run it off the UI thread."""
    import socket
    try:
        ip, port = parse_tv_address(text)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    try:
        (connect or socket.create_connection)((ip, int(port)), timeout=timeout).close()
    except OSError:
        return {"ok": False, "error": f"Nothing answered at {ip}:{port}. Check that the TV is "
                                      "on and the address is right."}
    named = []
    try:
        if ask_host is None:
            from .mdns import ask_host
        named = ask_host(ip)
    except Exception as exc:                    # noqa: BLE001 - the name is optional
        log.info("cast add: couldn't ask %s for its name: %s", ip, exc)
    found = named[0] if named else {}
    device = {"name": found.get("name") or f"TV at {ip}", "addr": ip, "cast_port": port,
              "uuid": found.get("uuid") or ""}
    remember_discovered([device])
    return {"ok": True, "device": device}
