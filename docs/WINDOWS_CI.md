# Windows native checks (GitHub-hosted runners)

`.github/workflows/windows-native.yml` runs VizGui's Windows SMB code on real
Windows, on GitHub's Windows Server 2022 and Windows Server 2025 runners
(x64), with Python 3.12. It's a substitute for some of the Windows checks in
[SMB_NATIVE_VALIDATION.md](SMB_NATIVE_VALIDATION.md), not for all of them.
It follows the macOS workflow ([MACOS_CI.md](MACOS_CI.md)): required native
checks, required unit tests, an experimental disposable server and an
informational full suite.

## Running it

Actions → **Windows native checks** → **Run workflow**. It only starts by
hand.

- **Side effects:** none outside the runner. The token is read-only, and
  the workflow uses no secrets, artifacts or caches. Results go to each
  job's summary and log.
- **Default branch:** GitHub only offers a manually started workflow once
  the file is on the default branch.
- **Cost:** free for a public repository. Each job should take about 15–30
  minutes; every step has a time limit, and the job 60 minutes.

## Kinds of evidence

| Kind | Means | Where |
|---|---|---|
| **Windows run** | VizGui's code ran on real Windows and Windows answered | Native and live steps |
| **Server's log** | What the runner's SMB server and process table recorded (Security log 4624, 4625, 4688) | Live step |
| **SDK header** | Checked against the runner's Windows SDK headers (`winnetwk.h`, `winerror.h`) | Native step |
| **Mocked** | VizGui's logic against fakes: what VizGui *sends*, not what Windows does | The unit tests, on Linux CI and here |
| **Needs a Windows 11 PC** | Not covered by any of the above | "What still needs a Windows 11 PC", below |

| Step | Kind | Must pass? | A failure means |
|---|---|---|---|
| Native Windows checks (`tests/test_windows_native.py`) | Windows run, SDK header | Yes | Windows behaves differently from what VizGui expects |
| SMB and platform tests | Mocked | Yes | A Windows difference in Python or filesystem behaviour, or a test assumption |
| Disposable SMB server (`tests/test_windows_live_smb.py`) | Windows run, server's log | No, experimental | See "The disposable SMB server" |
| Full test suite | Mostly mocked | No, informational | Sorted into "probably a Linux/POSIX-only test assumption" and "needs a look" |

Each job's summary has: a pass/fail table per step; one line on the
disposable server's outcome; failures and skips per step; the Windows error
codes and connection behaviour observed (with Windows' own text for each
code); every observation; and what still needs a Windows 11 PC.

## Native step: what it verifies

No SMB server is involved.

