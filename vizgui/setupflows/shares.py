"""Network (SMB) shares: the form, turning its answers into a source, the
checks, and the add/edit flow. Used by the new interface's flow window and
by the classic share dialog (``source_from``), so both save the same thing.
"""
import re

from .. import smb
from .flow import Ask, Done, Field, Form, Work

SIGN_IN = ((smb.AUTH_PASSWORD, "User name and password"),
           (smb.AUTH_GUEST, "Guest (no sign-in)"),
           (smb.AUTH_SYSTEM, "The login already saved on this computer"))
HINTS = {
    smb.AUTH_GUEST: "Connects without signing in. The server must allow guests.",
    smb.AUTH_SYSTEM: ("VizGui stores no password for this share. Windows signs in as you, or "
                      "with a login saved for this server in Credential Manager."),
}
UNCHANGED = "unchanged (type to replace)"


def sign_in_modes(existing=None, allow_system=None):
    """The sign-in choices to offer. The computer's saved login only where
    this OS supports it, but never hidden from a share already set to it."""
    if allow_system is None:
        from .. import platforms
        allow_system = platforms.system_login_supported()
    saved = _saved(existing)
    system_saved = saved.get("auth") == smb.AUTH_SYSTEM or (existing or {}).get("system_login") is True
    return tuple(m for m, _ in SIGN_IN if m != smb.AUTH_SYSTEM or allow_system or system_saved)


def _saved(existing):
    if not existing:
        return {}
    return existing.get("smb") if isinstance(existing.get("smb"), dict) else existing


def mode_of(existing):
    saved = _saved(existing)
    if saved.get("auth") == smb.AUTH_SYSTEM or (existing or {}).get("system_login") is True:
        return smb.AUTH_SYSTEM
    return smb.AUTH_GUEST if saved.get("guest") else smb.AUTH_PASSWORD


def form(modes, values=None, editing=False, error=""):
    values = values or {}
    labels = dict(SIGN_IN)
    password = modes.index(smb.AUTH_PASSWORD)
    login_hint = UNCHANGED if editing else ""
    return Form(
        "Edit network share" if editing else "Add a network share",
        fields=(
            Field("server", "Server", default=values.get("server", ""), placeholder="nas.local or 192.168.1.50"),
            Field("share", "Share", default=values.get("share", ""), placeholder="media"),
            Field("name", "Name", default=values.get("name", ""), placeholder="the share's name", optional=True),
            Field("auth", "Sign in", kind="choice", options=tuple(labels[m] for m in modes),
                  default=values.get("auth", password), hints=tuple(HINTS.get(m, "") for m in modes)),
            Field("user", "User name", default=values.get("user", ""), placeholder=login_hint,
                  show_if=("auth", password), optional=editing),
            Field("password", "Password", kind="password", placeholder=login_hint,
                  show_if=("auth", password), optional=True),
            Field("domain", "Domain", default=values.get("domain", ""),
                  placeholder=login_hint or "usually blank", show_if=("auth", password), optional=True),
        ),
        text="A folder shared from a NAS or another computer. VizGui connects to it when it plays.",
        action="Save", error=error)


def values_of(existing, modes):
    """Form values for editing ``existing`` (credentials aren't shown)."""
    saved = _saved(existing)
    mode = mode_of(existing)
    return {"server": saved.get("server", ""), "share": saved.get("share", ""),
            "name": (existing or {}).get("name", ""),
            "auth": modes.index(mode) if mode in modes else 0}


def source_from(values, modes):
    """The source entry for these form values, or None without a server and
    share. Dashed IPs (Synology QuickConnect: 192-168-0-58) become dotted;
    a valid target is saved in its canonical form."""
    server = str(values.get("server", "")).strip().strip("/\\")
    share = str(values.get("share", "")).strip().strip("/\\")
    dashed = re.search(r"(\d{1,3})-(\d{1,3})-(\d{1,3})-(\d{1,3})", server)
    if dashed:
        server = ".".join(dashed.groups())
    if not server or not share:
        return None
    try:
        server, share = smb.validate_target(server, share)
    except smb.SmbInputError:
        pass                                  # problem() says why
    index = values.get("auth", 0)
    mode = modes[index] if isinstance(index, int) and 0 <= index < len(modes) else smb.AUTH_PASSWORD
    login = mode == smb.AUTH_PASSWORD
    entry = {"server": server, "share": share, "guest": mode == smb.AUTH_GUEST,
             "user": str(values.get("user", "")).strip() if login else "",
             "domain": str(values.get("domain", "")).strip() if login else "",
             "password": str(values.get("password", "")) if login else ""}
    if mode == smb.AUTH_SYSTEM:
        entry["auth"] = smb.AUTH_SYSTEM
    return {"name": str(values.get("name", "")).strip() or share, "kind": "smb", "smb": entry}


def problem(source):
    """Why ``source`` can't be used (names the field, never the value), or None."""
    entry = source["smb"]
    try:
        smb.validate_target(entry["server"], entry["share"])
        smb.validate_credentials(entry["user"], entry["domain"], entry["password"])
    except smb.SmbInputError as exc:
        return str(exc)
    return None


def share_flow(existing=None, allow_system=None, test=None, merge=None):
    """Add (``existing`` None) or edit a share. ``test(entry)`` tries to
    connect (raises why it can't); offered "save anyway" when it fails.
    ``merge(source)`` fills in kept credentials for the test (editing).
    Returns Done(result={"source", "keep_credentials"}): blank credential
    fields while editing mean keep the saved ones."""
    editing = existing is not None
    modes = sign_in_modes(existing, allow_system)
    values = values_of(existing, modes) if editing else {"auth": modes.index(smb.AUTH_PASSWORD)}
    error = ""
    while True:
        values = dict(values, **(yield form(modes, values, editing, error)))
        source = source_from(values, modes)
        if source is None:
            error = "Type the server and the share."
            continue
        error = problem(source) or ""
        if error:
            continue
        keep = editing and smb.effective_mode(source["smb"]) == smb.AUTH_PASSWORD
        if test is not None:
            entry = (merge(source) if merge and keep else source)["smb"]
            where = f"\\\\{source['smb']['server']}\\{source['smb']['share']}"
            try:
                yield Work(f"Connecting to {where}…", lambda: test(entry))
            except Exception as exc:          # noqa: BLE001 - shown, with a choice
                again = yield Ask("Couldn't connect to the share", f"{exc}",
                                  choices=("Save it anyway", "Change the details"))
                if again == 1:
                    continue
        return Done(f"Saved {source['name']}.", {"source": source, "keep_credentials": keep})
