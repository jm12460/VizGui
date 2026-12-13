"""Test-only variant of vizgui/platforms/_netfs_mount.py that also sets
NetFS's kNetFSAllowLoopbackKey ("AllowLoopback", an open option documented in
NetFS.h as "Allow a loopback mount").

VizGui itself never sets this key. It matters only for a share served by
the same Mac, which is how the macOS native workflow's disposable SMB server
works (macOS file sharing on the runner). tests/test_macos_live_smb.py uses
this helper only if the production helper can't mount that share, and
records that it did.

It runs the production helper's own code: it loads _netfs_mount.py from the
source tree and changes one thing, adding AllowLoopback=true to the options
dictionary the helper builds. Like the production helper it's run as
``python -I -S`` with the request on stdin, so it uses the standard library
only.
"""
import importlib.util
import os
import sys

_PRODUCTION = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "vizgui",
                           "platforms", "_netfs_mount.py")
_spec = importlib.util.spec_from_file_location("_netfs_mount", _PRODUCTION)
netfs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(netfs)


class _AllowLoopbackCF:
    """CoreFoundation, except that the first value set on each dictionary
    (the helper's options dictionary) is followed by AllowLoopback=true."""

    def __init__(self, cf, true):
        self._cf, self._true, self._seen = cf, true, set()

    def __getattr__(self, name):
        return getattr(self._cf, name)

    def CFDictionarySetValue(self, dictionary, key, value):     # noqa: N802 - CF name
        self._cf.CFDictionarySetValue(dictionary, key, value)
        if dictionary not in self._seen:
            self._seen.add(dictionary)
            name = self._cf.CFStringCreateWithCString(None, b"AllowLoopback", netfs.UTF8)
            if not name:
                raise ValueError("string")
            self._cf.CFDictionarySetValue(dictionary, name, self._true)   # retained by it
            self._cf.CFRelease(name)


class AllowLoopbackNative(netfs.Native):
    def __init__(self):
        super().__init__()
        self.cf = _AllowLoopbackCF(self.cf, self.true)


if __name__ == "__main__":
    sys.exit(netfs.main(native_factory=AllowLoopbackNative))
