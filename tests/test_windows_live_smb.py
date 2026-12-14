"""Connect to a disposable SMB share on a GitHub-hosted Windows runner
(experimental).

Runs only with VIZGUI_WINDOWS_LIVE_SMB=1, after .github/windows/smb_server.py
has shared folders from the runner to itself with throwaway accounts and
random passwords, and checked them with PowerShell's New-SmbMapping
(independent of VizGui). Skipped everywhere else.

**Telling a new sign-in from a reused session.** Windows keeps one SMB
session per server name and reuses it; a test that signs in where a session
already exists says nothing about the password. So:

- the runner answers to a few names (127.0.0.1, localhost, its computer
  name, its IPv4 address; the setup checked which sign in, and that Windows
  keeps them apart). Tests take turns with them. Before a test, the name
  must have no connection on this machine and the server no session for
  the test accounts, or the test fails as a *precondition* failure; after
  it, both are cleared again;
- the server's Security log decides what happened: 4624 (network logon) for
  the account during the test, together with a connection to the test's
  own name signed in as that account, is a new sign-in; 4625 a sign-in the
  server refused; neither means no sign-in reached the server (a reused
  session, or a refusal before the network);
- the same log's 4688 events (process creation, with command lines) show
  every process started while VizGui connected, and whether any command line
  carried a password.

No assertion compares against a password: a failing comparison would print
it. Observations go to $VIZGUI_NATIVE_REPORT with every password scrubbed.
"""
import os
import secrets
import sys
import threading
import time

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or os.environ.get("VIZGUI_WINDOWS_LIVE_SMB") != "1",
    reason="disposable Windows SMB server only (VIZGUI_WINDOWS_LIVE_SMB=1)")

from winsmb_ci import (command_lines_recorded, command_lines_with_a_password,  # noqa: E402
                       connected_as, disconnect, guard_hosts, powershell, event_mark, events_since, failure_codes, format_message,
                       leaked, logons, net_use_lines, observe, oracle_connect,
                       processes_started_by, saved_credentials, smb_state)

from vizgui import smb  # noqa: E402
from vizgui.platforms import windows  # noqa: E402

ENV = os.environ.get
NAMES = [h for h in (ENV("VIZGUI_SMB_NAMES") or "").split(",") if h]
IPV6 = [h for h in NAMES if ":" in h]
POOL = [h for h in NAMES if ":" not in h]
ORACLE_HOST = ENV("VIZGUI_SMB_ORACLE_HOST", "127.0.0.1")
USER, USER2 = ENV("VIZGUI_SMB_USER", ""), ENV("VIZGUI_SMB_USER2", "")
PW_FILE, PW2_FILE = ENV("VIZGUI_SMB_PASSWORD_FILE", ""), ENV("VIZGUI_SMB_PASSWORD2_FILE", "")
SHARE, PRIVATE = ENV("VIZGUI_SMB_SHARE", ""), ENV("VIZGUI_SMB_PRIVATE_SHARE", "")
EXTRA = [s for s in (ENV("VIZGUI_SMB_EXTRA_SHARES") or "").split("|") if s]
MARKER, MARKER_TEXT = ENV("VIZGUI_SMB_MARKER", ""), ENV("VIZGUI_SMB_MARKER_TEXT", "")
ALL_SHARES = [s for s in [SHARE, PRIVATE, *EXTRA, "vizgui-ci-missing"] if s]


def _read(path):
    if not path or not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


PASSWORD, PASSWORD2 = _read(PW_FILE), _read(PW2_FILE)
_turns = list(POOL)          # names in the order their next turn comes
_start = {}


def _helper(row):
    """True for the PowerShell processes these tests start themselves."""
    return "vizgui-ps-" in (row["data"].get("CommandLine") or "")


def started_by_vizgui(rows):
    return processes_started_by([r for r in rows if not _helper(r)], os.getpid())


def unc(host, share):
    return rf"\\{smb.unc_host(host)}\{share}"


def close_server_sessions():
    """End the server side's sessions for the CI accounts (this runner's own
    disposable server only), so no earlier sign-in can serve a later test."""
    powershell("""
Get-SmbSession -ErrorAction SilentlyContinue |
    Where-Object { $p.users -contains ($_.ClientUserName -split '\\\\')[-1] } |
    ForEach-Object { Close-SmbSession -SessionId $_.SessionId -Force -ErrorAction SilentlyContinue }
Out-Json $true
""", {"users": [USER, USER2]})


