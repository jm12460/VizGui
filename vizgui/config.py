"""Config load/save/migration.

Other modules read the loaded config as ``config.CFG`` (always via the module,
never ``from config import CFG``, so updates propagate). Which TV something
plays on isn't kept here: each engine has its own (Engine.use_tv).
"""
import copy
import json
import os
import secrets
import tempfile
import threading

from .paths import CONFIG_DIR, CONFIG_PATH, log
from . import platforms


def _migrate_default():
    """Build a clean first-run config so the app is useful immediately: the user's
    standard media folders (those that exist) as sources, plus a local VLC target.
    Cast devices and SmartCast TVs are discovered/added through the setup wizard."""
    sources = [{"name": name, "path": path}
               for name, path in platforms.default_media_dirs()]
    return {
        "sources": sources,
        "targets": [{"type": "vlc", "name": "VLC (this PC)"}],
        "web": {"enabled": True, "port": 8950},
        "auto_next": True,
    }


# The settings as this process last read or saved them: (path, content).
_known = (None, None)
_save_lock = threading.Lock()
_ABSENT = object()


def _with_others(mine, known, disk):
    """``mine``, with what another process changed in the file since this one
    last read or saved it (``known``). Where both changed a value, mine wins."""
    if not (isinstance(mine, dict) and isinstance(known, dict) and isinstance(disk, dict)):
        return disk if mine == known else mine
    merged = {}
    for key in [*mine, *(k for k in disk if k not in mine)]:
        value = _with_others(*(d.get(key, _ABSENT) for d in (mine, known, disk)))
        if value is not _ABSENT:
            merged[key] = value
    return merged


def save_config(cfg):
    """Save ``cfg`` to the file. The server and a desktop app on the same
    computer share it and each keeps its own copy in memory, so only what
    changed in ``cfg`` since this process last read or saved the file is
    written: a phone the server paired meanwhile, say, stays paired."""
    global _known
    with _save_lock:
        path, known = _known
        content = cfg
        if path == CONFIG_PATH:
            try:
                with open(CONFIG_PATH) as f:
                    disk = json.load(f)
            except (OSError, ValueError):
                disk = None
            if isinstance(disk, dict):    # else gone or damaged: write all of ours
                content = _with_others(cfg, known, disk)
        _write(content)
        _known = (CONFIG_PATH, copy.deepcopy(cfg))


def _write(cfg):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".config-", dir=CONFIG_DIR)
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(cfg, f, indent=2)
            # On disk before the rename, so a power cut can't leave an empty
            # file in place of the credentials just saved.
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, CONFIG_PATH)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def ensure_web_secrets(cfg):
    """Make sure the phone remote has an auth token and a pairing PIN."""
    w = cfg.setdefault("web", {"enabled": True, "port": 8950})
    changed = False
    if not w.get("token"):
        w["token"] = secrets.token_urlsafe(24); changed = True
    if not w.get("pin"):
        w["pin"] = f"{secrets.randbelow(1000000):06d}"; changed = True
    return changed


def ensure_admin_secrets(cfg):
    """Server only: managing it from another computer uses a separate, longer
    code shown only on the server machine, exchanged once for the admin token."""
    w = cfg.setdefault("web", {"enabled": True, "port": 8950})
    changed = False
    if not w.get("admin_token"):
        w["admin_token"] = secrets.token_urlsafe(32); changed = True
    if not w.get("admin_code"):
        w["admin_code"] = new_admin_code(); changed = True
    return changed


def new_admin_code():
    n = f"{secrets.randbelow(10 ** 8):08d}"
    return f"{n[:4]}-{n[4:]}"


# True when this launch created the config from scratch (no file existed) —
# the app uses it to open the setup wizard on a genuine first run.
FRESH_INSTALL = False


def load_config():
    """Load existing settings without silently replacing a damaged config."""
    global FRESH_INSTALL, _known
    FRESH_INSTALL = False

    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
    except FileNotFoundError:
        # Only a genuinely absent configuration is a first run.
        if os.path.lexists(CONFIG_PATH):
            raise RuntimeError(
                f"VizGui configuration cannot be opened: {CONFIG_PATH}"
            )
        cfg = _migrate_default()
        ensure_web_secrets(cfg)
        save_config(cfg)
        FRESH_INSTALL = True
        return cfg
    except json.JSONDecodeError as e:
        raise RuntimeError(
            f"VizGui configuration contains invalid JSON: {CONFIG_PATH}. "
            "The original file has been left untouched."
        ) from e
    except OSError as e:
        raise RuntimeError(
            f"Cannot read VizGui configuration: {CONFIG_PATH}. "
            "The original file has been left untouched."
        ) from e

    if not isinstance(cfg, dict):
        raise RuntimeError(
            f"VizGui configuration must be a JSON object: {CONFIG_PATH}. "
            "The original file has been left untouched."
        )

    _known = (CONFIG_PATH, copy.deepcopy(cfg))
    # Preserve existing values, including fields from older or newer versions.
    cfg.setdefault("sources", [])
    cfg.setdefault("targets", [])
    cfg.setdefault("web", {"enabled": True, "port": 8950})
    cfg.setdefault("auto_next", True)

    if not isinstance(cfg["sources"], list):
        raise RuntimeError("VizGui configuration 'sources' must be a list.")
    if not isinstance(cfg["targets"], list):
        raise RuntimeError("VizGui configuration 'targets' must be a list.")
    if not isinstance(cfg["web"], dict):
        raise RuntimeError("VizGui configuration 'web' must be an object.")

    if ensure_web_secrets(cfg):
        # Existing behavior: persist newly generated pairing credentials.
        # If saving fails, do not prevent an otherwise valid config from loading.
        try:
            save_config(cfg)
        except OSError as e:
            log.warning("Could not persist web credentials: %s", e)

    return cfg


CFG = load_config()


def active_cast(cfg=None):
    for t in (cfg or CFG).get("targets", []):
        if t.get("type") == "cast":
            return t
    return None


log.info("=== viz-gui started; host=%s tv_ip=%s ===",
         *((active_cast() or {}).get(key) for key in ("smartcast_host", "addr")))
