# VizGui

[![CI](https://github.com/jm12460/VizGui/actions/workflows/ci.yml/badge.svg)](https://github.com/jm12460/VizGui/actions/workflows/ci.yml)

Cast your own video files to a Chromecast, a Google TV or a Vizio SmartCast TV,
or play them in VLC, with a streaming-style Library, an on-screen TV remote
and a phone remote. No account, no subscription: everything stays on your network except
optional poster lookups and the daily update check.

![VizGui desktop app: Home with Keep watching, the TV remote and the player bar](docs/screenshots/library.png)

<p align="center">
  <img src="docs/screenshots/show.png" width="62%" alt="VizGui desktop app: a show's page with seasons and episode frames">
  &nbsp;
  <img src="docs/screenshots/phone-library.png" width="17%" alt="Phone remote: the Library">
  &nbsp;
  <img src="docs/screenshots/phone-remote.png" width="17%" alt="Phone remote: playback and TV keys">
</p>

## Install

### Linux (Arch, Debian/Ubuntu, Fedora)

One command installs the dependencies, go-chromecast, the app, a `viz-gui`
launcher and an app-menu entry (it detects `pacman`, `apt` or `dnf`):

```
bash <(curl -fsSL https://raw.githubusercontent.com/jm12460/VizGui/stable/install.sh)
```

Or clone first and run the script:

```
git clone --branch stable https://github.com/jm12460/VizGui.git ~/Projects/vizgui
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
checkout to the newest release and refreshes the launcher and icons, but skips
dependencies and never restarts a running server. (For a custom location, set
`VIZGUI_DEST` to the checkout path.)

Installs and updates get the newest **release**: the `stable` branch, which
moves only when one is published. For the development version, which can be
unfinished, set `VIZGUI_BRANCH=main` for either command.

The installer downloads go-chromecast 0.3.4 for your processor (x86-64, ARM64
or 32-bit x86) and checks it against the release's published SHA-256 sum.
There's no build for 32-bit ARM (older Raspberry Pi OS); VizGui still installs
there and plays to VLC.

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
tested; please report problems with the report from Settings → About →
**Diagnostics** (the Start menu's **VizGui logs** works even if the app won't
start). The background server is Linux-only.

NAS shares connect through Windows' own networking (`WNetAddConnection2W`),
so passwords never appear on a command line. This is **experimental**: it
passes checks on GitHub's Windows Server runners
([docs/WINDOWS_CI.md](docs/WINDOWS_CI.md)) but hasn't been tried on a
Windows 11 PC with a real NAS yet. Windows allows one sign-in per server: if
File Explorer is already connected to the NAS as another user, VizGui says so
and leaves that connection alone.

The first time the phone remote starts, Windows Defender Firewall may ask
whether VizGui can use the network: choose **Allow** for private networks. If
you chose Cancel, run the command shown in Settings → Server and phone →
**Firewall** (**Copy command**) from an **Administrator** terminal (right-click
Terminal or Command Prompt → Run as administrator).

### Other distros / manual

Install `python3`, `ffmpeg`, `vlc`, `playerctl`, `gvfs` (for SMB) and the
[`go-chromecast`](https://github.com/vishen/go-chromecast) binary on your
`PATH`, then `pipx install git+https://github.com/jm12460/VizGui.git@stable`
(pipx downloads PySide6 and VizGui's other Python packages; on Debian/Ubuntu
also install `libxcb-cursor0`). Or install PySide6, `qrcode` and `cryptography`
yourself and run `python -m vizgui` from a clone. Missing tools are reported
in the app.

## Getting started

Launch **VizGui** from your app menu (or run `viz-gui`). The first run walks
you through it: pick your TV (VizGui looks for it on your network) and add your
media folders. No config files to edit by hand. Everything is in **Settings**
(the gear at the top right) afterwards.

- **Phone remote:** Settings → Server and phone → **Pair a phone** shows the
  QR code to scan.
- **Test connection** checks that each TV answers and each folder or NAS
  share opens, with a plain-English fix for anything that fails (Settings →
  About → **Diagnostics**).
- **Something wrong?** See [Troubleshooting](#troubleshooting). The same
  Diagnostics window collects a redacted report to attach to a bug report
  (**Copy** or **Save as a file**) and has **Open logs folder**.

![Settings: TVs with the one in use, Pair remote and AirPlay, Find a setting, and the section list](docs/screenshots/settings.png)

Everything is in Settings itself: TVs and their remote keys, media folders and
network shares, the phone remote, the background server, appearance and
Diagnostics. Step-by-step setup (pairing a TV, adding a share, connecting to
another computer's server) opens its own small window, and **Find a setting**
at the top searches all of it.

VizGui 0.8 brought a redesigned window. The previous one is still there:
Settings → Appearance → **Switch to classic** (and back from its Setup →
Appearance), or `viz-gui --ui=classic` for one start.

## Features

- **Library:** Home with Keep watching and rows of your shows and movies,
  poster grids of Shows and Movies with sorting, a source menu at the top left
  (all sources, or one), and pages for each show (seasons, per-episode
  progress, a frame from each episode, the **next-up** episode) and movie
  (description, length, picture and audio). Episodes are grouped from file and
  folder names (`S01E02`, `1x02`, `EP12`, `Season 2`); fan edits named by arc,
  like One Pace, get a season per arc. Titles, descriptions and episode names
  come from the `.nfo` files that Kodi, Jellyfin, Sonarr and Radarr write
  (`tvshow.nfo`, `movie.nfo`, `<video name>.nfo`) and from a video's own
  description tag, with nothing sent anywhere. If you add a free
  [TMDB](https://www.themoviedb.org/) key in Settings → Library → **TMDB key**,
  TMDB fills in what's missing and supplies posters and episode pictures (only
  titles, TMDB ids and season numbers are sent). Without one, posters come from
  `poster.jpg` / `folder.jpg` / `cover.jpg` or a frame of the video. A folder
  with several movies in it, such as a trilogy, shows each of them. Shows and
  movies whose names were read wrong can be renamed.
- **Files and Search:** browse each source's folders, and search shows,
  movies, episodes and files at once (Ctrl+F).
- **Plays almost anything on Cast:** H.264 MP4 is sent directly, H.264 MKV is
  remuxed on the fly, and HEVC/x265 (including 10-bit) is transcoded live,
  using a hardware encoder when one works. HDR10 and HLG are tone-mapped to SDR.
  If a 4K stream keeps buffering, VizGui drops to 1080p and can remember that
  for the file and TV.
- **Two ways to watch:** cast to a Chromecast / SmartCast TV, or play on this PC
  in VLC.
- **Subtitles, audio tracks and chapters** from the desktop or the phone
  (subtitles are burned in on Cast, native in VLC; no chapters in "VLC on this
  PC" yet).
- **Resume anywhere:** remembers where you stopped in each file (and asks
  Resume or Start over; a partly watched episode also has a play-from-the-start
  button), reconnects to an active cast if the app restarts, and keeps Keep
  watching for resume or replay (Manage forgets items).
- **Continue on another screen:** pick another TV, VLC or computer while
  something plays, and **Continue here** goes on from the same place there, on
  the desktop and on the phone page. A TV that's left plays on until you do;
  VLC pauses.
- **TV remote:** power, input, volume, D-pad, menu/back/home and playback
  keys, always beside the library (it collapses). On the keyboard, Ctrl with
  the arrows, Enter or Backspace goes through the TV's menus. Settings → TVs → **Pair remote** asks what kind of TV it is and
  walks through pairing: Vizio SmartCast and Google TV / Android TV show a
  code to type (Google TV needs the optional `androidtvremote2` package,
  `python-androidtvremote2` on the AUR); Samsung and LG ask you to choose
  Allow on the TV. Volume and mute work without pairing too.
- **Keys in the window:** Space, the arrows, N, P, M, S, F and more; press ? for
  the list, and change them under Settings → Keys.
- **Media keys:** on Linux, the keyboard's play/pause/next keys, `playerctl`
  and desktop media widgets control what's casting (MPRIS).
- **Phone remote:** a mobile web page with Library, Browse, playback controls
  and Continue watching. Each phone gets its own key, removable in Settings →
  Server and phone → Paired phones and computers (classic window: Setup →
  Phone Remote → Paired devices).
- **A history for each person:** add people in Settings → People, and each has
  their own Continue watching. Pairing a phone or computer makes it someone's,
  or anyone's.
- **Private screens:** Settings → TVs says who can use each one. Your own
  computer's VLC is only yours until you add someone; TVs are for everyone.
- **Media sources:** local folders, mounted drives, or SMB shares mounted on
  demand (no root, no manual mounting).
- **Next, Previous and auto-play** follow a show's episodes in Library order
  (season, then episode), across folders, so one folder per episode works;
  anything outside the Library plays in folder order.
- **Update notice:** once a day VizGui checks GitHub for a newer release (no
  personal data sent) and shows a banner; **Update** brings a git clone or
  pipx install up to that release, then VizGui asks whether to restart now or later. Turn it off
  in Settings → About (classic window: Setup → Appearance; headless server:
  `"updates": {"check": false}` in `config.json`).

### Experimental: AirPlay

- **Desktop AirPlay:** `python -m pip install '.[airplay]'` in the Python
  environment that runs VizGui, then Settings → TVs → **Add AirPlay** (classic
  window: Setup → Playback targets → **Add AirPlay**).
  Plays MP4, M4V and MOV the TV supports; H.264 MKVs up to 1 GiB are converted
  to a temporary MP4 first (needs FFmpeg and cache space). Pause, seeking,
  resume, subtitles and audio tracks aren't available, and some TVs can't
  confirm that playback started. If pairing fails, VizGui offers AirPlay 1. Still
  needs real-device testing.
- **Phone / AirPlay:** in the phone remote's Browse tab choose **Phone /
  AirPlay**, play an MP4, M4V or MOV, and pick AirPlay in the iPhone's video
  controls. No transcoding, progress or track selection. The temporary link
  lets anyone who has it fetch that one file for six hours, or until VizGui
  closes or the phone is removed from the paired devices.

## Troubleshooting

**The phone can't open the remote page.**
- The phone must be on the same Wi-Fi as the computer, not a guest network
  (those keep devices apart) and not a VPN, on either the phone or the
  computer.
- The computer's firewall blocks the page by default. Settings → Server and
  phone → **Firewall** shows the one command that allows only your home
  network, with **Copy command** (classic window: Setup → Phone Remote).
- If the page opened before and now says it can't reach VizGui, check that
  VizGui (or its background server) is still running. The page reconnects by
  itself.

**No TV found.**
- A "Missing: go-chromecast" banner means casting isn't installed yet. **How
  to fix** shows what to run.
- The TV or Chromecast must be on, and on the same network (not a guest
  network).
- TVs are found with mDNS (UDP port 5353), which some firewalls block. With
  ufw: `sudo ufw allow 5353/udp`. With firewalld:
  `sudo firewall-cmd --permanent --add-service=mdns && sudo firewall-cmd --reload`.
- Then click **Find TVs** in Settings → TVs. The message says whether the
  scan failed, timed out, or found nothing.
- If a scan finds nothing, VizGui asks again for direct replies, which get
  through on some networks that block the usual ones. If the TV still isn't
  found, type its IP address under **Add by address** (classic window: Setup
  → Playback targets → **Add by address…**). The TV's network settings show
  its address.
- **In a virtual machine:** NAT networking (libvirt's `default` network,
  VirtualBox's NAT) keeps the VM off your home network, so it can't see TVs.
  Give the VM an adapter on the home network. A macvtap ("direct") adapter
  can still drop the TV's replies: on the host,
  `sudo ip link set dev macvtap0 allmulticast on` fixes it until the VM
  restarts. A regular bridge (a `br0` holding the host's wired adapter) is
  the lasting fix.

**A NAS share won't open.**
- **Test connection** (Settings → About → **Diagnostics**; classic window:
  Setup → Test connection) says which step failed.
- Check the user name and password. Leave Domain empty unless your NAS uses one
  (often `WORKGROUP`). For a share without a password, choose **Guest (no
  sign-in)** under **Sign in**.
- Very old NAS models that only speak SMB1 don't work with current Linux; turn
  on SMB2 or SMB3 on the NAS.
- **Windows:** current Windows blocks guest access to shares by default, so
  give the share a user name and password. "Only one sign-in per server" means
  Windows is already connected to that NAS as a different user (File Explorer,
  a mapped drive): disconnect it or use the same account.

**The library takes a long time to appear.**
- The first scan of a large NAS can take a while. Titles appear as they're
  found ("Scanning NAS… 1,240 shows and movies so far").
- If VizGui closes or the NAS drops out, the scan carries on from where it
  stopped next time.
- "isn't responding" means the share stopped answering. Check the NAS and the
  network.

**Video stutters, has no sound, or the TV shows a black screen.**
- VizGui converts what the TV can't play, which needs a fast enough computer.
- If the TV stays black on a 4K or HDR file, use **Retry at 1080p** in Now
  playing.
- Stutter over Wi-Fi is usually bandwidth. Try a wired connection for the
  computer or the TV.

**The window is too big for the screen, or text is too small.** Settings →
Appearance → **Text size** (classic window: Setup → Appearance) sets the scale,
from the next start. In a narrow window the remote moves to a button at the
bottom right.

**The window feels slow.** Settings → Appearance → **Glass effects** off turns
off the glow and see-through panels.

### Reporting a problem

Settings → About → **Diagnostics** → **Collect**, then **Copy** (classic window:
Setup → **Copy diagnostics…**), gives a report with passwords, tokens and PINs
removed. Open an [issue](https://github.com/jm12460/VizGui/issues) and paste
it, with what you did and what happened. If VizGui won't start, attach the
newest log from the folder in [Files and logs](#files-and-logs).
Ideas are welcome as a feature request. Beta testers: see
[docs/BETA_TESTING.md](docs/BETA_TESTING.md).

## Uninstall

- **Linux install script:** `bash ~/Projects/vizgui/install.sh --uninstall`.
  It removes:
  - the menu entry, launcher and icons;
  - the background server, if VizGui installed it. A service file you wrote
    yourself is stopped but kept.

  It keeps the app folder, your settings and go-chromecast, and prints the
  commands to delete them. Packages from your package manager are left alone.
- **Flatpak:** `flatpak uninstall --user io.github.jm12460.VizGui`. Add
  `--delete-data` to remove its settings too.
- **Windows:** Settings → Apps → VizGui → Uninstall, or Start menu → Uninstall
  VizGui. Your settings in `%APPDATA%\vizgui` are kept; delete that folder to
  remove them.
- **pipx:** `pipx uninstall vizgui`.

## Headless server (Linux)

VizGui can also run as a background server that keeps casting without a
window, on an always-on PC. Set up a TV and the phone remote in the desktop app
first, then use Settings → Server and phone → **Background server → Install and
start** (classic window: Setup → Server). It installs a systemd *user* service
(no root) with Start/Stop, Restart and Remove; a service file you wrote
yourself is never replaced without asking. Updating VizGui restarts the server
only when it isn't playing anything. Manual setup: `python -m vizgui.server`.

When a server is running, the desktop asks whether to **Connect to the
server** (browse and control the server's playback) or **Run standalone**.
**Remember my choice** skips the question next time; change it in Settings →
Server and phone → **When a VizGui server is running**.

A desktop on **another computer** pairs with the server's phone PIN (Settings →
Server and phone → **Server on another computer → Connect**), then enters the
server's **admin code** (Settings → Server and phone → **Manage this server**),
shown only on the server machine under **Admin code**, to manage sources, TVs
and pairing. It talks to the server over an encrypted port (8951 by default; open
it along with 8950 in the server's firewall).

That desktop can also watch the server's library **on itself**: pick **VLC on
this PC** as the target (it needs VLC installed there). The file streams from
the server through the same encrypted link, any format VLC plays, and your
place goes into the server's history, so Continue watching and next-up are the
same on the TV, phones and every computer. The server's own VLC is listed as
**VLC on** *its computer's name*. On the server's own computer, "VLC on this
PC" isn't offered: it would be the same VLC.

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
  any client or put on a command line (Windows and macOS mount shares through
  the system's own APIs).
- The encrypted link's private key is readable only by you: mode 0600 on Linux
  and macOS, and on Windows a file permission of its own (you, SYSTEM and
  Administrators), whatever the folder allows.
- Found a security problem? Please report it privately: see
  [SECURITY.md](SECURITY.md).

## Appearance and accessibility

Settings → **Appearance** (classic window: Setup → Appearance) sets the text
size (system default, or 100–200%) and the display backend (Automatic,
Wayland, or X11/XWayland). If scaled dropdowns look misplaced on Wayland, try
X11/XWayland. Changes that need a restart say so; a
running server doesn't need one.

## Files and logs

| | Settings | Logs |
|---|---|---|
| Linux | `~/.config/vizgui/config.json` | `~/.cache/viz-gui/` |
| Flatpak | `~/.var/app/io.github.jm12460.VizGui/config/vizgui/` | `~/.var/app/io.github.jm12460.VizGui/cache/viz-gui/` |
| Windows | `%APPDATA%\vizgui\` | `%LOCALAPPDATA%\vizgui\logs` |
| macOS | `~/Library/Application Support/vizgui/` | `~/Library/Logs/vizgui` |

Settings → About → **Diagnostics** → **Open logs folder** opens the right one.

## Platform support

**Linux** is fully supported. **Windows** is experimental (installer above).
**macOS** has a backend but no installer yet. On both, the SMB code passes
manually started checks on GitHub's runners (Windows Server 2022/2025,
[docs/WINDOWS_CI.md](docs/WINDOWS_CI.md); macOS 15/26,
[docs/MACOS_CI.md](docs/MACOS_CI.md)); a Windows 11 PC, a Mac and a real NAS
are still to come ([checklist](docs/SMB_NATIVE_VALIDATION.md)). OS-specific
code (paths, SMB, processes, firewall, hardware encoders, VLC) lives in
`vizgui/platforms/`.

## Development

```
python -m pytest -q          # needs pytest
```

Tests use fake playback devices, temporary config and loopback servers; they
never touch a real TV, server or your settings, and Qt runs offscreen (no
windows open; set `VIZGUI_TEST_QPA=wayland` to watch them). Some checks use Node.js or
FFmpeg when available. CI runs the suite on Linux (Python 3.10 and 3.12) on
every push; the **macOS native checks** and **Windows native checks**
workflows run VizGui's platform code on real macOS and Windows runners, and
are started by hand from the Actions tab.

```
vizgui/
  app.py              desktop entry point
  server.py           headless server entry point
  engine*.py          playback engine shared by both
  qml/                the interface (Qt Quick): pages, Settings, windows
  qmlbridge/          Python models behind it (playback, library, settings…)
  setupflows/         step-by-step setup shared by both windows (pairing,
                      shares, phone, server, diagnostics), no interface code
  ui/                 the classic window (Qt Widgets) and its Setup dialog
  webremote.py        phone web server + JSON API (remote.html)
  server_client.py    desktop-to-server client
  securelink.py       encrypted desktop link: TLS + SPAKE2 pairing
  devices.py          paired phones/desktops (hashed tokens)
  attempts.py         wrong-code attempt limits
  playback/           Cast / VLC / AirPlay targets + media helpers
  transcode.py        live remux/transcode + subtitle burn-in
  chromecast.py       go-chromecast wrapper + device scan
  tvremote/           TV remotes: SmartCast, Android TV, Samsung, LG, Wake-on-LAN
  library.py          Library scan; artwork.py posters; localmeta.py .nfo files
  sources.py          local folders + on-demand SMB mounts
  history.py          continue-watching + active-cast restore
  profiles.py         who's watching: a history for each person
  access.py           whose each paired device is, who can use which screen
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
