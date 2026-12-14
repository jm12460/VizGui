"""SPAKE2 pairing: succeeds only with the same code and the same certificate."""
import os
import stat

import pytest

from vizgui import securelink


def _run(client_code, server_code, client_fp="aa", server_fp="aa", kind="admin"):
    client = securelink.ClientExchange(kind, client_code, client_fp)
    message = client.start()
    reply, expected = securelink.server_reply(kind, server_code, server_fp, message["t"])
    confirm = client.finish(reply)
    return confirm is not None and confirm == expected, message, reply


def test_same_code_and_certificate_pairs():
    ok, message, reply = _run("1234-5678", "12345678")
    assert ok
    # The code never appears in what crosses the network.
    assert "12345678" not in str(message) + str(reply)


def test_wrong_code_fails():
    assert not _run("1234-5679", "1234-5678")[0]


def test_impostor_certificate_fails_even_with_the_right_code():
    """An impostor relaying to the real server sees a different certificate."""
    assert not _run("1234-5678", "1234-5678", client_fp="impostor", server_fp="real")[0]


def test_pin_and_admin_codes_are_not_interchangeable():
    client = securelink.ClientExchange("pin", "123456", "aa")
    reply, _ = securelink.server_reply("admin", "123456", "aa", client.start()["t"])
    assert client.finish(reply) is None


# Smallest value outside the prime-order subgroup.
OUTSIDE = next(n for n in range(3, 100) if pow(n, securelink.Q, securelink.P) != 1)


@pytest.mark.parametrize("bad", [None, "", "zz", "0", "1", format(securelink.P - 1, "x"),
                                 format(securelink.P, "x"), format(OUTSIDE, "x")])
def test_invalid_elements_are_rejected(bad):
    with pytest.raises(ValueError):
        securelink.server_reply("pin", "123456", "aa", bad)
    client = securelink.ClientExchange("pin", "123456", "aa")
    assert client.finish({"s": bad, "confirm": "x"}) is None


# ── certificate and key on disk ─────────────────────────────────────────────

def _open_fds():
    """How many file descriptors this process has open, where the OS can say."""
    for folder in ("/proc/self/fd", "/dev/fd"):
        if os.path.isdir(folder):
            return len(os.listdir(folder))
    return None


def _leftovers(folder):
    return [n for n in os.listdir(folder) if n.startswith(".tmp-")]


def _a_pair(tmp_path):
    folder = str(tmp_path / "cfg")
    cert, key = securelink.ensure_certificate(folder)
    with open(key, "rb") as f:
        key_bytes = f.read()
    return folder, cert, key, key_bytes


def test_certificate_and_key_are_created_and_belong_together(tmp_path):
    folder, cert, key, key_bytes = _a_pair(tmp_path)
    assert b"PRIVATE KEY" in key_bytes
    securelink.server_context(cert, key)          # loads only if the pair matches
    assert _leftovers(folder) == []


def test_an_existing_pair_is_reused_untouched(tmp_path):
    folder, cert, key, _ = _a_pair(tmp_path)
    before = {p: (os.stat(p).st_mtime_ns, open(p, "rb").read()) for p in (cert, key)}
    assert securelink.ensure_certificate(folder) == (cert, key)
    assert {p: (os.stat(p).st_mtime_ns, open(p, "rb").read()) for p in (cert, key)} == before


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes (Windows: the ACL tests below)")
def test_posix_key_is_owner_only_whatever_the_umask(tmp_path):
    old = os.umask(0)
    try:
        _, cert, key, _ = _a_pair(tmp_path)
    finally:
        os.umask(old)
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(cert).st_mode) == 0o600


def _fail(*a, **k):
    raise OSError("injected failure")