def clear(host):
    disconnect(smb.unc_host(host), ALL_SHARES)
    close_server_sessions()


def quiet(host, limit=30):
    """The machine holds no connection to ``host`` and the server no session
    for the CI accounts; waits up to ``limit`` s. Returns the last state."""
    end = time.monotonic() + limit
    while True:
        state = smb_state(smb.unc_host(host))
        if not (state.get("connections") or state.get("mappings") or state.get("sessions")):
            return None
        if time.monotonic() >= end:
            return state
        time.sleep(2)


def take(host):
    state = quiet(host)
    if state:
        pytest.fail(f"precondition: Windows still holds a connection or session for {host}: "
                    f"{state}")


def read_marker(unc):
    with open(os.path.join(unc, MARKER), encoding="utf-8-sig") as f:
        return f.read().strip()


def wrong_password():
    return "Wx" + secrets.token_urlsafe(18) + "a1"      # random: unrelated to the real one


@pytest.fixture(scope="module", autouse=True)
def details():
    assert POOL and USER and USER2 and PASSWORD and PASSWORD2 and SHARE and PRIVATE, \
        "disposable server details missing"
    _start["mark"] = event_mark()


@pytest.fixture(autouse=True)
def only_the_disposable_server(monkeypatch):
    """VizGui's code can reach only the runner's own names."""
    refused = guard_hosts(monkeypatch, [ORACLE_HOST, *(smb.unc_host(h) for h in NAMES)])
    yield
    assert not refused, f"a test tried to reach {refused}"


@pytest.fixture
def fresh():
    """One of the runner's names, with no connection on this machine and no
    server session for the CI accounts (a precondition failure otherwise).
    Cleared again afterwards; the name's next turn comes after the others'."""
    if not _turns:
        pytest.skip("no name of the runner signs in")
    host = _turns.pop(0)
    _turns.append(host)
    clear(host)
    take(host)
    yield host
    clear(host)


@pytest.fixture
def calls(monkeypatch):
    """(unc, user, code) for every real WNetAddConnection2W call."""
    seen = []
    real = windows._connect

    def spy(unc, user, password):
        code = real(unc, user, password)
        seen.append((unc, user, code))
        return code

    monkeypatch.setattr(windows, "_connect", spy)
    return seen


def codes(calls):
    return [c for _, _, c in calls]


# ---- signing in ---------------------------------------------------------------

def test_w1_a_new_sign_in_mounts_and_reads_files(fresh, calls):
    """W1 (+ W15's Credential Manager part): user name and password, share
    not yet connected: a new sign-in the server records, files readable
    through the UNC path, no process started, no password in any command
    line, nothing saved in Credential Manager."""
    saved_before = saved_credentials(smb.unc_host(fresh))
    mark = event_mark()
    path = windows.mount_share(fresh, SHARE, user=USER, password=PASSWORD, timeout=60)
    rows = events_since(mark)
    ok, bad = logons(rows, USER)
    started = started_by_vizgui(rows)
    in_cmdline = command_lines_with_a_password(rows)
    content = read_marker(path)
    observe("live: W1 new sign-in", host=fresh, unc=path, codes=codes(calls), new_logons=len(ok),
            failed_logons=len(bad), processes_started=started, password_in_command_lines=in_cmdline,
            command_lines_audited=command_lines_recorded(rows), net_use=net_use_lines(smb.unc_host(fresh)),
            connections=smb_state(smb.unc_host(fresh)).get("connections"),
            saved_credentials=saved_credentials(smb.unc_host(fresh)))
    assert path == unc(fresh, SHARE)
    assert content == MARKER_TEXT
    assert codes(calls) == [0]
    # A new sign-in by VizGui's call: the address had no connection before
    # (fixture), the server logged a network logon for this account during
    # the test, and Windows now holds a connection to this address as it.
    assert ok, "the server recorded no network logon for the account during this test"
    assert connected_as(smb.unc_host(fresh), USER), "no connection to this address signed in as the account"
    assert started == [], f"VizGui started processes: {started}"
    assert in_cmdline == 0
    assert saved_credentials(smb.unc_host(fresh)) == saved_before == [], "a Credential Manager entry"


