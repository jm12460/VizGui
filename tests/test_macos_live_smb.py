"""Mount a disposable SMB share on a GitHub-hosted macOS runner (experimental).

Runs only with VIZGUI_MACOS_LIVE_SMB=1, after .github/macos/smb-server.sh has
turned on macOS file sharing on the runner with a throwaway account and a
random per-run password. It never touches any other server. Everywhere else
these tests are skipped.

The server's details come from the environment the script writes:
VIZGUI_SMB_HOSTS (addresses to try, in order), VIZGUI_SMB_USER,
VIZGUI_SMB_PASSWORD_FILE (a file only the runner user can read; the password
itself is never in the environment or the log), VIZGUI_SMB_SHARE,
VIZGUI_SMB_EXTRA_SHARES (names with a space or non-ASCII letters,
"|"-separated, possibly empty), VIZGUI_SMB_MARKER (a file in each share) and
VIZGUI_SMB_MARKER_TEXT (its contents).

The share is served by this same Mac. If VizGui's own helper can't mount it,
the tests retry with tests/netfs_loopback_helper.py, which adds NetFS's
"AllowLoopback" open option (VizGui never sets it; it only matters for a
share on the same Mac). Which one worked is recorded, and the summary says so.

No assertion here compares against the password directly: a failing
comparison would print it.
"""
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, unquote

import pytest

from vizgui.platforms import macos

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get("VIZGUI_MACOS_LIVE_SMB") != "1",
    reason="disposable macOS SMB server only (VIZGUI_MACOS_LIVE_SMB=1)")

from test_macos_native import (Sampler, generated_password, helpers,  # noqa: E402,F401
                               observe, scrub)

ENV = os.environ.get
HOSTS = [h for h in (ENV("VIZGUI_SMB_HOSTS") or "").split(",") if h]
USER = ENV("VIZGUI_SMB_USER", "")
PASSWORD = generated_password()
SHARE = ENV("VIZGUI_SMB_SHARE", "")
EXTRA = [s for s in (ENV("VIZGUI_SMB_EXTRA_SHARES") or "").split("|") if s]
MARKER = ENV("VIZGUI_SMB_MARKER", "")
MARKER_TEXT = ENV("VIZGUI_SMB_MARKER_TEXT", "")
LOOPBACK_HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "netfs_loopback_helper.py")


def leaked(text):
    """True if the password is in ``text``. A bool, so a
    failing assert shows True, not the password."""
    return bool(PASSWORD) and PASSWORD in (text or "")


def unmount(path):
    for cmd in (["umount", path], ["diskutil", "unmount", "force", path]):
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            return True
    return False


def server_mounts(host):
    """{share: mountpoint} of every SMB mount from ``host``, read from
    ``mount`` here rather than with find_mount, so cleanup and the
    password checks' preconditions don't depend on the code under test."""
    out = subprocess.run(["mount"], capture_output=True, text=True, timeout=10).stdout
    found = {}
    for line in out.splitlines():
        m = re.match(r"//(?:[^@/]+@)?([^/\s]+)/(\S+) on (.+) \(smbfs[^()]*\)$", line)
        if m and unquote(m.group(1)).lower() == host.lower():
            found[unquote(m.group(2))] = m.group(3)
    return found


def unmount_all(host):
    """Unmount every share mounted from the disposable server. Everything
    from ``host`` on the runner was mounted by these tests."""
    for _ in range(3):
        mounts = server_mounts(host)
        if not mounts:
            return
        for path in mounts.values():
            unmount(path)
        time.sleep(1)


def _mount_line(path):
    out = subprocess.run(["mount"], capture_output=True, text=True, timeout=10).stdout
    return next((x for x in out.splitlines() if f" on {path} (" in x), None)


@pytest.fixture(scope="module")
def server():
    """(host, helper path) the runner's own share mounts with. Tries
    VizGui's helper on each address (the machine's own first, then
    loopback), and only then the AllowLoopback test helper."""
    assert HOSTS and USER and PASSWORD and SHARE, "disposable server details missing"
    tried = {}
    for label, helper in (("vizgui", macos._HELPER), ("test-only AllowLoopback", LOOPBACK_HELPER)):
        with pytest.MonkeyPatch.context() as mp:
            mp.setattr(macos, "_HELPER", helper)
            for h in HOSTS:
                unmount_all(h)
                start = time.monotonic()
                try:
                    path = macos.mount_share(h, SHARE, user=USER, password=PASSWORD, timeout=60)
                except Exception as e:                  # noqa: BLE001 - recorded, then decided
                    tried[f"{label} @ {h}"] = scrub(f"{type(e).__name__}: {e}")
                    continue
                tried[f"{label} @ {h}"] = f"mounted at {path} in {time.monotonic() - start:.1f} s"
                unmount_all(h)
                observe("live: address", tried=tried, host=h, helper=label,
                        allow_loopback=helper == LOOPBACK_HELPER)
                return h, helper
    observe("live: address", tried=tried, host=None, helper=None)
    pytest.fail(f"neither helper mounted the share from {HOSTS}: {tried}")