| Check | Kind | How |
|---|---|---|
| Binding | Windows run | `mpr.dll`'s `WNetAddConnection2W` loads with VizGui's `ctypes` signature |
| `NETRESOURCEW` | SDK header, Windows run | Field names and types match `winnetwk.h` in order; size and the `lpRemoteName` offset match the runner's pointer size |
| Flags and call | SDK header | `RESOURCETYPE_DISK`, `CONNECT_TEMPORARY`; the call takes 4 parameters |
| Error codes | SDK header, Windows run | Every code VizGui maps is the `winerror.h` error its comment names, and Windows has text for each (recorded) |
| Password buffer | Windows run | `wchar_t` is 2 bytes; a password with a character outside the BMP is passed whole, and the buffer is sized in UTF-16 units and wiped after the call. (On Linux `wchar_t` is 4 bytes, so the unit test can't show this) |
| Unresolvable name | Windows run | The real call for `vizgui-ci-missing.invalid` returns a code VizGui maps; code, message and time recorded |
| IPv6 (W13) | Windows run | Windows resolves VizGui's `ipv6-literal.net` names for `fd00::1`, `2001:db8::5` and `::1` to those addresses |
| Unreachable server (W11, W12) | Windows run | Against 192.0.2.1 (documentation-only; nothing answers): VizGui stops at its 3 s deadline; a retry says "still running"; the call ends on its own later (time and code recorded) |
| Eight-attempt cap (W11b) | Windows run | Eight calls to unreachable shares run, a ninth says "Too many network shares…", and the threads end when Windows ends the calls |
| Exit while stuck (W14) | Windows run | A process that gave up on an unreachable share exits at once |
| Hardware encoder | Windows run | With the ffmpeg the installer bundles (fetched by the workflow, checksum pinned in `windows.yml`): it lists NVENC, Quick Sync and AMF, the runner has no GPU, and VizGui must not pick an encoder that can't encode there (libx264 instead). Recorded: what ffmpeg lists and what VizGui chose |

If 192.0.2.x doesn't hang on a runner (refused or routed instead), the
timing checks are skipped and say so; they aren't counted as passes.

## The disposable SMB server (experimental)

`.github/windows/smb_server.py start` shares folders from the runner to
itself with Windows' own SMB server. Stages, each recorded:

1. **preflight:** GitHub Actions on Windows as an administrator; the Server
   service (LanmanServer) running and 127.0.0.1:445 answering.
2. **firewall:** an inbound block rule for TCP 139/445 and UDP 137/138 from
   every address, with every firewall profile on. Windows Firewall doesn't
   filter loopback, so the runner reaches its own shares and nothing else
   does. If the rule isn't in force, the server isn't used.
3. **auditing:** Security log auditing of logons (success and failure) and of
   process creation with command lines.
4. **accounts:** `vizsmbci`, and `vizci-josé` (a non-ASCII name), each with a
   random password. The second password starts with `/` and has Cyrillic
   letters and `*`.
5. **shares:** `vizgui-media`, `VizGui Media CI` and `Видео CI` for both
   accounts, and `vizgui-private` for `vizsmbci` only, each with a marker
   file.
6. **check:** PowerShell's `New-SmbMapping`, which doesn't go through VizGui,
   connects as each account and reads the marker. Only then is the server
   used for VizGui's tests.
7. **addresses:** which of the runner's own names sign in: 127.0.0.1,
   `localhost`, its computer name, its IPv4 address and `::1`. (127.0.0.2
   and up don't: port 445 answers, but Windows' SMB client won't connect;
   seen in the second run.) Then whether Windows really treats two of them
   as separate servers, an assumption the live tests depend on, checked here
   with PowerShell alone: one account signs in on the first name, the other
   on the second, and each must keep its own sign-in (no 1219). If fewer
   than two names sign in, or they aren't kept apart, it's an environment
   limitation and VizGui's live tests don't run.

Three outcomes, kept apart in the summary:

- **Environment limitation:** a stage failed. The summary names it; VizGui's
  live tests don't run. Neither a pass nor a VizGui failure.
- **Ran:** the live tests ran against the checked server.
- **Precondition failure:** a test found Windows still connected to its
  name, or the server still holding a session for a test account. It says
  nothing about VizGui either way.

### New sign-ins versus reused sessions

Windows keeps one SMB session per server name and reuses it. A sign-in test
on a server Windows is already connected to can pass with a wrong password.
So:

- **Nothing held before a test.** The runner has only a few names, so
  tests take turns with them. Before each test, this machine's connections
  to the name are removed and the server's sessions for the test accounts
  closed (it's the runner's own disposable server), and the test checks
  that neither remains: a precondition failure otherwise. After it, both
  are cleared again.
- **The server's log, tied to the test.** A 4624 counts only if it names
  the test's account, is a network logon (type 3) and was logged between the
  test's start and its check. Even then it isn't taken alone as proof of a
  new session from VizGui: the test also requires that Windows now holds a
  connection to that test's own address, signed in as that account
  (`Get-SmbConnection`), where it held none before. 4625 is a sign-in the
  server refused, with its NTSTATUS; neither event means no sign-in reached
  the server.
- **Reuse is tested on purpose, separately.** W2 connects first with
  PowerShell, and "wrong password while already signed in" records what
  VizGui and the raw `WNetAddConnection2W` call do then, and whether the server
  saw a sign-in at all.

### Safety

- Synthetic accounts and random per-run passwords. No real server,
  credentials, NAS or TV is involved.
- **Only intended hosts.** Both test files put a guard in front of VizGui's
  connection code (the "already connected?" check and `WNetAddConnection2W`)
  that refuses any host not on the test's list and fails the test. The native
  checks may reach only 192.0.2.1-3 (documentation-only addresses, RFC 5737)
  and `vizgui-ci-missing.invalid` (never resolves, RFC 2606); the live checks
  only the runner's own names (127.0.0.1, `localhost`, its computer name,
  its IPv4 address, `::1`). The exit check's child process
  uses 192.0.2.3, hard-coded. The runner is in GitHub's network and can't
  reach a home LAN in any case.
