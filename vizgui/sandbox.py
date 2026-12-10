"""Facts about running inside a Flatpak sandbox. No side effects on import."""
import os

INFO_FILE = "/.flatpak-info"


def in_flatpak():
    return os.path.exists(INFO_FILE) and bool(os.environ.get("FLATPAK_ID"))


def app_id():
    return os.environ.get("FLATPAK_ID", "") if in_flatpak() else ""


def runtime_dir():
    """The private runtime directory every VizGui process can see. Each
    Flatpak instance gets its own XDG_RUNTIME_DIR; only app/<id> inside it is
    shared, so the desktop and a server spawned beside it meet there."""
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and in_flatpak():
        return os.path.join(runtime, "app", app_id())
    return runtime
