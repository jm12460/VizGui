# VizGui — Development handoff

**Snapshot: 2026-12-27.** Treat the current source, Git history, tests, and
`AGENTS.md` as authoritative if this handoff becomes stale. This is a concise
project summary, not a release note.

## Project

VizGui is a Python/PySide6 local media caster for Chromecast/SmartCast and VLC.
It supports local and SMB media sources, a streaming-style Library (posters,
per-show progress, next-up), a phone remote, continue-watching,
subtitle/audio/chapter controls, and an optional persistent headless playback
server with connected desktop clients. The server owns a playback session for each screen;
standalone observer mode must not seize or stop server-owned Cast playback.

The latest release is **v0.11.1** (2026-12-30), fixes: rows, pages and posters
that didn't fit the window, one TV by Cast and AirPlay as one screen, skips made
while something starts, and what the simulated evenings found.
v0.11.0 (2026-12-28): people with a history each
(`vizgui/profiles.py`), an engine for every screen so two people can watch
different things (`vizgui/screens.py`), whose each device is and who gets to
which screen (`vizgui/access.py`, `vizgui/devices.py`), the window's keys
(`vizgui/qmlbridge/keybinds.py`), and a random password for each VLC. Whose
place counts is explained in [WHOSE_PLACE.md](WHOSE_PLACE.md); what three
reviews found is in `tests/test_two_people.py`, `test_private_changes.py`,
`test_changed_meanwhile.py` and `test_last_review.py`.
v0.10.2 (2026-12-27): repackaged videos counted from
the keyframe they begin at (`transcode.stream_began`, `Engine._stream_begins`),
with their sound from there; tracks for "VLC on this PC"
(`vizgui/qmlbridge/localtracks.py`); the phone's position bar and fitting Remote
tab; the time bubble (`SeekBar.qml`).
v0.10.1 (2026-12-27), fixes: long pauses in "VLC on
this PC" (`vizgui/streamrelay.py` reconnects from the next byte), text
subtitles timed from where the video starts, one more try when a TV gets stuck
starting (`Engine._try_stuck_start`), saves that keep what another VizGui
process changed, and video links that end with their device.
v0.10.0 (2026-12-27), playback reliability:
"Continue here" between screens (window and phone page), a connected
computer's own VLC as a target ("VLC on this PC"), one newest place per file
(`vizgui/places.py`), and the switching, stopping and takeover fixes found
with the simulated house (`tests/virtual_house.py`, `tests/house_rules.py`:
run more evenings with `VIZGUI_HOUSE_EVENINGS`).
v0.9.0 (2026-12-22): every setting native in the new
interface's Settings (see below), Find a setting, episode restart, the source
menu, plain-text names (a TV advertising an HTML name could make the window
fetch a URL), and the installer pulling in Qt Quick on Debian and Ubuntu.
v0.8.1 (2026-12-21) fixed the now-playing artwork placeholder in v0.8.0
(2026-12-21): the redesigned interface
(`vizgui/qml`, bridged to the engine by `vizgui/qmlbridge`), now the default,
with the classic window behind Settings → Appearance or `--ui=classic`;
episode frames (`/api/still`), TMDB episode names, MPRIS media keys, movie
pages (`/api/library/movie`), the 4K-H.264 1080p fallback and the stale
reattach fix; the phone remote restyled to match. v0.7.0 (2026-12-13) brought native SMB mounting on Windows
(`WNetAddConnection2W`) and macOS (NetFS helper), experimental and checked on
GitHub's Windows and macOS runners; Next/Previous across episode folders;
Windows fixes for the encrypted link and VLC; refused redirects, stricter
pairing codes and atomic credential saves; fast large libraries with resumable
first scans; installer hardening. v0.6.1 (2026-12-11) brought pairing security fixes (one-time
phone PIN, credential-rotation revocation, scan-only phone addcast,
anti-framing headers, pinned CI), an experimental Windows installer, a signed
Flatpak repository with its own ffmpeg, Setup → Test connection, and fixes
from the 2026-12-10 real-TV recovery matrix. v0.6.0 (2026-12-10) brought TV
remote keys for Samsung, LG and Google TV alongside Vizio, an encrypted SPAKE2/TLS link and per-device keys
for desktops on other computers, volume keys for every target, update notices,
Copy diagnostics, a faster Library for big collections, a Flatpak build, and
live transcoding without a bash script. v0.5.0 (2026-12-09) brought the
Library and connected-mode Setup. Linux is the supported platform.

Since v0.9.0, every setting the classic Setup window had
is native in the new interface's Settings, and nothing there opens the classic
window any more. How it's built:

