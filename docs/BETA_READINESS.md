# Beta readiness audit

Audit of VizGui 0.6.1 plus the unreleased security fixes (`main` at `9f734d1`),
done on 2026-12-11 before a small external beta and a later public showcase.
It reviews the product as a new user would meet it. No production code,
configuration or running service was changed. This file is the only change.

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

## Progress

| Stage | Items | State |
|---|---|---|
| 1 | P0-1, P0-2 | Fixed, uncommitted. |
| 2 | P1-1, P1-2, P1-3, P1-5, P1-6 | Fixed, uncommitted. |
| 3 | P1-4, P1-7, P1-8, P1-9, P1-10 | Not started. |
| Later | P1-11 to P1-14, P2 | Not started; see the checklist. |

Each item below has a **Status** line that separates what automated tests
verified from what still needs a person, a real desktop or a real TV.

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

---

## P2: optional polish

| # | Issue | Evidence / where | Fix | Size |
|---|---|---|---|---|
| P2-1 | The name appears five ways: window `vizgui`, `vizgui — Connected`, dialog `viz-gui Setup`, phone `viz remote`, login text "the viz app", firewall hint "restart viz-gui". | `mainwindow.py:73,294`; `dialogs.py:127`; `remote.html:4,137,152`; `dialogs.py` `_upd_web` | Use "VizGui" everywhere users see it. | S |
| P2-2 | Labels draw dark rectangles inside cards ("Media", "NOW PLAYING", "Nothing playing.", "→"), visible in renders. | `theme.py`: `QMainWindow, QWidget { background: … }` also matches `QLabel` | Add `QLabel { background: transparent; }`. | S |
| P2-3 | The empty Library says "No videos found in your sources." with no next step. The phone says "No sources configured." | `ui/library.py:449`, `remote.html` `loadSources` | Add "Add a folder in ⚙ Setup → Sources" with a button. | S |
| P2-4 | Default sources include `~/Music` (rarely holds video) and `~/Downloads` (large, untidy). | `platforms/linux.py:36-42` (`default_media_dirs`) | Default to Videos only, and suggest the others in Setup. | S |
| P2-5 | First-run Setup opens on Sources, while the Cast discovery result appears on Playback targets. | `SetupDialog.__init__`, `_autoscan` | On first run, open on Playback targets after discovery, or show a summary line above the tabs. | S |
| P2-6 | Disabled TV keys (Back/Home/Menu/Exit/Input/Info) don't say why. | `ui/remote.py` `set_tv_enabled` clears the tooltip | Tooltip: "Pair the TV in Setup → Playback targets → Pair TV remote…". | S |
| P2-7 | Raw errors shown to users: "phone remote off ([Errno 98] Address already in use)" and "Command ['gio', 'mount', …] timed out after 30 seconds". | `mainwindow.py` web server start; `platforms/linux.py:75-95` | Translate the common errno and `TimeoutExpired` cases into plain sentences. | S |
| P2-8 | No keyboard shortcuts for playback (Space, ←/→ seek, Ctrl+, for Setup). Desktop transport buttons are glyph-only, with a tooltip but no accessible name. | `ui/remote.py`, `mainwindow.py`; no `QShortcut` anywhere | Add `QShortcut`s and `setAccessibleName`. | M |
| P2-9 | The phone polls every 1.5 s even when the tab is hidden (battery). Season chips are about 33 px tall (under the 44 px touch-target guideline). | `remote.html:615`, `#seasons button` | Pause on `visibilitychange`; add padding. | S |
| P2-10 | A corrupt `config.json` correctly stops startup without touching the file, but offers no way forward. | `app.py` configuration-error dialog | Add "Open config folder" and "Move it aside and start fresh" buttons. | S–M |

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
  `test_phone_media`. The page's JavaScript itself is **not** tested.
- **Installer and service:** the `--update` path with a fake HOME and fake
  commands, systemd unit rendering and service control
  (`test_installer_update`, `test_service*`); Windows process handling with
  mocks (`test_windows_processes`).

**Found in this audit and now covered by tests:** P0-1, P0-2, P1-1, P1-2,
P1-3, P1-5 and P1-6 (see each item's Status). Setup's Cast discovery is now
stubbed for every test, so the suite never runs a real `go-chromecast ls`.

**Found in this audit, not yet covered by tests:** P1-4 (minimum size), P1-9
(combo-box focus) and P1-10 (contrast). Each fix should add the matching test.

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
- [ ] Repeatable CI job running the apt and dnf branches in clean Debian,
      Ubuntu and Fedora containers (not done: stage 1 was a one-off local
      check).
- [ ] Fedora: a failed `dnf install` stops the installer instead of carrying
      on (`|| true`, P1-11).
- [ ] Full install checked on Arch and Fedora (only package names were
      checked).
- [ ] Flatpak installs from the repository and plays to a real TV on GNOME and
      on KDE.
- [ ] The Windows installer installs, starts and casts on a clean Windows 11
      VM; uninstall leaves only settings (as documented).
- [ ] An uninstall path is documented for every install method (P1-11, P1-13).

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
- [ ] Damaged history and config are explained in the app, not only in the
      log and diagnostics (P2-10).
- [ ] P1-7 fixed; the phone shows a disconnected state within about 5 s of
      the server going away, and recovers by itself.
- [ ] The real-device network-failure cases above have each been tried once,
      with the result written down.

**Display and accessibility**
- [ ] P1-4 fixed; the main window fits 1366×768 and 1080p at 150%.
- [x] P1-5 fixed.
- [ ] P1-8, P1-9, P1-10 fixed.
- [ ] Keyboard-only pass: Setup and the main window can be used without a
      mouse, and the focus is always visible.

**Support**
- [ ] P1-13: Troubleshooting section published.
- [ ] Beta testers know how to send Copy diagnostics, and where.
- [ ] Full suite plus `git diff --check` clean; CHANGELOG lists the beta
      fixes.

**Before the public showcase (beyond the limited beta)**
- [ ] P1-14: `SECURITY.md` and issue templates.
- [ ] P2 naming and visual polish (P2-1, P2-2, P2-3) done; screenshots
      retaken afterwards.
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
- **Setup's own size:** its minimum is 672×458, which fits every screen above
  at 100%.
- **Corrupt `current_playback.json` or library scan cache:** both are
  discarded safely; neither holds user data that can't be rebuilt.
