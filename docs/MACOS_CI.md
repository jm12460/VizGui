# macOS native checks (GitHub-hosted runners)

`.github/workflows/macos-native.yml` runs VizGui's macOS SMB code on real
macOS, on GitHub's macOS 15 and macOS 26 runners (Apple Silicon), with
Python 3.12. It's a substitute for some of the hardware checks in
[SMB_NATIVE_VALIDATION.md](SMB_NATIVE_VALIDATION.md), not for all of them.

## Running it

Actions → **macOS native checks** → **Run workflow**. It only starts by hand.

- **Side effects:** none outside the runner. The token is read-only, and
  the workflow uses no secrets, artifacts or caches. Results go to each
  job's summary and log.
- **Default branch:** GitHub only offers a manually started workflow once
  the file is on the default branch. After that, the Run workflow menu can
  run it from any branch.
- **Cost:** free for a public repository. Each job takes about 10–20
  minutes; every step has a time limit.

## Kinds of evidence

Every result below is one of these. They aren't interchangeable:

| Kind | Means | Where |
|---|---|---|
| **macOS run** | VizGui's code ran on real macOS and macOS answered | This workflow's native and live steps |
| **SDK header** | Checked against the runner's own Xcode SDK headers | This workflow's native step |
| **Mocked** | VizGui's logic against fakes. Shows what VizGui *sends* and how it reads answers, not what macOS does | The existing unit tests, on Linux CI and here |
| **Needs a real Mac** | Not covered by any of the above | "What still needs a real Mac", below |

The workflow's steps, in order:

| Step | Kind | Must pass? | A failure means |
|---|---|---|---|
| Native macOS checks (`tests/test_macos_native.py`) | macOS run, SDK header | Yes | macOS behaves differently from what VizGui expects |
| SMB and platform tests | Mocked | Yes | A macOS difference in Python or filesystem behaviour, or a test assumption |
| Disposable SMB server (`tests/test_macos_live_smb.py`) | macOS run, against the runner's own file sharing | No, experimental | See "The disposable SMB server" below |
| Full test suite | Mostly mocked | No, informational | Sorted into "probably a Linux-only test assumption" and "needs a look" |

The full-suite sorting is a heuristic. It looks at the test file name
(installer, systemd service, Flatpak and similar) and at Linux-only tools and
paths in the failure text (gvfs, `/run/user`, `systemctl`, `XDG_`, and so
on). It's a reading aid, not a verdict.

Each job's summary has three parts:

- a pass/fail table per step;
- one line on the disposable server's outcome;
- an "observations" table of what macOS actually returned: result codes,
  timings, the processes NetFS started, `mount` lines.

## Native step: what it verifies

