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
    # Qt names the adapter at debug level; the window's own driver info
    # (graphics_adapter) is the main source, these lines are the fallback.
    QLoggingCategory.setFilterRules("qt.rhi.general.debug=true\nqt.rhi.general.info=true")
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


_DEVICE_TYPES = {"UnknownDevice": "unknown type", "IntegratedDevice": "integrated GPU",
                 "DiscreteDevice": "discrete GPU", "ExternalDevice": "external GPU",
                 "VirtualDevice": "virtual GPU", "CpuDevice": "software, on the CPU"}


def graphics_adapter(window):
    """'Microsoft Basic Render Driver (software, on the CPU)' for a window
    that has drawn, from Qt's own driver info; "" when it can't say (an old
    PySide6, or the software backend, which has no adapter)."""
    try:
        rhi = window.rhi()
        if rhi is None:
            return ""
        info = rhi.driverInfo()
        name = info.deviceName
        name = bytes(name).decode("utf-8", "replace") if not isinstance(name, str) else name
        kind = getattr(info.deviceType, "name", str(info.deviceType)).split(".")[-1]
    except (AttributeError, RuntimeError, TypeError):
        return ""
    name = name.strip()
    if not name:
        return ""
    return f"{name} ({_DEVICE_TYPES.get(kind, kind)})"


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
            adapter = graphics_adapter(window)
            log.info("graphics: Qt Quick draws with %s%s", graphics_api_name(window),
                     f" on {adapter}" if adapter else "")

    window.visibleChanged.connect(visible)
    window.frameSwapped.connect(swapped)
    if window.isVisible():
        visible(True)
    return state
