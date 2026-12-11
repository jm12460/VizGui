# vizgui

[![CI](https://github.com/jm12460/VizGui/actions/workflows/ci.yml/badge.svg)](https://github.com/jm12460/VizGui/actions/workflows/ci.yml)

Cast local media to a SmartCast TV / Chromecast, or play it in VLC — with a
streaming-style Library (posters, per-show progress, next-up episodes), an
on-screen remote, a phone web-remote, continue-watching, subtitle / audio-track /
chapter selection, SMB network sources, and a first-run setup wizard. No account,
no subscription. Use it as a standalone PySide6 desktop app or connect to an
optional persistent headless casting server.

![VizGui desktop app: the Library with Continue watching, and the TV remote](docs/screenshots/library.png)

<p align="center">
  <img src="docs/screenshots/phone-library.png" width="31%" alt="Phone remote: the Library">
  &nbsp;
  <img src="docs/screenshots/phone-remote.png" width="31%" alt="Phone remote: playback and TV keys">
</p>


## Headless server

VizGui can run without a desktop window:

    python -m vizgui.server

Configure a Chromecast target and enable the phone remote in the desktop
setup wizard first.

On Linux, the easiest way to keep it running is **Setup → Server → Install and
start**: it installs a systemd *user* service (no root) that starts when you log
in, and offers Restart, Stop/Start and Remove. A service file you wrote yourself
is never replaced without asking. For manual installs, see
[server setup and recovery](docs/SERVER_SETUP.md); the app installer/updater
never controls the service.

When a server is detected, the desktop offers:

- **Connect to Server:** Browse media and control server-owned playback.
- **Run Standalone:** Use local playback independently. Chromecast playback
  owned by the server is visible but read-only; local VLC remains independent.
- **Quit:** Exit without opening the desktop.

The headless server currently supports one playback-owning session.

In connected mode, **Sources** adds server-local folders or SMB shares and
removes existing sources without restarting playback. On the server computer
this uses a private same-user channel. A desktop on **another computer** pairs
with the server's phone PIN (Setup → Server → Connect to a server on another
computer…), then enters the server's **admin code** once — shown only on the
server machine in Setup → Server — to manage sources, targets and pairing.
That desktop talks to the server over an encrypted port (8951 by default; open
it along with 8950 if the server has a firewall), and the PIN and code never
cross the network. Paired phones can only control playback; saved SMB passwords are never sent
back to any client. See
[server setup](docs/SERVER_SETUP.md#managing-server-sources) for details.

**Setup** in connected mode edits the server's playback targets (scan for Cast
devices, pair SmartCast or AirPlay, add VLC, remove) and the Library's TMDB
key, with the same access rules as Sources. The server keeps
your selected receiver when the list changes. Phone pairing stays on the
server. VLC is selectable from connected clients when **Play VLC on the server
machine** is on (Setup → Server; applies after a server restart); see
[server setup](docs/SERVER_SETUP.md#managing-playback-targets).

Connected desktops retry temporary connection failures automatically while
keeping the last playback display. A different server installation at the same
address requires closing and reopening the desktop. Updated servers identify
each process and reject commands intended for a previous process; older servers
support installation checks but cannot provide this restart safeguard. These
changes take effect when the server is next started; updating never restarts it.


## Features
- **Library:** a streaming-style view on the desktop and the phone remote's
  first tab. A **Continue watching** row, poster grids of Shows and Movies, and
  show pages with seasons, per-episode progress and a **next-up** episode that
  picks up where you left off (moving across seasons and skipping specials).
  Shows and episodes are grouped from folder and file names (`S01E02`, `1x02`,
  `EP12`, `Season 2` folders); progress comes from your local watch history.
  Posters come from [TMDB](https://www.themoviedb.org/) when you enter a free
  key in **Setup → Library** (only show and movie titles are sent); otherwise
  from `poster.jpg`/`folder.jpg`/`cover.jpg` in the folder, or a frame of the
  video. Artwork is cached in `~/.cache/viz-gui/library/`. Switch between
  **Library** and **Files** at the top of the media pane; **Cast selected**
  plays the highlighted episode or movie.
- **Experimental desktop AirPlay:** install the optional dependencies in the
  Python environment used to launch VizGui with `python -m pip install '.[airplay]'`,
  then use Setup → Playback targets → Add AirPlay to
  discover and pair a TV. Select the TV in the target picker. Currently only
  MP4, M4V and MOV are accepted when their codecs are supported by the receiver.
  H.264 MKVs up to 1 GiB are prepared as temporary MP4s, using the first audio
  track and converting it to stereo AAC when needed. Preparation may take time
  and requires FFmpeg and sufficient cache space. Other MKV video codecs aren't
  supported yet.
  Pause, seeking, resume, subtitles and audio-track selection are unavailable.
  Some TVs do not report enough information to confirm that playback started;
  in that case VizGui reports an unconfirmed start even if the TV plays video.
  This path still needs real-device testing.
  TVs that require the AirPlay 2 video queue cannot yet play video through the
  desktop target; the separate queue diagnostic is still experimental.
  If automatic AirPlay negotiation fails, Setup also offers an experimental
  **Add AirPlay 1 (compatibility)** option. This pairs again using the older
  protocol; receiver support is not guaranteed.
- **Phone / AirPlay playback (experimental):** in the phone remote's Browse tab,
  choose **Phone / AirPlay**, select an MP4, M4V or MOV, press play and choose
  AirPlay in the iPhone video controls. The computer running VizGui, phone and
  TV need network access to one another. Playback requires codecs supported by
  the phone and TV; this path does not transcode, save progress, select tracks,
  or use the shared Cast transport. Test with a compatible H.264/AAC MP4 first.
  A temporary link grants access to the selected file for six hours or until
  VizGui closes; anyone with that link can retrieve that file while it is valid.
- **Two playback targets:** cast to a Chromecast / SmartCast TV, or play on this
  PC in VLC (reuses a running VLC; controlled over its HTTP interface, or MPRIS
  for a VLC you opened yourself).
- **Cast media compatibility:** H.264 MP4 is served directly; H.264 in MKV and
  similar containers is live-**remuxed**; HEVC/x265 (including 10-bit) is
  **live-transcoded** to H.264, using a verified hardware encoder when available
  and software encoding otherwise. HDR10/PQ and HLG sources are tone-mapped to
  SDR BT.709 during transcoding when FFmpeg includes `zscale`. If an eligible
  4K transcode remains buffering, VizGui can retry at 1080p and remember that
  successful choice for that file and Cast target.
- **Subtitles, audio tracks & chapters:** choose a subtitle (embedded or sidecar
  `.srt`/`.ass` — burned in on Cast, native in VLC), switch the audio track, or
  jump to a chapter — from the desktop or the phone.
- **Recent watching:** shows recent files and their progress, including items
  watched to completion; select one to resume or replay. History starts with
  playback recorded after this update; previously discarded completed items
  cannot be recovered. The list is stored on the playback-owning machine.
- **Continue watching:** remembers where you stopped, per file; resume from the
  desktop or phone. Works across direct cast, remux, live transcode, and VLC, and
  reconnects to an active cast if the app restarts. All local.
- **TV remote:** power, input, a volume rocker, D-pad, menu/back/home + media
  transport, all in one panel. Pair the TV in Setup → Playback targets → **Pair
  TV remote…**: Vizio SmartCast, Google TV / Android TV (needs the optional
  `androidtvremote2` package: `python-androidtvremote2` on the AUR), Samsung, or
  LG. Volume and mute also work without a paired TV: they control VLC when
  playing in VLC, or the Cast device itself.
- **Phone remote:** a mobile web page with a persistent now-playing/transport bar
  over Remote and Browse tabs, a Continue-watching view, and a settings sheet
  (auto-next, Cast rescan, source). Paired by QR scan or a PIN, which
  changes after each phone pairs (the phone remote is plain HTTP, so a PIN
  someone overheard is already used up); each phone gets its own key and can be removed in Setup → Phone Remote → Paired devices.
- **Media sources:** local folders, mounted drives, or SMB shares mounted on
  demand (no root, no manual mounting).
- **Auto-play-next** through a folder, with Prev/Next skip.
- **Setup wizard:** tabbed (Sources / Playback targets / Phone Remote / Library /
  Server / Appearance). Auto-discovers
  your TV, seeds your media folders on first run, and shows the firewall command
  matching your firewall — no config files to edit by hand. **Test connection**
  checks that each TV answers and each folder or NAS share opens and has videos,
  with a plain-English fix for anything that fails. **Copy diagnostics…**
  gives a redacted troubleshooting report to copy or save as a file for a bug
  report, plus an **Open logs folder** button.
- **Updates:** once a day VizGui asks GitHub for the latest release (no
  personal data is sent) and shows a small button when a newer one is out;
  **Update and restart** updates a git clone or pipx install in place and
  restarts (system packages: use your package manager). Turn it off in Setup →
  Appearance, or for a headless server with `"updates": {"check": false}` in
  `config.json`.

## Appearance and accessibility

Use **Setup → Appearance** (standalone or connected) to choose system-default scaling or 100%, 125%, 150%, 175%, or 200%.
The display backend can be Automatic, Wayland, or X11/XWayland.

An inline warning identifies settings requiring a restart of the desktop GUI.
The headless server can continue running. If scaled dropdowns appear
misplaced under Wayland, try the X11/XWayland compatibility backend.

## Install (Linux)

Works on **Arch, Debian/Ubuntu, and Fedora** — the installer detects
`pacman` / `apt` / `dnf`. One command installs the dependencies, the
go-chromecast binary, the app, a `viz-gui` launcher, and an app-menu entry:

```
bash <(curl -fsSL https://raw.githubusercontent.com/jm12460/VizGui/main/install.sh)
```

Or clone and run the script:

```
git clone https://github.com/jm12460/VizGui.git ~/Projects/vizgui
bash ~/Projects/vizgui/install.sh
```

Then launch **vizgui** from your app menu (or run `viz-gui`). First run seeds your
media folders and opens the setup wizard, which auto-discovers your TV.

On **Fedora**, VLC and the full ffmpeg build live in [RPM Fusion](https://rpmfusion.org/)
(the installer notes this); enable it and `sudo dnf install vlc ffmpeg` for the VLC
target and all codecs.

### Updating an existing installation

If VizGui was installed using `install.sh`, update it with:

    bash ~/Projects/vizgui/install.sh --update

This updates the source checkout and refreshes the desktop launcher, PNG
icons, and KDE application cache when available. It skips dependency
installation and does not restart the headless server.

A plain `git pull` only updates the source files; it does not refresh the
installed desktop integration. If using a custom installation directory,
set `VIZGUI_DEST` to the existing checkout path.

### Other distros / manual
Install `python3`, `PySide6`, `ffmpeg`, `vlc`, `playerctl`, `gvfs` (SMB backend),
plus the [`go-chromecast`](https://github.com/vishen/go-chromecast) binary on your
`PATH`. Then `pipx install git+https://github.com/jm12460/VizGui.git` (which also
pulls the `qrcode` lib for pairing and `cryptography` for the server
certificate), or run `python -m vizgui` from a clone.
Missing tools are reported in-app.

### Windows (experimental)
Download `VizGui-Setup-<version>.exe` from the
[latest release](https://github.com/jm12460/VizGui/releases/latest) and run it.
It installs for your user only (no administrator prompt) and includes ffmpeg and
go-chromecast. Install [VLC](https://www.videolan.org) too if you want to play on
the PC itself; casting to a TV doesn't need it. The installer isn't code-signed
yet, so Windows SmartScreen may say "Windows protected your PC": choose
**More info → Run anyway**. Windows support is new and lightly tested; please
report problems on the issue tracker, with the report from Setup → **Copy
diagnostics…** (the Start menu's **VizGui logs** opens the logs even if the app
won't start). The background server is Linux-only.

The installer is built by `.github/workflows/windows.yml` (PyInstaller +
Inno Setup, files in `packaging/windows/`) whenever a version tag is pushed.

### Flatpak (any distro)
Install from VizGui's own Flatpak repository, which also gives you updates
through `flatpak update` or your software center:

    flatpak install --user https://jm12460.github.io/VizGui/io.github.jm12460.VizGui.flatpakref

The Qt runtime comes from Flathub. Builds are signed (key
`B5037F6F3BE48A56F9F7338A39A5A755E8545E60`). Each release also has a
single-file `vizgui-<version>.flatpak` (`flatpak install --user <file>`), which
doesn't update itself.

The Flatpak includes VLC (without its own window controls, since VizGui is the
interface), go-chromecast built from source, and its own ffmpeg 8.1 (libass
for burned-in subtitles, zimg for HDR tone mapping, x264, NVENC and VAAPI). `.github/workflows/flatpak.yml` builds and publishes it on
each release tag. To build it yourself from `packaging/flatpak/`:

    flatpak install --user flathub org.flatpak.Builder
    flatpak run org.flatpak.Builder --user --install --force-clean \
        build-dir packaging/flatpak/io.github.jm12460.VizGui.yml

Differences from a normal install:
- Media folders are readable anywhere (read-only); SMB shares use your
  desktop's gvfs, as usual.
- The background server starts at login through your desktop's background-apps
  permission (GNOME, KDE) instead of a systemd service; Setup → Server works the
  same way. Desktops without one (Hyprland, Sway, …) still start and stop it from
  Setup; for login, add `flatpak run --command=vizgui-server
  io.github.jm12460.VizGui --no-print-pin` to your autostart.
- VLC plays in its own plain video window (through XWayland on Wayland).
- Settings live in `~/.var/app/io.github.jm12460.VizGui/`, separate from a
  non-Flatpak install.
- Updates come from `flatpak update`, not the in-app button.

## Platform support
**Linux** is fully supported. OS-specific behavior (data paths, SMB mounting,
process launching, subnet/firewall, hardware encoder, VLC location) lives behind
`vizgui/platforms/` behind a single contract, with `linux.py`, `windows.py`, and
`macos.py` backends. **Windows and macOS backends exist but are experimental and
untested on real hardware** — macOS should be close to complete. Live
remux/transcode hands go-chromecast the ffmpeg command directly (no shell
script), so it works the same on Windows, with NVENC, Quick Sync or AMF when
ffmpeg has them.

## Module layout
```
vizgui/
  app.py            entry point
  config.py         load/save/migrate config + shared active-cast state
  paths.py          dirs, tool paths, logging
  health.py         startup "which required tools are missing" check
  history.py        continue-watching + active-cast restore
  library.py        Library scan: shows/seasons/episodes/movies + progress
  artwork.py        posters: TMDB, folder images, or a video frame (cached)
  probe.py          audio tracks / subtitles / chapters (ffprobe)
  platforms/        OS integration (base.py contract + linux / windows / macos)
  playback/         playback-target contract + Cast / VLC adapters + media helpers
  smartcast.py      SmartCast TV keys, status, pairing
  chromecast.py     go-chromecast wrapper + device scan
  vlc.py            VLC control — HTTP (launched) + MPRIS (manual) backends
  transcode.py      live transcode/remux ffmpeg commands + subtitle burn-in
  diagnostics.py    redacted troubleshooting report (Setup → Copy diagnostics…)
  setupcheck.py     Setup → Test connection (TVs reachable, sources open)
  service.py        background server: systemd user service or Flatpak portal
  sources.py        local folders + on-demand SMB mounts
  webremote.py      phone web server + JSON API (+ remote.html)
  net.py            LAN IP / subnet detection
  helpers.py        time formatting, status parsing, cast planning, discovery
  qtasync.py        run work off the UI thread, deliver back on the main thread
  ui/               Qt GUI: theme, dpad, remote, dialogs, library, mainwindow
```
Settings live in `~/.config/vizgui/config.json` (chmod 600). Logs are in
`~/.cache/viz-gui/` on Linux, `~/.var/app/io.github.jm12460.VizGui/cache/viz-gui/`
in the Flatpak, `%LOCALAPPDATA%\vizgui\logs` on Windows and
`~/Library/Logs/vizgui` on macOS; Setup → Copy diagnostics… → **Open logs
folder** opens the right one.

## Tests
```
python -m pytest -q   # requires pytest (e.g. `sudo pacman -S python-pytest`)
```
Automated tests in `tests/` use fake playback devices and temporary state,
including offscreen Qt checks, isolated loopback HTTP integration tests, service
generation, direct/remux/transcode restart recovery, receiver ownership,
compatibility fallbacks, and mocked hardware encoder selection. Some checks use
Node.js or FFmpeg when available. They do not control a real TV or live service.
Coverage includes status & cast
planning, Cast-device discovery, continue-watching + active-cast recovery, the
media probe (audio/subtitle/chapter parsing), config, the playback targets &
media helpers, VLC/MPRIS/Chromecast parsing, the transcode & subtitle-burn
commands, web browsing, subnet detection, the platform layer, and the health
check.

## Roadmap & releases
Headed toward easy, out-of-the-box install everywhere: Linux (install script,
Flatpak repository, AUR once registration reopens), an experimental Windows
installer, and later macOS. See [ROADMAP.md](ROADMAP.md) for the plan and
[CHANGELOG.md](CHANGELOG.md) for what's shipped.

## License
MIT — see [LICENSE](LICENSE).
