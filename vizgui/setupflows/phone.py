"""The phone remote's settings, shared by both interfaces: its port, the
firewall command that lets phones reach it, and how paired devices are
described. No interface code; ``vizgui.devices`` keeps the devices.
"""
import sys
from copy import deepcopy

DEFAULT_PORT = 8950


def port_problem(text):
    """Why ``text`` isn't a usable port, or None."""
    try:
        port = int(str(text).strip())
    except ValueError:
        return "The port is a number, like 8950."
    if not 1024 <= port <= 65534:
        return "Use a port from 1024 to 65534."
    return None


def save_port(port, save=None):
    """Save the phone remote's port (config web.port), keeping the rest of
    the config; the caller restarts the phone page on it."""
    from .. import config, devices
    save = save or config.save_config
    with devices.locked():
        updated = deepcopy(config.CFG)
        updated.setdefault("web", {})["port"] = int(port)
        save(updated)
        config.CFG = updated


def firewall_help(port, cidr=None, command=None):
    """``{"command", "text"}``: the one command that opens the phone port
    (and the next one, the encrypted port other computers use) to the home
    network only, and what to do with it. No firewall: no command."""
    if cidr is None:
        from ..net import lan_cidr
        cidr = lan_cidr()
    if command is None:
        from ..platforms import firewall_allow_cmd as command
    try:
        secure = int(port) + 1
    except (TypeError, ValueError):
        secure = None
    cmd = command(cidr, port, secure)
    if not cmd:
        return {"command": "", "text": "No active firewall found, so phones should reach VizGui "
                f"already. If you add one later, allow TCP port {port} from your home network."}
    where = ("an Administrator terminal (right-click Terminal, Run as administrator)"
             if sys.platform == "win32" else "a terminal")
    return {"command": cmd, "text": f"Your firewall blocks phones by default. Run this once in "
            f"{where}. It allows only your home network, on port {port} and {secure} "
            "(other computers use that one to reach a VizGui server)."}


def device_row(entry, ago=None):
    """A paired phone or computer for display."""
    if ago is None:
        from ..devices import ago
    parts = []
    if entry.get("added"):
        parts.append(f"added {ago(entry['added'])}")
    if entry.get("last_seen"):
        parts.append(f"used {ago(entry['last_seen'])}")
    kind = "desktop" if entry.get("kind") == "desktop" else "phone"
    return {"id": str(entry.get("id", "")), "name": str(entry.get("name") or "Device"),
            "who": str(entry.get("who") or ""),
            "kind": kind, "detail": " · ".join(parts) or ("Computer" if kind == "desktop" else "Phone")}