def test_w2_an_existing_connection_is_reused_without_signing_in_again(fresh, calls):
    """W2: the share is already connected (here by PowerShell, as File
    Explorer would): VizGui uses it, makes no call and no new sign-in."""
    assert oracle_connect(smb.unc_host(fresh), SHARE, USER, PW_FILE).strip() == MARKER_TEXT
    mark = event_mark()
    path = windows.mount_share(fresh, SHARE, user=USER, password=PASSWORD, timeout=60)
    again = windows.mount_share(fresh, SHARE, user=USER, password=PASSWORD, timeout=60)
    rows = events_since(mark)
    ok, bad = logons(rows, USER)
    observe("live: W2 reuse", host=fresh, codes=codes(calls), new_logons=len(ok),
            failed_logons=len(bad))
    assert path == again == unc(fresh, SHARE)
    assert calls == [] and not ok and not bad


def test_w3_another_accounts_connection_gives_1219_and_is_left_alone(fresh, calls):
    """W3: Windows is connected to the server as another account; VizGui
    gets 1219 for a share that account can't open, says so, and doesn't
    disconnect it."""
    assert oracle_connect(smb.unc_host(fresh), SHARE, USER2, PW2_FILE).strip() == MARKER_TEXT
    with pytest.raises(RuntimeError) as err:
        windows.mount_share(fresh, PRIVATE, user=USER, password=PASSWORD, timeout=60)
    after = smb_state(smb.unc_host(fresh))
    kept = [m for m in after.get("mappings") or [] if m.get("remote", "").endswith("\\" + SHARE)]
    observe("live: W3 credential conflict", host=fresh, codes=codes(calls), message=str(err.value),
            other_connection_kept=bool(kept), connections=after.get("connections"))
    assert codes(calls) == [windows.ERROR_SESSION_CREDENTIAL_CONFLICT]
    assert str(err.value) == windows.CREDENTIAL_CONFLICT
    assert kept, "the other account's connection is gone"


def test_another_accounts_session_reaches_a_share_it_can_open(fresh, calls):
    """Observation for W2/W3: with Windows connected as another account,
    VizGui's 'already connected?' check succeeds for any share that account
    can read, so VizGui uses it under that account (by design: an existing
    usable connection is reused as it is)."""
    if not EXTRA:
        pytest.skip("no second shared share")
    assert oracle_connect(smb.unc_host(fresh), SHARE, USER2, PW2_FILE).strip() == MARKER_TEXT
    path = windows.mount_share(fresh, EXTRA[0], user=USER, password=PASSWORD, timeout=60)
    observe("live: other account's session", host=fresh, codes=codes(calls), unc=path,
            connections=smb_state(smb.unc_host(fresh)).get("connections"))
    assert calls == [], "VizGui signed in although the folder was reachable"


def test_w6_wrong_password_is_refused_by_the_server(fresh, calls):
    """W6: a wrong password on a server with no session: the server itself
    refuses it (4625), and VizGui says so without the password or user."""
    wrong = wrong_password()
    mark = event_mark()
    try:
        windows.mount_share(fresh, SHARE, user=USER, password=wrong, timeout=60)
        message = None
    except RuntimeError as e:
        message = str(e)
    rows = events_since(mark)
    ok, bad = logons(rows, USER)
    verdict = ("refused by the server" if message and bad else
               "refused without a sign-in reaching the server" if message else
               "accepted: the server signed the account in" if ok else
               "accepted without a new sign-in: a reused session")
    observe("live: W6 wrong password", host=fresh, codes=codes(calls),
            message=(message or "").replace(wrong, "***"), new_logons=len(ok),
            failed_logons=len(bad), status=failure_codes(bad), verdict=verdict)
    assert message is not None, verdict
    assert not leaked(message) and wrong not in message and USER not in message
    assert codes(calls) in ([1326], [86])           # ERROR_LOGON_FAILURE / ERROR_INVALID_PASSWORD
    assert message == windows._WNET_ERRORS[codes(calls)[0]]
    assert bad, verdict