| Check | Kind | How |
|---|---|---|
| Frameworks and symbols | macOS run | The helper's own `ctypes` bindings load CoreFoundation and NetFS. Every function and data symbol it uses resolves |
| M14 option keys | SDK header | `kNAUIOptionKey`="UIOption", `kNAUIOptionNoUI`="NoUI", `kNetFSUseGuestKey`="Guest" in `NetFS.h`, and the helper uses those literals |
| Call signature | SDK header | `NetFSMountURLSync` takes 7 parameters |
| "No shares" codes | SDK header | Both are mapped: -5998 (`ENETFSNOSHARESAVAIL`, defined in `NetFS.h`) and -6003 (`kNetAuthErrorNoSharesAvailable`, listed in `NetFS.h`'s error comment) |
| Other result codes | SDK header, macOS run | `userCanceledErr` = -128 from the SDK. The errno values VizGui maps (80, 13, 1, 2, 60, 61, 64, 65, 17) checked against this system |
| CoreFoundation | macOS run | Round trip through the helper's bindings: CFString, type IDs, a dictionary with the CF callbacks. `CFURLCreateWithString` accepts every URL shape VizGui builds (IPv6, Unicode, `#%?`, domain;user) |
| Helper launch | macOS run | The real helper starts as `python -I -S` from a virtual environment, reaches NetFS and answers with a code. Tested against a closed port; it doesn't hang and doesn't echo the password |
| Deadline and reaping (M8, M8b, M10) | macOS run | Against a local listener that accepts and never answers: VizGui stops at its deadline, kills the helper and keeps the share claimed until it's reaped. Records how long the kill takes and any process NetFS starts |
| Helper cap (M8c) | macOS run | Eight silent shares, then a ninth, with real processes: never more than 8 helpers, and the ninth is refused |
| Password exposure | macOS run | `ps` sampling during helper runs: the synthetic password never appears in a command line or a helper's environment. Sampling, not exhaustive; a real Mac can use `eslogger` |
| `mount` output | macOS run | `find_mount` runs against this system's real `mount` output |

**Silent-listener checks:** these need NetFS to honour a port in the URL
(`smb://127.0.0.1:PORT/…`). If it doesn't, the test records that and skips
instead of failing.

## The disposable SMB server (experimental)

`.github/macos/smb-server.sh` turns on macOS's own file sharing on the
runner. Why not Samba from Homebrew: another project mounted shares from macOS
file sharing on a GitHub macOS runner in CI, using a dedicated account,
while Homebrew's Samba gave files the macOS client created mode 000.

The script:

- creates a throwaway account for this run, with a random password, and
  enables SMB logins for it;
- shares three folders, each holding one marker file. Their names are
  `vizgui-media`, one with a space, and one with Cyrillic letters;
- starts `com.apple.smbd`;
- checks the share with `mount_smbfs`, independently of VizGui.

### Three possible outcomes

The summary keeps these apart:

1. **Environment limitation.** File sharing couldn't be set up on this
   runner. The script records the stage that failed (firewall, account,
   sharing, smbd, or the `mount_smbfs` check) and cleans up. The live tests
   don't run. This is neither a pass nor a VizGui failure.
2. **Ran.** VizGui's live tests ran against the share. A failure is
   experimental: it's not a confirmed defect until reproduced on a real Mac
   against a NAS.
3. **Needs a look.** `mount_smbfs` could use the share but VizGui couldn't,
   even with AllowLoopback (next section).

### AllowLoopback: needed for a share on the same Mac?

NetFS has an open option `kNetFSAllowLoopbackKey` ("AllowLoopback").
`NetFS.h` documents it only as "Allow a loopback mount". It doesn't say what
happens without it. It's an open (session) option, not a mount option.
Because the test share is served by the runner itself, NetFS may refuse it
without this key. `mount_smbfs` doesn't go through NetFS, which is why the
server check uses it.

**The production helper doesn't set it, and this change doesn't change that.**
The live tests:

1. try VizGui's own helper first, on the runner's address and then on
   127.0.0.1;
2. only if both fail, retry with `tests/netfs_loopback_helper.py`, a
   test-only wrapper. It runs the production helper's code unchanged, but
   adds `AllowLoopback=true` to the options dictionary;
3. record which helper worked. The summary says when the checks ran with
   the test-only option.

**Consequences of setting it in production:**

- It would only matter for a share hosted on the same Mac VizGui runs on.
  Such folders can be added as local folder sources instead, without SMB.
- Allowing it would let VizGui mount the Mac's own shares over SMB. That
  routes local files through the network stack, and could make one folder
  appear twice. NetFS makes it opt-in.
- It has no effect on mounting a NAS.

So there's no reason to set it in VizGui. If a run shows NetFS needs it
here, that's a limitation of serving the share from the runner. It says
nothing about NAS mounts.

### Safety

- **Ephemeral:** everything happens on the throwaway runner VM, which is
  deleted after the job. The script refuses to run anywhere but a
  GitHub-hosted macOS runner.
- **Limited to the runner:** a pf rule (anchor `com.apple/vizgui-ci`) drops
  SMB ports 137–139 and 445 on every interface except loopback. Connections
  to the runner's own address are still allowed, because they travel over
  loopback. If the rule can't be loaded, the server isn't started (outcome 1).
- **The password:**
  - generated for this run and masked in the log;
  - kept in a file only the runner user can read, never in `$GITHUB_ENV`;
  - replaced by `***` in the observations and the summary;
  - never compared directly in a test assertion, so a failing assertion
    can't print it.

  It does appear in the command lines of `sysadminctl`, `dscl` and
  `mount_smbfs` on the runner. That's why the script must never run on a
  real Mac.
- **Bounded:** every step has a time limit. Every mount call has a timeout,
  and pytest dumps stacks if a test hangs.
- **Cleanup:**
  - the stop step runs even after failures or cancellation;
  - a failed start cleans up after itself;
  - each live test unmounts every share from the disposable server
    before and after it runs. Cleanup reads `mount` itself rather than
    calling VizGui's `find_mount`, so a `find_mount` bug can't leave
    mounts behind for the next test.

  Cleanup unmounts the shares, unshares the folders, stops smbd, deletes
  the account and removes the pf rule.

### Live checks

All of these are "macOS run" evidence against macOS's own `smbd` on the
runner:

| Check | What it covers |
|---|---|
| M1 + M13 | Mounts under `/Volumes`; the path NetFS reports is the one `mount` shows; no password in any sampled command line |
| M2 | An already-mounted share is reused without starting a helper |
| M11 | Mounting again as the same user: records the code (0 or EEXIST) |
| M7 | Share names with a space and with Cyrillic letters; `find_mount` must recognise how `mount` prints them |
| Unknown share | Mapped to "no share by that name"; records the code |
| Concurrent | Two callers for one share start one helper |
| M6 | User name without a password: records the code, and must fail within the timeout. A sign-in window would show up as a timeout |
| M5 | Wrong password (random, unrelated to the real one): "refused the user name or password" |

**M5 and M6 can't be trusted on their own.** A mount that should be
refused can succeed without anything being wrong with VizGui: another
mount from the same server keeps its signed-in session open, and some
macOS releases have been reported to accept a wrong password after one
correct sign-in, even for `mount_smbfs`. So each check:

1. fails as a *precondition* failure if anything from the server is still
   mounted;
2. records `smbutil statshares -a` before it tries;
3. if VizGui's mount succeeds anyway, asks `mount_smbfs -N` (independent
   of VizGui and NetFS) to mount with the same credentials, then with the
   right password as a control, and fails with one of:
   - *credential reuse*: `mount_smbfs` accepted them too, so macOS or the
     server didn't check this password; not evidence about VizGui;
   - *VizGui-only*: `mount_smbfs` refused them and accepted the right
     password;
   - *inconclusive*: `mount_smbfs` couldn't mount the share from that
     address at all.

