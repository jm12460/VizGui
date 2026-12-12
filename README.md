# VizGui

[![CI](https://github.com/jm12460/VizGui/actions/workflows/ci.yml/badge.svg)](https://github.com/jm12460/VizGui/actions/workflows/ci.yml)

Cast your own video files to a Chromecast or Vizio SmartCast TV, or play them
in VLC, with a streaming-style Library, an on-screen TV remote and a phone
remote. No account, no subscription: everything stays on your network except
optional poster lookups and the daily update check.

![VizGui desktop app: the Library with Continue watching, and the TV remote](docs/screenshots/library.png)

<p align="center">
  <img src="docs/screenshots/phone-library.png" width="31%" alt="Phone remote: the Library">
  &nbsp;
  <img src="docs/screenshots/phone-remote.png" width="31%" alt="Phone remote: playback and TV keys">
</p>

## Install

### Linux (Arch, Debian/Ubuntu, Fedora)

One command installs the dependencies, go-chromecast, the app, a `viz-gui`
launcher and an app-menu entry (it detects `pacman`, `apt` or `dnf`):

```
bash <(curl -fsSL https://raw.githubusercontent.com/jm12460/VizGui/main/install.sh)
```

Or clone first and run the script:

```
git clone https://github.com/jm12460/VizGui.git ~/Projects/vizgui
bash ~/Projects/vizgui/install.sh
```

On **Fedora**, VLC and the full ffmpeg build come from
[RPM Fusion](https://rpmfusion.org/): enable it, then
`sudo dnf install vlc ffmpeg`.

On **Debian and Ubuntu** the script needs Debian 13 (trixie) or Ubuntu 25.10
or newer, the first releases that package PySide6. On Debian 12, Ubuntu 24.04
and older it stops before installing anything and explains the two
alternatives: the [Flatpak](#flatpak-any-distro), or a `pipx` install (see
[Other distros / manual](#other-distros--manual)).

To update, run `bash ~/Projects/vizgui/install.sh --update`. It updates the
checkout and refreshes the launcher and icons, but skips dependencies and never
restarts a running server. (A plain `git pull` updates only the source. For a
custom location, set `VIZGUI_DEST` to the checkout path.)

### Flatpak (any distro)

Install from VizGui's own Flatpak repository; updates then come through
`flatpak update` or your software center:

    flatpak install --user https://jm12460.github.io/VizGui/io.github.jm12460.VizGui.flatpakref

Builds are signed (key `B5037F6F3BE48A56F9F7338A39A5A755E8545E60`) and use the
Qt runtime from Flathub. Each release also has a single-file
`vizgui-<version>.flatpak`, which doesn't update itself. The Flatpak bundles
VLC, go-chromecast and its own ffmpeg (subtitles, HDR tone mapping, NVENC and
VAAPI).

How the Flatpak differs from a normal install:
- Media folders are readable anywhere (read-only); SMB shares use your
  desktop's gvfs.
- The background server starts at login through your desktop's background-apps
  permission (GNOME, KDE) instead of a systemd service. On desktops without one
  (Hyprland, Sway, …) add `flatpak run --command=vizgui-server
  io.github.jm12460.VizGui --no-print-pin` to your autostart.
- VLC plays in its own plain video window (through XWayland on Wayland).
- Settings are separate from a normal install, and updates come from
  `flatpak update`, not the in-app button.

### Windows (experimental)

Download `VizGui-Setup-<version>.exe` from the
[latest release](https://github.com/jm12460/VizGui/releases/latest) and run it.
It installs for your user only (no administrator prompt) and includes ffmpeg and
go-chromecast. Install [VLC](https://www.videolan.org) if you want to play on
the PC itself; casting doesn't need it.

The installer isn't code-signed yet, so SmartScreen may say "Windows protected
your PC": choose **More info → Run anyway**. Windows support is new and lightly
tested; please report problems with the report from Setup → **Copy
diagnostics…** (the Start menu's **VizGui logs** works even if the app won't
start). The background server is Linux-only.

### Other distros / manual

Install `python3`, `ffmpeg`, `vlc`, `playerctl`, `gvfs` (for SMB) and the
[`go-chromecast`](https://github.com/vishen/go-chromecast) binary on your
`PATH`, then `pipx install git+https://github.com/jm12460/VizGui.git` (pipx
downloads PySide6 and VizGui's other Python packages; on Debian/Ubuntu also
install `libxcb-cursor0`). Or install PySide6, `qrcode` and `cryptography`
yourself and run `python -m vizgui` from a clone. Missing tools are reported
in the app.

## Getting started

Launch **VizGui** from your app menu (or run `viz-gui`). The first run finds
your media folders and opens the setup wizard, which discovers your TV and shows
the firewall command for your system. No config files to edit by hand.

- **Test connection** (Setup) checks that each TV answers and each folder or
  NAS share opens, with a plain-English fix for anything that fails.
- **Phone remote:** scan the QR code in Setup → Phone Remote.
- **Something wrong?** Setup → **Copy diagnostics…** makes a redacted report to
  attach to a bug report; **Open logs folder** opens the logs.

## Features

- **Library:** Continue watching, poster grids of Shows and Movies, and show
  pages with per-episode progress and the **next-up** episode. Episodes are
  grouped from file and folder names (`S01E02`, `1x02`, `EP12`, `Season 2`).
  Posters come from [TMDB](https://www.themoviedb.org/) if you add a free key in
  Setup → Library (only titles are sent), otherwise from `poster.jpg` /
  `folder.jpg` / `cover.jpg` or a frame of the video.
- **Plays almost anything on Cast:** H.264 MP4 is sent directly, H.264 MKV is
  remuxed on the fly, and HEVC/x265 (including 10-bit) is transcoded live,
  using a hardware encoder when one works. HDR10 and HLG are tone-mapped to SDR.
  If a 4K transcode keeps buffering, VizGui can drop to 1080p and remember that
  for the file and TV.
- **Two ways to watch:** cast to a Chromecast / SmartCast TV, or play on this PC
  in VLC.
- **Subtitles, audio tracks and chapters** from the desktop or the phone
  (subtitles are burned in on Cast, native in VLC).
- **Resume anywhere:** remembers where you stopped in each file, reconnects to
  an active cast if the app restarts, and keeps a Recent list for resume or
  replay.
- **TV remote:** power, input, volume, D-pad, menu/back/home and playback keys.
  Pair the TV in Setup → Playback targets → **Pair TV remote…**: Vizio
  SmartCast, Google TV / Android TV (needs the optional `androidtvremote2`
  package, `python-androidtvremote2` on the AUR), Samsung or LG. Volume and mute
  work without pairing too.
- **Phone remote:** a mobile web page with Library, Browse, playback controls
  and Continue watching. Each phone gets its own key, removable in Setup → Phone
  Remote → Paired devices.
- **Media sources:** local folders, mounted drives, or SMB shares mounted on
  demand (no root, no manual mounting).
- **Auto-play next** through a folder, with previous/next.
- **Update notice:** once a day VizGui checks GitHub for a newer release (no
  personal data sent); **Update and restart** updates a git clone or pipx
  install. Turn it off in Setup → Appearance (headless server:
  `"updates": {"check": false}` in `config.json`).

### Experimental: AirPlay

- **Desktop AirPlay:** `python -m pip install '.[airplay]'` in the Python
  environment that runs VizGui, then Setup → Playback targets → **Add AirPlay**.
  Plays MP4, M4V and MOV the TV supports; H.264 MKVs up to 1 GiB are converted
  to a temporary MP4 first (needs FFmpeg and cache space). Pause, seeking,
  resume, subtitles and audio tracks aren't available, and some TVs can't
  confirm that playback started. If pairing fails, try **Add AirPlay 1
  (compatibility)**. Still needs real-device testing.
- **Phone / AirPlay:** in the phone remote's Browse tab choose **Phone /
  AirPlay**, play an MP4, M4V or MOV, and pick AirPlay in the iPhone's video
  controls. No transcoding, progress or track selection. The temporary link
  lets anyone who has it fetch that one file for six hours or until VizGui
  closes.

## Headless server (Linux)

VizGui can also run as a background server that keeps casting without a
window, on an always-on PC. Set up a TV and the phone remote in the desktop app
first, then use **Setup → Server → Install and start**. It installs a systemd
*user* service (no root) with Restart, Stop/Start and Remove; a service file
you wrote yourself is never replaced without asking. Updating VizGui never
restarts the server. Manual setup: `python -m vizgui.server`.

When a server is running, the desktop asks whether to **Connect to Server**
(browse and control the server's playback) or **Run Standalone**.

A desktop on **another computer** pairs with the server's phone PIN (Setup →
Server → Connect to a server on another computer…), then enters the server's
**admin code**, shown only on the server machine, to manage sources, TVs and
pairing. It talks to the server over an encrypted port (8951 by default; open
it along with 8950 in the server's firewall).

See [server setup and recovery](docs/SERVER_SETUP.md) for everything else:
manual service files, managing sources and TVs remotely, VLC on the server,
reconnection and recovery.

## Security and privacy

- No account, no cloud: settings (`config.json`, readable only by you), watch
  history and artwork stay on your machine.
- Phones pair with a QR code or PIN, and the PIN changes after every pairing
  (the phone page is plain HTTP, so an overheard PIN is already used up).
- Desktops on other computers use an encrypted, certificate-pinned connection,
  and the PIN and admin code never cross the network
  ([how pairing works](docs/PAKE_DECISION.md)).
- Phones can only control playback, and saved SMB passwords are never sent to
  any client.

## Appearance and accessibility

Setup → **Appearance** sets the scale (system default, or 100–200%) and the
display backend (Automatic, Wayland, or X11/XWayland). If scaled dropdowns look
misplaced on Wayland, try X11/XWayland. Changes that need a restart say so; a
running server doesn't need one.

## Files and logs

| | Settings | Logs |
|---|---|---|
| Linux | `~/.config/vizgui/config.json` | `~/.cache/viz-gui/` |
| Flatpak | `~/.var/app/io.github.jm12460.VizGui/config/vizgui/` | `~/.var/app/io.github.jm12460.VizGui/cache/viz-gui/` |
| Windows | `%APPDATA%\vizgui\` | `%LOCALAPPDATA%\vizgui\logs` |
| macOS | `~/Library/Application Support/vizgui/` | `~/Library/Logs/vizgui` |

Setup → Copy diagnostics… → **Open logs folder** opens the right one.

## Platform support

**Linux** is fully supported. Windows is experimental (installer above), and
macOS has an untested backend. OS-specific code (paths, SMB, processes,
firewall, hardware encoders, VLC) lives in `vizgui/platforms/`.

## Development

```
python -m pytest -q          # needs pytest; Qt checks run offscreen
```

Tests use fake playback devices, temporary config and loopback servers; they
never touch a real TV, server or your settings. Some checks use Node.js or
FFmpeg when available.

```
vizgui/
  app.py              desktop entry point
  server.py           headless server entry point
  engine.py           playback engine shared by both
  ui/                 Qt GUI: main window, Library, remote, Setup dialogs
  webremote.py        phone web server + JSON API (remote.html)
  server_client.py    desktop-to-server client
  securelink.py       encrypted desktop link: TLS + SPAKE2 pairing
  devices.py          paired phones/desktops (hashed tokens)
  attempts.py         wrong-code attempt limits
  playback/           Cast / VLC / AirPlay targets + media helpers
  transcode.py        live remux/transcode + subtitle burn-in
  chromecast.py       go-chromecast wrapper + device scan
  tvremote/           TV remotes: SmartCast, Android TV, Samsung, LG, Wake-on-LAN
  library.py          Library scan; artwork.py posters
  sources.py          local folders + on-demand SMB mounts
  history.py          continue-watching + active-cast restore
  config.py, paths.py settings, directories, logging
  diagnostics.py      redacted report; setupcheck.py Test connection
  service.py          systemd user service / Flatpak background portal
  platforms/          OS integration (linux / windows / macos)
```

Packaging: the Windows installer is built by `.github/workflows/windows.yml`
(PyInstaller + Inno Setup, `packaging/windows/`), and the Flatpak by
`.github/workflows/flatpak.yml` on each release tag. To build the Flatpak
yourself:

    flatpak install --user flathub org.flatpak.Builder
    flatpak run org.flatpak.Builder --user --install --force-clean \
        build-dir packaging/flatpak/io.github.jm12460.VizGui.yml

## Roadmap and releases

Headed toward easy install everywhere: Linux (install script, Flatpak, AUR once
registration reopens), Windows, and later macOS. See [ROADMAP.md](ROADMAP.md)
for the plan and [CHANGELOG.md](CHANGELOG.md) for what's shipped.

## License

MIT, see [LICENSE](LICENSE).
