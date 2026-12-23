"""Desktop-only preferences (display, update notices).

Read before QApplication starts. Never imported by the headless server.
Preferences are separate from the shared playback configuration.
"""
import os

from PySide6.QtCore import QSettings

SCALES = ("system", "1", "1.25", "1.5", "1.75", "2")
BACKENDS = ("auto", "wayland", "xcb")


def settings():
    return QSettings("vizgui", "appearance")


def load():
    store = settings()
    scale = str(store.value("scale", "system"))
    backend = str(store.value("backend", "auto"))

    if scale not in SCALES:
        scale = "system"
    if backend not in BACKENDS:
        backend = "auto"

    return scale, backend


def save(scale, backend):
    if scale not in SCALES:
        raise ValueError("Invalid interface scale")
    if backend not in BACKENDS:
        raise ValueError("Invalid display backend")

    store = settings()
    store.setValue("scale", scale)
    store.setValue("backend", backend)
    store.sync()

    if store.status() != QSettings.NoError:
        raise RuntimeError("Could not save appearance preferences")


def backend_choice_applies(platform=None):
    """The display backend (native Wayland or X11) is a Linux choice; on
    Windows and macOS there's nothing to choose, so it isn't offered or used."""
    import sys
    return (platform or sys.platform).startswith(("linux", "freebsd", "openbsd", "netbsd"))


def apply_startup():
    """Apply preferences before creating QApplication.

    Explicit environment variables take precedence so users can
    override a problematic setting from the terminal.
    """
    scale, backend = load()

    if scale != "system":
        os.environ.setdefault("QT_SCALE_FACTOR", scale)

    # Saved desktop preferences override inherited Qt platform lists
    # such as "wayland;xcb". A VizGui-specific variable provides an
    # intentional per-launch escape hatch for troubleshooting.
    if not backend_choice_applies():
        return              # a saved "wayland"/"xcb" would stop Qt starting there
    override = os.environ.get("VIZGUI_QPA_PLATFORM")
    selected = override if override in ("wayland", "xcb") else backend

    if selected != "auto":
        os.environ["QT_QPA_PLATFORM"] = selected


def interface():
    """'new' (the QML interface, the default) or 'classic', chosen in either
    window's settings; `--ui=` and VIZGUI_UI override it for one start."""
    value = str(settings().value("interface", "new")).lower()
    return "classic" if value == "classic" else "new"


def set_interface(name):
    store = settings()
    store.setValue("interface", "classic" if name == "classic" else "new")
    store.sync()
    return store.status() == QSettings.NoError


STARTUP_CHOICES = ("ask", "connect", "standalone")


def startup_choice():
    """When a VizGui server is running at start: "ask" (the default),
    "connect" to it, or run "standalone"."""
    value = str(settings().value("startup", "ask"))
    return value if value in STARTUP_CHOICES else "ask"


def set_startup_choice(value):
    if value not in STARTUP_CHOICES:
        raise ValueError("Invalid startup choice")
    store = settings()
    store.setValue("startup", value)
    store.sync()


def update_check_enabled():
    """Whether this desktop checks GitHub for new versions (default on)."""
    return str(settings().value("update_check", "true")).lower() != "false"


def set_update_check(enabled):
    store = settings()
    store.setValue("update_check", "true" if enabled else "false")
    store.sync()


def dismissed_update():
    return str(settings().value("update_dismissed", ""))


def dismiss_update(version):
    store = settings()
    store.setValue("update_dismissed", str(version))
    store.sync()
