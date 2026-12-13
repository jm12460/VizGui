"""Validation and credential-safe projections for server-managed sources.

This module does not persist configuration or expose an API. Callers must
perform authorization and serialize any eventual configuration updates.
"""
import os

from . import platforms, smb


def _text(value, field, *, required=False):
    if not isinstance(value, str) or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise ValueError(f"Invalid {field}")
    if required and not value.strip():
        raise ValueError(f"{field} is required")
    return value


def validate_new_source(source):
    """Return a new source using only supported fields and server-local paths."""
    if not isinstance(source, dict):
        raise ValueError("Invalid source")
    kind = source.get("kind", "local")
    name = _text(source.get("name", ""), "name").strip()
    if kind == "local":
        path = os.path.expanduser(_text(source.get("path", ""), "path", required=True).strip())
        if not os.path.isabs(path) or not os.path.isdir(path):
            raise ValueError("Folder must be an existing absolute server path")
        path = os.path.normpath(path)
        return {"name": name or os.path.basename(path) or path, "path": path}
    if kind != "smb" or not isinstance(source.get("smb"), dict):
        raise ValueError("Invalid source type")
    raw = source["smb"]
    server = _text(raw.get("server", ""), "server", required=True).strip().strip("/\\")
    share = _text(raw.get("share", ""), "share", required=True).strip().strip("/\\")
    server, share = smb.validate_target(server, share)
    guest = raw.get("guest", False)
    if type(guest) is not bool:
        raise ValueError("Invalid guest setting")
    auth = raw.get("auth")
    if auth is not None and auth not in smb.AUTH_MODES:
        raise ValueError("Invalid sign-in setting")
    if auth == smb.AUTH_SYSTEM and not platforms.system_login_supported():
        raise smb.SmbInputError("Using a login saved on the server's computer isn't "
                                "available on this server")
    if auth is not None:
        guest = auth == smb.AUTH_GUEST
    system = auth == smb.AUTH_SYSTEM
    user = _text(raw.get("user", ""), "username").strip()
    domain = _text(raw.get("domain", ""), "domain").strip()
    password = _text(raw.get("password", ""), "password")
    smb.validate_credentials(user, domain, password)
    stored = not (guest or system)          # only password shares keep a login
    entry = {"server": server, "share": share, "guest": guest,
             "user": user if stored else "", "domain": domain if stored else "",
             "password": password if stored else ""}
    if system:
        entry["auth"] = smb.AUTH_SYSTEM
    return {"name": name or share, "kind": "smb", "smb": entry}


def keep_smb_credentials(new, old, keep):
    """An edited SMB source keeps each saved credential (username, domain,
    password) left blank. They are never sent to clients, so an edit form
    cannot show them for re-entry; switching to guest or to the computer's
    saved login clears them."""
    if (keep and new.get("kind") == "smb" and isinstance(old, dict)
            and old.get("kind") == "smb"
            and smb.effective_mode(new["smb"]) == smb.AUTH_PASSWORD):
        saved = old.get("smb") or {}
        new = {**new, "smb": {**new["smb"], **{
            k: saved.get(k, "") for k in ("user", "domain", "password")
            if not new["smb"].get(k)}}}
    return new


def public_sources(sources):
    """Expose only display information; never return SMB credentials or unknown fields."""
    result = []
    for index, source in enumerate(sources):
        item = {"index": index, "name": source.get("name", ""),
                "kind": "smb" if source.get("kind") == "smb" else "local"}
        if item["kind"] == "smb":
            saved = source.get("smb") or {}
            item.update(server=saved.get("server", ""), share=saved.get("share", ""),
                        guest=bool(saved.get("guest")),
                        system_login=saved.get("auth") == smb.AUTH_SYSTEM,
                        has_credentials=bool(saved.get("user") or saved.get("password")))
        else:
            item["path"] = source.get("path", "")
        result.append(item)
    return result
