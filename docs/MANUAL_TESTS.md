# Manual release checks

Checks the automated suite can't make: real desktops, real phones, real TVs.
Run them on the exact build testers will get (the latest release, v0.11.0
as of 2026-12-28, whichever way it's installed), and write the result next to each box: ✅, ❌ with an issue
link, or "n/a".

Automated coverage (offscreen Qt, a fake DOM for the phone page, mocked
network and TVs, installer containers) is listed in
[BETA_READINESS.md](BETA_READINESS.md#whats-covered-by-automated-tests-and-what-needs-real-devices).
Nothing below has been checked on real hardware yet. On Windows and macOS,
some of the SMB checks already pass on GitHub's runners
([SMB_NATIVE_VALIDATION.md](SMB_NATIVE_VALIDATION.md#covered-on-the-github-runners-2026-12-13-vizgui-070));
the boxes here are for a real PC, a real NAS and a real TV.

**Record for every run:** VizGui version (Settings → About, or the
Diagnostics report), OS and
version, desktop and session (Wayland/X11), display scale, TV model, phone
model and browser version.

## Every platform: the core journey

- [ ] Install → first run → the first-run steps find the TV → a file plays on
      the TV, without reading the README.
- [ ] Pause, seek, stop, next episode; resume from **Keep watching** after
      restarting VizGui.
- [ ] Leave a show's page open, watch on for a while (here, or on another
      device), stop, and press **Resume** on that page: it starts where you
      stopped, not where the page was loaded.
- [ ] Play without a screen picked (a computer for anyone, while a private
      screen is picked for that person): it asks where to play, and plays
      there. The same on the phone. No error stays under the remote.
- [ ] An HEVC 10-bit or HDR file plays (transcoded); a file with ASS/PGS
      subtitles shows them.
- [ ] Library: add a large folder or NAS share; titles appear while the first
      scan runs; quit mid-scan, reopen, and the scan resumes.
- [ ] TV switched off mid-cast, NAS unplugged mid-playback, computer asleep
      and woken: VizGui says what happened and recovers or offers to.
- [ ] Left open and connected for 8+ hours: memory use stays flat (Task
      Manager / System Monitor), the window still responds.
- [ ] Settings → About → Diagnostics → Collect: no password, token, PIN,
      user name, home path or public IP in the report; Copy and Save as a
      file work.

## Every platform: the new interface (0.8)

- [ ] It opens from the app menu / Start menu with no options, draws without
      glitches (glow behind, see-through panels, Manrope text in all weights),
      and scrolls smoothly in Shows, a show page and Files.
- [ ] Settings → Appearance → **Glass effects** off: solid panels, no glow;
      the choice survives a restart.
- [ ] A window narrower than 1000 px: the remote moves to a button at the
      bottom right and opens as a pop-up.
- [ ] Banners: with go-chromecast removed, "Missing: go-chromecast" with
      **How to fix**; after an update is found, **Update**, then **Restart
      now** / **Later** (Later keeps playing).
- [ ] A file with a saved position from Files or Search asks **Resume** /
      **Start over**.
- [ ] Keys: **?** shows them; Space, ← →, ↑ ↓, N, M and F do what it says, on
      Windows too. → five times quickly is one jump of 50 seconds. In the Search
      box they're letters. Ctrl with the arrows, Enter or Backspace goes
      through the TV's menus (with a paired remote). Settings → Keys: change one, use it, reset it.
- [ ] Media keys (Linux): play/pause and next on the keyboard, and
      `playerctl -p vizgui metadata`, show and control what's casting.
- [ ] Settings → Appearance → **Switch to classic** restarts in the classic
      window; its Setup → Appearance → **Use the new interface** switches
      back.
- [ ] On a VM or a PC without a working GPU driver the window still opens
      (Qt falls back to software rendering; turn Glass effects off if slow).
- [ ] Extra windows (Pair remote, Network share, Diagnostics): they open
      over the main window, the pointer stays visible over empty areas
      (Hyprland), Esc / Cancel / closing the window stops what they were
      doing, and nothing is saved on Cancel.
- [ ] Settings → **Find a setting**: "pair", "port", "tmdb" and "wayland"
      each narrow Settings to the right rows; clearing it shows everything.

## Every platform: setup in Settings (0.9)

- [ ] **Pair remote** for each TV brand you have: Vizio (type the code),
      Samsung / LG (choose Allow on the TV), Google TV (type the code). A
      wrong code asks again; the remote keys then control the TV.
- [ ] **Add AirPlay** (with the airplay extra): the TV is found, pairs with
      its code; if it fails, **Try AirPlay 1 instead** is offered.
- [ ] Media sources → **Network share**: a share with a login is tested and
      saved; a wrong password says why and offers **Save it anyway**;
      **Edit** shows no saved password and keeps it when left blank.
- [ ] Connected to a server: Media sources lists the server's folders and
      shares; **Add a server folder**, **Edit** and **Remove** change the
      server (Browse still opens them).
- [ ] Server and phone: the **port** change moves the phone page at once;
      **Firewall → Copy command** copies the right command; **Remove** on a
      paired phone signs only that one out.
- [ ] On the phone's Remote tab, every button and the TV's status line show
      without scrolling, also with something playing; dragging the position
      bar shows the time above the finger and goes there.
- [ ] Server and phone → **Background server**: Install and start, Stop,
      Start, Restart and Remove each work and say so; Stop/Restart/Remove
      ask first while it plays.
- [ ] Starting VizGui with a server running shows the new question; **Remember
      my choice** skips it next time, and Settings → **When a VizGui server
      is running** changes it back.
- [ ] Another computer: **Server on another computer → Connect** pairs with
      the phone PIN; after restarting and connecting, **Manage this server →
      Enter admin code** lets it change the server's TVs and folders.

## Windows 11

Use a clean VM or PC with no Python, VLC or ffmpeg installed.

- [ ] `VizGui-Setup-<version>.exe` from the release: SmartScreen shows
      "Windows protected your PC"; **More info → Run anyway** installs
      without an administrator prompt.
- [ ] The Start menu has **VizGui** and **VizGui logs**; VizGui starts with
      its own icon in the taskbar.
- [ ] No "missing tool" warning: the bundled ffmpeg and go-chromecast are
      found. Without VLC, the VLC target says it's missing; casting still
      works.
- [ ] First phone-remote start: the Defender Firewall prompt appears; after
      **Allow** (private networks) a phone connects. After **Cancel**, the
      Administrator command shown in Settings → Server and phone → **Firewall**
      (classic window: Setup → Phone Remote) fixes it.
- [ ] A user name with non-ASCII letters (e.g. `José`) and a Videos folder
      redirected to OneDrive both work as media sources.
- [ ] An SMB share (`\\NAS\Media`) with a login can be added and played.
      The full native SMB checklist is
      [SMB_NATIVE_VALIDATION.md](SMB_NATIVE_VALIDATION.md) (W1–W16).
- [ ] Display scale 100 %, 125 %, 150 %, 175 % and 200 %: Now Playing and the
      transport buttons stay reachable; text isn't clipped. Moving the window
      to a monitor with another scale redraws it correctly.
- [ ] Windows 11 style: check boxes and the keyboard focus ring are visible
      on every control; light and dark Windows themes.
- [ ] Keyboard only: Tab reaches every control in the main window and
      Setup; Esc closes Setup. Narrator reads button names (D-pad, transport,
      tabs, Play on).
- [ ] Quit VizGui while casting: no `go-chromecast.exe` or `ffmpeg.exe` is
      left in Task Manager.
- [ ] Uninstall (Settings → Apps): the app is removed, `%APPDATA%\vizgui`
      stays; reinstalling picks the old settings up.

## KDE Plasma 6

Test the native install (`install.sh` on Arch, Fedora KDE or Kubuntu 25.10)
and the Flatpak, on Wayland and on X11.

- [ ] The app-menu entry and the task-manager icon are VizGui's (not a
      generic icon) for both installs, on Wayland.
- [ ] Fractional scaling 125 %, 150 % and 200 %; a second monitor at a
      different scale. Now Playing is always reachable.
- [ ] Breeze style: check boxes, radio buttons and the focus ring are
      visible; the app's dark theme reads well next to a light Plasma theme.
- [ ] Diagnostics → Save as a file opens the KDE file dialog (the portal one
      in the Flatpak) and the file is written where chosen.
- [ ] SMB source: KDE uses KIO, not gvfs. Check that the native install
      pulled in gvfs-smb and that adding and playing a share works; in the
      Flatpak too.
- [ ] Settings → Server and phone → Background server → Install and start:
      the server starts, is running after logging out and in, and the
      desktop app connects to it.
- [ ] With firewalld or ufw active, the phone can't connect until the rule
      Settings → Server and phone → Firewall shows is added; afterwards it can.
- [ ] Orca reads the main controls, Settings' rows and buttons, and the extra
      windows (pairing, Diagnostics).

## GNOME (Wayland)

Fedora Workstation and Ubuntu 25.10; native install and Flatpak.

- [ ] The dash and Activities show VizGui's icon and name (the window's app
      ID matches the desktop file).
- [ ] The title bar (client-side decorations) can move, maximize and resize
      the window; double-click maximizes.
- [ ] 100 % and 200 % scaling; with experimental fractional scaling on,
      125 % and 150 %.
- [ ] Fusion style (no Breeze): check boxes and the focus ring are visible.
- [ ] An SMB share mounted through gvfs works as a source, including one
      that asks for a login.
- [ ] A big first library scan never brings up "VizGui is not responding".
- [ ] The Flatpak's file chooser (portal) opens and saves diagnostics.
- [ ] Orca reads the main controls and Setup.

## iOS Safari (phone remote)

A small iPhone (SE or mini, 375 px wide) and a large one; the latest iOS and
one version older; optionally an iPad.

- [ ] Scanning the QR code with the Camera app opens Safari and pairs on the
      first try. Typing the PIN by hand also works.
- [ ] No sideways scrolling in portrait or landscape; pinch-zoom works;
      every button is easy to hit.
- [ ] Play/pause, seek, volume, the D-pad and the TV keys work; library
      search and posters load.
- [ ] Wi-Fi off: the "connection lost" banner appears within about 10 s.
      Wi-Fi back on: it recovers without reloading the page.
- [ ] Lock the phone for 5 minutes and unlock; switch to another app and
      back; restart the VizGui server: the page recovers each time.
- [ ] Added to the Home Screen, it opens full-screen and stays paired.
- [ ] Private browsing: pairing works or says why it can't be remembered.
- [ ] On a guest network or with a VPN on, the page says it can't reach
      VizGui instead of hanging.
- [ ] VoiceOver names every button; the active tab is announced as current.
- [ ] Safari page zoom at 150 %: the layout still works.

## Android Chrome (phone remote)

A small phone (360 px wide) and a large one; the latest Android and Chrome,
and one older Android version.

- [ ] Scanning the QR code with the camera or Google Lens opens Chrome and
      pairs on the first try. Typing the PIN by hand also works.
- [ ] No sideways scrolling in portrait or landscape; with the largest font
      and display size, controls still fit.
- [ ] Play/pause, seek, volume, the D-pad and the TV keys work; library
      search and posters load.
- [ ] Wi-Fi off and on, screen off for 5 minutes, switching apps,
      restarting the VizGui server: the banner appears, then the page
      recovers by itself.
- [ ] With Battery Saver on, the page still updates after returning to it.
- [ ] On a Wi-Fi network without internet, Android may route through mobile
      data: the page says it lost the connection rather than failing
      silently.
- [ ] Add to Home screen opens it as its own window, still paired.
- [ ] TalkBack names every button; the active tab is announced as current.

## Two people

A computer connected to the server and a phone.

- [ ] With one person, nothing about people shows outside Settings.
- [ ] Settings → People: add someone. The computer stays with the first
      person; the phone asks "Who's watching?" once.
- [ ] The first person's history and Continue watching are as before; the
      second person's are empty.
- [ ] Both play the same episode, one after the other, to different places:
      each goes on from their own.
- [ ] The next episode starts by itself, or someone else presses Next: it
      still counts for whoever started watching.
- [ ] Restart the server while something plays: it still counts for the same
      person.
- [ ] Settings → Server and phone → Pair a phone asks whose it is before it
      shows a code. Paired for the second person, the phone has no "Who's
      watching?", and its Settings show only that person.
- [ ] That phone doesn't list the server's VLC. Add the person under Settings →
      TVs → Who can use it: it's in the list a moment later. Take them off
      while they play there: it pauses, their place is saved, and they're on
      another screen.
- [ ] With a paired TV remote: make that TV private, pick it, then the server's
      VLC. The second person, on the same VLC, has no TV remote; you do.
- [ ] Say that the phone is for anyone, in the list of paired devices: it asks
      who's watching, and the server's VLC is gone from its list. Its Settings
      no longer offer to remove anyone.
- [ ] Switch to the other person while the Library, a show's page or Recent is
      open: what's shown is theirs at once.
- [ ] Watch something on a TV, pick another screen, and have the other person
      take over the first one with the same episode from the start. Press
      **Continue here**: it goes on from your place, not theirs.
- [ ] Remove a TV in Settings while a phone still shows it, then pick it there:
      it says that the screen isn't there anymore.
- [ ] Remove the second person: their history is gone, the first one's isn't,
      and their phone has to be paired again.

## Results

| Date | Tester | Platform / device | Build | Passed | Failed (issues) |
|---|---|---|---|---|---|
| | | | | | |
