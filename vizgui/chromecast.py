"""go-chromecast wrapper: run commands against the active Cast device, and scan."""
import re
import subprocess
import threading
import time

from . import config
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
                           capture_output=True, text=True, timeout=timeout)
        out = (p.stdout + p.stderr).strip()
        if args and args[0] != "status":
            log.info("gc %s -> rc=%s %s", " ".join(args), p.returncode, out)
        return p.returncode == 0, out
    except Exception as e:
        log.warning("gc %s FAILED: %s", " ".join(args), e)
        return False, str(e)


def scan_cast_devices(timeout=8):
    """Discover Cast devices on the LAN via `go-chromecast ls`.
    -> [{name, addr, cast_port, uuid}]."""
    try:
        r = subprocess.run([GC, "ls"], capture_output=True, text=True, timeout=timeout)
        out = r.stdout
    except Exception:
        return []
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
    remember_discovered(devices)
    return devices