def test_wrong_password_while_already_signed_in(fresh, calls):
    """Observation (session reuse): VizGui is signed in on this server; a
    second share with a wrong password. Records what VizGui and Windows
    itself do: whether the wrong password is checked at all."""
    windows.mount_share(fresh, SHARE, user=USER, password=PASSWORD, timeout=60)
    wrong = wrong_password()
    mark = event_mark()
    try:
        windows.mount_share(fresh, PRIVATE, user=USER, password=wrong, timeout=60)
        vizgui = "mounted"
    except RuntimeError as e:
        vizgui = str(e).replace(wrong, "***")
    direct = windows._connect(unc(fresh, PRIVATE), USER, wrong)
    rows = events_since(mark)
    ok, bad = logons(rows, USER)
    observe("live: wrong password with a session", host=fresh, vizgui=vizgui,
            vizgui_codes=codes(calls)[1:], windows_direct_code=direct,
            windows_text=format_message(direct) if direct else "", new_logons=len(ok),
            failed_logons=len(bad), status=failure_codes(bad))
    assert not leaked(vizgui) and wrong not in vizgui


def test_w10a_user_name_without_password_is_refused_before_the_network(calls):
    mark = event_mark()
    with pytest.raises(smb.SmbInputError) as err:
        windows.mount_share(ORACLE_HOST, SHARE, user=USER, password=None, timeout=30)
    ok, bad = logons(events_since(mark), USER)
    observe("live: W10a no password", message=str(err.value), codes=codes(calls),
            new_logons=len(ok), failed_logons=len(bad))
    assert str(err.value) == windows.NEEDS_PASSWORD
    assert calls == [] and not ok and not bad


def test_no_user_name_windows_uses_the_signed_in_account(fresh, calls):
    """W9a/W10 on the runner: no user name and no password make Windows sign
    in as the account VizGui runs under (here the runner's administrator,
    who isn't allowed on the share). Records who the server saw."""
    mark = event_mark()
    start = time.monotonic()
    try:
        windows.mount_share(fresh, PRIVATE, timeout=60)
        message = "mounted"
    except RuntimeError as e:
        message = str(e)
    rows = events_since(mark)
    seen = sorted({(r["data"].get("TargetUserName"), r["id"]) for r in rows
                   if r["id"] in (4624, 4625) and r["data"].get("LogonType") == "3"})
    observe("live: no credentials", host=fresh, codes=codes(calls), message=message,
            seconds=round(time.monotonic() - start, 1), signed_in_as=seen,
            runner_user=os.environ.get("USERNAME"))
    # Seen on both runners: Windows connects as the runner's account (code 0)
    # but the share won't let it read, which VizGui reports as such.
    assert len(calls) == 1
    if codes(calls) == [0]:
        assert message in ("mounted", "Connected, but the share's folder isn't accessible")
    else:
        assert codes(calls)[0] in windows._WNET_ERRORS and message == windows._WNET_ERRORS[codes(calls)[0]]


def test_w5_guest(fresh, calls):
    """W5 as far as the runner allows: the server has no guest access (the
    Guest account is off), so this records what Windows returns, not a
    guest mount."""
    try:
        windows.mount_share(fresh, SHARE, guest=True, timeout=60)
        message = "mounted"
    except RuntimeError as e:
        message = str(e)
    code = codes(calls)[0] if calls else None
    observe("live: W5 guest", host=fresh, code=code, message=message,
            windows_text=format_message(code) if code else "")
    assert code in windows._WNET_ERRORS, f"unmapped code {code}"


@pytest.mark.parametrize("share", EXTRA or ["(none set up)"])
def test_w7_w8_non_ascii_account_password_and_share(fresh, calls, share):
    """W7 + W8: a non-ASCII account name, a password starting with '/' with
    Cyrillic letters and '*', and share names with a space or Cyrillic."""
    if not EXTRA:
        pytest.skip("the setup couldn't create the extra shares")
    mark = event_mark()
    path = windows.mount_share(fresh, share, user=USER2, password=PASSWORD2, timeout=60)
    rows = events_since(mark)
    ok, bad = logons(rows, USER2)
    content = read_marker(path)
    observe("live: W7/W8 names", host=fresh, share=share, unc=path, codes=codes(calls),
            new_logons=len(ok), failed_logons=len(bad))
    assert codes(calls) == [0] and content == MARKER_TEXT
    assert ok, "the server recorded no network logon for the non-ASCII account"
    assert connected_as(smb.unc_host(fresh), USER2), "no connection to this address signed in as the account"