**Not set up:** guest access (M3). How to enable SMB guest access on macOS
15/26 file sharing from the command line isn't verified.

## What still needs a real Mac

- **A real NAS:** Synology or Samba rather than macOS's own `smbd`. That
  includes guest shares (M3), domain accounts (M4) and SMB dialect or
  signing differences.
- **The desktop app:**
  - the Setup dialog and adding a share;
  - browsing a mounted share;
  - a UI that stays responsive during a slow mount.
- **Sign-in windows (M5, M6):** whether NetFS shows a window with
  `NoUI` in a session where someone is watching. On the runner, a window
  would only show up as a timeout.
- **M15 saved login (Keychain):** needs a Finder-saved Keychain item and
  someone to see whether macOS prompts.
- **Local Network privacy prompts** (macOS 15+), from Terminal or an app
  bundle.
- **M11 with a different user**, against a share already mounted by Finder.
- **M12:** `leaks` or Instruments on the helper.
- **Timing (M8, M8a):** a real unreachable server, or one that answers just
  after the timeout, rather than a local silent listener.
- **Other hardware:** Intel Macs and macOS 14.
- **Network changes:** sleep and wake, Wi-Fi changes, a server that
  disappears while mounted.

## Known findings

- **`find_mount` missed share names with a space or non-ASCII letters
  (fixed).** On macOS 15 and 26, `mount` prints the server and share
  URL-encoded (`//user@host/VizGui%20Media%20CI on /Volumes/VizGui Media
  CI (smbfs, ...)`). `find_mount` compared that to the plain name, so it
  never found such a share: mounting it again while mounted failed with
  "Mounted, but the /Volumes folder wasn't found". It now decodes once
  before comparing. Found by M7 in the first run.