@pytest.mark.parametrize("step", ["protect", "write", "replace"])
def test_a_failed_write_keeps_the_old_file_and_leaves_nothing_open(tmp_path, monkeypatch, step):
    """Every failure closes the temporary file's descriptor, removes the file
    and leaves the existing key as it was. (Before the fix, a failure to set
    permissions, e.g. os.fchmod missing on Windows, leaked the descriptor.)
    On Windows an open file can't be deleted, so its removal also shows it
    was closed."""
    folder = tmp_path / "cfg"
    folder.mkdir()
    path = folder / securelink.KEY_NAME
    path.write_bytes(b"old key")
    if step == "protect":
        if os.name == "nt":
            monkeypatch.setattr(securelink, "_restrict_to_this_user", _fail)
        else:
            monkeypatch.setattr(os, "fchmod", _fail)
    else:
        monkeypatch.setattr(os, "replace", _fail)
    data = b"new key"
    if step == "write":
        data = memoryview(b"new key").cast("B", shape=[7])[::2]   # write() refuses it
    fds = _open_fds()
    with pytest.raises((OSError, BufferError, TypeError, ValueError)):
        securelink._write_private(str(path), data)
    monkeypatch.undo()
    assert path.read_bytes() == b"old key"
    assert _leftovers(str(folder)) == []
    assert _open_fds() == fds


def test_a_failed_regeneration_keeps_the_existing_key(tmp_path, monkeypatch):
    folder, cert, key, key_bytes = _a_pair(tmp_path)
    os.unlink(cert)                                # forces a new pair
    monkeypatch.setattr(os, "replace", _fail)
    with pytest.raises(OSError, match="injected"):
        securelink.ensure_certificate(folder)
    monkeypatch.undo()
    assert open(key, "rb").read() == key_bytes
    assert not os.path.exists(cert) and _leftovers(folder) == []
    cert, key = securelink.ensure_certificate(folder)     # and it recovers
    securelink.server_context(cert, key)


def test_a_certificate_left_without_its_key_never_ends_up_beside_a_new_key(tmp_path, monkeypatch):
    """Regenerating writes the key, then the certificate. If writing the
    certificate fails, the old certificate must not be left looking like a
    complete (but mismatched) pair."""
    folder, cert, key, _ = _a_pair(tmp_path)
    os.unlink(key)
    real = securelink._write_private

    def fail_on_the_certificate(path, data):
        if path.endswith(securelink.CERT_NAME):
            raise OSError("injected failure")
        real(path, data)

    monkeypatch.setattr(securelink, "_write_private", fail_on_the_certificate)
    with pytest.raises(OSError, match="injected"):
        securelink.ensure_certificate(folder)
    monkeypatch.undo()
    assert not os.path.exists(cert)
    cert, key = securelink.ensure_certificate(folder)
    securelink.server_context(cert, key)


# ── Windows: the key's own ACL (runs on the Windows runners) ────────────────

windows_only = pytest.mark.skipif(os.name != "nt", reason="Windows ACLs")


def _sddl(path):
    """The file's DACL as SDDL, read back from Windows."""
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR),
        ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    dacl, sd = ctypes.c_void_p(), ctypes.c_void_p()
    err = advapi32.GetNamedSecurityInfoW(path, 1, 4, None, None, ctypes.byref(dacl), None,
                                         ctypes.byref(sd))
    assert err == 0, err
    text = wintypes.LPWSTR()
    try:
        assert advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            sd, 1, 4, ctypes.byref(text), None)
        return text.value
    finally:
        kernel32.LocalFree(text)
        kernel32.LocalFree(sd)


def _canonical(sddl):
    """``sddl`` as Windows itself writes it back (so a SID Windows has an
    alias for, like the built-in Administrator account's "LA", compares
    equal to its S-1-5-... form)."""
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(wintypes.LPWSTR),
        ctypes.c_void_p]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    sd, text = ctypes.c_void_p(), wintypes.LPWSTR()
    assert advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(
        sddl, 1, ctypes.byref(sd), None)
    try:
        assert advapi32.ConvertSecurityDescriptorToStringSecurityDescriptorW(
            sd, 1, 4, ctypes.byref(text), None)
        return text.value
    finally:
        kernel32.LocalFree(text)
        kernel32.LocalFree(sd)


def _aces(sddl):
    """[(type, flags, rights, trustee)] from an SDDL DACL."""
    import re
    out = []
    for ace in re.findall(r"\(([^)]*)\)", sddl):
        f = ace.split(";")
        out.append((f[0], f[1], f[2], f[5]))
    return out


def _whoami_sid():
    """The current user's SID from whoami (independent of VizGui's code)."""
    import csv
    import subprocess
    r = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True,
                       text=True, timeout=30)
    return next(csv.reader([r.stdout.strip()]))[1]


