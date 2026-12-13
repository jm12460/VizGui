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
| "No shares" codes | SDK header | -6003 (`kNetAuthErrorNoSharesAvailable`, listed in `NetFS.h`'s error comment) is mapped. -5998 (`ENETFSNOSHARESAVAIL`, defined in `NetFS.h`) isn't yet; that check is marked "expected to fail" until the separate fix lands |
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
  - each live test unmounts its shares.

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
| M5 | Wrong password: "refused the user name or password" |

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

- **-5998 isn't mapped.** `ENETFSNOSHARESAVAIL` is -5998 in `NetFS.h`, in
  public copies of the macOS 11.3 and 15.5 SDKs. `macos.py` maps -6003 under
  that name. -6003 is real, but it's a different code:
  `kNetAuthErrorNoSharesAvailable`, from NetAuth's `NetAuthErrors.h`. That
  header isn't in the public SDK, but `NetFS.h` lists it in its error
  comment. Both mean "signed in, but no shares are available".
  - The fix is separate: map -5998 to the same message, keep -6003 with its
    correct name, and add a regression test.
  - Until it lands, the native check for -5998 is marked "expected to fail"
    (strict). Remove that marker together with the fix.
  - Which code macOS actually returns for an unknown share is recorded by
    the live "unknown share" check.
- **Test isolation on macOS:** `tests/conftest.py` redirects only the XDG
  directories. On macOS, VizGui uses `~/Library`, so the workflow sets
  `HOME` to a temporary folder for every test step.
