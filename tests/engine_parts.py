"""Replace a name the engine uses, in each file its code is in."""
import contextlib
import sys
from unittest import mock

from vizgui.engine import Engine


def engine_modules(name):
    found = [m for m in (sys.modules[c.__module__] for c in Engine.__mro__[:-1]) if hasattr(m, name)]
    assert found, f"no part of the engine uses {name}"
    return found


def patch_engine(monkeypatch, name, value):
    for module in engine_modules(name):
        monkeypatch.setattr(module, name, value)


@contextlib.contextmanager
def engine_patched(name, value=None):
    """The same for a ``with`` block; -> what it's replaced by."""
    value = mock.Mock() if value is None else value
    with contextlib.ExitStack() as patches:
        for module in engine_modules(name):
            patches.enter_context(mock.patch.object(module, name, value))
        yield value
