# Roadmap

Where vizgui is headed: from a working single-user Linux app to something
**anyone can download and use, cross-platform, with ease-of-use and
functionality out of the box.**

Current release: **v0.11.1** · Linux daily-driven, with a redesigned interface
(Qt Quick, now the default; the classic window stays available), a
streaming-style Library, an optional headless server, connected GUI with full Setup, TV remote
keys for Vizio, Samsung, LG and Google TV, an encrypted link for desktops on
other computers, a Flatpak (signed repository on GitHub Pages), an
experimental Windows installer, and experimental native SMB mounting on
Windows and macOS (checked on GitHub's runners). `main` has **2807 passing
tests** (full isolated run: 2026-12-30), covering the Library scanner and API, reconnect,
interrupted-playback recovery, playback-request feedback, HDR tone mapping,
guarded 4K compatibility fallback, SPAKE2 pairing, and the TV remote protocols
(against fake TVs). The `dev` branch is `main` plus experimental
test tooling (AirPlay queue/PSK probes, virtual receiver lab); features land on
`main` first and are merged into `dev`, never the reverse.
The Windows installer passes a CI smoke test and was tried in a Windows 11
virtual machine with a real TV, but not yet on a real Windows PC. VizGui's Windows and macOS platform code, native SMB included,
passes manually started checks on GitHub's Windows Server 2022/2025 and
macOS 15/26 runners (docs/WINDOWS_CI.md, docs/MACOS_CI.md); a Windows 11 PC,
a Mac and a real NAS are still to come. `install.sh` supports
pacman/apt/dnf; AUR recipes are ready, but publication remains blocked.

Phases ship in order; each one is usable on its own. Linux first (that's what
works today), then Windows and macOS.

---

## Release plan (agreed 2026-12-24)

Goals, not promises: a release ships when its items are done, and the order
can change with what testers find. The phases further down keep the detail.

**The aim: watch the server's library on any device in the house.**

- **0.10.0, playback reliability.** Released 2026-12-27: R1–R7 below and what
  the simulated house and the tests on real devices found. Windows stays
  labelled experimental.
- **0.10.1, fixes from an independent review of 0.10.0.** Released 2026-12-27:
  long pauses in "VLC on this PC", subtitles after a resume, settings shared by
  the server and a desktop app, video links of a removed phone. Also a second
  try when a TV gets stuck starting something, found while testing the
  subtitles on a real TV. Next to them, tests with real VLC and ffmpeg: every
  player in the tests was a fake, and the subtitle tests read the command, not
  the picture, so both main bugs got through.
- **0.10.2, from using it.** Released 2026-12-27: Subtitles and Audio buttons
  for "VLC on this PC", going to a time from the phone's position bar, a phone
  Remote tab that fits its screen, and converted videos counted from where they
  really begin, with their sound from there too. The simulated TVs began
  exactly where asked, which real ones don't, so no test had noticed.
- **Released with 0.11.0:** installs and updates that follow releases instead of
  `main` (the `stable` branch), and a random password for VLC's control
  interface.
- **From 0.10.0 on, outside testers.** Other people's TVs, networks and
  libraries, before 1.0 rather than during it, with a short redacted
  bug-report path.
- **Right after 0.10.0, before profiles: make `engine.py` smaller.** Done
  2026-12-27, released with 0.11.0: from 2,504 lines to about 1,970, with no
  change in behavior. The phone and desktop commands, the format fallback and the TV's
  own remote have files of their own (`engine_phone.py`, `engine_formats.py`,
  `engine_tv.py`), "whose place is it" is in `places.py` and explained in
  [docs/WHOSE_PLACE.md](docs/WHOSE_PLACE.md), and the two longest methods are
  named steps now. The code that switches between TVs and VLC stays where it
  is: every value it changes is changed elsewhere too. New features go in files
  of their own where they can.
- **A better simulated TV, alongside it.** `tests/virtual_receiver.py` drives
  the real engine through slow starts, buffering, outages, pause and seek.
  `tests/virtual_house.py` (2026-12-25) goes further: two TVs, the server's
  VLC, two computers with their own and a phone, with start times measured on a
  real TV, and random evenings held against rules (`tests/house_rules.py`). It
  found the switching problems fixed for 0.10.0; run more evenings with
  `VIZGUI_HOUSE_EVENINGS` after any change to playback. Next: what real TVs do
  wrong, such as reporting PLAYING with no picture, and replaying a session
  recorded from a real one. It can't prove what a real TV's decoder or
  firmware does.
- **0.11, whose place and which screen.** Released 2026-12-28. First, soft local profiles (built
  2026-12-27, `profiles.py`): a name and color, no password, email or account;
  each with its own history and Continue watching; a device remembers its
  profile, and playback counts for whoever started it, with no "watching
  together". Nothing changes until a second one is added, and the history so
  far becomes the first one's.
  Then two people watching different things at once (asked for 2026-12-27): a
  playback of its own for each screen, where the server had one for all of
  them, and each phone or window following the screen it picked. Two converted
  videos at once were measured (BACKLOG.md): fine up to 4K, but not when one of
  them is HDR kept at 4K.
  Decided 2026-12-27: anyone can pick any screen and control it. Play on a
  screen someone else is using asks first, saying what's on and how long is
  left, with "Pick another screen" as the main button and "Take over" as the
  smaller one; their place is saved, they're told, and can go on elsewhere. A
  "Don't let others take over" switch for each person, which stops counting
  once their video has been paused for more than 30 minutes. 0.11.0 waits for
  all of this.
  Steps: (1) nothing shared between two TVs, done: address, remote, served
  files, burned-in subtitles and log are each TV's own; (2) an engine for each
  screen, done (`screens.py`): a TV that isn't picked is still followed, with
  its place, next episode and recovery after a restart; (3) everyone picks a screen of their own, the same one on
  all their devices, and a screen that's in use asks first, done: on the server,
  the phone page and the app; (4) two people on two real screens: tried
  2026-12-28 with a Vizio TV and the server's VLC, and all of it worked, but
  what someone had left paused in VLC was replaced without asking. It asks too
  now.
  Asked for 2026-12-28, before others at home use it: someone's own computer
  isn't a screen for everyone, as a TV is. Built the same day (`access.py`):
  each paired phone and computer is someone's, or anyone's, and each
  screen says who can use it. The server's own VLC starts as the first
  person's, TVs as everyone's. What isn't yours isn't shown. It doesn't stop
  someone sitting at the server's computer, or listening in on the Wi-Fi: the
  phone page is plain HTTP.
  Next, after 0.11.1: playing on another computer's VLC, picked by its name,
  and only by people who are allowed to use it. Built 2026-12-30, to be tried
  on real computers.
  Added 2026-12-28 at the user's request: keys for playback and the window,
  with a list (?) and a place to change them (`qmlbridge/keybinds.py`).
- **0.11.1, fixes.** Released 2026-12-30: rows and pages that didn't fit the
  window, one TV by Cast and AirPlay as one screen, and what the simulated
  evenings found.
- **0.12, first use and keyboard.** First-run setup, every main action
  reachable and named for keyboard and screen readers (the shortcuts are in
  0.11), server-side diagnostics (Test connection from the machine that does the
  work).
- **0.13, reading and phone comfort.** Text size, contrast and reduced
  motion settings, narrow windows, phone remote accessibility.
- **0.14, more devices and a queue.** Wider device support first (AirPlay if
  the experiments hold up, other TV types by demand), and a play queue the
  phone can edit. Then subtitle preferences, a playback information panel,
  favorites and a watchlist, local artwork, a mini player.
- **0.15, music.** Play your own music on a speaker, receiver, TV or this
  computer, controlled from the desktop or the phone. Needs the 0.14 queue
  (with shuffle and "play next"), a library by artist and album read from the
  files' tags, cover art, and a history that stays out of Continue watching.
  Songs must follow each other without a long gap: today each file is started
  on its own, so measure that first by playing an album folder from Browse on
  `dev`. Not planned: streaming to a phone away from home.
- **Once outside testers are happy with the new interface, retire the classic
  one**, rather than waiting for the 1.0 freeze: about 5,400 lines. First, the
  config-error dialog gets a new version, and the three helpers the new
  interface borrows from `vizgui/ui/` move out.
- **Before the 1.0 freeze.** Decide whether VizGui is renamed (every new user
  makes it harder). Neither this nor retiring the classic interface belongs in
  a release candidate.
- **1.0 release candidates.** Feature freeze, clean install and upgrade tests
  on each platform, performance baselines, documentation, packaging.
- **After 1.0.** Couch Mode, playlists, translations.

---

## Reliability review, 2026-12-23 (R1–R7)

An outside review of `main` at 73d9a86 listed seven reliability problems,
triaged against that commit the same day. Status is only as strong as the
evidence noted: tests use fakes and loopback; no physical TV or phone yet.

| ID | Problem | Where | Status |
|----|---------|-------|--------|
| R1 | Late work wins: an older start, Next answer or poll could reach VLC, play the wrong item or record its place against the new one | `qmlbridge/localplay.py` | **Fixed** for VLC on this PC (generations, one-at-a-time VLC commands, stale-poll rejection, refresh on return, 60 s start limit). 17 ordering tests fail on 73d9a86, pass now. Still open: a Retry button for a stalled start; the server's own engine paths were not re-audited |
| R2 | Stop near the end counted as finishing and auto-played the next episode | `qmlbridge/localplay.py`, `engine.py`, `playback/targets.py` | **Fixed**: the next episode starts only when this one reached its end, once. Not after Stop (counted from the press, even if the player plays a moment longer), a closed VLC, a lost connection, a failed start or a clip given up on at its start. Being watched (92%) is separate: a TV stopped with its own remote during the credits is watched, but the next one waits. 70 of 72 past auto-plays on a real TV came within seconds of the file's length, so the 30 s allowed is ample. Tests use fake players |
| R3 | One desktop stopping cleared the "a computer is playing" record of another, and an unreadable server status still allowed the post-update restart | `engine.py`, `updates.py`, `qmlbridge/localplay.py` | **Fixed**: each desktop player reports a random per-run id and a count; the server tracks each one with its own 60 s expiry and drops late reports (older desktops: one record per file). A paused desktop counts as playing. The update restarts the server only on a clear "nothing plays"; no answer, refusal or unreadable status keeps it running. Settings → Restart is unchanged. Tests: engine, update check, and two desktops over the real HTTP handler. Not yet run against a real second computer |
| R4 | Up Next matched the playing file by name alone, so another show's `S01E01` could suggest the wrong episode; duplicate releases listed twice; nothing suggested unless the show's page was open | `qmlbridge/library.py`, `webremote.py`, `library.py`, `playback/media.py` | **Fixed**: the server answers `/api/library/next` for the playing file's whole path, from the same order Next, Previous, auto-play and the VLC queue use. Late answers are dropped, and the list clears as soon as the file changes. Desktops connected to a server older than this suggest nothing. Tested with synthetic libraries, over loopback HTTP and in the QML window; not yet against a real library |
| R5 | Phone folder and show views had no request sequencing: a slow folder or show could replace a newer one | `remote.html`, `qmlbridge/library.py`, `qmlbridge/playback.py` | **Fixed**: in each view (folders with search and sources, the detail page, Recent, what to play) the latest action owns the list, breadcrumb, message and errors. The desktop had the same race in two places, library reloads and picking a file, also fixed. Reply-order tests in Node; a slow folder also checked in Chromium |
| R6 | The phone gave up on TV scans after 6 s, while the server's scan takes up to 8 s plus a 2.6 s fallback | `remote.html` | **Fixed**: a scan gets 15 s, can be cancelled, and ends when Settings closes; status polling goes on meanwhile. Not finished, nothing found and cancelled say different things. The phone may only add TVs a scan found, so it points to Add by address on the computer. A 7 s scan checked in Chromium |
| R7 | With Phone / AirPlay chosen, Resume and Start over both played from the start, Recent always cast to the TV, and Browse ignored the saved place on both | `remote.html` | **Fixed**: Library, Browse, search and Recent share one decision, name the screen before playing, and resume from the same place. On the phone the video goes to the place once it's ready and checks it got there. A file the phone can't play offers the TV by name, never by itself. Checked in Chromium with a real video; **not yet on an iPhone or with AirPlay**. Places reached on the phone aren't saved |

---

## Already done (the foundation)

These are the architectural pieces the rest of the roadmap builds on — worth
noting because they make the cross-platform work *additive* instead of a rewrite:

- [x] Modular package (`config` / backends / `sources` / `webremote` / `ui`)
- [x] **Platform abstraction** (`vizgui/platforms/` — a contract + `linux.py`);
      new OSes are a new backend file, not surgery on the app
- [x] **Playback-engine extraction** (`vizgui/playback/` — `PlaybackTarget`
      contract + `CastTarget`/`VlcTarget` adapters); a new target (e.g. DLNA) is
      a self-contained file
- [x] Automated test suite (including offscreen Qt and isolated HTTP checks;
      further real hardware testing is still needed)
- [x] Reliability pass (status bar, startup health check, graceful
      tool-missing handling)
- [x] MIT licensed, generic branding, public repo

---

## Shipped since v0.1.0 (v0.2.0 – v0.5.0)

Feature and hardening work beyond the original roadmap — captured here so the
plan reflects reality:

- [x] **Continue watching** — per-file resume across cast/remux/transcode/VLC
      (desktop button + phone overlay).
- [x] **Audio-track / subtitle / chapter selection** — embedded + sidecar subs;
      burned in on Cast (text + image/PGS), native on VLC; chapter jumps.
- [x] **Cast-session restore** — reattach to an active cast after an app restart.
- [x] **Media search** — recursive, per-source, in both the desktop tree and the
      phone Browse tab; multi-word AND matching; a matching folder collapses to
      one entry instead of dumping every episode.
- [x] **Desktop browser polish** — themed folder/video icons, clean row
      selection, single-click folder expand.
- [x] **Security + reliability fixes** — XSS-safe phone UI (DOM, no innerHTML);
      web-cast paths confined to source roots; corrupted config backed up, not
      wiped; VLC launch/reuse reliability; VLC Continue-watching tracks the real
      file after a native skip.

- [x] **Headless server + connected GUI (v0.4.0)** — shared playback engine,
      server-owned playback, and safe standalone observer mode.
- [x] **Appearance and desktop integration (v0.4.1)** — persistent scaling,
      XWayland compatibility, and a proper application icon.
- [x] **Library (v0.5.0)** — streaming-style desktop and phone Library:
      Continue watching row, show/movie poster grids (TMDB, folder image, or
      video frame), seasons, per-episode progress and next-up episodes.
- [x] **Connected Setup (v0.5.0)** — a connected desktop on the server machine
      manages the server's playback targets and TMDB key.
- [x] **Reliability (v0.5.0)** — server-side source management, coordinated
      recovery across clients, explicit playback request states, seekable
      preparation for compatible media, HDR tone-mapping, and a guarded 1080p
      retry for 4K streams that remain buffering, with Cast startup timings.
- [x] **Experimental AirPlay and phone playback (v0.5.0)** — AirPlay TV
      discovery/pairing/direct playback and MP4/M4V/MOV playback on the phone;
      real-device validation is still outstanding.

Cross-file compatibility preference application remains an explicit
development-only opt-in pending real receiver comparison.
Real-device validation is recorded in the
[hardware checklist](docs/RECOVERY_HARDWARE_TESTS.md).

---

## Reliability milestone (v0.6.0 shipped; open items carry over past v0.7.0)

Finish the reliability work carried over from v0.5.0, and round out the Library.
v0.6.0 shipped everything checked below; the two open items remain.

- [x] **Library title overrides:** rename a show/movie in the app when
      folder-name parsing (or TMDB) picks the wrong title.
- [x] **Large libraries:** saved scan cache and background rescans, so big NAS
      libraries open instantly after the first scan.
- [x] **Library on real hardware:** full episodes played from the Library to
      the TV; next-up and Continue watching advance as expected.

- [ ] **Server disconnect recovery:** GUI reconnection and explicit interrupted
      playback recovery are implemented; complete the real-device recovery matrix.
      GUI disconnects leave playback alone; server outages may interrupt streams.
      Server restarts mid-episode reconnect and resume on the real TV. Seen once
      (2026-12-09): after such a restart the Vizio receiver wedged and failed
      every stream with "Something went wrong" until a wall power-cycle.
- [x] **Multiple connected clients:** isolated tests cover two desktops and the
      phone API sharing one session, concurrent commands, and stale recovery
      requests. Basic real-device controls and client lifecycle were also checked.
- [x] **Playback ownership boundaries:** audited (2026-12-09). Same machine:
      a detected server makes Standalone an observer (no Cast/AirPlay control,
      history, auto-next or recovery choices), and an owner app and the server
      can't both run because both bind the remote port. Connected clients have
      no local engine, so a disconnect can't take over. Another device casting
      to the TV now releases our item with its place saved (no history writes,
      no auto-next). Server-owned VLC (`VIZGUI_DEV_SERVER_VLC=1`) plays on the
      server machine by design.
- [x] **Integration and regression tests:** cover client lifecycle, shutdown,
      reconnects, and direct/remux/transcode restart recovery with fake devices.
- [x] **Explicit playback-request results:** accepted acknowledgements, starting
      feedback, receiver-confirmed playing, and persistent failures across clients.
- [ ] **Real-hardware recovery matrix:** test direct Cast, remux, and transcode
      separately, including paused receivers, expired buffers, network outages,
      and launch failures. See [the checklist](docs/RECOVERY_HARDWARE_TESTS.md).
      Re-run 2026-12-10 on one build: restarts (playing, paused, twice in a
      row), expired buffer, concurrent Resume and bad media all pass, with no
      receiver wedge. Still open: server network outage for direct and MKV.
- [x] **KDE/Hyprland validation:** application name and launcher icons display
      correctly on Hyprland and KDE Plasma.

This is a proposed scope, not a committed release date. One shared server-owned
playback session remains the model; independent simultaneous servers are not
part of this milestone.

---

## Phase 1 — Linux, properly installable (AUR)

Turn "clone + shim + curl a binary" into a real, managed package.

- [x] Add **`pyproject.toml`** so vizgui is a proper installable package
      (entry point, package data for `remote.html`). *Load-bearing: this
      unblocks AUR, Flatpak, and PyInstaller later.*
- [x] Write **stable and rolling PKGBUILDs** (`packaging/`) with dependencies:
      `python pyside6 python-qrcode ffmpeg vlc playerctl gvfs-smb` and
      `go-chromecast-git` (the AUR dependency that builds from Go source).
      Both `vizgui` and `vizgui-git` recipes are prepared; publication is pending.
- [x] Ship a `.desktop` entry and PNG application icons (64/256/512 px),
      including Qt window-icon integration and Linux installer support.
- [x] **Test in a clean Arch container** with nothing pre-installed
      (2026-12-11, `archlinux:latest` in Podman): `go-chromecast-git`, `vizgui`
      (v0.6.0) and `vizgui-git` all build with `makepkg -s`; the installed app
      starts with no errors, writes a fresh config, finds go-chromecast, ffmpeg
      (with libass and tone mapping), VLC and playerctl, and the server refuses
      to start without a target with a clear message.
- [ ] Publish to the AUR. *(Blocked externally: AUR account registration
      freeze. PKGBUILDs are ready in `packaging/`.)*

**Risk:** low. Fastest win; covers the Arch/CachyOS crowd (most early users).

## Phase 1.5 — Release & CI plumbing (cross-cutting)

Needed before AUR/Flatpak can pull versioned tarballs, and before multi-platform
makes manual testing untenable.

- [x] **GitHub Actions**: run the test suite on push/PR
      (`.github/workflows/ci.yml`, Python 3.10 + 3.12).
- [x] A **release process**: push a `v*` tag → `release.yml` builds sdist/wheel
      and cuts a GitHub release (AUR & Flatpak can reference these tags).
- [x] **`CHANGELOG.md`** (keep-a-changelog style).
- [x] Cut tags **`v0.1.0`**, **`v0.2.0`**, **`v0.3.0`**,
      **`v0.4.0`**, **`v0.4.1`**, **`v0.5.0`**, **`v0.6.0`**, **`v0.6.1`**, **`v0.7.0`**, **`v0.8.0`**, **`v0.8.1`**, **`v0.9.0`**, **`v0.10.0`**, **`v0.10.1`**, **`v0.10.2`**, **`v0.11.0`**, and **`v0.11.1`**. The release workflow builds
      sdist/wheel artifacts and creates GitHub Releases from version tags.
- [x] Add a stable `vizgui` PKGBUILD targeting v0.5.0
      (`packaging/vizgui/`), alongside the rolling `vizgui-git`
      (`packaging/vizgui-git/`).

**Risk:** low.

## Phase 2 — "Just works" out of the box

The ease-of-use half. Mostly hardening what already exists.

- [x] **Auto-discover the TV** via mDNS in the wizard (background scan on open;
      fresh setups auto-add found TVs; manual Scan no longer blocks the UI).
- [x] **Every failure path graceful** — audited all network/IO calls; added
      timeouts where missing, surfaced silent remote-key failures, matched the
      firewall command to the running firewall (ufw/firewalld/none). SMB and
      cast paths were already off-thread with clear messages.
- [x] **Zero-config defaults** — fresh config seeds the user's Videos/Music/
      Downloads (those that exist) via `platforms.default_media_dirs()`, so the
      app opens with media to browse. Wizard auto-opens on a genuine first run
      (tracked by `config.FRESH_INSTALL`), with the TV auto-appearing in it.
- [x] A **Test connection** button in Setup: each TV answers (Cast port, AirPlay,
      SmartCast remote keys), each folder or SMB share opens and has videos,
      VLC/go-chromecast/ffmpeg present. Tests unsaved edits; every step has a
      timeout.
- [x] Config **upgrade safety** — load backfills missing keys via setdefault,
      and a present-but-unreadable config is backed up (`.corrupt`) rather than
      silently overwritten, so SMB passwords / phone pairings survive (v0.3.0).

**Risk:** low, high payoff. This is what makes a stranger keep the app.

## Phase 3 — Flatpak (any-distro reach)

- [x] Flatpak manifest (`packaging/flatpak/`) bundling VLC, go-chromecast
      (built from source) and its own ffmpeg 8.1 (libass, zimg, x264, NVENC,
      VAAPI); installs on any distro.
- [x] **The sandbox:** network, read-only host files, gvfs for SMB, and the
      headless server via `flatpak-spawn` + the Background portal (manual
      autostart hint where the desktop has no such portal). Verified: VLC
      playback and its web control, server start/stop across instances.
- [x] **Real hardware (2026-12-10):** discovery inside the sandbox found the
      TV; direct MP4, prepared H.264 MKV, HEVC live NVENC transcode and burned-in
      subtitles all played on the Vizio. (The subtitle test found the runtime's
      ffmpeg lacked libass, hence the bundled ffmpeg.)
- [x] **Own signed repository:** `.github/workflows/flatpak.yml` builds, GPG-signs
      and publishes to https://jm12460.github.io/VizGui/ on each release tag;
      users install from the `.flatpakref` and update with `flatpak update`.
- [ ] SMB shares inside the sandbox (gvfs) are still untested.
- [ ] Flathub: not planned for now. Flathub's submission policy doesn't accept
      AI-generated manifests or AI-opened submissions; the own repository covers
      updates meanwhile.

**Risk:** medium — the sandbox is the first genuinely tricky bit.

## Phase 4 — Windows & macOS backends

`windows.py` / `macos.py` fill the existing platform contract (shared POSIX
process launch factored into `_posix.py`). Pure logic is unit-tested on every
OS. The platform code runs on GitHub's Windows Server 2022/2025 and macOS
15/26 runners (docs/WINDOWS_CI.md, docs/MACOS_CI.md), including SMB sign-ins
to a share on the runner itself; it hasn't run on a Windows 11 PC or a Mac.

- [x] **Windows:** `%APPDATA%`/`%LOCALAPPDATA%` paths; VLC in Program Files; SMB
      via UNC/`WNetAddConnection2W` (was `net use`; checked on Windows Server
      runners, not yet with a real NAS: docs/SMB_NATIVE_VALIDATION.md); firewall
      via `netsh`; no MPRIS; `CREATE_NO_WINDOW` + taskkill tree; hw encode
      nvenc/qsv/amf. The encrypted link's key gets its own ACL (v0.7.0; it
      couldn't be created at all before), and VLC's playing file is followed
      (v0.7.0).
- [x] **macOS:** `~/Library` paths; VLC at `/Applications/VLC.app/...`; SMB via
      NetFS in a helper process → /Volumes (was `osascript`; checked on macOS
      runners against the runner's own file sharing, not yet on a Mac with a
      NAS: docs/SMB_NATIVE_VALIDATION.md); `ifconfig` subnet; no MPRIS;
      hw encode videotoolbox; PTY caster shared with Linux.
- [x] Add `vlc_exe()`/`has_vlc()` to the contract so VLC is found off-PATH.
- [x] Platform unit tests for both backends (`test_platforms.py`).
- [x] Replace the `qrencode` CLI with the **`qrcode` Python lib** so QR pairing
      works on Win/Mac (painted with Qt, no external binary) — done in v0.2.0.
- [x] **Windows transcode/remux:** go-chromecast runs the ffmpeg argument list
      directly (after `--`), no bash script, on every OS. Untested on Windows
      hardware.
- [ ] Verify go-chromecast stays alive on Windows without a PTY (unknown).
- [ ] **Windows-hosted server:** Setup can't fetch the server's admin code
      there (local source administration is Linux-only), so remote
      administration needs a hand-edited `config.json`.
- [ ] **Test suite on Windows:** 62 full-suite tests still fail on Windows,
      all Linux/POSIX test assumptions or Linux-only features apart from four
      window-size checks to look at (docs/WINDOWS_CI.md). The SMB and platform
      tests pass there.

**Risk:** medium — volume of per-OS detail, but the contract says exactly what
to fill. Real-hardware testing is the remaining unknown.

## Phase 5 — Windows & macOS packaging

- [x] **Windows installer:** PyInstaller + Inno Setup per-user
      `VizGui-Setup-<version>.exe`, built and smoke-tested by
      `.github/workflows/windows.yml` on each tag; bundles ffmpeg and
      go-chromecast (pinned checksums), uses an installed VLC.
- [ ] **Windows on real hardware:** install, cast, transcode, subtitles,
      phone remote and update notice on a real PC (checklist in progress).
- [ ] **macOS** .app/.dmg (PyInstaller), same layout as Windows.
- [ ] **Windows one-click updates** (download and run the new installer).
- [ ] **macOS notarization** (Apple dev account, ~$99/yr) to avoid Gatekeeper
      blocks.
- [ ] **Windows signing.** The SmartScreen warning for unsigned builds is
      documented in the README.

**Risk:** medium — signing/notarization is bureaucracy more than code.

---

## The new interface (0.8 → 1.0)

- [x] **Redesigned interface** (Qt Quick), the default since v0.8.0, with the
      classic window one switch away.
- [x] **Every setting native** (v0.9.0): TV remote-key pairing
      for every brand, AirPlay, network shares, a connected server's folders,
      the phone remote's port / firewall / paired devices, Diagnostics, the
      background server, admin codes, servers on other computers, the TMDB
      key and the startup question, in Settings or its own small windows,
      with **Find a setting**.
- [ ] **Config-error dialog** in the new style (the last widgets dialog the
      new interface can show).
- [ ] **Server-side Test connection**: today a connected desktop checks the
      server's TVs from here and notes that its folders aren't checked
      (the server's admin requests time out before a share check can).
- [ ] **Mini player.**
- [ ] **Retire the classic interface** (`vizgui/ui/`, Switch to classic,
      `--ui=classic`) once outside testers are happy with the new one; see
      the release plan.

## Polish & adoption (ongoing)

- [x] **README screenshots** — desktop + phone remote (Remote/Browse) in the
      README. *(A short demo gif is still a nice-to-have.)*
- [ ] **`CONTRIBUTING.md`** + dev-setup notes (it's a public repo now).
- [x] Surface logs easily for supporting non-technical users: the diagnostics
      report can be copied or saved as a file, **Open logs folder** opens the
      logs, and the Windows Start menu has a **VizGui logs** shortcut.

## Deferred / maybe

Considered and intentionally **not** doing yet — revisit only if the project's
shape changes:

- **VAAPI encoder** for AMD GPUs (currently HEVC→TV falls back to CPU libx264).
  Wire up when an AMD user needs it.
- **DLNA target** — designed (SSDP + AVTransport + HTTP server); Chromecast
  covers most TVs for now. Drops in as a new `PlaybackTarget` when needed.
- **Event bus / DI container / config-service-with-listeners / deeper package
  split** — team-of-many patterns; over-engineering for the current scale. The
  Qt signal we already use (`WebBridge`) covers the one place decoupling pays
  off. Revisit only with multiple contributors.
- **Rust rewrite** — separate learning side-project, not a replacement.