- Failure tracebacks in the native and live steps are short (`--tb=short`),
  so pytest never prints function arguments, which could include a password.
- Passwords live only in files under `$RUNNER_TEMP\vizgui-smb\secrets`.
  PowerShell reads them from there; no command line carries one, and the live
  tests check that against every process-creation event. They're masked in
  the log with `::add-mask::`, and the summary replaces them with `***`.
- `stop` runs even after a failure or cancellation. It undoes, each step on
  its own, what `start` recorded:
  - connections to every address;
  - the server's sessions for the CI accounts;
  - shares, folders and accounts;
  - the firewall rule and any profile it turned on;
  - the audit policy and the command-line auditing registry value.
- Nothing persists: VizGui connects with `CONNECT_TEMPORARY`, and the
  runner is discarded after the job.

### Live checks

| Check | What it covers | Judged by |
|---|---|---|
| W1 (+ W15 in part) | New sign-in with user name and password; files read through `\\host\share`; no process started; no password in any command line; nothing saved in Credential Manager | Code 0, marker, 4624 + connection as the account, 4688, `cmdkey /list` |
| W2 | An existing connection (made by PowerShell) is reused: no call, no sign-in | No call, no 4624/4625 |
| W3 | Connected as another account: 1219, VizGui's message, the other connection left alone | Code 1219, `Get-SmbMapping` |
| Other account's session | With Windows connected as another account, VizGui's "already connected?" check succeeds for any share that account can read, and VizGui uses it as it is | No call (recorded) |
| W6 | Wrong password with no connection or session held: refused by the server, message without the password or user name | Code 1326 or 86, 4625 |
| Wrong password, signed in | Observation: what VizGui and the raw call do with a wrong password when already signed in | Codes, 4624/4625 (recorded) |
| W10a | User name without a password: refused before any network call | No call, no 4624/4625 |
| No user name | Windows signs in as the account VizGui runs under; recorded which account the server saw | 4624/4625 (recorded) |
| W5 | Guest: what Windows returns (the runner's server has no guest access) | Code (recorded, must be mapped) |
| W7, W8 | Non-ASCII account name; password with `/`, Cyrillic and `*`; share names with a space and Cyrillic | Code 0, marker, 4624 + connection as that account |
| Unknown share | "The server or share wasn't found" (error 67) | Message |
| W13 | IPv6 loopback (`::1`) | Code 0, marker |
| W11a | VizGui stops waiting after 1 ms; Windows connects anyway; the next attempt reuses it without a call | Code 0 late, no new call |
| Concurrent | Two callers, one share: one call, both get the path | One call |
| Command lines | No process created during the live step had a password in its command line | 4688 |

## Results of the fifth run (first fully green)

Run [49159555673](https://github.com/jm12460/VizGui/actions/runs/49159555673)
(commit `6e18cd5`) on Windows Server 2022 (build 20348) and Windows Server
2025 (build 26100), x64, Python 3.12:

| Step | 2022 | 2025 |
|---|---|---|
| Native checks | 12 passed | 12 passed |
| SMB and platform tests | 247 passed, 19 skipped (Linux/macOS-only) | the same |
| Disposable SMB server (experimental) | 16 passed | 15 passed, 1 skipped |
| Full suite (informational) | 1151 passed, 123 failed, 103 skipped | the same |

- **The 2025 skip** is W11a: Windows had already connected when VizGui's
  1 ms deadline passed, so the check couldn't happen and said so. It passed
  on 2022 in this run and on both runners in the third and fourth.
- **Setup:** every name of the runner signed in (127.0.0.1, `localhost`,
  the computer name, two IPv4 addresses, `::1`), and Windows kept two of
  them apart.
- **Confirmed by the server's Security log**, on both runners: W1 one
  network logon for `vizsmbci`; W7/W8 one for `vizci-josé` per share; W6 one
  refusal, `0xc000006a` (wrong password); W2 no logon at all. Over the whole
  live step: 7 sign-ins as `vizsmbci`, 4 as `vizci-josé`, 1 refused wrong
  password, 1 refused guest.
- **No password in any command line:** 305 processes on 2022, 308 on 2025.
- **Still open, outside the SMB work:** the full suite's failures on
  Windows; investigated since, see "Known findings".

## What still needs a Windows 11 PC

- **Windows 11 24H2 as the client.** The runners are Windows Server, whose
  guest and SMB signing defaults differ (W5).
- **A real NAS** (Synology, Samba) and its own logs, rather than Windows'
  SMB server serving itself over loopback.
- **File Explorer** holding the connection (W2, W3), rather than PowerShell.
- **A domain account** (W4) and the saved-login mode with Credential Manager
  (W9, W9a, W10).
- **Real network timing:** a server that answers just after VizGui's timeout
  over a network, and one that hangs after connecting (W11a over a network,
  W11c).
- **The rest:** signing out and back in (W15), the phone remote's address
  on a real LAN (W16), and the desktop app staying responsive.

## Known findings

- **Error 67 isn't only "no such share" (fixed).** In the first run, both
  Windows Server 2022 and 2025 returned 67 (`ERROR_BAD_NET_NAME`) for a
  server name that doesn't resolve (at once) and for a server that never
  answers (after about 21 s). VizGui said "The server has no share by that
  name", which was wrong for a missing server; it now says "The server or
  share wasn't found". Whether Windows 11 returns 53 instead is still to
  be seen on a PC.
- **`linux.py` and `macos.py` didn't import on Windows (fixed).** `pty`
  needs `termios`, which Windows Python lacks; only the cross-platform
  tests were affected, not the app.
- **127.0.0.2 and up aren't usable SMB servers** (second run, both runners).
  Port 445 answers there, but `New-SmbMapping` fails ("network location
  cannot be reached" on 2025, "network path was not found" on 2022). The
  setup now uses the runner's other names instead.
- **A unit test looked up a host called `nas` on Windows (fixed).**
  `test_native_waits_do_not_block_shutdown` let its fake call end after
  its fake `isdir` was gone, so the worker's real folder check looked `nas`
  up on the network and kept the share claimed; two later tests failed.
- **Config file permissions:** `config.save_config` sets mode 600, which
  means nothing on Windows; there the profile folder's permissions protect
  the saved passwords. The unit test only checks the mode where modes exist.
- **GitHub masks text that merely looks like a password.** Lines such as
  `password=SECRET,` in test source and `-Password (Read-Secret ...)` in a
  PowerShell error showed as `***` in the log, before any password existed.
  That's GitHub's pattern masking, not a leak; the setup no longer passes on
  PowerShell's echo of the source line.
- **Third run: what Windows did on both runners** (live checks, against the
  runner's own server):
  - every name of the runner signed in (127.0.0.1, `localhost`, the computer
    name, two IPv4 addresses, `::1`), and Windows kept two of them apart;
  - W1, W7/W8 (non-ASCII account, `/`, Cyrillic and `*` in the password,
    space and Cyrillic in share names) and W13 (`::1`) connected (code 0)
    and read the marker; `net use` lists the W1 connection with no drive
    letter, and nothing was saved in Credential Manager;
  - W2 reused an existing connection without a call; W3 got 1219 and left
    the other account's connection alone; W11a's connection, finished after
    VizGui gave up, was reused without a new call; two callers made one call;
  - wrong password with no session: 1326, and on 2025 the server's 4625
    showed `0xc000006a` (wrong password);
  - wrong password for the same account while it's already connected: 1219
    from the raw call (Windows doesn't sign in again with it), while VizGui's
    own call isn't made at all because the folder is already reachable (by
    design: an existing connection is reused as it is);
  - no user name: Windows connects as the runner's own account (code 0), and
    the share then refuses to list the folder; VizGui says "Connected, but
    the share's folder isn't accessible";
  - guest: 1331 ("The account is disabled"), from the runner's disabled
    Guest account;
  - no process created during the live step had a password in its command
    line (267 on 2022, 291 on 2025).
- **The Security log lags behind, at both ends of a test.** In the third
  run checks read it before Windows had written the sign-in events, so W1
  and W7 reported "no network logon" although they had connected. In the
  fourth, events from just *before* a test landed inside its window: W2
  counted PowerShell's own sign-in as VizGui's, and W1 on 2025 counted the
  test's own `cmdkey` as a process VizGui started. Both the start mark and
  the end of each window are now a marker process's own 4688 event, waited
  for; events are written in order, so each window holds exactly what
  happened in between.
- **Fourth run, from the server's log:** W1 one network logon for
  `vizsmbci`, W7/W8 one for `vizci-josé` per share, W6 one refusal with
  `0xc000006a` (wrong password), on both runners. Over the whole live step:
  7 sign-ins as `vizsmbci`, 4 as `vizci-josé`, 1 refused wrong password,
  1 refused guest. "No user name" produced no logon event at all: on its
  own machine, Windows used the runner account's existing logon.
- **Full suite on Windows (investigated 2026-12-13).** The second run had 143
  failures; with the unit-test fixes, the fifth had 123, the same on both
  runners. Two were real bugs, now fixed:
  - **The encrypted link's key (61 failures):** `securelink._write_private`
    called `os.fchmod`, which Windows Python lacks before 3.13, so a Windows
    server never created its certificate. Fixed in 0.7.0, with the key given
    its own protected ACL (this user, SYSTEM, Administrators); the 53
    encrypted-link tests that couldn't even start now pass on Windows.
  - **VLC's playing file (1):** VLC's `file:///D:/...` was read back as
    `/D:/...`, so VizGui lost track of the file. Fixed in 0.7.0.

  The seventh run had 64, and with two VLC tests fixed to expect Windows
  paths, 62 remain, none a known VizGui bug on Windows:
  - 28 test Linux-only features: the install script, the systemd service,
    local source administration, MPRIS and the server handoff. One real gap
    shows here: on a Windows-hosted server, Setup can't fetch the admin code
    (it goes through the Linux-only local socket). And Windows reports a busy
    port as `PermissionError` (10013), which the Linux-only handoff wait
    doesn't treat as busy.
  - 24 tests write POSIX paths (`/m/a.mkv`, `"TV/Arc Show"`, `/` in an
    expected path); VizGui normalises real paths, so this is the tests.
  - 6 check POSIX file modes (0600), which Windows doesn't have; the profile
    folder's permissions protect those files there.
  - 4 window-size checks give larger sizes under Windows' offscreen Qt: to
    check on a real Windows screen.

## Known limits of this setup

- **Guest:** the runner's server doesn't allow guests, so W5 records the
  code Windows returns for a guest sign-in to it, not a guest mount.
  Allowing guests would mean changing the runner's security policy (the
  Guest account, and "deny access from the network").
- **A password of exactly `*`:** Windows' default password rules refuse it,
  so W8 uses a password that starts with `/` and contains `*` instead.
- **The macOS NetFS findings don't carry over.** Windows has no NoUI
  option and no helper process; its risks are sessions shared per server and
  calls that can't be cancelled, which is what the checks above aim at.