@pytest.fixture
def host(server, monkeypatch):
    h, helper = server
    monkeypatch.setattr(macos, "_HELPER", helper)
    unmount_all(h)
    yield h
    unmount_all(h)


@pytest.fixture
def replies(monkeypatch):
    """Every helper reply mount_share sees (the result codes)."""
    seen = []
    real = macos._run_helper

    def spy(request, timeout, attempt):
        reply = real(request, timeout, attempt)
        seen.append(reply)
        return reply

    monkeypatch.setattr(macos, "_run_helper", spy)
    return seen


def _check_contents(path):
    assert path.startswith("/Volumes/"), path
    assert MARKER in os.listdir(path)
    with open(os.path.join(path, MARKER), encoding="utf-8") as f:
        assert f.read().strip() == MARKER_TEXT


def test_m1_mounts_with_user_name_and_password(host, replies, helpers):
    """M1 + M13: mounts under /Volumes, the path NetFS reports is the one
    ``mount`` shows, and the password never appears in a command line or a
    helper's environment."""
    sampler = Sampler(helpers, PASSWORD).start()
    try:
        path = macos.mount_share(host, SHARE, user=USER, password=PASSWORD, timeout=60)
    finally:
        sampler.stop()
    line = _mount_line(path)
    observe("live: M1/M13", reply=replies, path=path, mount_line=line,
            ps_samples=sampler.samples, helper_children=sorted(sampler.children))
    _check_contents(path)
    assert replies and replies[0]["code"] == 0
    assert replies[0]["path"] == path, "NetFS's mountpoint differs from the path used"
    assert macos.find_mount(host, SHARE) == path
    assert not sampler.secret_seen, f"password seen in {sorted(set(sampler.secret_seen))}"
    assert not leaked(line), "password in the mount table"


def test_m2_already_mounted_share_is_reused_without_a_helper(host, monkeypatch):
    first = macos.mount_share(host, SHARE, user=USER, password=PASSWORD, timeout=60)

    def no_helper(*a, **k):
        raise AssertionError("started a helper for a mounted share")

    monkeypatch.setattr(macos, "_run_helper", no_helper)
    assert macos.mount_share(host, SHARE, user=USER, password=PASSWORD, timeout=60) == first


def test_m11_mounting_again_reports_a_code(host):
    """M11 (same user): what NetFS returns for a share that's already
    mounted. VizGui treats 0 and 17 (EEXIST) as success."""
    path = macos.mount_share(host, SHARE, user=USER, password=PASSWORD, timeout=60)
    request = {"url": macos._mount_url(host, SHARE, USER, "", False), "user": None,
               "password": PASSWORD, "guest": False}
    p = subprocess.run([sys.executable, "-I", "-S", macos._HELPER],
                       input=json.dumps(request).encode(), capture_output=True, timeout=90)
    reply = json.loads(p.stdout or b"null")
    observe("live: M11 mount again", reply=reply, first_path=path)
    assert isinstance(reply, dict) and reply["code"] in (0, 17)


@pytest.mark.parametrize("share", EXTRA or ["(none set up)"])
def test_m7_share_names_with_spaces_and_non_ascii(host, replies, share):
    """M7: percent-encoding in the URL, and find_mount against how ``mount``
    prints such names (a mismatch would break M2's reuse)."""
    if not EXTRA:
        pytest.skip("the setup script couldn't create the extra shares")
    path = macos.mount_share(host, share, user=USER, password=PASSWORD, timeout=60)
    found = macos.find_mount(host, share)
    observe("live: M7 names", share=share, path=path, mount_line=_mount_line(path),
            find_mount=found)
    _check_contents(path)
    assert found == path, "find_mount doesn't recognise how mount prints this name"


def test_unknown_share_is_reported_as_missing(host, replies):
    with pytest.raises(RuntimeError) as err:
        macos.mount_share(host, "vizgui-ci-missing", user=USER, password=PASSWORD,
                          timeout=60)
    message = str(err.value)
    observe("live: unknown share", reply=replies, message=message)
    assert not leaked(message), "password in the error message"
    assert "no share by that name" in message


def test_concurrent_mounts_of_one_share_start_one_helper(host, helpers):
    """Two callers for the same unmounted share: one helper, both get the
    mount (the second waits for the first attempt, then finds it)."""
    results, lock = [], threading.Lock()

    def go():
        try:
            r = macos.mount_share(host, SHARE, user=USER, password=PASSWORD, timeout=60)
        except Exception as e:                      # noqa: BLE001 - asserted below
            r = e
        with lock:
            results.append(r)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(90)
    observe("live: concurrent", helpers=len(helpers), results=[str(r) for r in results])
    assert len(results) == 2 and all(isinstance(r, str) for r in results)
    assert results[0] == results[1]
    assert len(helpers) == 1


