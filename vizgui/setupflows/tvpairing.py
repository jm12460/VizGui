"""Pairing a TV's remote keys (Vizio SmartCast, Samsung, LG, Google TV) to a
cast target: the steps as a flow (see ``flow``), and the helpers both
interfaces share (which brands, what to ask, what to save).

The pairing calls themselves live in ``vizgui.smartcast`` and
``vizgui.tvremote``; they're passed in as ``calls`` so tests use fakes.
"""
from .. import tvremote
from .flow import Ask, Done, Failed, Work

VIZIO = "vizio"
# (key, label), Vizio first: it pairs with the Cast address and a code.
BRANDS = ((VIZIO, "Vizio SmartCast"),) + tuple(tvremote.BRANDS.items())
VIZIO_PORTS = ("7345", "9000")       # current SmartCast, then older sets


def brand_label(brand):
    return dict(BRANDS).get(brand, brand)


def address_hint(brand):
    """Which address to type for ``brand``'s remote keys."""
    if brand == "androidtv":
        return ("The Google TV's address. For a TV with Google TV built in, that's "
                "the address VizGui casts to.")
    return (f"The {brand_label(brand)} TV's own address. If you cast to a Chromecast "
            "plugged into it, this is the TV's address, not the Chromecast's (it's in "
            "the TV's network settings).")


def with_pairing(target, fields):
    """``target`` with its remote keys replaced by ``fields`` (any earlier
    pairing, of any brand, is dropped)."""
    clean = tvremote.without_tv(target)
    clean.update(fields)
    return clean


def pairing_fields(target):
    """Just the remote-key fields of ``target`` (any brand)."""
    return {k: v for k, v in target.items()
            if k in tvremote.TV_FIELDS or k in ("smartcast_host", "auth_token")}


def default_calls():
    """The real pairing calls, imported only when a flow runs."""
    from ..smartcast import sc_pair_finish, sc_pair_start
    from ..tvremote import androidtv, lg, samsung
    return {"vizio_start": sc_pair_start, "vizio_finish": sc_pair_finish,
            "samsung": samsung.pair, "lg": lg.pair,
            "androidtv_available": androidtv.available,
            "androidtv_hint": androidtv.INSTALL_HINT,
            "androidtv_session": androidtv.PairingSession}


def pair_tv(target, brand=None, calls=None):
    """The whole flow. Returns Done(result=<target with the pairing>)."""
    calls = calls or default_calls()
    name = target.get("name") or "the TV"
    if brand is None:
        keys = [key for key, _ in BRANDS]
        chosen = yield Ask(f"What kind of TV is {name}?",
                           "VizGui pairs with the TV so the remote keys (power, input, "
                           "arrows, volume) control it.",
                           choices=tuple(label for _, label in BRANDS))
        brand = keys[int(chosen)]
    if brand == VIZIO:
        fields = yield from _vizio(target, calls)
    elif brand == "androidtv":
        fields = yield from _androidtv(target, calls)
    elif brand in ("samsung", "lg"):
        fields = yield from _allow_on_tv(target, brand, calls)
    else:
        return Failed(f"VizGui can't pair {brand} TVs")
    if isinstance(fields, Failed):
        return fields
    return Done(f"Paired. The remote keys now control {name}.", with_pairing(target, fields))


def _vizio(target, calls):
    addr = target.get("addr")
    if not addr:
        return Failed("This TV has no address to pair with")
    error = ""
    while True:
        port, started, first_error = None, None, None
        for port in VIZIO_PORTS:
            try:
                started = yield Work("Asking the TV to show a code…",
                                     lambda p=port: calls["vizio_start"](addr, p))
                break
            except Exception as exc:          # noqa: BLE001 - try the older port, then say why
                first_error = first_error or exc
        if started is None:
            return Failed(f"The TV didn't answer. Is it a Vizio SmartCast TV, and is it on? "
                          f"({first_error})")
        token, challenge = started
        code = yield Ask("Type the code on the TV", "The TV is showing a short code.",
                         field="Code", placeholder="1234", action="Pair", error=error)
        try:
            auth = yield Work("Pairing…", lambda: calls["vizio_finish"](
                addr, port, token, str(code or "").strip(), challenge))
        except Exception as exc:              # noqa: BLE001 - shown, then a fresh code
            error = f"That didn't work ({exc}). The TV shows a new code."
            continue
        if not auth:
            error = "The TV didn't accept that code. It shows a new one."
            continue
        return {"smartcast_host": f"{addr}:{port}", "auth_token": auth}


def _host(target, brand, error=""):
    host = yield Ask(f"Where is the {brand_label(brand)} TV?", address_hint(brand),
                     field="TV address", default=target.get("tv_host") or target.get("addr", ""),
                     placeholder="192.168.1.50", error=error)
    return str(host or "").strip()


def _allow_on_tv(target, brand, calls):
    error = ""
    while True:
        host = yield from _host(target, brand, error)
        if not host:
            error = "Type the TV's address"
            continue
        yield Ask("Get the TV's remote ready",
                  "Make sure the TV is on. When you continue, the TV asks whether to allow "
                  "VizGui: choose Allow with the TV's own remote.", action="Continue")
        try:
            return (yield Work("Waiting for you to choose Allow on the TV…",
                               lambda: calls[brand](host)))
        except Exception as exc:              # noqa: BLE001 - shown, then try again
            error = f"Pairing didn't work: {exc}"


def _androidtv(target, calls):
    if not calls["androidtv_available"]():
        return Failed(calls["androidtv_hint"])
    error = ""
    while True:
        host = yield from _host(target, "androidtv", error)
        if not host:
            error = "Type the TV's address"
            continue
        try:
            session = yield Work("Connecting to the TV…", lambda: _started(calls, host))
        except Exception as exc:              # noqa: BLE001 - shown, then try again
            error = f"Couldn't reach the TV: {exc}"
            continue
        code_error = ""
        while True:
            code = yield Ask("Type the code on the TV", "The TV is showing a code.",
                             field="Code", action="Pair", error=code_error)
            try:
                return (yield Work("Pairing…", lambda: session.finish(str(code or "").strip())))
            except Exception as exc:          # noqa: BLE001 - shown, then type it again
                code_error = f"That didn't work: {exc}"


def _started(calls, host):
    session = calls["androidtv_session"](host)
    session.start()
    return session