- `vizgui/setupflows/`: multi-step setup with no interface code. A flow is a
  generator that yields `Ask` (a question, text field or choices), `Form`
  (several `Field`s) and `Work` (a slow call the driver runs off the UI
  thread, sending back its result or throwing its exception in), and ends with
  `Done(result)` or `Failed`. `run_sync` drives one in tests. Modules:
  `tvpairing` (Vizio, Samsung, LG, Google TV), `airplay`, `shares`, `phone`,
  `server` (service summary, pairing with another computer's server, admin
  codes), `diagnostics`. The classic window uses their helpers too, so the
  logic exists once.
- `vizgui/qmlbridge/flows.py` (`FlowModel`) runs any flow for `FlowWindow.qml`;
  every extra window builds on `AppWindow.qml` (dialog, ground colour, an arrow
  cursor everywhere, for Hyprland).
- Simple settings are data: `qmlbridge/schema.py` (`Setting`: toggle, choice,
  text or buttons) and `qmlbridge/settings_rows.py` (the entries), drawn by
  `SettingsPage.qml`'s `DataRow` and searched by its Find box.
- Models per area: `setup` (TVs, this PC's folders and shares, VLC on the
  server, TMDB key), `server_sources` (a connected server's sources),
  `phone` (pairing, port, firewall, devices), `server` (background service,
  admin code, other computers' servers), `diagnostics`, `startup` (the "a
  server is running" question, `StartupWindow.qml`, remembered in appearance
  `startup_choice`).

Left before the classic interface can be removed: the config-error dialog
(`app.config_error_dialog`) is still a widgets dialog.

Branches: `main` holds everything that works and is what the maintainer's app
and headless server run; its version is the next release's `.dev0`. `stable`
is the newest release, moved by `release.yml` and by nothing else:
`install.sh`, the Update button and pipx installs follow it. `dev` is `main` plus one commit of experimental test
tooling (AirPlay queue/PSK probes, the Sony script, the virtual receiver lab).
Build features on `main`, then merge `main` into `dev`; never merge `dev` into
`main`. Windows and macOS backends are experimental: their platform code,
native SMB included, passes the manually started **Windows native checks** and
**macOS native checks** workflows on GitHub's runners (`docs/WINDOWS_CI.md`,
`docs/MACOS_CI.md`; never start them without the maintainer's go-ahead), but
hasn't run on a Windows 11 PC, a Mac or a real NAS
(`docs/SMB_NATIVE_VALIDATION.md`).

## Current playback behavior

- Playback requests report accepted, starting, playing, or failed. A new launch
  is confirmed against receiver state, and verifiably unrelated senders cannot
  confirm a request.
- Interrupted playback recovery is shared across the desktop and phone. Resume
  and dismissal choices resolve other clients' prompts; stale choices are
  rejected. Reconnection preserves the last confirmed position and paused state.
- Compatible H.264/AAC media can be prepared as a temporary seekable MP4.
  Transcoded HDR10/PQ and HLG are tone-mapped to SDR BT.709 when FFmpeg has
  `zscale`; Dolby Vision Profile 5 is not covered by the current detection.
- An eligible 4K transcode that remains buffering can retry at 1080p after
  sustained, repeated buffering from the verified VizGui sender. A confirmed
  choice is remembered per target and file. The recent Vizio test used this
  early path, with playback starting about 35 seconds after the request. The
  engine logs monotonic timing for the combined probe, preparation, receiver
  handoff, caster launch, first owned buffering, retry, and confirmed PLAYING.
  Cast status cannot reveal the physical first visible frame. Cross-file
  output-format observations are bounded and private, but their application is
  disabled unless `VIZGUI_DEV_CROSS_FILE_COMPAT=1` is set for the development
  server.
- Continue Watching now saves the previous VLC playlist item on a native path
  change and uses the new item's title. Paused items remain visible; an actively
  playing item is omitted from the list. This passed focused regression tests
  and was confirmed during dev playback with two retained episode entries.
- Source administration from a connected desktop uses a same-user Linux Unix
  socket; phone tokens cannot administer sources and SMB credentials are not
  returned to clients. The same socket serves `setup_get`/`setup_save` for
  connected Setup (playback targets and the TMDB key).
- The Library (`library.py`, `artwork.py`, `ui/library.py`, phone Library tab)
  scans sources with a 10-minute cache and derives progress from
  `history.json`. `/api/library`, `/api/library/show` and `/api/art` are
  token-authenticated. Posters are cached under `~/.cache/viz-gui/library/`;
  TMDB is used only when a key is configured. `localmeta.py` reads Kodi-style
  `.nfo` files during the scan (stored on each item as `nfo` and on episodes
  as `title`/`overview`) and a movie file's description tag on its page; an
  `.nfo` title outranks TMDB's name.

## Verification and open checks

The isolated clone's full test run of `main` passed 2807 tests on 2026-12-30;
the count is also recorded in
[`ROADMAP.md`](../ROADMAP.md). Automated tests use mocks and temporary state;
they do not validate TV firmware or codecs. See
[the hardware checklist](RECOVERY_HARDWARE_TESTS.md) for observed Vizio 4K
playback/recovery behavior and untested scenarios.

Still open:

- Confirm the new early fallback does not downgrade a 4K stream that is merely
  slow to start. This Vizio has failed the tested direct 4K samples, so it may
  not be able to verify that edge case.
- Test AMD/Intel VAAPI encoding and real subtitle-burn casting on the AMD
  machine; prior use there was VLC-only.
- Investigate receiver codec/profile limits behind direct 4K black screens.
- Compare same-profile second-file startup before and after a learned preference
  on the Vizio; the dev-only preference must not become default until its
  startup benefit and failure attribution are measured.
- Reduce the observed 4K retry and live-transcode seek delays without weakening
  receiver-ownership safeguards.
- Complete KDE/Hyprland validation and the remaining direct/remux outage matrix.
- Library: in-app title overrides for misparsed names, and a full-episode TV
  test of next-up and Continue watching.

Near-term product ideas are tracked in [BACKLOG.md](../BACKLOG.md), including
output-format compatibility learning and an isolated virtual receiver lab for
cross-file policy regression tests. The learned preference can be reset by
retrying original resolution. A simulator cannot prove real decoder, firmware,
first-visible-frame timing, or network behavior.

## Architecture

- `vizgui/engine.py`: Qt-independent playback lifecycle, requests, polling, and
  recovery coordination.
  `Engine` inherits its less entangled parts:
  `engine_phone.py` (phone and connected-desktop commands), `engine_formats.py`
  (going to 1080p) and `engine_tv.py` (the TV's own remote). A test that
  replaces a name the engine uses does it with `tests/engine_parts.py`.
- `vizgui/screens.py`: the server's engines, one for each screen, so different
  things can play at once. Everyone has picked one of them (`Screens.of(who)`),
  the same on all their devices. Play where someone else is watching is refused
  with what they watch, until it's a take-over (`Engine._play_for`);
  `ScreenEngine` replaces what an engine that goes from screen to screen (the
  desktop app's) does when another one is picked. What they share is in
  `Common` (engine.py) and the `Book` (places.py).
- A target's number changes when one before it is removed. To tell later
  whether it's still the same screen, keep `engine.where()`, not `target_index`.
  A window's list of targets has a revision (`source_admin.py`): an older one
  isn't saved.
- `vizgui/profiles.py`: the people who watch. Each has a history file of their
  own (`history-<id>.json`; the first person's stays `history.json`). Anything
  that reads or saves a place takes `who`.
- `vizgui/access.py`: whose a paired device is and who gets to which screen
  (`target["people"]`: `"everyone"`, or ids with spaces between; without it,
  VLC is the first person's and the rest everyone's). `webremote.py` puts
  `who`, `sure` and `locked` in every command from the device's own key, over
  whatever the request said, and `web_do` starts with `kept_from`; what a
  device may see goes through `access.shown`. With one person all of it is off.
  A new way to reach another screen has to ask `access.may_use` too, and so
  does anything that belongs to a TV but works from elsewhere: its remote stays
  with VLC (`tv_index`), a scan finds it (`access.hides`). The classic window can't say whose a new phone is: that's in the current one.
- `vizgui/places.py`: whose place in a file counts, explained in
  [WHOSE_PLACE.md](WHOSE_PLACE.md).
- `vizgui/playback/`: target adapters, media probes, seekable preparation, and
  Cast/VLC behavior.
- `vizgui/platforms/`: Linux, Windows, and macOS operating-system backends.
- `vizgui/server.py`, `server_client.py`, and `remote_controller.py`: headless
  server and connected desktop/phone coordination.
- `vizgui/library.py`, `artwork.py`, and `ui/library.py`: Library scanning,
  progress, posters, and the desktop Library view.
- `install.sh`, `packaging/`, and `pyproject.toml`: Linux install/update and
  package metadata.

## Workflow and safety

Read the repository `AGENTS.md` before changes. Preserve unrelated work and
real configuration. Never restart, stop, or modify the live headless server or
interrupt a server-owned Cast session without explicit approval. Use temporary
directories and mocks for tests. Do not commit, push, merge, tag, or publish
without explicit user authorization.

Run `python -m pytest -q` and `git diff --check` for code changes. Installer
changes also require `bash -n install.sh` and isolated-HOME tests with fake
commands. Report automated results separately from hardware verification.