- **M5 and M6 passed wrong or missing passwords in the first run
  (resolved in the isolated macOS CI environment).** That run's cleanup
  used `find_mount`, so the two oddly named shares from M7 stayed mounted
  and their signed-in session was still open when M5 and M6 ran. In the
  second run, with cleanup that doesn't depend on `find_mount`, nothing
  from the server was mounted before either check (`smbutil statshares
  -a` listed no shares), and both were refused with error 80 (EAUTH),
  "The server refused the user name or password". That strongly supports
  the leftover-mount explanation, but doesn't prove it: the first run's
  situation wasn't reproduced on purpose. This covers only a share served
  by the runner itself through the test-only AllowLoopback helper. Sign-in
  against a real NAS and sign-in windows in a session someone is watching
  are still unverified (see "What still needs a real Mac").
- **-5998 was unmapped (fixed).** `ENETFSNOSHARESAVAIL` is -5998 in
  `NetFS.h`, in public copies of the macOS 11.3 and 15.5 SDKs. `macos.py`
  used to map only -6003 under that name. -6003 is real, but it's a
  different code: `kNetAuthErrorNoSharesAvailable`, from NetAuth's
  `NetAuthErrors.h`. That header isn't in the public SDK, but `NetFS.h`
  lists it in its error comment. Both mean "signed in, but no shares are
  available", and both are now mapped. Which code macOS actually returns
  for an unknown share is recorded by the live "unknown share" check.
- **Test isolation on macOS:** `tests/conftest.py` redirects only the XDG
  directories. On macOS, VizGui uses `~/Library`, so the workflow sets
  `HOME` to a temporary folder for every test step.

## Results of the second run

Run [49093208951](https://github.com/jm12460/VizGui/actions/runs/49093208951)
(commit `3898752`) on macOS 15.8.3 and macOS 26.7.3, arm64. Both gave the
same results:

| Step | Result |
|---|---|
| Native checks | 16 passed (the -5998 check now passes normally) |
| SMB and platform tests | 262 passed, 3 skipped |
| Disposable SMB server (experimental) | 9 passed, 0 failed |
| Full suite (informational) | 1251 passed, 26 failed, 58 skipped |

- **M7:** both names mounted, and `find_mount` found them.
- **M5 and M6:** both refused with error 80, with nothing from the server
  mounted beforehand (see "Known findings").
- **Which helper:** the live checks used the test-only AllowLoopback
  helper. VizGui's own helper got "The server is unreachable" at both
  addresses, because the share is served by the same Mac. VizGui's own
  helper against a separate SMB server remains unverified.
- **Full suite:** the same 26 failures as the first run, including the
  nine below that need separate investigation. No new failures.

## Full-suite failures to look into (not yet investigated)

The first and second runs (macOS 15 and 26, identical) each had the same
26 full-suite failures.
17 are Linux-only test assumptions (apt and Fedora installer tests,
Linux-only source administration, MPRIS). These nine aren't obviously
Linux-only and are left for separate work, outside the SMB changes:

| Test | Failure |
|---|---|
| `test_server_handoff::test_server_waits_for_a_busy_port_then_binds` | `KeyError: 'httpd'` |
| `test_setup_unsaved::test_found_tv_is_kept_when_saved_from_the_close_prompt` | `ValueError: not enough values to unpack (expected 1, got 0)` |
| `test_setup_unsaved::test_discard_closes_without_saving_or_touching_targets` | same |
| `test_setup_unsaved::test_cancel_in_the_prompt_keeps_editing` | same |
| `test_setup_unsaved::test_completed_samsung_pairing_is_not_dropped` | same |
| `test_setup_unsaved::test_completed_vizio_pairing_changed_in_place_is_noticed` | same |
| `test_setup_unsaved::test_connected_setup_asks_before_dropping_server_changes` | same |
| `test_setup_unsaved::test_window_close_button_asks_instead_of_closing` | `assert 0 == 1` |
| `test_setup_unsaved::test_main_window_close_lets_setup_ask_first` | `assert 0 == 1` |

The eight Setup tests all look for a close prompt that didn't appear,
which may be how Qt's offscreen platform behaves on macOS rather than a
Setup bug. The full suite also took about 13 minutes on macOS; which
tests are slow there isn't known yet.