# Wrong-password checks last: some servers slow down or lock out after failures.
#
# A sign-in that should fail can succeed for reasons that aren't about
# VizGui: another mount from the same server keeps its signed-in session
# open, and some macOS releases have been reported to accept a wrong
# password for a server after one correct sign-in, even for mount_smbfs.
# So each check first makes sure nothing from the server is mounted, and if
# VizGui's mount succeeds anyway, asks mount_smbfs (independent of VizGui
# and NetFS) the same question to tell the two apart.

def _nothing_mounted_from(host):
    leftover = server_mounts(host)
    if leftover:
        pytest.fail(f"precondition: still mounted from the server: {sorted(leftover)}; "
                    "a password check now would test the open session, not the password")


def _statshares():
    """smbutil's list of mounted SMB shares and their sessions (read-only)."""
    try:
        r = subprocess.run(["smbutil", "statshares", "-a"], capture_output=True,
                           text=True, timeout=20)
        return scrub(r.stdout.strip() or r.stderr.strip())
    except Exception as e:                          # noqa: BLE001 - only recorded
        return f"{type(e).__name__}"


def _mount_smbfs_accepts(host, user, password):
    """Does mount_smbfs, with no prompt (-N), mount the share with these
    credentials? Unmounts what it mounted."""
    auth = quote(user, safe="") + (":" + quote(password, safe="") if password is not None else "")
    probe = tempfile.mkdtemp(prefix="vizgui-oracle-")
    try:
        r = subprocess.run(["mount_smbfs", "-N", f"//{auth}@{host}/{quote(SHARE)}", probe],
                           capture_output=True, text=True, timeout=60)
        if r.returncode == 0:
            unmount(probe)
        return r.returncode == 0
    finally:
        try:
            os.rmdir(probe)                         # only if empty: never removes share contents
        except OSError:
            pass


def _accepted_anyway(check, host, password, **facts):
    """VizGui's mount succeeded with credentials that should fail: record
    whether mount_smbfs accepts them too, then fail with which it is."""
    before = server_mounts(host)
    unmount_all(host)
    oracle = _mount_smbfs_accepts(host, USER, password)
    unmount_all(host)
    # Control, after the oracle so it can't be what opened a session: can
    # mount_smbfs mount the share from this address at all?
    control = _mount_smbfs_accepts(host, USER, PASSWORD)
    unmount_all(host)
    if oracle:
        verdict = ("credential reuse: mount_smbfs accepted the same credentials with "
                   "nothing mounted, so macOS (or the server) didn't check this password; "
                   "not evidence about VizGui")
    elif control:
        verdict = ("VizGui-only: mount_smbfs refused the same credentials and accepted the "
                   "right ones, but VizGui's mount succeeded")
    else:
        verdict = ("inconclusive: mount_smbfs couldn't mount the share from this address "
                   "even with the right password")
    observe(check, outcome="mounted", mounts=sorted(before), mount_smbfs_accepted=oracle,
            mount_smbfs_control=control, verdict=verdict, **facts)
    pytest.fail(verdict)


def test_m6_user_name_without_password_fails_without_a_window(host, replies):
    """M6: no password given for an account that needs one. Records the
    code (expected -128 or 80); must fail within VizGui's timeout. On the
    runner nobody sees a window, so a sign-in window shows up as a timeout."""
    _nothing_mounted_from(host)
    sessions = _statshares()
    start = time.monotonic()
    try:
        macos.mount_share(host, SHARE, user=USER, password=None, timeout=30)
    except (RuntimeError, TimeoutError) as e:
        observe("live: M6 no password", outcome="refused", reply=replies, message=str(e),
                seconds=round(time.monotonic() - start, 1), statshares_before=sessions)
        assert server_mounts(host) == {}
        return
    _accepted_anyway("live: M6 no password", host, None, reply=replies,
                     statshares_before=sessions)


def test_m5_wrong_password(host, replies):
    """M5: expected errno 80 (EAUTH) and VizGui's "refused" message."""
    wrong = "Wx" + secrets.token_urlsafe(18)        # random: says nothing about the real one
    _nothing_mounted_from(host)
    sessions = _statshares()
    try:
        macos.mount_share(host, SHARE, user=USER, password=wrong, timeout=60)
    except RuntimeError as e:
        message = str(e)
        observe("live: M5 wrong password", outcome="refused", reply=replies,
                message=message.replace(wrong, "***"), statshares_before=sessions)
        exposed = leaked(message) or wrong in message
        assert not exposed, "a password in the error message"
        assert USER not in message
        assert "refused the user name or password" in message
        return
    _accepted_anyway("live: M5 wrong password", host, wrong, reply=replies,
                     statshares_before=sessions)
