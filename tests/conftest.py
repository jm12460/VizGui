"""Shared test isolation."""
import atexit
import os
import shutil
import tempfile

import pytest

# Before any test imports vizgui: its log, caches and config load go to a
# throwaway folder, never the user's real ~/.cache and ~/.config.
_ISOLATED = tempfile.mkdtemp(prefix="vizgui-tests-")
os.environ["XDG_CACHE_HOME"] = os.path.join(_ISOLATED, "cache")
os.environ["XDG_CONFIG_HOME"] = os.path.join(_ISOLATED, "config")
# The QML interface never registers a media player on the desktop's bus.
os.environ["VIZGUI_NO_MPRIS"] = "1"
# The UI stall watchdog would replace this file's own hang watchdog (one
# faulthandler timer per process); tests/test_stallwatch.py uses fakes.
os.environ["VIZGUI_NO_STALLWATCH"] = "1"
# Never open real windows: desktops export QT_QPA_PLATFORM (e.g. "wayland;xcb"),
# and the tests' own os.environ.setdefault() calls would keep it. Set
# VIZGUI_TEST_QPA (e.g. to "wayland") to watch the windows on purpose.
os.environ["QT_QPA_PLATFORM"] = os.environ.get("VIZGUI_TEST_QPA") or "offscreen"
atexit.register(shutil.rmtree, _ISOLATED, True)


@pytest.fixture(autouse=True)
def _no_library_scan_cache(monkeypatch):
    """Tests never read or write the real on-disk library scan cache."""
    from vizgui import library
    monkeypatch.setattr(library.LIBRARY, "_cache_path", None)


@pytest.fixture(autouse=True)
def _no_vlc_from_another_test(monkeypatch):
    from vizgui import vlc
    monkeypatch.setattr(vlc, "_launched", None)


@pytest.fixture(autouse=True)
def _no_mdns_sockets(monkeypatch):
    """The unicast mDNS fallback never sends a real query from a test (a scan
    that finds nothing would otherwise ask the real network); tests of it
    pass their own fake socket opener."""
    from vizgui import mdns

    def refuse(ip):
        raise OSError("mDNS sockets are disabled in tests")
    monkeypatch.setattr(mdns, "_open", refuse)


@pytest.fixture(autouse=True)
def _no_systemd(monkeypatch):
    """Setup's Server tab never queries the real user systemd in tests."""
    from vizgui import service
    monkeypatch.setattr(service, "supported", lambda: False)


@pytest.fixture(autouse=True)
def _private_runtime_dir(monkeypatch):
    """Never reach a real server's admin socket or handoff marker from a test:
    each test gets its own private (and short, for AF_UNIX) runtime dir."""
    import shutil
    import tempfile
    run = tempfile.mkdtemp(prefix="vzt")
    monkeypatch.setenv("XDG_RUNTIME_DIR", run)
    yield
    shutil.rmtree(run, ignore_errors=True)


@pytest.fixture(autouse=True)
def _private_config_dir(monkeypatch, tmp_path_factory):
    """config.save_config never writes the real config.json from a test, and
    no test starts with the places, or the screen, that another one saved."""
    from vizgui import cast_compatibility, config, history
    directory = tmp_path_factory.mktemp("config")
    monkeypatch.setattr(history, "HISTORY_PATH", str(directory / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(directory / "current_playback.json"))
    monkeypatch.setattr(cast_compatibility, "COMPATIBILITY_PATH", str(directory / "cast_compatibility.json"))
    monkeypatch.setattr(config, "CONFIG_DIR", str(directory))
    monkeypatch.setattr(config, "CONFIG_PATH", str(directory / "config.json"))


@pytest.fixture(autouse=True)
def _no_update_check(monkeypatch):
    """No test ever asks GitHub for releases."""
    from vizgui import updates

    def offline():
        raise OSError("network disabled in tests")
    monkeypatch.setattr(updates, "_fetch", offline)


@pytest.fixture(autouse=True)
def _no_cast_discovery(monkeypatch):
    """Setup scans for Cast devices when it opens; in tests that scan never
    reaches the real network (tests that need a scan result stub their own)."""
    from vizgui.ui import dialogs
    monkeypatch.setattr(dialogs, "discover_cast_devices",
                        lambda *a, **k: {"devices": [], "error": None, "message": ""})


@pytest.fixture(autouse=True)
def _library_scans_inline(monkeypatch):
    """The app's shared library scans in a background thread; in
    tests that thread could outlive the widgets that asked for it. Tests of
    background scanning build their own Library."""
    from vizgui import library
    monkeypatch.setattr(library.LIBRARY, "_background_first", False)
    monkeypatch.setattr(library.LIBRARY, "_spawn", lambda job: job())   # no threads


@pytest.fixture(autouse=True)
def _history_notices_reset(monkeypatch):
    """A damaged-history notice from one test must not pop up in another."""
    from vizgui import history
    monkeypatch.setattr(history, "on_damaged", None)
    monkeypatch.setattr(history, "DAMAGED", [])


@pytest.fixture(autouse=True)
def _hang_watchdog():
    """A test stuck for two minutes dumps every thread's stack and ends the
    run, so a hang in CI is a readable failure instead of a silent timeout."""
    import faulthandler
    import os
    import sys
    # pytest captures stderr at the file level, so CI names a file to read
    # afterwards (VIZGUI_HANG_LOG); locally the dump goes to the terminal.
    target = os.environ.get("VIZGUI_HANG_LOG")
    out = open(target, "w") if target else sys.__stderr__
    seconds = int(os.environ.get("VIZGUI_HANG_SECONDS", "120"))
    faulthandler.dump_traceback_later(seconds, exit=True, file=out)
    yield
    faulthandler.cancel_dump_traceback_later()
    if target:
        out.close()


@pytest.fixture(autouse=True, scope="session")
def _garbage_collected_on_main_thread():
    """As in the app (qtasync.collect_garbage_on_gui_thread): automatic cycle
    collection off, so it never runs on a Qt worker thread and deadlocks with
    the GUI thread over Qt's connection lock (seen in CI on Python 3.12)."""
    import gc
    gc.disable()
    yield
    gc.enable()


@pytest.fixture(autouse=True)
def _collect_after_each_test():
    """Collect on the main thread between tests, when the usual thresholds
    say it's due (the app's timer does the same check)."""
    import gc
    yield
    limits, counts = gc.get_threshold(), gc.get_count()
    if counts[0] > limits[0]:
        gc.collect(2 if counts[2] > limits[2] else 1 if counts[1] > limits[1] else 0)
