"""The background server and other computers' servers, for both interfaces:
the service's state in words, pairing with a server on another computer
(its address, then its phone PIN), and entering a server's admin code to
manage it. The service itself is ``vizgui.service``; connections are
``vizgui.server_client``.
"""
from .flow import Ask, Done, Failed, Work

STATES = {"active": "Running", "activating": "Starting…",
          "failed": "Failed: the server's log says why"}


def service_summary(st):
    """What the Server row shows for ``service.status()``."""
    st = st or {}
    installed = bool(st.get("installed"))
    if not st.get("supported"):
        text = "The background server needs Linux with systemd (or the Flatpak's background permission)."
    elif not installed:
        text = "Not installed."
    else:
        parts = [STATES.get(st.get("active"), "Stopped")]
        if st.get("enabled"):
            parts.append("starts when you log in")
        if not st.get("managed"):
            parts.append("a service file you wrote")
        elif not st.get("current"):
            parts.append("this VizGui moved or changed version: Reinstall")
        text = " · ".join(parts)
    return {"text": text, "supported": bool(st.get("supported")), "installed": installed,
            "running": st.get("active") == "active", "custom": installed and not st.get("managed"),
            "install": ("Install and start" if not installed else
                        "Reinstall" if st.get("managed") else "Replace the custom service")}


def pair_remote(host, port, pin, client_class=None, remember=None):
    """Pair this desktop with the server at host:port using its phone PIN;
    saves it for next time. Returns {"ok": True} or {"ok": False, "error"}."""
    if client_class is None:
        from ..server_client import ServerClient as client_class
    if remember is None:
        from ..server_client import remember_remote as remember
    client = client_class(host=host, port=port, token="")
    try:
        result = client.secure_pair("pin", pin)
        if result.get("ok") is not True:
            from ..attempts import wait_text
            return {"ok": False, "error": (
                f"Too many wrong PINs. Try again in {wait_text(result.get('retry_after'))}, "
                "or make a new PIN on the server." if result.get("locked")
                else result.get("error") or "That PIN isn't right.")}
        if client.status().get("ok") is not True:
            return {"ok": False, "error": "The server didn't accept the pairing."}
        remember(client)
        return {"ok": True}
    except Exception as exc:                  # noqa: BLE001 - shown to the person
        return {"ok": False, "error": str(exc) or "Couldn't reach the server"}


def connect_flow(parse=None, pair=None):
    """Pair with a server on another computer. Returns Done(result=host)."""
    if parse is None:
        from ..server_client import parse_address as parse
    pair = pair or pair_remote
    error = ""
    while True:
        text = yield Ask("Where is the VizGui server?",
                         "The address of the computer that runs it, as shown on that computer.",
                         field="Address", placeholder="192.168.1.20", error=error)
        try:
            host, port = parse(str(text or "").strip())
            break
        except ValueError as exc:
            error = str(exc)
    error = ""
    while True:
        pin = yield Ask(f"Type {host}'s phone PIN",
                        "On that computer: Settings → Server and phone → Pair a phone shows it.",
                        field="Phone PIN", placeholder="123456", action="Connect", error=error)
        result = yield Work(f"Connecting to {host}…", lambda: pair(host, port, str(pin or "").strip()))
        if result.get("ok") is True:
            return Done(f"Connected to {host}. Restart VizGui and choose Connect to Server; "
                        "enter its admin code the first time you change its settings.", host)
        error = result.get("error") or "That didn't work."


def admin_flow(client, remember=None):
    """Enter a remote server's admin code (shown on that computer) so this
    desktop can manage its TVs, folders and pairing. Saved for next time."""
    if remember is None:
        from ..server_client import remember_remote as remember
    error = ""
    while True:
        code = yield Ask("Type the server's admin code",
                         f"It's shown on {client.host}: Settings → Server and phone → Admin code. "
                         "You only need it once on this computer.",
                         field="Admin code", placeholder="ABCD-1234", action="Continue", error=error)
        try:
            result = yield Work("Checking the code…", lambda: client.secure_pair("admin", str(code or "").strip()))
        except Exception as exc:              # noqa: BLE001 - shown, then try again
            error = str(exc) or "Couldn't reach the server"
            continue
        if isinstance(result, dict) and result.get("ok") is True:
            try:
                remember(client)
            except Exception:                 # noqa: BLE001 - paired for this session anyway
                pass
            return Done("You can manage this server from here now.")
        if isinstance(result, dict) and result.get("locked"):
            from ..attempts import wait_text
            return Failed(f"Too many wrong codes. Try again in {wait_text(result.get('retry_after'))}, "
                          "or make a new admin code on the server computer.")
        error = (result or {}).get("error") if isinstance(result, dict) else ""
        error = error or "That admin code isn't right."
