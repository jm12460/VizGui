"""Shared test isolation."""
import pytest


@pytest.fixture(autouse=True)
def _no_library_scan_cache(monkeypatch):
    """Tests never read or write the real on-disk library scan cache."""
    from vizgui import library
    monkeypatch.setattr(library.LIBRARY, "_cache_path", None)
