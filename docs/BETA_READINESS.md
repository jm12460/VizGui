# Beta readiness audit

Audit of VizGui 0.6.1 plus the unreleased security fixes (`main` at `9f734d1`),
done on 2026-12-11 before a small external beta and a later public showcase.
It reviews the product as a new user would meet it. The audit itself changed
no production code, configuration or running service. Fixes followed in
stages (see Progress).

## Verdict

**Not ready for an external beta yet. It's close, and most fixes are small.**
The playback engine, recovery and security work are well covered by tests
(943 passing). The gaps are at the edges a new user hits first:

- the Debian/Ubuntu install command fails;
- a missing tool is never shown at startup;
- Setup can drop the TV it just found;
- the window doesn't fit common laptop screens.

Two P0 items and about a dozen P1 items stand between the current build and a
limited beta. Most of them are small changes.

**Update, 2026-12-12, after Stages 1–3 (uncommitted):** both P0s and P1-1 to
P1-10 are fixed, with automated tests. Still open before a limited beta:

- P1-11 to P1-14;
- the repeatable installer CI job;
- the manual real-desktop, real-phone and real-TV checks in the checklist.

**Update, 2026-12-12, release-candidate validation:** all stages are
committed and CI is green. The validation found three more problems, each
fixed in a focused patch with tests: a memory leak in every background task
(RC-1), an installer that could report success with a Python that can't run
VizGui (RC-2), and public IPv6 addresses left in diagnostics (RC-3). See
[Release-candidate validation](#release-candidate-validation-2026-12-12).
**Recommendation: go for a small private pilot of Linux testers on `main`**
once RC-1 to RC-3 are merged, **without a release tag.** Install-script
testers already run `main` (the installer clones it; `--update` pulls it), and
every diagnostics report names the exact commit. A `v*` tag would publish to
the stable Flatpak channel, attach a Windows installer and become the GitHub
"latest" release, which every installed VizGui offers as an update. Windows
and Flatpak testers wait for real-platform validation
([MANUAL_TESTS.md](MANUAL_TESTS.md)) and for prerelease handling in the
release workflows.

**Update, 2026-12-13: v0.7.0 released.** The maintainer chose a normal
release over a beta tag (the whole project is still early). It publishes to
the stable Flatpak channel and as "latest", so installed copies are offered
it. Since the recommendation above:
- native Windows and macOS SMB now pass manually started checks on GitHub's
  Windows Server 2022/2025 and macOS 15/26 runners
  ([WINDOWS_CI.md](WINDOWS_CI.md), [MACOS_CI.md](MACOS_CI.md)); they stay
  marked experimental until a Windows 11 PC, a Mac and a NAS are checked;
- those runs found and fixed real bugs: the macOS "no shares" code and
  `find_mount` with spaces or non-ASCII names, the Windows error-67 message,
  a Windows server that couldn't create its TLS key, and VLC losing track
  of the playing file on Windows;
- the release workflows can publish a pre-release version as a GitHub
  prerelease for later betas.

The manual checks in [MANUAL_TESTS.md](MANUAL_TESTS.md) are still to do.

## Progress

| Stage | Items | State |
|---|---|---|
| 1 | P0-1, P0-2 | Fixed, committed. |
| 2 | P1-1, P1-2, P1-3, P1-5, P1-6 | Fixed, committed. |
| 3 | P1-4, P1-7, P1-8, P1-9, P1-10, plus P2-1, P2-2, P2-3 | Fixed, committed. |
| Field fix | Large NAS library: slow loads, Rescan greyed out, first scan lost on restart | Fixed, committed. |
| 4 | P1-11, P1-12, P1-13, P1-14, P2-10 | Done (2026-12-12); manual checks remain. |
| CI | A desktop freeze (garbage collection on a worker thread) and a file-browser crash, found by CI | Fixed, committed (`171d4ad`, `aa8727a`). |
| RC | RC-1, RC-2, RC-3 | Fixed, uncommitted patches. |
| Later | Other P2 items | Not started; see the checklist. |

**Field fix: a ~15 TB library on a NAS (standalone client).**

- **Cause:**
  - Every library load re-read `meta.json` once per item. That took 21 s for
    4,000 items, and the load repeats every 60 s, with Rescan disabled
    meanwhile.
  - The scan was saved only when it finished.
- **Now:**
  - A load takes 0.04 s.
  - Rescan runs in the background.
  - A first scan shows titles as it finds them and saves progress every 15 s.
  - After a crash, a disconnect or closing VizGui, it resumes from the first
    unfinished folder. Damaged entries are rescanned, an unreadable save is
    kept aside as `scan.json.damaged`, and a source silent for 60 s is
    reported as not responding.
- **Verified:**
  - Unit tests.
  - A real SIGKILL test with a fresh process resuming (300 shows,
    simulated slow NAS).
- **Manual:** a real NAS over gvfs SMB.

Each item below has a **Status** line that separates what automated tests
verified from what still needs a person, a real desktop or a real TV.

## Release-candidate validation (2026-12-12)

Validation of `main` at `2d109f3` before a small private beta: stability,
installers, packaging and beta documents. Throwaway `HOME`/`XDG_*` paths,
fake TVs and no network throughout; the live server, real config and real
TVs weren't touched.

**Stability**

- **The CI freeze fix addresses the cause.** The gdb capture shows a pool
  worker collecting garbage, disconnecting a Qt signal and waiting for the
  GIL, while the GUI thread held the GIL and waited for Qt's connection lock.
  Collection now runs only on the GUI thread (`qtasync`), checked on
  Python 3.11 and 3.14 (3.14's collector works differently). It bounds
  garbage as before.
- **RC-1 (P1, fixed): every background task leaked memory.**
  - **Cause:** each `run_async` call created a QObject that its own queued
    connection pointed back to, a cycle through C++ that Python can't
    collect. About 3 KB leaked per call, plus everything the callback held.
  - **Impact:** a client connected to a server polls every 2 s, so it grew
    by about 135 MB a day. Every closed Setup dialog stayed in memory.
  - **Also:** fire-and-forget jobs released their closures on the worker
    thread, which is the same hazard as the freeze.
  - **Fix:** one long-lived dispatcher on the GUI thread, which also
    releases each job's callables.
  - **Result:** about 11 bytes per call, allocator noise. After 20 Setup
    open/close cycles, 1 dialog is left alive instead of 20.
  - **Tests:** `test_qtasync_release` (fails on the old code).
- **Stress:** a script opened and closed the main window, Setup on every
  tab, the library and file views, and background rescans of a
  360-file tree with real worker threads, then quit.
  - **Runs:** 20 runs (5 seeds × Python 3.10, 3.12, 3.13, 3.14), 40 cycles
    each, about 800 windows, 700 Setup openings and 640 rescans.
  - **Result:** no crash, no hang, no leftover thread, exit code 0.
  - **Guard:** the script refused every network connection. The only
    attempts were the local-IP probe and the check for a local server
    (127.0.0.1:8950).
- **Full suite, repeated:**

  | Environment | Python / PySide6 | Runs | Result |
  |---|---|---|---|
  | Arch (host) | 3.14 / 6.12.1 | 5 | all passed |
  | uv venv | 3.12 / 6.12.1 | 4 | all passed |
  | uv venv | 3.10 / 6.12.1 | 4 | 1 environment failure each run* |
  | uv venv | 3.13 / 6.12.1 | 3 | 4 dev-only AirPlay tests need aiohttp† |
  | Debian 13 container, distro packages | 3.13 / 6.8.2 | 2 | same † only |
  | Fedora container, distro packages | 3.15 / 6.12.1 | 2 | same † only |
  | Installed Flatpak runtime, no network | 3.13 / 6.11.3 | 1 | same †, plus tests that need git or assume a non-Flatpak host‡ |

  \* `test_installed_package_uses_selected_venv_without_checkout` creates a
  venv from inside a uv-built 3.10 venv, which is broken in that build in
  general. It passes with a plain 3.10 interpreter.
  † dev branch only; `main` doesn't have these tests.
  ‡ run with `FLATPAK_ID` unset so the host code paths are tested on the
  Flatpak's Python, Qt and PySide6.
- **Not verified:** PySide6 below 6.8 (`pyproject.toml` allows 6.5), macOS,
  real desktops and screen readers.

**Installers and packaging**

- **Installer CI:** run 48956221592 passed on GitHub on all six images
  (install: Debian 13, Ubuntu 25.10, Fedora, Arch; refuse: Ubuntu 24.04,
  Debian 12).
- **Failures exit nonzero:** a new fake-command matrix
  (`test_installer_failures`) breaks one step at a time:
  - the package manager: pacman, `apt-get update`, `apt-get install`, dnf,
    or none found;
  - the go-chromecast download, checksum or unpack;
  - the git clone, or a clone with missing files.

  Each exits nonzero, stops at that step and never prints "Done!".
- **RC-2 (P1, fixed): the launcher's `python3` was never checked.** The
  launcher runs the first `python3` on PATH. With conda or pyenv first, the
  installer said "Done!" and VizGui wouldn't start. A fresh install now
  imports PySide6, qrcode and cryptography with that `python3`, and stops
  with an explanation if it can't.
  - It runs no code from the checkout.
  - `--update` still runs only git and the desktop tools, as its tests
    require.
  - Container installs pass with the check on Debian 13, Fedora and Arch.
- **Flatpak:** the workflow builds, signs and publishes. It never starts the
  app. The published repo is 0.6.1, which has none of the beta fixes.
- **Windows:** the workflow builds and smoke-tests `VizGui.exe` offscreen. It
  never runs the Inno Setup installer or uninstaller. The last build is
  v0.6.1, also without the beta fixes.
- **Nothing here is a hardware check.** No real Windows, Flatpak-on-desktop
  or phone run has happened; see [MANUAL_TESTS.md](MANUAL_TESTS.md).

**Beta preparation**

- [BETA_TESTING.md](BETA_TESTING.md) is a one-page guide for testers.
- A feature-request form was added. The bug form now warns that file names
  stay in the diagnostics.
- `SECURITY.md` links GitHub private vulnerability reporting, which is now on.
- **Diagnostics redaction** was re-checked against adversarial text: secrets
  from the config, the home path (also inside `file://` URLs), the user name
  (also in JSON-escaped Windows paths), the host name, e-mail addresses and
  public IPv4 are removed.
  - **RC-3 (P2, fixed):** public IPv6 addresses were kept, and so were
    secrets stored as a list. LAN IPv6, times and MAC addresses are kept.
  - **Still kept, by design:** file and show names, which is why the report
    is shown for review.
  - **Cosmetic:** a 6-digit PIN is also blanked inside longer numbers.

## How this was checked

| Method | What it covered |
|---|---|
| Code reading | Entry point, Setup wizard, main window, library view, phone remote page, installers (shell, Flatpak, Inno Setup), config/history storage, README and docs. |
| Full test suite | `env QT_QPA_PLATFORM=offscreen python -m pytest -q`: **943 passed, 1 skipped** (isolated config, cache and runtime dirs). |
| Offscreen GUI probes | The real `MainWindow` and `SetupDialog` built under a throwaway `HOME`/`XDG_*`. Cast scan, update check and web server were stubbed. The probes measured minimum sizes at scale 1, 1.5 and 2, tried long names, forced a missing tool, and rendered images of the app's own widgets. No desktop screenshots. |
| Isolated reproductions | A corrupt `history.json` in a temp dir; keyboard-focus pixel diffs; WCAG contrast ratios computed from the stylesheet colours. |
| External lookup | packages.debian.org search for the PySide6 package names that `install.sh` uses. |

The live server wasn't touched, no TV was contacted, and nothing was played.
**Verified** below means confirmed by a reproduction, a measurement or a test.
**Code** means read from source but not run. **Manual** means it needs real
hardware or a real OS install.

## Stage 3 visual review (offscreen renders)

Before changing the UI, the real `MainWindow`, `SetupDialog` and phone page
were rendered under a throwaway `HOME`. Fake `go-chromecast`/`vlc`/`ffmpeg`
on `PATH` meant nothing could reach the network or a TV. The phone page was
served by a local mock API on 127.0.0.1 and rendered in QtWebEngine. The same
renders were repeated after the fixes.

**Everything in this section is offscreen rendering**:

- Qt's `offscreen` platform with the Fusion base style;
- QtWebEngine (desktop Chromium) at phone sizes, not a phone browser;
- no window-manager title bar, real fonts or touch input.

Screen sizes are the logical area a maximised window gets after scaling,
minus about 64 px for a panel and title bar:

| Screen | Logical window area |
|---|---|
| 1366×768 at 100% | 1366×704 |
| 1080p at 150% | 1280×672 |
| 1080p at 175% | 1097×571 |
| 1080p at 200% | 960×496 |
| Phone | 390×844, 320×568 |

Screenshots are in `review/beta-polish/stage3-screens/`, which git ignores:

- `before/` and `after/`;
- `compare/` (side by side);
- `tools/` (the render scripts).

**Before (Stage 2 code):**

- **Clipping:**
  - The main window's minimum is 767×711. It clipped at every size, even
    1366×768, where the status bar was cut by 7 px.
  - At 175% and 200%, Now Playing and half of the playback transport were
    off-screen.
  - At 200% the Files header was 991 px wide in a 960 px window.
- **Dark boxes:** dark rectangles behind "Media", "NOW PLAYING", "→", the
  target line, "Nothing playing." and the progress-time label. The library
  area inside the rounded card had square corners. An empty phone-remote
  line took a row (P2-2).
- **Odd glyphs:** ⏪ and ⏩ rendered as colour emoji while the other four
  transport glyphs were plain.
- **Check boxes:** an unchecked box had no visible box at all (Setup → Phone
  remote "Enable"). A checked one was a bare tick.
- **Empty library:** "No videos found in your sources." in small grey text in
  an empty panel, with no next step.
- **Phone at 320 px:**
  - The TV picker collapsed to just its arrow.
  - The library search box collapsed to an empty square ("Sear" at 390 px).
  - The sticky now-playing bar takes about half the screen when the
    Subs/Audio row shows.
- **Phone with the server gone:** nothing changed after 7 s, or after a key
  press.

**After:** no clipping at any of the sizes above.

- Now Playing and the transport stay on screen at 200%.
- At 1366×768 the TV keys fit without scrolling.
- No dark boxes.
- Consistent transport glyphs.
- Visible check boxes and focus rings.
- An empty-library panel with an **Add a media folder…** button.
- On the phone: a readable header and search at 320 px, a connection banner,
  and "Not sent" / "Reconnected" messages.

The sticky phone bar at 320×568 is unchanged. It's a trade-off: it keeps the
transport always reachable.

---

## First-run journey

This is what a new Linux user experiences today, with the points where they
can get stuck marked ⚠.

1. **Install.**
   - Arch: works.
   - ⚠ Debian/Ubuntu: `apt-get` fails on `python3-pyside6` and the script
     aborts (P0-1).
   - ⚠ Fedora: if `dnf` fails, the script carries on anyway (P1-11).
   - Flatpak and Windows (unsigned, SmartScreen warning documented): no
     blockers found in code; need manual installs.
2. **First launch.**
   - VizGui creates a config with `~/Videos`, `~/Music` and `~/Downloads` (if
     they exist) as sources and "VLC (this PC)" as the target, then opens Setup.
   - ⚠ If go-chromecast, ffmpeg or VLC is missing, the warning is replaced by
     "Ready" at once and disappears after 3 s (P0-2).
3. **Setup, Sources tab** (the tab it opens on).
   - Clear: Add folder / Add NAS/SMB share, with a one-line hint.
   - ⚠ Six tabs with no "do this, then this" guidance.
   - ⚠ Cast discovery is already running, but its result appears on a
     different tab (P2-5).
4. **Setup, Playback targets.**
   - If exactly one Cast device is found, it is added automatically.
   - ⚠ The message tells the user to click "Pair SmartCast…", but that button
     is now named "Pair TV remote…" (P1-2).
   - ⚠ Without go-chromecast, the scan says "Make sure the TV is on and on the
     same Wi-Fi" (P1-3).
   - ⚠ If the user closes Setup with ✕ or Cancel, the TV it found or paired is
     silently discarded (P1-1).
5. **Phone Remote tab.**
   - Shows the address, the PIN (hold the eye button to reveal it) and the QR.
   - Shows a `sudo ufw …` / `firewall-cmd` command to run in a terminal.
   - ⚠ On Windows the command needs an elevated prompt, and the UI doesn't say
     so (P1-12).
6. **Main window.**
   - Library view: "No videos found in your sources." with no next step
     (P2-3).
   - ⚠ On a 1366×768 laptop, or a 1080p screen at 150% or more, the window
     doesn't fit: its minimum height is 705 logical px, so the Now Playing
     card is cut off (P1-4).
7. **Play.** Double-click a file or open a Library tile. If something fails,
   the Now Playing card states why (code; covered by playback-request tests).
8. **Phone.**
   - Scan the QR, pair, use the remote.
   - ⚠ If the computer sleeps or the Wi-Fi drops, the page keeps showing the
     last state and buttons silently do nothing (P1-7).

---

## P0: must fix before any external tester

### P0-1. The Debian/Ubuntu install command fails

**Status: fixed (stage 1).** The split packages are installed when available; otherwise the script stops with Flatpak and pipx instructions. Checked in Debian 13 and Ubuntu 24.04 containers; tests in `tests/test_installer_apt.py`.

- **Evidence (verified, external):**
  - `install.sh:33` runs `apt-get install -y python3 python3-pyside6 …`.
  - No Debian suite has a package named `python3-pyside6`. In trixie PySide6
    is split into `python3-pyside6.qtcore`, `.qtgui`, `.qtwidgets` and so on
    (59 `python3-pyside6.*` packages).
  - bookworm has no PySide6 at all.
  - packages.ubuntu.com returned 503, so Ubuntu wasn't checked directly.
    Ubuntu inherits Debian's package names.
  - With `set -euo pipefail`, the failed `apt-get` stops the script before
    go-chromecast or the app is installed.
  - The README advertises "Linux (Arch, Debian/Ubuntu, Fedora)".
- **Affected:** `install.sh:31-34`, `README.md` Install section.
- **Fix:**
  - Install `python3-pyside6.qtcore python3-pyside6.qtgui
    python3-pyside6.qtwidgets` (the only Qt modules VizGui imports).
  - If those packages don't exist (bookworm, older Ubuntu LTS), stop with a
    clear message pointing to the Flatpak or a `pipx` install.
  - Add a CI job that runs the apt and dnf branches in `debian:trixie`,
    `ubuntu:24.04` and `fedora` containers (`--dry-run`/`--assumeno` is
    enough).
- **Complexity:** S for the fix, M with the CI job.

### P0-2. Missing go-chromecast, ffmpeg or VLC is never shown at startup

**Status: fixed (stage 1).** A permanent status-bar button opens per-platform fix instructions; it is rechecked after Setup saves. Tests in `tests/test_missing_tools_warning.py` and `tests/test_health.py`.

- **Evidence (verified, offscreen probe):**
  - `MainWindow.__init__` calls `_health_check()`, which posts "⚠ Missing: …"
    with no timeout.
  - The last line of `__init__` then calls
    `self.statusBar().showMessage("Ready", 3000)`.
  - With a forced missing tool, the status bar read `'Ready'` straight after
    start and `''` 3.5 s later.
  - The details exist only in a status-bar tooltip.
- **Why P0:** a missing tool is the most likely beta failure (manual installs,
  Debian, Windows without VLC). Without this warning the user can't tell why
  casting or VLC does nothing.
- **Affected:** `vizgui/ui/mainwindow.py` (`_health_check`, end of `__init__`).
- **Fix:**
  - Don't post "Ready" when something is missing.
  - Better: show a dismissible banner or a one-time dialog listing what's
    missing and how to install it. Setup → Test connection already words this
    well (`setupcheck`).
  - Add a test that the warning is still visible after the event loop runs.
- **Complexity:** S.

---

## P1: should fix before the beta (or before the showcase, where noted)

### P1-1. Setup silently drops discovered or paired TVs on Cancel or ✕

**Status: fixed (stage 2).**
- **Behaviour:**
  - Save still saves and closes.
  - Cancel, Esc, the window's ✕, and closing the main window while Setup is
    open now ask *Save / Discard / Cancel*, but only if something changed.
  - The prompt names any TV that was found or paired and isn't saved yet.
  - Discard writes nothing and leaves the live targets alone.
- **Verified by tests** (`tests/test_setup_unsaved.py`, offscreen):
  - Save from the prompt;
  - Discard;
  - Cancel (keep editing);
  - the window's close button;
  - closing the main window;
  - no changes, so no prompt;
  - completed Samsung pairing and in-place Vizio pairing;
  - connected (server) Setup;
  - the real non-modal popup path.
- **Still manual:** the prompt on a real KDE, GNOME and Windows desktop,
  including window-manager close buttons and Alt+F4.
- **Unchanged and noted:** saving Setup re-applies the current target (it
  already did). Discarding never reaches that code.

- **Evidence (code):**
  - These all change only `SetupDialog.targets`:
    - `_autoscan_done`, which auto-adds the one TV it found;
    - `_pair_vizio`;
    - `_pair_brand_at`;
    - AirPlay pairing.
  - Only `_save()` writes them, and `reject()` has no unsaved-changes guard.
  - The README says the wizard "discovers your TV", so a user who found their
    TV and closed the window loses it.
  - A pairing token obtained from the TV is lost too, so the user has to pair
    on the TV again.
- **Affected:** `vizgui/ui/dialogs.py` (`SetupDialog`).
- **Fix:** compare the edited sources and targets with `config.CFG` when
  closing, and ask "Save changes?". Alternatively, save discovery and pairing
  results immediately, as phone pairing already does.
- **Complexity:** S–M.

### P1-2. The first-run discovery message names a button that no longer exists

**Status: fixed (stage 2).** The message now reads "✓ Found your TV: <name>.
Click Save to keep it. To use the remote's power, input and menu keys too,
select it and click “Pair TV remote…”." A test checks that it names the real
buttons (`tests/test_helpers.py`).

- **Evidence (code):**
  - `vizgui/helpers.py:53`: "Select it and “Pair SmartCast…” to enable the
    remote."
  - The button is "Pair TV remote…" (`dialogs.py`, `_add_targets_tab`).
  - Nothing else in the repo says "Pair SmartCast".
- **Fix:** rename the button in the message. Also mention that the TV remote
  is optional and that Save keeps the TV.
- **Complexity:** S.

### P1-3. Cast scan blames the TV when go-chromecast is missing

**Status: fixed (stage 2).**
- **How the outcomes were told apart:** go-chromecast's source shows that
  `ls` exits 0 with an `error: no cast devices found` line when it finds
  nothing. It exits 1 only when discovery itself breaks.
- **New `chromecast.discover()`** reports one of four outcomes, each with its
  own message:
  - *not installed*: explains how to install it for this platform;
  - *timed out*: says to scan again and report it if it repeats;
  - *failed*: shows go-chromecast's error, without colour codes;
  - *ran fine and found nothing*: says to check the TV is on and on the same
    network.
- **Where it's shown:** Setup's automatic scan and its Scan button, and the
  phone's Rescan for TVs (`/api/scan` now includes `error` and `message`).
- **Verified by tests** (`tests/test_chromecast.py`, `tests/test_helpers.py`,
  `tests/test_session_api.py`), with go-chromecast's output simulated.
- **Test assertion changed:** `test_discovery_handles_error_dict` had asserted
  that a failed scan reads "No Cast devices found", which was this bug. It
  now asserts that the failure is reported.
- **Test isolation fix:** an autouse conftest fixture now stubs Setup's
  discovery, because two existing tests had built Setup with the real scan
  running.
- **Still manual:** a real network with no TVs, with a TV, and with
  multicast blocked; the phone's Rescan on a real phone.

- **Evidence (code):**
  - `scan_cast_devices()` (`vizgui/chromecast.py:52-58`) returns `[]` on any
    exception, including a missing binary or a timeout.
  - Setup then says "No Cast devices found yet. Make sure the TV is on and on
    the same Wi-Fi…".
  - The phone's "Rescan for TVs" says the same.
- **Fix:** return an error (or raise) when the tool is missing or the scan
  fails, and show "go-chromecast isn't installed" instead. `CastTarget`
  already has that wording.
- **Complexity:** S.

### P1-4. The main window doesn't fit common screens

- **Evidence (verified, measured):**
  - `MainWindow.minimumSizeHint()` is **767×705** logical px at every scale;
    the fixed remote panel sets the height.
  - On 1366×768, about 700 px is available after a title bar and panel.
  - On 1080p at 150%, 720 logical px is available; at 175% and 200%, which
    Setup → Appearance offers, 617 and 540.
  - The bottom of the window (Now Playing, status bar) ends up off-screen.
  - Long titles and source names were tried and don't widen the window
    (good).
- **Affected:** `vizgui/ui/mainwindow.py` (left column), `vizgui/ui/remote.py`
  (fixed-size remote), `dialogs.py` Appearance options.
- **Fix:**
  - Put the left column in a `QScrollArea`, or tighten the remote's vertical
    spacing.
  - In Appearance, warn when the chosen size won't fit the current screen.
- **Complexity:** M.
- **Status (Stage 3): fixed, uncommitted.**
  - **Minimum size:** the window's minimum went from 767×711 to **767×434**.
  - **Remote panel:** the TV keys sit in a scroll area inside the remote and
    scroll only when the window is short. The divider, target line and the
    six transport buttons stay pinned below them, always on screen.
  - **Library:** the show page (poster, seasons, episodes) scrolls instead of
    setting the window's minimum height. Now Playing keeps its natural
    height, extra height goes to the library, and the splitter can't
    collapse Now Playing.
  - **Opening size:** the window opens no larger than the screen.
  - **Header:** long source names elide.
  - **Phone-remote line:** it takes no space when empty.
  - **Verified by tests:**
    - `test_responsive_layout.py`: Now Playing, the progress bar, Cast and the
      transport sit inside the window at all four sizes above.
    - The same file also checks:
      - no TV-key scrolling at 1366×768;
      - the Files header fits 960 px;
      - the window opens no larger than the screen;
      - the minimum fits 960×480.
    - 13 of its 17 tests fail on the Stage 2 code.
  - **Manual:**
    - Check on real KDE, GNOME and Windows at these scales, where fonts,
      title bars and panels differ.
    - Check 4K at 200%.
  - **Not done:** the Appearance tab doesn't warn when the chosen size can't
    fit. VizGui's own 200% on a 1366×768 screen gives 683×384 logical px,
    narrower than the 767 px minimum width.

### P1-5. "New PIN & QR" buttons render as "New PIN  QR"

**Status: fixed (stage 2).** Both buttons use `&&`.
- **Verified:**
  - A test checks that no Setup button label (in full Setup or
    Appearance-only) contains an accidental keyboard-shortcut marker.
  - The offscreen render shows "New PIN & QR".

- **Evidence (verified, render):** `&` is Qt's mnemonic marker, so the label
  shows "New PIN _QR" (underlined space) or "New PIN  QR".
  - Desktop: `dialogs.py:297,327`.
  - The phone's lockout message tells users to tap "New PIN & QR", a label
    that never appears on the desktop.
- **Fix:** use `"New PIN && QR"`.
- **Complexity:** S.

### P1-6. A corrupt `history.json` is silently replaced, losing all resume points

**Status: fixed (stage 2).**
- **A damaged history** is renamed to `history.json.damaged-<time>`, so
  repeats never overwrite each other. This covers:
  - a truncated file;
  - an empty file;
  - garbage bytes;
  - valid JSON that isn't an object.
- **What happens next:**
  - Reading starts with an empty history; earlier resume points aren't
    guessed back.
  - The log says where the old file went.
  - Copy diagnostics lists the kept files.
- **A history file that exists but can't be read** (permissions) is never
  written over by record, mark-finished, forget or clear.
- **Saves:**
  - Each save writes a unique temporary file, fsyncs it, atomically replaces
    the old file, then fsyncs the folder.
  - Any failure leaves the previous file untouched and no temporary file
    behind.
  - The current-cast and interrupted-playback notes use the same write.
- **Verified by tests** (`tests/test_history_safety.py`, 16 tests): each
  damage type; repeated damage; a permission-denied read for each writer; a
  crash mid-write; a failed rename; fsync before rename; normal round trips;
  the diagnostics line.
- **Still manual:** a real power cut, which can't be simulated in a test.
- **Limitation:** the desktop doesn't yet show an in-app notice when history
  was damaged. It is reported only in the log and in diagnostics (see P2-10).

- **Evidence (verified, isolated reproduction):**
  - A truncated history file with two entries, then one
    `history.record(...)`, leaves only the new entry.
  - `history.load()` returns `{}` on any parse error, and `record()` then
    saves over the file.
  - `_save()` doesn't fsync, unlike `config.save_config`.
- **Affected:** `vizgui/history.py` (`load`, `_save`).
- **Fix:**
  - On a parse error, rename the file to `history.json.corrupt-<time>` and log
    it before starting fresh.
  - Fsync in `_save` like the config does.
  - Add a regression test.
- **Complexity:** S.

### P1-7. The phone remote never says it lost the connection

- **Evidence (code):**
  - `api()` in `remote.html` catches every network error and returns `{}`.
  - `poll()` then returns early (`if(!d.ok)return;`), so the page keeps the
    last title and progress forever.
  - `key()`/`tr()` ignore the result, so button presses fail silently.
  - `pairWith()` doesn't catch a failed `fetch`, so **Connect** does nothing
    when the server is unreachable.
- **Fix:**
  - Count consecutive failed polls. After 2–3, show a banner: "Can't reach
    VizGui. Is the computer on and on this Wi-Fi?". Clear it on success.
  - Show a short message when a command returns `ok:false`.
  - Catch errors in `pairWith`.
- **Complexity:** M (JavaScript has no automated tests today; see the test
  gap below).
- **Status (Stage 3): fixed, uncommitted.** Behaviour now:
  - **Requests:** every request has a 6 s timeout, so a sleeping computer
    can't hang the page.
  - **Disconnect banner:** after **3** failed polls (about 4.5 s, or longer if
    requests time out), an amber banner says "Can't reach VizGui. Make sure
    its computer is on and this phone is on the same Wi-Fi. Retrying…".
    - The now-playing bar greys out.
    - A 5xx reply says "VizGui is restarting. Reconnecting…" instead.
  - **Polling:**
    - Polls never overlap.
    - They back off to 3, 5 and then 10 s while unreachable (about 7 a minute
      instead of 40).
    - They stop while the tab is hidden and resume at once when it's shown
      (P2-9, first half).
    - There's no fixed-rate `setInterval` any more.
  - **Recovery:** the first good poll clears the banner and shows
    "Reconnected to VizGui." once, for 4 s.
  - **Pairing expired (401):** this is not shown as a network problem.
    Polling stops and the pairing screen explains that this phone isn't paired
    any more. A first visit gets the normal pairing text.
  - **Commands:**
    - A failed command shows the server's reason in a single message that
      replaces itself and never stacks.
    - A command that couldn't be sent says "Not sent — can't reach VizGui."
    - Add-TV and the compatibility buttons keep reporting in place.
  - **Pairing errors:** Connect reports an unreachable server, a server error,
    a wrong PIN, a lockout, or an empty PIN, and can be retried.
  - **Other views:** Browse, Library and Recent watching say "Can't reach
    VizGui." instead of looking empty.
  - **Verified by tests:**
    - `test_phone_connection.py` (16 tests) runs the page's real script in
      Node through `tests/phone_harness.js`. The harness provides a fake DOM,
      a manual clock and a mocked `fetch`; no sockets are opened.
    - 15 of the 16 fail on the Stage 2 page.
    - The existing `test_remote_request_status.py` stubs gained the two new
      state variables. Their assertions are unchanged.
  - **Manual:**
    - Real phones (iOS Safari, Android Chrome): Wi-Fi off and on, the computer
      asleep, the server restarting, a tab left in the background.
    - Real network timeouts differ from the mocked ones.

### P1-8. Phone remote accessibility basics

- **Evidence (code):**
  - `remote.html:2` sets `maximum-scale=1, user-scalable=no`, which blocks
    pinch-zoom (WCAG 1.4.4).
  - These buttons have only an icon or glyph, plus at most a `title` (which
    mobile screen readers don't reliably read):
    - transport;
    - ⚙;
    - ⏻ power;
    - D-pad arrows ▲▼◀▶;
    - ✕ close;
    - ⟳ rescan.
- **Fix:** drop `maximum-scale`/`user-scalable`, and add `aria-label` to those
  buttons.
- **Complexity:** S. VoiceOver/TalkBack need a manual check.
- **Status (Stage 3): fixed, uncommitted.**
  - **Zoom:** pinch-zoom is allowed (`width=device-width, initial-scale=1`).
  - **Button names:** every icon-only button has an `aria-label`:
    - transport, ⚙, ⏻, the arrows, ✕, ⟳ and the per-item "Forget …" buttons;
    - Play/Pause follows the state.
    - The decorative D-pad ring is hidden from screen readers, since OK is
      its own button.
  - **Field labels:** every field and drop-down has a label.
  - **Announcements:** the banner and messages are `aria-live`, and PIN errors
    are `role=alert`.
  - **Navigation:** the bottom nav marks the current tab.
  - **Focus:** keyboard and switch-access users get a 2 px `:focus-visible`
    ring.
  - **Touch targets:** drop-downs, season chips, Subs/Audio, ⚙, Recent, ✕
    and ⟳ are at least 44 px tall.
  - **Narrow phones:**
    - Below 370 px the header drops the name so the TV picker has room.
    - Library search gets its own row, with sort, source and ⟳ beneath.
  - **Verified by tests:** `test_theme_a11y.py`, a static check of the page,
    which fails on the Stage 2 page. The 390 and 320 px offscreen renders
    were looked at.
  - **Manual:**
    - VoiceOver and TalkBack.
    - Pinch-zoom and on-screen keyboard behaviour on real phones.

### P1-9. Keyboard focus isn't always visible on the desktop

- **Evidence:**
  - **Verified:** with the app stylesheet, a `QComboBox` looks identical
    focused and unfocused (pixel diff). That affects the target picker, source
    picker, sort and filter boxes, and Appearance.
  - `QPushButton` and `QCheckBox` do change on focus, but how visible that is
    still needs a check by eye.
  - **Render, manual check needed:** unchecked checkboxes showed no visible
    box (e.g. "Play VLC on the server machine"). That render used the Fusion
    style; KDE Breeze and Windows may differ.
- **Fix:** add `:focus` rules (e.g. a 2 px `#3f7bff` border) for
  `QPushButton`, `QComboBox` and `QListView`/`QTreeView`, and an explicit
  `QCheckBox::indicator` style.
- **Complexity:** S.
- **Status (Stage 3): fixed, uncommitted.**
  - **Focus rings:** 2 px rings on buttons, TV keys, drop-downs, text fields
    and the file tree. Accent buttons get a light ring and ⏻ a white ring.
  - **Check boxes:** a small proxy style (`theme.VizStyle`) draws every
    check box the same way on Breeze, Windows and Fusion: a visible box, an
    accent tick, and a focus ring.
  - **D-pad:** it now takes keyboard focus, answers the arrow keys and
    Enter/Space, and draws a ring.
  - **Behaviour change:** buttons and check boxes now take focus from Tab but
    not from a mouse click, as on macOS and Windows. The ring then means "the
    keyboard is here", and Qt has no `:focus-visible`.
  - **Accessible names:** desktop transport, ⏻ and the D-pad have them.
  - **Verified by tests:** `test_keyboard_focus.py` checks:
    - a pixel difference when each of 10 control types takes focus;
    - that Tab reaches every main control and cycles back with no trap;
    - D-pad keys;
    - the unchecked box is drawn;
    - in Setup, arrow keys switch tabs, Tab reaches Save, Cancel and Add
      folder, and Esc closes.
    - 5 of its 6 tests fail on the Stage 2 code.
  - **Manual:**
    - Native Breeze and Windows 11 styles. The proxy wraps the platform
      style, and offscreen renders only cover Fusion.
    - Orca or NVDA reading the accessible names.
    - The focused Setup tab is shown only by white, underlined text, which is
      subtle.

### P1-10. Secondary text fails WCAG contrast

- **Evidence (verified, computed):**
  - `QLabel#dim` (#6f7682, 12 px) is **3.81:1** on cards (#171a20) and
    **4.19:1** on the window background. AA needs 4.5:1.
  - It's used for the "Playback controls are on the remote ◀" hint, the
    phone-remote address, the playback time and Setup intros.
  - The other text colours pass: `#status` 5.8:1, `#title` 4.8:1, status bar
    7.1:1.
- **Fix:** lighten `#dim` to about #8b929e (the `#status` colour).
- **Complexity:** S.
- **Status (Stage 3): fixed, uncommitted.** The blue stays #3f7bff for lines,
  progress, active tabs and focus rings. Fills behind white text use a deeper
  #2d66e3. Ratios (AA: 4.5 for text, 3 for rings and borders):

  | Pair | Before | After |
  |---|---|---|
  | Secondary text (`#dim`) on a card / the window | 3.81 / 4.19 | 5.56 / 6.12 |
  | White on accent buttons, selected rows, D-pad OK (desktop and phone) | 3.83 | 5.10 (hover 4.66, pressed 6.33) |
  | Phone placeholder text on a card | 3.78 (browser default) | 5.56 |
  | Unchecked check-box border on a card | not drawn | 4.56 |
  | Focus ring on a card / on a button | none on drop-downs | 4.55 / 3.86 |
  | Phone focus ring on the page / on a button | browser default | 8.97 / 6.91 |
  | Phone "can't reach" banner | (none) | 8.81 |

  - **Verified by tests:** `test_theme_a11y.py` reads the colours from the
    real stylesheet and page, so a later change that drops below AA fails.
    It caught one miss during the work: the first hover shade was 4.49.
  - **Manual:** a look on a real (non-calibrated) laptop panel.

### P1-11. Linux installer robustness and removal

- **Evidence (code):**
  - **Fedora:** `dnf install … || true` hides a failed dependency install, and
    the script reports "Done!".
  - **go-chromecast:**
    - It is always the `Linux_x86_64` build, so an ARM machine (a Raspberry Pi
      as an always-on server) gets a binary that can't run.
    - The download isn't checked against a checksum or signature.
  - **Existing folder:** if `$DEST` exists but isn't a git checkout,
    `git clone` fails with git's own error.
  - **Uninstall:** there is no `--uninstall`. The README doesn't say how to
    remove `~/.local/bin/viz-gui`, the desktop entry, the icons, the
    user service, the checkout, or the config, cache and logs.
- **Fix:**
  - Fail loudly on a failed `dnf` install.
  - Choose the go-chromecast asset from `uname -m` and check the release's
    checksums file.
  - Add `install.sh --uninstall`, which keeps settings unless asked, and an
    Uninstall section in the README covering the script, the Flatpak and
    Windows.
- **Complexity:** M. Use the existing fake-command harness in
  `tests/test_installer_update.py`.
- **Status: fixed.**
  - **Fedora:** a failed `dnf` stops with the command to retry.
  - **go-chromecast:** pinned to v0.3.4, picked by `uname -m` (x86-64,
    ARM64, i386) and checked against its published SHA-256. 32-bit ARM gets
    a message and still installs, with VLC only.
  - **Existing folder:** a non-git folder at the install path is refused
    before anything is installed.
  - **`--uninstall`:** added.
  - **Tests:** `tests/test_installer_robustness.py` (12 tests, 11 fail on
    the old script); container runs on five distros.

### P1-12. Windows phone-remote setup

- **Evidence (code):**
  - `platforms/windows.py:97` builds a `netsh advfirewall …` command that
    must run from an **elevated** prompt.
  - Setup's hint just says "Run this once in a terminal".
  - Windows Defender also asks on the first listen, and choosing Cancel there
    blocks the phone without any explanation.
- **Fix:**
  - Say "Run in an Administrator terminal" on Windows.
  - Mention the Defender prompt in the README.
- **Complexity:** S. Manual: a fresh Windows 10/11 install.
- **Status: fixed** (Setup's hint and the README; tested by text). Manual: a
  fresh Windows install.

### P1-13. Documentation gaps for testers

- **Evidence (code/docs):**
  - The README has no **Troubleshooting** section, so these common questions
    go unanswered:
    - Phone can't open the page: firewall, a different Wi-Fi or a guest
      network, a VPN.
    - TV not found: mDNS blocked, go-chromecast missing.
    - SMB login fails: domain, guest access, SMB1.
    - The video plays without sound or keeps buffering: codecs, transcoding,
      the 1080p fallback.
  - There is no **Uninstall** section (see P1-11).
  - "Open logs folder" is a button inside the **Copy diagnostics…** dialog,
    not in Setup itself, as the README implies.
- **Fix:** add short Troubleshooting and Uninstall sections, and reword the
  logs sentence.
- **Complexity:** S.
- **Status: fixed** (README).

### P1-14. Before the public showcase: security contact and issue templates

- **Evidence:**
  - There is no `SECURITY.md`, so researchers have no private reporting path.
    This project has just received an external security review.
  - There is no `.github/ISSUE_TEMPLATE`, so bug reports won't ask for the
    diagnostics report.
- **Fix:**
  - Add `SECURITY.md` (GitHub private vulnerability reporting).
  - Add a bug template that asks for the version, the install method and the
    Copy diagnostics output.
- **Complexity:** S. Optional for a small invite-only beta; needed before the
  public showcase.
- **Status: done.** Files added; private vulnerability reporting is on. A
  feature-request form followed with the release-candidate validation.

---

## P2: optional polish

| # | Issue | Evidence / where | Fix | Size |
|---|---|---|---|---|
| P2-1 | **Done (stage 3):** "VizGui" in window, Setup, phone title, login and firewall text. Was: the name appears five ways: window `vizgui`, `vizgui — Connected`, dialog `viz-gui Setup`, phone `viz remote`, login text "the viz app", firewall hint "restart viz-gui". | `mainwindow.py:73,294`; `dialogs.py:127`; `remote.html:4,137,152`; `dialogs.py` `_upd_web` | Use "VizGui" everywhere users see it. | S |
| P2-2 | **Done (stage 3):** labels, check boxes, stack pages, scroll bodies and poster grids are transparent. Was: labels draw dark rectangles inside cards ("Media", "NOW PLAYING", "Nothing playing.", "→"), visible in renders. | `theme.py`: `QMainWindow, QWidget { background: … }` also matches `QLabel` | Add `QLabel { background: transparent; }`. | S |
| P2-3 | **Done (stage 3):** desktop panel ("No media folders yet" / "No videos found yet", naming the folders) with **Add a media folder…** (opens Setup → Sources; connected: Manage server sources…); the phone says where to add one. Was: the empty Library says "No videos found in your sources." with no next step. The phone says "No sources configured." | `ui/library.py:449`, `remote.html` `loadSources` | Add "Add a folder in ⚙ Setup → Sources" with a button. | S |
| P2-4 | Default sources include `~/Music` (rarely holds video) and `~/Downloads` (large, untidy). | `platforms/linux.py:36-42` (`default_media_dirs`) | Default to Videos only, and suggest the others in Setup. | S |
| P2-5 | First-run Setup opens on Sources, while the Cast discovery result appears on Playback targets. | `SetupDialog.__init__`, `_autoscan` | On first run, open on Playback targets after discovery, or show a summary line above the tabs. | S |
| P2-6 | Disabled TV keys (Back/Home/Menu/Exit/Input/Info) don't say why. | `ui/remote.py` `set_tv_enabled` clears the tooltip | Tooltip: "Pair the TV in Setup → Playback targets → Pair TV remote…". | S |
| P2-7 | Raw errors shown to users: "phone remote off ([Errno 98] Address already in use)" and "Command ['gio', 'mount', …] timed out after 30 seconds". | `mainwindow.py` web server start; `platforms/linux.py:75-95` | Translate the common errno and `TimeoutExpired` cases into plain sentences. | S |
| P2-8 | No keyboard shortcuts for playback (Space, ←/→ seek, Ctrl+, for Setup). Desktop transport buttons are glyph-only, with a tooltip but no accessible name. | `ui/remote.py`, `mainwindow.py`; no `QShortcut` anywhere | Add `QShortcut`s and `setAccessibleName`. | M |
| P2-9 | **Half done (stage 3):** polling pauses while hidden. Was: the phone polls every 1.5 s even when the tab is hidden (battery). Season chips are about 33 px tall (under the 44 px touch-target guideline). | `remote.html:615`, `#seasons button` | Pause on `visibilitychange`; add padding. | S |
| P2-10 | **Done (stage 4):** config error offers Open settings folder / Set it aside and start fresh / Quit; damaged history shows a notice. Was: a corrupt `config.json` correctly stops startup without touching the file, but offers no way forward. | `app.py` configuration-error dialog | Add "Open config folder" and "Move it aside and start fresh" buttons. | S–M |

---

## What's covered by automated tests, and what needs real devices

**Covered by the existing suite** (943 tests, isolated, no network or real
config):

- **Config:** load, save and migration; refusing invalid or non-object JSON
  without overwriting it (`test_config*`, `test_server_config_startup`).
- **Playback:** request states, failure and interruption reporting, restart
  and interrupted-playback recovery, observer mode, server handoff
  (`test_playback*`, `test_interrupted_playback`, `test_restart_recovery`,
  `test_observer_mode`, `test_server_handoff`).
- **Transcoding and HDR:** decisions, the 1080p compatibility fallback,
  ffmpeg probing (`test_transcode`, `test_hdr`, `test_cast_compatibility`,
  `test_probe`); these use mocked tools.
- **Library:** parsing (episodes, seasons, extras, samples), the scan cache,
  progress (`test_library`, `test_history`).
- **Setup → Test connection:** per-step timeouts and messages
  (`test_setupcheck`).
- **Pairing and security:** PIN/QR pairing, device revocation, admin codes,
  SPAKE2 link, redirect refusal, adversarial cases (`test_multi_client`,
  `test_pairing_revocation`, `test_securelink`, `test_redirect_credentials`,
  `test_vizgui_*security*`).
- **Phone remote HTTP API and phone media links:** `test_webremote`,
  `test_phone_media`. Before Stage 3, only the page's render and recovery
  functions were checked (`test_remote_request_status`,
  `test_remote_interrupted`). Stage 3 added whole-script tests through
  `tests/phone_harness.js` (`test_phone_connection`). They skip if Node.js
  is missing.
- **Installer and service:** the `--update` path with a fake HOME and fake
  commands, systemd unit rendering and service control
  (`test_installer_update`, `test_service*`); Windows process handling with
  mocks (`test_windows_processes`).

**Found in this audit and now covered by tests:** P0-1, P0-2, P1-1 to P1-10,
and P2-1 to P2-3 (see each item's Status). Setup's Cast discovery is stubbed
for every test, so the suite never runs a real `go-chromecast ls`.

Suite after Stage 3: **1039 passed, 1 skipped**. That's 943 at the audit, 952
after Stage 1, 990 after Stage 2, and 49 new.

**Limits of the automated checks:**

- Layout and focus are checked under Qt's `offscreen` platform with Fusion.
- The phone script runs in Node with a fake DOM, not a browser.

**Needs manual or real-device testing:**

- **Clean installs:**
  - Arch; Debian trixie; Ubuntu 24.04 and the latest release; Fedora with and
    without RPM Fusion.
  - Flatpak on GNOME and KDE, including SMB through gvfs, still untested.
  - Windows 10 and 11: SmartScreen, the Defender firewall prompt, a PC
    without VLC.
- **Upgrade and removal:** upgrade from 0.6.0 and 0.6.1 with an existing
  config and paired phones; reinstall after uninstall; Flatpak →
  native-install side by side.
- **TVs:**
  - Chromecast or Google TV casting.
  - Pairing the TV remote on Vizio SmartCast, Google TV, Samsung and LG.
  - AirPlay (marked experimental).
- **Network failures:** NAS powered off mid-playback, Wi-Fi drop and
  reconnect, TV switched off mid-cast, laptop sleep and resume, phone on a
  guest network or a VPN.
- **Media:** HEVC 10-bit and HDR10/HLG tone mapping on NVENC, VAAPI and
  software encoders; burned-in ASS and PGS subtitles; the 4K → 1080p fallback
  on a slow link; very long files and folder names on a real TV UI.
- **Display:** 1366×768; 1080p at 125/150/175/200%; 4K at 200%; KDE Breeze,
  GNOME (Adwaita/Fusion) and Windows 11 styles (checkbox and focus
  visibility); Wayland and X11 backends.
- **Assistive tech:** Orca or NVDA on the desktop, VoiceOver on iOS Safari,
  TalkBack on Android Chrome; keyboard-only use of Setup and the main window.

---

## Limited-beta readiness checklist

Declare the limited beta ready when every box is ticked.

**Install and remove**
- [x] P0-1 code fix: split PySide6 packages, or a clear Flatpak/pipx
      fallback. Checked once by hand in Debian 13 and Ubuntu 24.04
      containers, including the pipx route.
- [x] Repeatable install check: `packaging/ci/install-check.sh` installs
      with `install.sh` in a fresh container, starts VizGui offscreen and
      uninstalls. `.github/workflows/installer.yml` runs it on installer
      changes and weekly. Passed locally (podman) on Debian 13, Ubuntu 25.10,
      Fedora and Arch; Ubuntu 24.04 and Debian 12 refuse with instructions as
      intended.
- [x] The installer workflow passes on GitHub (Installer #2: all six
      distros).
- [x] Fedora: a failed `dnf install` stops the installer with a clear message
      (P1-11). RPM Fusion's ffmpeg is kept rather than conflicting with
      ffmpeg-free.
- [x] Full install checked on Arch and Fedora (containers: install, start,
      uninstall).
- [ ] Flatpak installs from the repository and plays to a real TV on GNOME and
      on KDE.
- [ ] The Windows installer installs, starts and casts on a clean Windows 11
      VM; uninstall leaves only settings (as documented).
- [x] An uninstall path for every install method: `install.sh --uninstall`
      (keeps the app folder and settings, prints how to delete them), and a
      README section for Flatpak, Windows and pipx.

**First run**
- [x] P0-2 fixed: a missing tool is visible without hovering, and stays
      visible.
- [x] P1-1, P1-2, P1-3 fixed: the discovered TV survives closing Setup (or the
      user is asked), and messages name real buttons and real causes
      (automated tests).
- [ ] The Setup close prompt and the scan messages checked on a real desktop
      and network.
- [ ] A person who has never seen VizGui gets from install to playing a file
      on their TV **without reading the README** (watch at least two people
      do it, and note where they hesitate).
- [ ] The phone pairs by QR on iOS and Android on the first try, on a machine
      with an active firewall.

**Reliability**
- [x] P1-6 fixed: damaged history is kept aside, never overwritten; saves
      are atomic (automated tests). Damaged config was already refused
      without being touched.
- [x] Damaged history and config are explained in the app (P2-10). A
      damaged config offers Open settings folder / Set it aside and start
      fresh (old file kept) / Quit. Damaged history shows a one-time notice
      with the kept file's path.
- [x] P1-7 fixed; the phone shows a disconnected state within about 5 s of
      the server going away, and recovers by itself (automated, mocked
      network).
- [ ] P1-7 checked on real iOS and Android phones: Wi-Fi off and on, the
      computer asleep, the server restarting.
- [ ] The real-device network-failure cases above have each been tried once,
      with the result written down.

**Display and accessibility**
- [x] P1-4 fixed; the main window fits 1366×768 and 1080p at 150%, 175% and
      200% (automated and offscreen renders).
- [ ] P1-4 checked on a real 1366×768 laptop and on 1080p at 150–200% under
      KDE, GNOME and Windows.
- [x] P1-5 fixed.
- [x] P1-8, P1-9, P1-10 fixed (automated).
- [x] Keyboard-only pass, automated: Tab reaches every main-window control
      and cycles; Setup tabs, Save, Cancel and Esc work; focus changes
      pixels on every control type.
- [ ] Keyboard-only pass by a person on native Breeze and Windows 11 styles;
      Orca or NVDA, VoiceOver and TalkBack.

**Support**
- [x] P1-13: README Troubleshooting covers the phone page, TV discovery
      (mDNS), NAS logins, large libraries, playback and scaling.
- [x] Beta testers know how to send Copy diagnostics, and where (README
      "Reporting a problem" and the bug-report form).
- [ ] Testers have been told where to report (send them the issues link
      and [BETA_TESTING.md](BETA_TESTING.md)).
- [ ] The Linux pilot's commit on `main` is recorded and passes CI; testers
      are told to update (`install.sh --update`) only when asked.
- [x] Before Windows or Flatpak testers: beta tags become GitHub
      prereleases and never reach the stable Flatpak channel. A PEP 440
      pre-release version (e.g. `0.8.0b1`, tagged `v0.8.0b1`; the tag must match
      `vizgui.__version__`) is published as a pre-release, not "latest", by
      the release, Windows and Flatpak workflows; the Flatpak repository on
      Pages isn't republished. The update check already ignores prereleases.
      Note: a beta install itself isn't offered updates (`parse_version`
      only reads plain X.Y.Z), so beta testers update when asked.
- [ ] [MANUAL_TESTS.md](MANUAL_TESTS.md) has been run once on Windows 11,
      KDE, GNOME, iOS Safari and Android Chrome.
- [x] Full suite plus `git diff --check` clean; CHANGELOG lists the beta
      fixes.

**Before the public showcase (beyond the limited beta)**
- [x] P1-14: `SECURITY.md` and issue templates (bug form asks for install
      method, system and diagnostics).
- [x] GitHub private vulnerability reporting turned on (SECURITY.md links to
      it).
- [x] P2 naming and visual polish (P2-1, P2-2, P2-3) done.
- [ ] README and store screenshots retaken after the visual changes.
- [ ] Beta feedback triaged; no open P0/P1.

---

## Checked and found fine

- **Long filenames and source names:** the Now Playing title wraps; tree,
  tiles and phone lists elide. Neither widens the window (measured).
- **A damaged `config.json` is never overwritten:** startup stops with the
  path and reason (tested).
- **Test connection never hangs:** every network step has a timeout
  (`setupcheck.py`: 3 s TCP, 5 s folder, 20 s SMB).
- **The phone page builds lists safely:** untrusted names and paths go
  through `textContent` and click closures, never `innerHTML`.
- **The library scan doesn't follow symlinks:** `os.walk` defaults to
  `followlinks=False`, so link loops can't hang it, and unreadable folders
  are skipped.
- **Setup's own size:** its minimum is 672×458, which fits every screen above,
  including 1080p at 200% (960×496 logical; offscreen render).
- **Corrupt `current_playback.json` or library scan cache:** both are
  discarded safely; neither holds user data that can't be rebuilt.