def test_unknown_share_is_reported_as_missing(fresh, calls):
    with pytest.raises(RuntimeError) as err:
        windows.mount_share(fresh, "vizgui-ci-missing", user=USER, password=PASSWORD, timeout=60)
    observe("live: unknown share", host=fresh, codes=codes(calls), message=str(err.value))
    assert str(err.value) == windows._WNET_ERRORS[67]       # "The server or share wasn't found"


def test_w13_ipv6_loopback(calls):
    if not IPV6:
        pytest.skip("::1 didn't sign in on this runner (see the setup's names)")
    host = IPV6[0]
    clear(host)
    take(host)
    try:
        got = windows.mount_share(host, SHARE, user=USER, password=PASSWORD, timeout=60)
        message = "mounted"
    except RuntimeError as e:
        got, message = None, str(e)
    observe("live: W13 IPv6", host=host, unc=unc(host, SHARE), codes=codes(calls),
            message=message)
    try:
        assert got == unc(host, SHARE) and read_marker(got) == MARKER_TEXT
    finally:
        clear(host)


# ---- timing -------------------------------------------------------------------

def _wait_idle(limit):
    start = time.monotonic()
    while time.monotonic() - start < limit:
        with smb._attempts_lock:
            if not smb._attempts:
                return round(time.monotonic() - start, 2)
        time.sleep(0.05)
    return None


def test_w11a_a_connection_windows_finishes_after_vizgui_gave_up_is_reused(fresh, calls):
    """W11a: VizGui stops waiting before Windows has connected. The call
    carries on and connects; the next attempt finds it and makes no call."""
    try:
        windows.mount_share(fresh, SHARE, user=USER, password=PASSWORD, timeout=0.001)
        pytest.skip("Windows connected within VizGui's 1 ms deadline")
    except TimeoutError:
        pass
    ended = _wait_idle(120)
    path = unc(fresh, SHARE)
    connected = os.path.isdir(path)
    before = len(calls)
    again = windows.mount_share(fresh, SHARE, user=USER, password=PASSWORD, timeout=60)
    observe("live: W11a late connection", host=fresh, windows_code=codes(calls)[:1],
            call_ended_after_s=ended, connected_after=connected,
            new_calls_on_retry=len(calls) - before)
    assert ended is not None and codes(calls)[:1] == [0]
    assert connected and again == path and len(calls) == before
    assert connected_as(smb.unc_host(fresh), USER)


def test_two_callers_for_one_share_make_one_call(fresh, calls):
    results, lock = [], threading.Lock()

    def go():
        try:
            r = windows.mount_share(fresh, SHARE, user=USER, password=PASSWORD, timeout=60)
        except Exception as e:                   # noqa: BLE001 - asserted below
            r = f"{type(e).__name__}: {e}"
        with lock:
            results.append(r)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(90)
    observe("live: concurrent", host=fresh, calls=len(calls), results=results)
    assert results == [unc(fresh, SHARE)] * 2
    assert len(calls) == 1


# ---- over the whole run ---------------------------------------------------------

def test_zz_no_command_line_carried_a_password():
    """Every process created while these tests ran, PowerShell's
    New-SmbMapping checks included: none had a password in its command line."""
    rows = events_since(_start["mark"], ids=(4624, 4625, 4688))
    audited = command_lines_recorded(rows)
    count = command_lines_with_a_password(rows)
    signins = {}
    for r in rows:
        if r["id"] in (4624, 4625):
            key = f"{r['id']} {r['data'].get('TargetUserName')} type {r['data'].get('LogonType')}"
            signins[key] = signins.get(key, 0) + 1
    observe("live: command lines", processes=sum(r["id"] == 4688 for r in rows),
            command_lines_audited=audited, with_a_password=count, signins=signins)
    if not audited:
        pytest.fail("process command lines weren't recorded, so this can't be checked")
    assert count == 0
