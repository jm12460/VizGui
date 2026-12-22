# SMB native mounting: Windows and macOS validation checklist

VizGui's Windows and macOS SMB mounting now uses native APIs:

- **Windows:** `WNetAddConnection2W`, replacing `net use`.
- **macOS:** `NetFSMountURLSync` in a helper process, replacing `osascript`.

The Linux CI tests replace both APIs with fakes. They show what VizGui
*sends*, not what the OS *does*. Since 2026-12-13 the manually started
**Windows native checks** and **macOS native checks** workflows also run
VizGui's real code on GitHub's runners, signing in to a throwaway share the
runner serves to itself ([WINDOWS_CI.md](WINDOWS_CI.md),
[MACOS_CI.md](MACOS_CI.md)). That's real Windows and macOS, but not a
Windows 11 PC, a Mac a person is watching, or a real NAS, so the checks below
still need running on real devices. Record results here, with the OS version
and the VizGui commit.

### Covered on the GitHub runners (2026-12-13, VizGui 0.7.0)

Windows Server 2022 and 2025 (runs 49159555673 and later); macOS 15 and 26
(run 49093208951). "Runner" means against the runner's own SMB server over
loopback.

| Check | On the runners | Still needs a real device |
|---|---|---|
| W1 | Passed: new sign-in confirmed by the server's log (4624), files read through the UNC path, no process started, no password in any command line, `net use` shows no drive letter | A NAS; Windows 11 as the client |
| W2, W3 | Passed, with PowerShell's `New-SmbMapping` holding the other connection | File Explorer holding it |
| W5 | Guest refused with 1331 (the runner's Guest account is off); no guest mount possible there | Both halves on Windows 11 |
| W6 | Passed: 1326, and the server logged the rejection (`0xc000006a`) | A NAS's own log |
| W7, W8 | Passed: non-ASCII account name, password starting with `/` with Cyrillic and `*`, share names with a space and Cyrillic | A password of exactly `*` (Windows' password rules refuse it) |
| W10a | Passed: refused before any network call | — |
| W11, W12 | Passed against a documentation-only address: VizGui stops at its deadline, a retry says "still running", Windows' call ends about 21 s later (error 67) | A real server switched off |
| W11a | Passed over loopback: a connection Windows finishes after VizGui gave up is reused without a new call | Over a real network |
| W11b | Passed: eight outstanding calls, the ninth refused, threads gone once Windows' calls end | — |
| W13 | Passed with `::1` | A NAS on IPv6 |
| W14 | Passed: the process exits at once (about 2 s) | A crash-dialog/WER check on a desktop |
| W15 | Part: no Credential Manager entry is created | Signing out and back in |
| W4, W9, W9a, W10, W11c, W16 | Not covered | All |
| M1, M13 | Passed, through a test-only helper that adds NetFS's AllowLoopback option (the share is on the same Mac) | VizGui's own helper against a NAS |
| M2, M7, M11 (same user) | Passed (M7 found the `find_mount` bug fixed in 0.7.0) | — |
| M5, M6 | Passed in the CI environment: both refused with 80, no window | A session someone is watching |
| M8, M8b, M8c, M10 | Passed against a local listener that never answers | A real unreachable server |
| M14 | Matches the SDK headers | — |
| M3, M4, M8a, M9, M12, M15 | Not covered | All |


What each kind of evidence covers:

| Evidence | Covers | Doesn't cover |
|---|---|---|
| Verified on Linux, real code | Validation, URL/UNC building, gvfs directory matching, the helper running as a real `python -I -S` process (off macOS, so it reports `no-netfs`), attempt bookkeeping and caps, config round-trips | Anything a native API does |
| Mocked | The arguments VizGui passes to `WNetAddConnection2W` (decoded from the real `ctypes` objects) and to NetFS; how VizGui maps each result code; timeout, late completion and kill handling against fakes that block | Whether Windows/macOS accept those arguments, return those codes, or block where the fakes block |
| Unverified native assumptions | Listed per check below (W/M) and in the plan's §2.2 | — |

## Ground rules

- Use a test NAS or a throwaway share with a test account, never real
  credentials.
- Use a test VizGui config (a separate user account or a copied, scrubbed
  config).
- After each check, confirm the password is absent:
  - from the process command lines listed below;
  - from `viz-gui.log`;
  - from the Diagnostics report (Settings → About → Diagnostics → Collect);
  - from every error message shown.

## Windows 11 (24H2 or later)

Before starting, enable process command-line auditing:

1. Local Security Policy → Advanced Audit Policy → Detailed Tracking →
   **Audit Process Creation: Success**.
2. Group Policy → Administrative Templates → System → Audit Process Creation →
   **Include command line in process creation events: Enabled**.
3. Optionally, install Sysmon with process-creation logging (event ID 1).

| # | Check | Expected |
|---|---|---|
| W1 | New share, user name and password; share not yet connected | Mounts. `net use` lists `\\server\share` with no drive letter. Security log 4688 and Sysmon 1 contain **no** VizGui-started process carrying the password; there should be no new process at all |
| W2 | Same share already open in File Explorer as the same user | VizGui reuses it (no new connection, no prompt) |
| W3 | Explorer connected to the server as **a different** user, then VizGui connects with its own login | VizGui shows "only one sign-in per server… VizGui won't disconnect it". Explorer's connection is still there afterwards (`net use`) |
| W4 | Domain account (`DOMAIN` field set) | Mounts as `DOMAIN\user` |
| W5 | Guest share | On 24H2 defaults, expect the "Windows blocks guest access" message (error 1272). With insecure guest logons allowed by policy, it mounts |
| W6 | Wrong password | "The server refused the user name or password". Neither the password nor the user name appears in the message, log or diagnostics |
| W7 | Non-ASCII user name, password and share name (e.g. `josé`, `пароль`, `Видео`) | Mounts. Files list correctly |
| W8 | Password starting with `/`, and a password of `*` | Mounts with that password; nothing is treated as a switch, and there is no prompt |
| W9 | "The login already saved on this computer" with a Credential Manager entry for the server (added by the tester). **Not offered in the UI yet** (`SYSTEM_LOGIN_VALIDATED = False`): add `"auth": "system"` to a test config's share | Mounts using that entry; VizGui stores no password. If W9, W10 and W9a pass, set `SYSTEM_LOGIN_VALIDATED = True` |
| W9a | Same mode, no Credential Manager entry, a Microsoft-account or local user whose name differs from the NAS account | Record what Windows sends (the NAS's auth log): it should be the signed-in user's own credentials, which is what `net use \\server\share` did before. Record whether the failed sign-in counts towards the NAS account's lockout |
| W10 | Same mode, no saved entry and a local account | Fails with a clear message and no prompt |
| W10a | User name set, password left blank (hand-edited config, or added before this version) | Refused before any network traffic: "Enter the password for this user name". (A NULL password with a named user makes Windows choose "the default password" for that user, undefined for non-signed-in accounts, so VizGui doesn't ask it to.) |
| W11 | Server powered off or unplugged | VizGui stops waiting at its timeout (30 s; Setup check 20 s) and says so. The UI stays responsive. Note how long the background call takes to end on its own (Windows' SMB timeout) |
| W12 | During W11, retry the same share several times quickly | "An earlier attempt … is still running" until the first ends. There is never more than one outstanding attempt |
| W13 | IPv6 server address | Mounts via `fd00--1.ipv6-literal.net`-style UNC |
| W11a | During W11, wait until VizGui reports the timeout, then bring the server back before Windows gives up | Record whether the connection is then made anyway (`net use` lists it). Expected: yes; the next VizGui attempt reuses it without a new call |
| W11b | Nine or more shares on unreachable servers, opened in quick succession (phone browsing works) | At most 8 outstanding attempts; further shares say "Too many network shares are still trying to connect". Thread count (Task Manager → Details → Threads) returns to normal once Windows' timeouts end |
| W11c | Server reachable on the network but its SMB service hung (e.g. a VM paused after connecting) | Even the "already connected?" check is bounded: VizGui reports the timeout at 30 s |
| W14 | Close VizGui during W11 | It exits without waiting for the stuck call. No crash dialog or WER report. Run `net use` afterwards: no half-made connection is listed (or record one if it is) |
| W15 | Sign out and back in, then run `net use` | No VizGui connection persists (`CONNECT_TEMPORARY`, no profile update). No new Credential Manager entry was created |
| W16 | Phone remote's LAN address (Settings → Server and phone → Pair a phone) | Correct prefix (from `Get-NetIPAddress` JSON). The PowerShell command line contains no address |

## macOS 14, 15 and 26 (Apple Silicon; Intel if available)

Before each run, start `sudo eslogger exec` or watch `ps -axww -o pid,args`
in a loop to capture command lines.

| # | Check | Expected |
|---|---|---|
| M1 | New share, user name and password | Mounts under `/Volumes/<share>`. No `osascript` process. The helper's command line is `python -I -S …/_netfs_mount.py` with **no** password. No Keychain prompt, no Finder sign-in window |
| M2 | Share already mounted by Finder | VizGui reuses it (`mount` output match); no helper starts |
| M3 | Guest share | Mounts as guest (`Guest` open option) |
| M4 | Domain account | Mounts. Check `mount` output shows the expected user. Unverified: whether the domain must be in the URL (`DOMAIN;user@`, current behaviour) or the user parameter |
| M5 | Wrong password | "The server refused the user name or password" (errno 80, EAUTH). No sign-in window appears (`UIOption=NoUI`). Record the actual code if different |
| M6 | No password saved, server requires one | A clear failure and no window. Record the code (expected -128 or 80). Some reports say NoUI still shows a window when no password is saved: verify |
| M7 | Unicode server name, share and credentials | Mounts. Paths list correctly |
| M8 | Server unreachable or unresponsive (firewall dropping 445) | VizGui stops waiting at its timeout; the UI stays responsive. Note whether the mount later completes or the helper exits by itself, and how long the killed helper takes to disappear from `ps` |
| M8a | As M8, but let the server answer just after VizGui's timeout | Record whether a mount appears in `mount` after VizGui killed the helper (it can if the kernel mount call had already started). Expected: the next VizGui attempt reuses it |
| M8b | During M8, `ps -axo pid,ppid,stat,args` | Record any process NetFS starts on the helper's behalf. VizGui reaps only the helper (by `wait`), so a child holding the helper's output pipe can't keep the share claimed |
| M8c | Nine or more unreachable shares in quick succession | At most 8 helpers alive at once; further shares say "Too many network shares…" |
| M9 | Retry during M8 | "Still running" until the first helper exits; never more than one helper per share |
| M10 | Quit VizGui during M8 | VizGui exits. The helper is gone or exits by itself shortly after |
| M11 | Already mounted under a different user name | Record the NetFS result. Expected: EEXIST (17) and the existing mount reused. Unverified |
| M12 | Helper memory and resources | `leaks <helper pid>` (or Instruments) on a deliberately slowed mount shows no CF leaks. No crash reports in Console for the helper |
| M13 | Returned mountpoint | Equals the `/Volumes/…` path shown by `mount`, i.e. the array holds CFStrings. (The helper no longer releases the array, so its ownership doesn't matter: the process exits right after.) |
| M14 | Option keys | Confirm in the SDK's `NetFS.h` that `kNAUIOptionKey` is `"UIOption"`, `kNAUIOptionNoUI` is `"NoUI"` and `kNetFSUseGuestKey` is `"Guest"` |
| M15 | "Saved login" mode (not offered in the UI yet) | With a Finder-saved Keychain item for the server, call `mount_share(..., system_login=True)` from a test script. Record whether NetFS uses the Keychain item silently, prompts, or fails. Only if silent and predictable should `system_login_supported()` become True on macOS |

## Linux (regression only; behaviour should be unchanged)

| # | Check | Expected |
|---|---|---|
| L1 | Existing saved share (GNOME Files/gvfs) | Mounts exactly as before; `gio` receives the same URL and answers |
| L2 | Share name with spaces or Unicode | Same as before |
| L3 | Share name with `#` or `%` | Now mounts (previously the URL broke). Unverified on gvfs |
| L4 | IPv6 server | `smb://[addr]/share`. Record how gvfs names the mount directory, because `find_mount` accepts both forms |
| L4a | Two shares `media` and `media2` on one server, and a server `nas` next to `nas2` | Each source opens its own share. (Before patch 0007, `media` could resolve to a mounted `media2`.) Record `ls /run/user/$UID/gvfs` to confirm the `smb-share:key=value,…` naming the matcher parses |
| L4b | A share whose name contains `,` or `=` (Samba allows them) | Opens; the gvfs directory shows them as `%2C` / `%3D` |
| L5 | Password containing a line break (hand-edited config) | Refused with "Password can't contain line breaks"; no `gio` runs |
| L6 | KDE desktop with gvfs installed, and the headless server under systemd | Unchanged |
