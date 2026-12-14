"""Local network helpers: this machine's LAN IP and its subnet CIDR."""
import ipaddress
import shutil
import socket
import subprocess

from . import config, platforms

# Interfaces that are never the home LAN a phone or TV can reach.
_VIRTUAL_PREFIXES = ("lo", "tun", "tap", "wg", "proton", "tailscale", "zt", "virbr",
                     "docker", "br-", "veth", "vmnet", "vboxnet", "cni", "flannel")


def _source_for(dest):
    """The local address the OS would use to reach dest (no packets sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.settimeout(1)   # never block the UI, even on a pathological network
        s.connect((dest, 80))
        return s.getsockname()[0]
    except Exception:
        return None
    finally:
        s.close()


def _is_lan(ip):
    try:
        a = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return a.is_private and not a.is_loopback and not a.is_link_local


def _target_addresses():
    out = []
    for t in config.CFG.get("targets", []) or []:
        addr = t.get("addr") if isinstance(t, dict) else None
        if isinstance(addr, str) and _is_lan(addr):
            out.append(addr)
    return out


def _interface_addresses(run=subprocess.run):
    """[(interface, ip, prefix)] from `ip -4 -o addr` (Linux), else []."""
    tool = shutil.which("ip")
    if not tool:
        return []
    try:
        r = run([tool, "-4", "-o", "addr", "show"], capture_output=True, text=True, timeout=2,
                **platforms.no_window())
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for line in (r.stdout or "").splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[2] == "inet" and "/" in parts[3]:
            ip, prefix = parts[3].split("/", 1)
            out.append((parts[1].rstrip(":"), ip, int(prefix) if prefix.isdigit() else 32))
    return out


def local_ip(targets=None, interfaces=None, probe=_source_for):
    """This machine's address on the home network, for phone/QR links.

    A VPN can own the default route (e.g. 10.2.0.2 on proton0), so the
    internet-facing address is not necessarily reachable from a phone. Prefer
    the address used to reach a configured TV; then a private address on a
    physical-looking interface; then the default-route address."""
    for dest in (targets if targets is not None else _target_addresses()):
        ip = probe(dest)
        if ip and _is_lan(ip):
            return ip
    default = probe("8.8.8.8")
    ifaces = interfaces if interfaces is not None else _interface_addresses()
    lan = [(name, ip) for name, ip, prefix in ifaces
           if _is_lan(ip) and prefix < 32
           and not name.lower().startswith(_VIRTUAL_PREFIXES)]
    if lan:
        if default and any(ip == default for _, ip in lan):
            return default
        return lan[0][1]
    return default or "127.0.0.1"


def lan_cidr():
    """The network CIDR this machine is on (platform-specific detection)."""
    return platforms.lan_cidr(local_ip())
