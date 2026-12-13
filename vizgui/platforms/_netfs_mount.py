"""macOS SMB mount helper: one NetFSMountURLSync call in its own process.

VizGui runs this file as ``python -I -S <this file>`` and writes the request to
its stdin as JSON: {"url", "user", "password", "guest"}. It answers on stdout
with {"code": int|str, "path": str|null} and exits. Why a separate process:

- The password travels over a pipe, never in argv or the environment.
- VizGui can stop waiting at its deadline and kill this process. NetFS's
  async cancel call exists but its semantics are undocumented.
- NetFS and CoreFoundation run on this process's main thread, away from Qt.
  A mistake in native memory handling crashes this helper, not VizGui.
- The password's native copies die with the process when it exits.

Standard library only (``-I -S``: no user site, PYTHONPATH, site module or
.pth files), and
importable anywhere: native libraries load only when ``main()`` runs.
Nothing from the request is ever printed.

Unverified on real macOS (see docs/SMB_NATIVE_VALIDATION.md): the option
keys come from NetFS.h as reproduced in public examples ("UIOption"="NoUI",
"Guest"), and that the mountpoints array holds CFStrings (checked by type
before use). The array is never released: whether the caller owns it isn't
documented, an over-release would crash before the reply is written, and the
process exits immediately anyway.
"""
import json
import sys

UTF8 = 0x08000100                      # kCFStringEncodingUTF8
MAX_REQUEST = 64 * 1024


class Native:
    """ctypes bindings for the CoreFoundation and NetFS calls used here."""
    def __init__(self):
        import ctypes
        from ctypes import (POINTER, c_char_p, c_int32, c_long, c_ubyte, c_uint32, c_ulong,
                            c_void_p)
        self.ctypes = ctypes
        cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        nf = ctypes.CDLL("/System/Library/Frameworks/NetFS.framework/NetFS")
        cf.CFStringCreateWithCString.argtypes = [c_void_p, c_char_p, c_uint32]
        cf.CFStringCreateWithCString.restype = c_void_p
        cf.CFURLCreateWithString.argtypes = [c_void_p, c_void_p, c_void_p]
        cf.CFURLCreateWithString.restype = c_void_p
        cf.CFDictionaryCreateMutable.argtypes = [c_void_p, c_long, c_void_p, c_void_p]
        cf.CFDictionaryCreateMutable.restype = c_void_p
        cf.CFDictionarySetValue.argtypes = [c_void_p, c_void_p, c_void_p]
        cf.CFDictionarySetValue.restype = None
        cf.CFArrayGetCount.argtypes = [c_void_p]
        cf.CFArrayGetCount.restype = c_long
        cf.CFArrayGetValueAtIndex.argtypes = [c_void_p, c_long]
        cf.CFArrayGetValueAtIndex.restype = c_void_p
        cf.CFStringGetCString.argtypes = [c_void_p, c_char_p, c_long, c_uint32]
        cf.CFStringGetCString.restype = c_ubyte
        cf.CFGetTypeID.argtypes = [c_void_p]
        cf.CFGetTypeID.restype = c_ulong
        cf.CFStringGetTypeID.argtypes = []
        cf.CFStringGetTypeID.restype = c_ulong
        cf.CFRelease.argtypes = [c_void_p]
        cf.CFRelease.restype = None
        nf.NetFSMountURLSync.argtypes = [c_void_p, c_void_p, c_void_p, c_void_p,
                                         c_void_p, c_void_p, POINTER(c_void_p)]
        nf.NetFSMountURLSync.restype = c_int32
        self.cf, self.nf = cf, nf
        # Addresses of the callback structs, and the CFBoolean singleton.
        self.key_cb = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
        self.val_cb = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
        self.true = c_void_p.in_dll(cf, "kCFBooleanTrue").value

    def mount(self, url, user, password, guest):
        """(code, mount path or None). code 0 is success."""
        ctypes, cf = self.ctypes, self.cf
        owned = []                       # Create-rule objects we must release

        def cfstr(text):
            if text is None:
                return None
            ref = cf.CFStringCreateWithCString(None, text.encode("utf-8"), UTF8)
            if not ref:
                raise ValueError("string")
            owned.append(ref)
            return ref

        try:
            url_ref = cf.CFURLCreateWithString(None, cfstr(url), None)
            if not url_ref:
                return "bad-url", None
            owned.append(url_ref)
            options = cf.CFDictionaryCreateMutable(None, 0, self.key_cb, self.val_cb)
            if not options:
                return "no-memory", None
            owned.append(options)
            cf.CFDictionarySetValue(options, cfstr("UIOption"), cfstr("NoUI"))
            if guest:
                cf.CFDictionarySetValue(options, cfstr("Guest"), self.true)
            points = ctypes.c_void_p()
            code = self.nf.NetFSMountURLSync(url_ref, None, cfstr(user), cfstr(password),
                                             options, None, ctypes.byref(points))
            path = None
            if points.value and cf.CFArrayGetCount(points.value) > 0:   # not released: see above
                item = cf.CFArrayGetValueAtIndex(points.value, 0)       # Get rule: not owned
                buf = ctypes.create_string_buffer(4096)
                if (item and cf.CFGetTypeID(item) == cf.CFStringGetTypeID()
                        and cf.CFStringGetCString(item, buf, len(buf), UTF8)):
                    path = buf.value.decode("utf-8", "replace")
            return int(code), path
        finally:
            for ref in reversed(owned):
                cf.CFRelease(ref)


def handle(request, native):
    """Validate the request's shape and run one mount. Never echoes it."""
    if not isinstance(request, dict):
        return {"code": "bad-request", "path": None}
    url, user, password = request.get("url"), request.get("user"), request.get("password")
    guest = request.get("guest")
    if (not isinstance(url, str) or not url.startswith("smb://")
            or not all(v is None or isinstance(v, str) for v in (user, password))
            or type(guest) is not bool):
        return {"code": "bad-request", "path": None}
    try:
        code, path = native.mount(url, user, password, guest)
    except Exception:                  # no traceback: it could quote the call
        return {"code": "native-error", "path": None}
    return {"code": code, "path": path}


def main(stdin=None, stdout=None, native_factory=Native):
    stdin = stdin or sys.stdin.buffer
    stdout = stdout or sys.stdout
    try:
        request = json.loads(stdin.read(MAX_REQUEST + 1)[:MAX_REQUEST] or b"null")
    except ValueError:
        request = None
    try:
        native = native_factory()
    except Exception:
        reply = {"code": "no-netfs", "path": None}
    else:
        reply = handle(request, native)
    stdout.write(json.dumps(reply))
    stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
