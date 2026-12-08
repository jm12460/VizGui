# VizGui — Development handoff

**Snapshot: 2026-11-01.** Treat the current source, Git history, tests, and
`AGENTS.md` as authoritative if this handoff becomes stale. This is a concise
project summary, not a release note.

## Project

VizGui is a Python/PySide6 local media caster for Chromecast/SmartCast and VLC.
It supports local and SMB media sources, a phone remote, continue-watching,
subtitle/audio/chapter controls, and an optional persistent headless playback
server with connected desktop clients. The server owns one playback session;
standalone observer mode must not seize or stop server-owned Cast playback.

The latest release is **v0.4.1**. Newer playback reliability, source-management,
HDR, and compatibility work is in the unreleased development branch; no newer
release tag exists. Linux is the supported platform. Windows and macOS backends
are experimental and have not been validated on real hardware.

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
  returned to clients.

## Verification and open checks

The main checkout's full test run passed 540 tests on 2026-11-01; the count is
also recorded in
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

Near-term product ideas are tracked in [BACKLOG.md](../BACKLOG.md), including
output-format compatibility learning and an isolated virtual receiver lab for
cross-file policy regression tests. The learned preference can be reset by
retrying original resolution. A simulator cannot prove real decoder, firmware,
first-visible-frame timing, or network behavior.

## Architecture

- `vizgui/engine.py`: Qt-independent playback lifecycle, requests, polling, and
  recovery coordination.
- `vizgui/playback/`: target adapters, media probes, seekable preparation, and
  Cast/VLC behavior.
- `vizgui/platforms/`: Linux, Windows, and macOS operating-system backends.
- `vizgui/server.py`, `server_client.py`, and `remote_controller.py`: headless
  server and connected desktop/phone coordination.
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
