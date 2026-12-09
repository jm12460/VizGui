"""Shared test isolation."""
import pytest


@pytest.fixture(autouse=True)
def _no_library_scan_cache(monkeypatch):
    """Tests never read or write the real on-disk library scan cache."""
    from vizgui import library
    monkeypatch.setattr(library.LIBRARY, "_cache_path", None)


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
