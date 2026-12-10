"""Wake-on-LAN, to turn on a TV that's in standby (its remote API is off)."""
import re
import socket
import subprocess

_MAC = re.compile(r"^([0-9a-f]{2}[:-]){5}[0-9a-f]{2}$", re.IGNORECASE)


def normalize(mac):
    mac = str(mac or "").strip()
    return mac.lower().replace("-", ":") if _MAC.match(mac) else None


def wake(mac, broadcast="255.255.255.255"):
    """Send the magic packet. Returns True if a valid MAC was given."""
    mac = normalize(mac)
    if not mac:
        return False
    packet = b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for port in (9, 7):
            sock.sendto(packet, (broadcast, port))
    return True


def mac_for(host, run=subprocess.run):
    """The MAC address of a LAN host we just talked to (from the neighbour
    table), or None. Linux uses `ip neigh`; elsewhere `arp -a`."""
    for cmd in (["ip", "neigh", "show", host], ["arp", "-a", host], ["arp", "-a"]):
        try:
            out = run(cmd, capture_output=True, text=True, timeout=3).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        for line in out.splitlines():
            if host not in line.split() and f"({host})" not in line:
                continue
            for word in line.replace("(", " ").replace(")", " ").split():
                mac = normalize(word)
                if mac and mac != "ff:ff:ff:ff:ff:ff" and mac != "00:00:00:00:00:00":
                    return mac
    return None
