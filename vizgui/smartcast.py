"""SmartCast control (TV remote keys + status) and pairing.

``tv`` is a target from the settings, with its ``smartcast_host`` and the
``auth_token`` from pairing.
"""
import json
import re
import socket
import ssl
import urllib.request

_SSL = ssl.create_default_context()
_SSL.check_hostname = False
_SSL.verify_mode = ssl.CERT_NONE

# SmartCast key codes (codeset, code).
KEYS = {
    "power": (11, 2), "input": (7, 1),
    "volup": (5, 1), "voldown": (5, 0), "mute": (5, 4),
    "up": (3, 8), "down": (3, 0), "left": (3, 1), "right": (3, 7),
    "ok": (3, 2), "back": (4, 0), "exit": (9, 0),
    "home": (4, 15), "menu": (4, 8), "info": (4, 6),
}


def _req(tv, method, path, body=None):
    host = (tv or {}).get("smartcast_host")
    if not host:
        raise RuntimeError("no SmartCast TV configured")
    url = f"https://{host}{path}"
    data = json.dumps(body).encode() if body is not None else None
    r = urllib.request.Request(url, data=data, method=method,
                               headers={"Content-Type": "application/json", "AUTH": tv.get("auth_token")})
    with urllib.request.urlopen(r, context=_SSL, timeout=6) as resp:
        return json.load(resp)


def sc_key(tv, codeset, code):
    return _req(tv, "PUT", "/key_command/",
                {"KEYLIST": [{"CODESET": codeset, "CODE": code, "ACTION": "KEYPRESS"}]})


def sc_status(tv):
    """-> dict(power,input,vol,mute) or {'error': str, 'reason': 'auth' |
    'unreachable' | 'other'}: 'auth' when the TV refuses the paired key (it
    was paired again, or reset), so the message doesn't blame the TV."""
    import urllib.error
    try:
        first = _req(tv, "GET", "/state/device/power_mode")
        if _refused(first):
            return {"error": "the TV refused the remote key", "reason": "auth"}
        pw = first["ITEMS"][0]["VALUE"]
        inp = _req(tv, "GET", "/menu_native/dynamic/tv_settings/devices/current_input")["ITEMS"][0]["VALUE"]
        vol = mute = "?"
        for i in _req(tv, "GET", "/menu_native/dynamic/tv_settings/audio")["ITEMS"]:
            if i.get("CNAME") == "volume":
                vol = i["VALUE"]
            if i.get("CNAME") == "mute":
                mute = i["VALUE"]
        return {"power": "on" if pw else "off", "input": inp, "vol": vol, "mute": mute}
    except urllib.error.HTTPError as e:
        return {"error": str(e), "reason": "auth" if e.code in (401, 403) else "other"}
    except (urllib.error.URLError, OSError) as e:      # no answer, refused, timed out
        return {"error": str(e), "reason": "unreachable"}
    except Exception as e:
        return {"error": str(e), "reason": "other"}


def _refused(answer):
    """SmartCast answers a bad AUTH key with a STATUS result, not an HTTP error."""
    result = ((answer or {}).get("STATUS") or {}).get("RESULT", "") if isinstance(answer, dict) else ""
    return "AUTH" in str(result).upper()


def _sc_put(ip, port, path, body):
    url = f"https://{ip}:{port}{path}"
    r = urllib.request.Request(url, data=json.dumps(body).encode(), method="PUT",
                               headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(r, context=_SSL, timeout=8) as resp:
        return json.load(resp)


def pairing_identity(hostname=None):
    """(device id, name shown on the TV) for pairing from this computer.

    A SmartCast TV keeps one remote key per device id, so when every VizGui
    paired as "vizgui", pairing a second computer cancelled the first one's
    key (it then got HTTP 403). Each computer pairs under its own id, from
    its name; VizGui and its server on one computer share a key, as they
    share their settings."""
    host = (hostname if hostname is not None else socket.gethostname()).split(".", 1)[0]
    slug = re.sub(r"[^a-z0-9-]+", "-", host.lower()).strip("-")[:24]
    if not slug:
        return "vizgui", "VizGui"
    return f"vizgui-{slug}", f"VizGui on {host[:24]}"


def sc_pair_start(ip, port="7345", device_id=None):
    device_id, name = (device_id, device_id) if device_id else pairing_identity()
    it = _sc_put(ip, port, "/pairing/start",
                 {"DEVICE_ID": device_id, "DEVICE_NAME": name})["ITEM"]
    return it["PAIRING_REQ_TOKEN"], it.get("CHALLENGE_TYPE", 1)


def sc_pair_finish(ip, port, req_token, code, challenge=1, device_id=None):
    device_id = device_id or pairing_identity()[0]
    return _sc_put(ip, port, "/pairing/pair",
                   {"DEVICE_ID": device_id, "CHALLENGE_TYPE": challenge,
                    "RESPONSE_VALUE": str(code), "PAIRING_REQ_TOKEN": req_token})["ITEM"]["AUTH_TOKEN"]
