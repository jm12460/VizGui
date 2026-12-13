# SMB native mounting: Windows and macOS validation checklist

VizGui's Windows and macOS SMB mounting now uses native APIs:

- **Windows:** `WNetAddConnection2W`, replacing `net use`.
- **macOS:** `NetFSMountURLSync` in a helper process, replacing `osascript`.

The Linux CI tests replace both APIs with fakes. They show what VizGui
*sends*, not what the OS *does*. **None of the checks below has been run yet.**
Record results here, with the OS version and the VizGui commit, before
relying on these backends.

## Ground rules

- Use a test NAS or a throwaway share with a test account, never real
  credentials.
- Use a test VizGui config (a separate user account or a copied, scrubbed
  config).
- After each check, confirm the password is absent:
  - from the process command lines listed below;
  - from `viz-gui.log`;
  - from Setup → Copy diagnostics;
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
| W9 | "The login already saved on this computer" with a Credential Manager entry for the server (added by the tester) | Mounts using that entry; VizGui stores no password |
| W10 | Same mode, no saved entry and a local account | Fails with a clear message and no prompt |
| W11 | Server powered off or unplugged | VizGui stops waiting at its timeout (30 s; Setup check 20 s) and says so. The UI stays responsive. Note how long the background call takes to end on its own (Windows' SMB timeout) |
| W12 | During W11, retry the same share several times quickly | "An earlier attempt … is still running" until the first ends. There is never more than one outstanding attempt |
| W13 | IPv6 server address | Mounts via `fd00--1.ipv6-literal.net`-style UNC |
| W14 | Close VizGui during W11 | It exits without waiting for the stuck call |
| W15 | Sign out and back in, then run `net use` | No VizGui connection persists (`CONNECT_TEMPORARY`, no profile update). No new Credential Manager entry was created |
| W16 | Phone remote's LAN address (Setup → Phone) | Correct prefix (from `Get-NetIPAddress` JSON). The PowerShell command line contains no address |

## macOS 14, 15 and 26 (Apple Silicon; Intel if available)

Before each run, start `sudo eslogger exec` or watch `ps -axww -o pid,args`
in a loop to capture command lines.

| # | Check | Expected |
|---|---|---|
| M1 | New share, user name and password | Mounts under `/Volumes/<share>`. No `osascript` process. The helper's command line is `python -I …/_netfs_mount.py` with **no** password. No Keychain prompt, no Finder sign-in window |
| M2 | Share already mounted by Finder | VizGui reuses it (`mount` output match); no helper starts |
| M3 | Guest share | Mounts as guest (`Guest` open option) |
| M4 | Domain account | Mounts. Check `mount` output shows the expected user. Unverified: whether the domain must be in the URL (`DOMAIN;user@`, current behaviour) or the user parameter |
| M5 | Wrong password | "The server refused the user name or password" (errno 80, EAUTH). No sign-in window appears (`UIOption=NoUI`). Record the actual code if different |
| M6 | No password saved, server requires one | A clear failure and no window. Record the code (expected -128 or 80). Some reports say NoUI still shows a window when no password is saved: verify |
| M7 | Unicode server name, share and credentials | Mounts. Paths list correctly |
| M8 | Server unreachable or unresponsive (firewall dropping 445) | VizGui stops waiting at its timeout; the UI stays responsive. Note whether the mount later completes or the helper exits by itself, and how long the killed helper takes to disappear from `ps` |
| M9 | Retry during M8 | "Still running" until the first helper exits; never more than one helper per share |
| M10 | Quit VizGui during M8 | VizGui exits. The helper is gone or exits by itself shortly after |
| M11 | Already mounted under a different user name | Record the NetFS result. Expected: EEXIST (17) and the existing mount reused. Unverified |
| M12 | Helper memory and resources | `leaks <helper pid>` (or Instruments) on a deliberately slowed mount shows no CF leaks. No crash reports in Console for the helper |
| M13 | Returned mountpoint | Equals the `/Volumes/…` path shown by `mount`. Confirms the caller owns and must release the `mountpoints` array (no crash after `CFRelease`) |
| M14 | Option keys | Confirm in the SDK's `NetFS.h` that `kNAUIOptionKey` is `"UIOption"`, `kNAUIOptionNoUI` is `"NoUI"` and `kNetFSUseGuestKey` is `"Guest"` |
| M15 | "Saved login" mode (not offered in the UI yet) | With a Finder-saved Keychain item for the server, call `mount_share(..., system_login=True)` from a test script. Record whether NetFS uses the Keychain item silently, prompts, or fails. Only if silent and predictable should `system_login_supported()` become True on macOS |

## Linux (regression only; behaviour should be unchanged)

| # | Check | Expected |
|---|---|---|
| L1 | Existing saved share (GNOME Files/gvfs) | Mounts exactly as before; `gio` receives the same URL and answers |
| L2 | Share name with spaces or Unicode | Same as before |
| L3 | Share name with `#` or `%` | Now mounts (previously the URL broke). Unverified on gvfs |
| L4 | IPv6 server | `smb://[addr]/share`. Record how gvfs names the mount directory, because `find_mount` accepts both forms |
| L5 | Password containing a line break (hand-edited config) | Refused with "Password can't contain line breaks"; no `gio` runs |
| L6 | KDE desktop with gvfs installed, and the headless server under systemd | Unchanged |