@windows_only
def test_windows_key_has_its_own_acl_even_in_a_folder_everyone_can_read(tmp_path, monkeypatch):
    """The key mustn't inherit a permissive folder ACL: here the folder lets
    Everyone read, and the key must still allow only this user, SYSTEM and
    Administrators, with inheritance blocked. Written without os.fchmod
    (missing before Python 3.13)."""
    import subprocess
    monkeypatch.delattr(os, "fchmod", raising=False)
    parent = tmp_path / "shared"
    parent.mkdir()
    r = subprocess.run(["icacls", str(parent), "/grant", "*S-1-1-0:(OI)(CI)R"],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr
    assert any(t == "WD" for *_, t in _aces(_sddl(str(parent)))), "setup: Everyone not granted"
    cert, key = securelink.ensure_certificate(str(parent / "cfg"))
    me = _whoami_sid()
    assert securelink._current_user_sid() == me
    # Windows writes some SIDs as aliases (the runner's built-in Administrator
    # account is "LA"), so compare with how it writes the expected ACL.
    want = {t for *_, t in _aces(_canonical(f"D:P(A;;FA;;;{me})(A;;FA;;;SY)(A;;FA;;;BA)"))}
    for path in (key, cert):
        sddl = _sddl(path)
        assert sddl.startswith("D:P"), f"inheritance not blocked: {sddl}"
        aces = _aces(sddl)
        assert all(kind == "A" and "ID" not in flags for kind, flags, _, _ in aces), sddl
        assert {t for *_, t in aces} == want, sddl
    securelink.server_context(cert, key)          # still usable by this user


@windows_only
def test_windows_replacing_a_key_keeps_the_new_files_acl(tmp_path):
    """os.replace over an existing key: the result carries the new file's
    protected ACL, not the old file's or the folder's."""
    folder = tmp_path / "cfg"
    folder.mkdir()
    path = folder / securelink.KEY_NAME
    path.write_bytes(b"old")                      # inherits the folder's ACL
    securelink._write_private(str(path), b"new")
    assert path.read_bytes() == b"new"
    assert _sddl(str(path)).startswith("D:P")


def test_pending_exchanges_expire_and_are_single_use():
    now = [0.0]
    pending = securelink.PendingExchanges(clock=lambda: now[0])
    ident = pending.add("pin", "c", "secret")
    assert pending.take(ident) == ("pin", "c", "secret")
    assert pending.take(ident) is None
    ident = pending.add("pin", "c", "secret")
    now[0] = securelink.PendingExchanges.TTL + 1
    assert pending.take(ident) is None


# ── independent security review, 2026-12-11 ────────────────────────────────

def test_codes_ignore_spaces_and_dashes_and_keep_existing_values():
    """Digit codes derive exactly what they always did, so existing
    installations and older desktops keep pairing."""
    old = securelink._expand(b"w|admin|12345678", securelink.ELEMENT_BYTES + 64) % securelink.Q
    for typed in ("1234-5678", "12345678", " 1234 5678 ", "１２３４－５６７８"):
        assert securelink._password_scalar("admin", typed) == old


def test_non_digit_codes_are_not_the_empty_code():
    assert securelink._password_scalar("pin", "secret") != securelink._password_scalar("pin", "x")
    assert not _run("letters", "secret", kind="pin")[0]
    assert _run("secret", "secret", kind="pin")[0]
    for empty in ("", " - ", "\t"):
        with pytest.raises(ValueError):
            securelink.ClientExchange("pin", empty, "aa")


def test_exponents_are_blinded():
    w = securelink._password_scalar("pin", "123456")
    seen = {securelink._blinded(w) for _ in range(8)}
    assert len(seen) == 8 and all(e % securelink.Q == w for e in seen)
    assert pow(securelink.M, securelink._blinded(-w), securelink.P) == pow(
        securelink.M, -w, securelink.P)


@pytest.mark.parametrize("confirm", ["é", "\ud800", None, 7])
def test_any_confirmation_text_is_refused_not_crashed_on(confirm):
    client = securelink.ClientExchange("pin", "123456", "aa")
    reply, _ = securelink.server_reply("pin", "123456", "aa", client.start()["t"])
    assert client.finish({"s": reply["s"], "confirm": confirm}) is None


def test_same_secret():
    assert securelink.same_secret("é", "é") and securelink.same_secret("abc", "abc")
    assert not securelink.same_secret("\ud800", "x") and not securelink.same_secret("a", "b")
