# VizGui beta testing guide

Thanks for trying VizGui before its public release. This page covers what to
install, what to try and how to tell us what went wrong. It takes about
30 minutes.

## What you need

- A computer on the same home network as your TV. The main route is Linux
  with the install script: Arch, Debian 13, Ubuntu 25.10 or newer, or Fedora.
  The [Flatpak](../README.md#flatpak-any-distro) and the
  [Windows installer](../README.md#windows-experimental) from the latest
  release (v0.10.1) work too, but are newer; Windows, and its NAS support in
  particular, is experimental.
- A Chromecast, a Google TV or a Vizio SmartCast TV. Without one you can still
  play to VLC on the computer.
- Some videos, in a folder or on a network share (NAS).
- Optionally a phone (iPhone or Android) for the phone remote.

## Install

Use the install script from [Install](../README.md#install) in the README:

```
bash <(curl -fsSL https://raw.githubusercontent.com/jm12460/VizGui/main/install.sh)
```

It installs the current development version (Flatpak and Windows testers
use the latest release instead). Your diagnostics report (below) names the
exact version and commit, so we always know which build you tested.

## What to try

1. **First run without the README.** Start VizGui and follow its first-run
   steps (pick your TV, add your media). Write down anywhere you hesitated or
   weren't sure what to do next; that's the most useful feedback of all.
2. **Play something.** Pause, seek, stop, then play the next episode. Quit and
   reopen VizGui, then resume from **Keep watching** on Home.
3. **Your library.** Add your real media folder or NAS share (Settings →
   Media sources) and open Shows and Movies. Large libraries are welcome: tell
   us roughly how many files and how long the first scan took.
4. **The phone remote.** Settings → Server and phone → **Pair a phone**: scan
   the QR code with your phone, then control playback from it. Turn the
   phone's Wi-Fi off and on and see whether it reconnects.
5. **Everyday use.** Leave VizGui open for an evening of watching and use it as
   you normally would.
6. **The two windows.** VizGui 0.8 has a redesigned window. If something is
   missing or confusing in it, say so; Settings → Appearance → **Switch to
   classic** brings back the previous one (and its Setup → Appearance switches
   back).

Things that are fine to skip: AirPlay (experimental), the headless server and
connecting from another computer, unless you want to try them.

## Reporting a problem

1. In VizGui: Settings → About → **Diagnostics**, then **Collect** and **Copy**. Passwords, tokens, PINs, your
   user name, home folder, computer name and public IP addresses are removed.
   **Read it before posting:** file and show names from the log stay in.
2. Open a [bug report](https://github.com/jm12460/VizGui/issues/new/choose),
   say what you did and what happened, and paste the report.
3. If VizGui won't start, attach the newest log instead: see
   [Files and logs](../README.md#files-and-logs), or on Windows use the Start
   menu's **VizGui logs**.

Ideas and wishes are welcome too: choose **Feature request** on the same page.

Found a security problem? Don't open an issue: report it privately as
described in [SECURITY.md](../SECURITY.md).

## Known limitations in this beta

- On Fedora, VLC and the full ffmpeg build need RPM Fusion.
- Debian 12 and Ubuntu 24.04 aren't part of this pilot: they don't package
  PySide6, and the install script explains this and stops.
- AirPlay is experimental and may not work with your TV.

## Updating and removing

- **Updates:** update only when we ask, so everyone tests the same build:
  `bash ~/Projects/vizgui/install.sh --update`.
- **Uninstall:** see [Uninstall](../README.md#uninstall). Your settings are
  kept unless you delete them.
