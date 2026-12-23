"""Log what the interface's drawing is doing, for slow-window reports: which
graphics API and adapter Qt Quick uses, and when a window was shown and first
drawn. Lines go to viz-gui.log with their own millisecond timings (the log's
clock shows whole seconds)."""
import sys
import time

from .paths import log

_installed = False


def log_graphics_adapter():
    """Turn on Qt's own graphics-setup messages (the adapter it picked, e.g.
    'Microsoft Basic Render Driver') and send them to the log. Call before the
    first window is created. Other Qt messages go where they went before."""
    global _installed
    if _installed:
        return
    from PySide6.QtCore import QLoggingCategory, qInstallMessageHandler
    QLoggingCategory.setFilterRules("qt.rhi.general.info=true")
    previous = None

    def handler(kind, context, message):
        category = getattr(context, "category", "") or ""
        if category.startswith("qt.rhi"):
            log.info("graphics: %s", message)
            return
        if previous is not None:
            previous(kind, context, message)
        elif sys.stderr is not None:            # Qt's default; None in the windowed build
            try:
                sys.stderr.write(message + "\n")
            except (OSError, ValueError):
                pass
    previous = qInstallMessageHandler(handler)
    _installed = True


def graphics_api_name(window):
    """'Direct3D11', 'OpenGL', 'Software'… for a QQuickWindow that has drawn."""
    try:
        api = window.rendererInterface().graphicsApi()
    except (AttributeError, RuntimeError):
        return "unknown"
    return getattr(api, "name", str(api)).split(".")[-1]


def watch_window(window, name, clock=time.monotonic, report_api=False):
    """Log when ``window`` is shown and when its first frame after that is
    drawn (frameSwapped), with the time between. ``report_api``: also log
    the graphics API once, after the first frame."""
    state = {"shown": None, "api_logged": False}

    def visible(on):
        if on:
            state["shown"] = clock()
            log.info("%s shown", name)

    def swapped():
        shown = state["shown"]
        if shown is None:
            return
        state["shown"] = None
        log.info("%s first frame drawn %.3f s after it was shown", name, clock() - shown)
        if report_api and not state["api_logged"]:
            state["api_logged"] = True
            log.info("graphics: Qt Quick draws with %s", graphics_api_name(window))

    window.visibleChanged.connect(visible)
    window.frameSwapped.connect(swapped)
    if window.isVisible():
        visible(True)
    return state
