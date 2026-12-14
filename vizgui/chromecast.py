"""go-chromecast wrapper: run commands against the active Cast device, and scan."""
import re
import subprocess
import threading
import time

from . import config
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


def discovered(addr, clock=time.monotonic):
    """The device a recent scan found at ``addr``, or None."""
    with _discovered_lock:
        found = _discovered.get(str(addr or ""))
    if found is None or clock() - found[1] > DISCOVERY_TTL:
        return None
    return dict(found[0])


def gc(*args, timeout=15):
    """Run go-chromecast against the active Cast device, return (ok, output)."""
    if not config.TV_IP:
        return False, "no cast device configured"
    try:
        p = subprocess.run([GC, "--addr", config.TV_IP, "--port", config.CAST_PORT, *args],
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


def discover(timeout=SCAN_TIMEOUT):
    """Look for Cast devices with `go-chromecast ls`.

    -> {"devices": [{name, addr, cast_port, uuid}], "error": None | MISSING |
    TIMEOUT | FAILED, "message": plain-English text for the user ("" when the
    scan ran fine)}. "Nothing found" is not an error: go-chromecast exits 0
    then, and only a broken discovery exits non-zero.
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
    remember_discovered(devices)
    return {"devices": devices, "error": None, "message": ""}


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
