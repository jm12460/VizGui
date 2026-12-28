# VizGui security architecture review and remediation plan

Status, 2026-12-12 (revision 3, after the integration-readiness review):

- **SMB Stages 1–4 implemented** as review patches 0001–0004 against `main`
  at `b015fd2`, plus review fixes in 0006 (native mount lifecycle) and 0007
  (exact Linux gvfs matching). **Merged to `main` on 2026-12-12 as
  experimental on Windows and macOS:** implemented, but **not yet verified
  on real hardware** (see §4, "Integration readiness"). Saved-login mode is
  hidden on both until tested. **Update, 2026-12-13 (released in v0.7.0):**
  both native backends now pass manually started checks on GitHub's Windows
  Server 2022/2025 and macOS 15/26 runners, against a share each runner serves
  to itself; see "Verification status" in §4 for what that settles. They stay
  experimental until a Windows 11 PC, a Mac and a NAS are checked.
  Validation checklist: [SMB_NATIVE_VALIDATION.md](SMB_NATIVE_VALIDATION.md).
- **Phone remote:** design only. §5 is revised; the per-server CA is no
  longer recommended. Token hardening:
  [PHONE_TOKEN_HARDENING.md](PHONE_TOKEN_HARDENING.md) (revised: no automatic
  PIN rotation).
- **VLC control interface:** a random password for each VLC (A10 below).
- **Confirmed**: shown in current source and reproduced on Linux with fake
  subprocesses, synthetic credentials and loopback sockets.
- **Documented**: stated by vendor documentation or a primary source, not
  tested here.
- **Plausible**: follows from the code or documentation, not demonstrated.
- **Unverified**: an assumption that needs a real device or OS before anyone
  relies on it.

No macOS or Windows machine, real NAS, TV or phone was used. No osascript,
`net` or `gio` command was executed; each was replaced by a recorder. The
reproduction harness is kept outside the tracked tree.

---

## 1. Current architecture and trust boundaries

### Components

| Component | Runs where | Talks to |
|---|---|---|
| Desktop app (`viz-gui`, PySide6) | User's desktop; standalone or connected to a server | TVs, SMB shares, the server, phones (standalone only) |
| Headless server (`vizgui-server`) | Linux user service in practice; nothing in `server.py` stops it starting on macOS or Windows | TVs, SMB shares, phones, desktops |
| Phone remote (`remote.html` + `webremote.py`) | Any browser on the LAN | The plain HTTP port (default 8950) |
| Encrypted desktop link (`securelink.py`) | Server, TLS on port + 1 (8951) | Desktops on other computers, pinned certificate |
| Local admin socket (`source_admin.py`) | Server machine, Linux only | Same-user desktop (peer-credential check, private runtime dir) |
| Platform layer (`vizgui/platforms/*`) | Every OS | `gio` (Linux), `net use` (Windows), `osascript` (macOS) |

### Credentials and where they live

| Secret | Stored | Crosses the network? |
|---|---|---|
| SMB user, domain, password | `config.json`, plaintext, file mode 0600 (dir 0750 here) | Desktop → server only inside the local socket or the pinned TLS admin channel |
| Phone PIN (6 digits) | `config.json` | **Plain HTTP**, `POST /api/pair` |
| Per-device phone token | SHA-256 hash in `config.json`; plaintext in the phone's `localStorage` | **Plain HTTP**, `X-Viz-Token` header on every request |
| Shared `web.token` | `config.json` | Loopback desktop; legacy devices (plain HTTP) |
| Media ticket (`/media/<ticket>`, valid 6 h) | Server memory | **Plain HTTP**, in the URL path |
| Admin code / admin token | `config.json` on the server | Code never sent (SPAKE2); token only over pinned TLS |
| Server TLS key | `server-key.pem`, 0600; on Windows its own protected ACL (this user, SYSTEM, Administrators) since 0.7.0 | Never |

### Trust boundaries

1. **LAN ↔ phone remote (plain HTTP).** Anyone who can see or alter Wi-Fi
   traffic is on the wrong side of no boundary at all. Host and Origin checks
   stop other websites (DNS rebinding, CSRF), not network attackers.
2. **LAN ↔ desktop link (TLS, pinned via SPAKE2).** Sound against passive and
   active network attackers once paired; this review found nothing to change.
3. **Admin ↔ server host.** An admin-paired desktop may change sources,
   targets and pairing. It is not meant to run code on the server host.
   Finding 1 crosses this boundary on macOS.
4. **VizGui ↔ operating system.** Secrets handed to subprocesses become
   visible to anything that can read process arguments or audit logs.
5. **Same-user processes.** Out of scope as an attacker: they can already
   read `config.json`. Process-argument findings matter where exposure goes
   beyond the same user, mainly persistent logs.

### Phone-token scope (confirmed in `webremote.py` and `engine.web_do`)

A phone token can:

- read status, history and the library;
- list and search every filename in every source;
- cast any video inside a source;
- send TV keys, including power;
- pick or add a Cast target, but only one found by the server's own scan;
- clear watch history;
- get a 6-hour media ticket that downloads MP4, M4V or MOV files from the
  sources.

A phone token cannot:

- reach `/api/admin` or `/api/secure/pair` on the plain port (both refuse
  without TLS);
- use `source_*` commands;
- read SMB credentials or configuration.

SECURITY.md says paired phones "can only control playback". That undersells
it: filename listing and media download are also in scope.

---

## 2. Reproduction evidence for each Copilot finding

Copilot's ratings, for reference: #1 CRITICAL 9/10, #2 HIGH 10/10, #3 MEDIUM
9/10, #4 MEDIUM 9/10. These were not treated as established.

### Finding 1: AppleScript built from server and share. **Confirmed (source construction)**

`platforms/macos.py:79-92` builds `smb://{server}/{share}` without encoding
either value. It then places the URL inside a double-quoted AppleScript string
literal passed to `osascript -e`. User, domain and password go through
`quote(..., safe="")`, so those three cannot break out. Server and share are
not encoded.

The harness ran a small AppleScript string-literal lexer over the recorded
`-e` argument:

| Input | Text left outside string literals |
|---|---|
| ordinary server and share | `mount volume` |
| share containing `"` | `mount volume … &`: an attacker-chosen operator is now parsed as code |
| server containing `"` | same |
| share ending in `\` | the closing quote is escaped, so the literal is unterminated |
| user or password containing `"` | `mount volume` (percent-encoding holds) |

The inert payload used only string concatenation.

**Input validation does not prevent it (confirmed):**

- The desktop path (`SmbDialog.result_source`) only strips slashes and
  whitespace.
- The server path (`source_management.validate_new_source`) rejects control
  characters, `/` and `\`, but accepts `"`. The harness confirmed a share
  containing `"` passes.

**Not demonstrated:**

- Execution on macOS. No macOS machine was used.
- A path to a shell. AppleScript code execution reaches a shell through
  Standard Additions' `do shell script`, which is ordinary AppleScript
  available to osascript. That step is **plausible and standard**, not
  verified here.

### Finding 2: phone credentials over plaintext HTTP. **Confirmed**

The harness ran the real `_WebHandler` and the real `Engine.web_pair` on
127.0.0.1, behind a loopback proxy that recorded the bytes. Results:

- The PIN appeared in captured traffic. The issued token appeared in the
  pairing response and in every later `X-Viz-Token` header.
- Replaying the captured token on a new connection succeeded (HTTP 200).
- Re-sending the observed PIN was refused with "already used". The one-time
  PIN rotation works; the token remains replayable.
- By code inspection, media tickets travel in the URL path and grant
  6 hours of download without the token. (Since 2026-12-27 they end with the
  device: removing it, or New PIN & QR, stops them within about a second of
  sending. Someone who copies a link can still use it until then.)

### Finding 3: Windows password in `net use` arguments. **Confirmed (argument construction)**

The recorded argv was `['net', 'use', '\\\\nas\\media', '<password>',
'/user:WG\\user']`. `list2cmdline` turns that into a command line containing
the password verbatim.

### Finding 4: macOS password in osascript arguments. **Confirmed (argument construction)**

The recorded argv was `['osascript', '-e', 'mount volume
"smb://user:<password>@nas/media"']`. Percent-encoding changes only reserved
characters; an ordinary password appears as typed. The existing
`tests/test_platforms.py::test_macos_mount_share_via_osascript` asserts this
shape, so it will need rewriting.

### Control: Linux. **Confirmed safe for arguments**

`gio mount smb://server/share` receives credentials on stdin; the password
never appears in argv.

One new problem: a newline in user, domain or password shifts the
line-oriented stdin answers. The harness turned `line1\nline2` into two
answers. The likely effect is a failed or mis-credentialed mount, not code
execution. The server path rejects control characters; the desktop dialog
does not.

### Additional findings from this review (not in Copilot's list)

| # | Finding | Status | Note |
|---|---|---|---|
| A1 | No shared validator for server and share; `"` accepted on both paths | Confirmed | Root enabler of Finding 1 |
| A2 | Newline in Linux credentials corrupts gio stdin answers | Confirmed | Low |
| A3 | Windows `net use` arguments: a password starting with `/` may be read as a switch, and `*` may prompt for a password | Plausible | net.exe parses its own switches; not tested |
| A4 | Windows `lan_cidr` puts an IP into a PowerShell `-Command` string | Confirmed construction; not attacker-controlled (`net.local_ip`) | Hardening only |
| A5 | Phone tokens never expire; `last_seen` is memory-only | Confirmed | Lengthens the replay window from Finding 2 |
| A6 | Shared `web.token` is accepted from any address on the plain port | Confirmed | Needed by legacy devices; see decisions |
| A7 | The pairing attempt limiter is global, so a LAN host can delay legitimate pairing | Confirmed by design | Deliberate trade-off; note only |
| A8 | The server certificate has a 100-year validity, no SAN and no EKU | Confirmed | Fine for pinned desktops; unusable for browsers (§5) |
| A9 | Linux `find_mount` matched `server=`/`share=` as substrings, so share `media` could resolve to a mounted `media2` (and `nas` to `mynas`) | Confirmed; **fixed in 0007** | Wrong folder, not a credential issue |
| A10 | VLC's HTTP interface is started with the fixed password `vizgui` on `127.0.0.1:9099` | Confirmed; **fixed in 0.11.0** | See below |

#### A10: the VLC control interface

**Implemented (2026-12-27, released with 0.11.0):** steps 1 to 3 and 5 below, in
`vlc.py`: a random password for each VLC, kept with its port and pid in
`vlc-control.json` (0600, in the log folder), and a free port when 9099 is
taken. Step 4 on Linux: the port must be held by VizGui's own account, checked
before each request; not by pid, which a Flatpak's processes can't see of each
other. On Windows and macOS the pid must still run; the port's owner isn't
compared. The Windows check has only been tested with a stand-in. The process
list still shows the password to other accounts while that VLC runs. A VLC
opened by an older version isn't taken over: on Linux it's followed as one
opened by hand. The rest of this section describes it as it was before.

**What the code does** (`vlc.py`, `playback/targets.py`): when no VLC is
running, VizGui starts one with `--extraintf http --http-host 127.0.0.1
--http-port 9099 --http-password vizgui` and leaves it running when VizGui
exits. Before launching, it reuses anything on port 9099 that answers
`status.xml` with that password.

**Who can reach it:**

| Actor | Reach | Today |
|---|---|---|
| Remote LAN host | None: bound to loopback | Safe |
| Web page in the user's browser | DNS rebinding makes the page same-origin with `127.0.0.1:9099`; it can then set the `Authorization` header itself, because the password is public. Chrome's Local Network Access prompt (Chrome 142+) stands in the way in Chrome; Firefox and Safari don't prompt. Requests with credentials in the URL are blocked by current browsers | **Plausible**, the main remote risk |
| Another local user (shared machine) | Loopback is shared between users. The password is public, and it is also in VLC's command line (`/proc/<pid>/cmdline`, `ps`) | Can control the VLC |
| Same-user process | Everything anyway | Out of scope |

**What control gives:** play, enqueue and seek any path or URL VLC can open,
list folders through `browse.xml` (names of everything the user can read),
and read the current playlist (paths of the user's media). Whether option
strings passed through the HTTP interface can enable stream output (`:sout`,
writing files) depends on VLC's unsafe-option filtering: **unverified**, so
treat it as possible.

**Mistaken identity:** anything listening on 9099 first, such as another
user's VizGui VLC or a squatting process, is treated as VizGui's VLC: it
receives the playlist (file paths), and its replies feed Continue-watching.
Conversely, a second VizGui user can't start their own VLC while the port is
taken.

**Proposal (not implemented; one small stage, `vlc.py` and `VlcTarget`
only):**

1. **Per-launch secret:** `secrets.token_urlsafe(24)` when VizGui starts
   VLC, never a constant.
2. **Restart and reattach:** write `{pid, port, password, started}` to a
   private state file (`0600`, in the per-user cache or runtime directory)
   when VLC starts. A restarted VizGui reattaches only if that pid is alive
   **and** an authenticated `status.xml` succeeds. Otherwise it deletes the
   file and starts a new VLC.
3. **Port:** try 9099. If anything answers there without accepting the
   current secret, or the port is taken, pick a free loopback port (bind
   port 0, read it, close it, pass it to VLC). Never send playlist commands
   to an endpoint that hasn't authenticated.
4. **Process identity, where cheap:** on Linux, compare the listening
   socket's owner uid (`/proc/net/tcp`) with VizGui's uid. On Windows,
   compare the port's owning pid (`GetExtendedTcpTable`) with the pid
   VizGui started. On macOS, rely on the secret.
5. **Credential exposure:** the secret still appears in VLC's command line,
   readable by other local users on Linux (without `hidepid`) and macOS.
   That's acceptable for a per-launch, loopback-only secret. It ends the
   public-password and rebinding risks, while same-machine users can still
   see it. Removing it from argv needs VLC to read it from a private config
   file (`--config <file>`, **unverified** across VLC 3 builds); evaluate
   that separately.
6. **Hand-opened VLC:** unchanged. MPRIS on Linux is per-user D-Bus. Other
   platforms can't control a hand-opened VLC.

Tests: a squatter on 9099 that accepts any password never receives a
playlist; stale state file plus a dead pid leads to a fresh launch; the secret
is absent from logs and diagnostics; the reattach path sends the stored
secret.

---

## 3. Verified attacker prerequisites and realistic impact

| Finding | Who can exploit it | What they gain | Assessment |
|---|---|---|---|
| 1 AppleScript injection | (a) Anyone who can write the user's `config.json`: already equals running code as that user, so no gain. (b) **An admin-paired desktop managing a macOS headless server**: adds an SMB source with a crafted share, and the next mount or scan runs it. (c) A user persuaded to paste a crafted share name | AppleScript execution as the VizGui user; shell execution **plausible** through `do shell script` | Real privilege-boundary violation (admin ≠ shell). Exposure is small today: macOS is an untested backend with no package. Severity: **High** for the class, **low current exposure**. Fix first, because it is executable-code injection |
| 2 Phone over HTTP | Someone on the LAN who can see phone traffic: open or guest Wi-Fi; another client on WPA2-PSK who captures the phone's handshake (**documented** property of WPA2-Personal; WPA3-SAE prevents it); a compromised LAN device doing ARP spoofing; a malicious access point or router | Permanent, replayable control (scope in §1): TV power, casting, reading filenames, downloading media. Not SMB credentials, admin, or config. An active attacker can also race the PIN or alter the page | **Medium** in the stated home-network model (Copilot: High). Known and documented, not a regression. Worth an architectural fix |
| 3 Windows argv | Same-user processes (gain nothing; they can read `config.json`). Administrators. Readers of logs: Event 4688 with "Include command line" enabled (**documented**, off by default), Sysmon or EDR telemetry, SIEM copies. Other standard users generally can't read another user's process memory (**plausible**) | The SMB password, often durably in logs collected off the machine | **Medium**, mostly for managed or corporate machines. Cheap, clean fix |
| 4 macOS argv | Same-user processes, root, endpoint-security and EDR tools (**plausible**; macOS argument visibility to other users is **unverified**) | The SMB password | **Medium-low**; removed by the same change as Finding 1 |

---

## 4. SMB credential handling

### Credential lifecycle today (all confirmed in source)

1. **Collect.** `SmbDialog` (desktop standalone) or the server Sources dialog
   collects the password in a `QLineEdit` set to password echo mode. In
   connected mode it reaches the server over the local socket or pinned TLS.
2. **Save.** Plaintext in `config.json`. The file is created with `mkstemp`,
   so it is mode 0600, and replaced atomically.
3. **Retrieve.** `sources.source_path()` reads `config.CFG` on every browse,
   scan or cast check. It runs on HTTP threads too: a phone's browse can
   trigger a mount.
4. **Between components.** The password is a plain `str` passed through
   `smb_mount` and `mount_share`. It is never returned by `public_sources`
   and never written to the library cache (`_cache_signature` strips it).
   Diagnostics redact it.
5. **Into the OS.** Linux uses stdin (good). Windows puts it in argv
   (Finding 3). macOS puts it in argv inside executable source (Findings 1
   and 4).
6. **Exceptions and logs.** Mount errors carry the OS tool's stderr. Neither
   `gio` nor `net use` is known to echo the password (**plausible**; not
   tested on Windows). The desktop shows `str(e)` in a dialog; the phone
   gets a generic "Could not connect to SMB source".
7. **Change or remove.**
   - On edit, blank fields keep the saved values.
   - Switching to guest clears them.
   - Removing a source deletes them from config but does not unmount; the
     OS session (gvfsd, SMB redirector, Finder) stays up until logout.
   - Copies already in backups, dotfile repositories or filesystem snapshots
     remain.

### Approach S-A: in-process OS mount APIs, config storage kept

Pass the password to the OS as a function argument, never as a process
argument or script text.

- **Linux:** keep `gio mount` with stdin. Reject CR, LF and NUL in user,
  domain and password at every entry point.
- **Windows:** `WNetAddConnection2W` (mpr.dll) via `ctypes`, with
  `NETRESOURCEW{dwType=RESOURCETYPE_DISK, lpRemoteName=UNC, lpLocalName=NULL}`,
  password and user as parameters, and `CONNECT_TEMPORARY`. No new
  dependency. (**Documented** API; `net use` is a front end for the same
  service.) Behaviour to design for:
  - Error 1219 `ERROR_SESSION_CREDENTIAL_CONFLICT`: Windows allows one
    credential set per server per logon session (**documented**). VizGui must
    report it clearly and never silently cancel the user's own connection.
  - Errors 1326 (logon failure), 67 (bad network name), 53 (path not found),
    5 (access denied) and 86 (bad password) map to messages with no
    credential text.
  - Guest: `user="guest"`, empty password, matching today's behaviour.
    Windows 11 24H2 blocks insecure guest logons and requires SMB signing by
    default, so guest may fail regardless (**documented**; needs a device test).
- **macOS:** `NetFSMountURLSync` (NetFS.framework, macOS 10.8+) via `ctypes`
  and CoreFoundation strings. The URL is built from validated, percent-encoded
  parts; user and password are separate parameters. Options:
  - `kNAUIOptionKey = NoUI`, so there is no unexpected dialog on a headless
    server;
  - `kNetFSUseGuestKey` for guest.

  The volume mounts under `/Volumes` like Finder, with no root and no
  AppleScript. This one change removes **both** macOS findings.

  The API is thinly documented; NetFS.h is the reference. Developer-forum
  reports describe Apple Silicon failures and a path regression in macOS
  26.4, so it is **unverified** until tested on real hardware.
- **Pros:** fixes Findings 1, 3 and 4 at the root, with no new dependencies.
  The OS-facing interface stays `mount_share(server, share, credential)`.
- **Cons:** `ctypes` code on two OSes the maintainer can't test locally, so
  CI coverage is fake-call tests only. Passwords stay plaintext at rest.

### Approach S-B: S-A plus a credential store with an OS secret-store backend

Add `vizgui/credentials.py` with:

- `SmbCredential(user, domain, password)`, whose `repr` and `str` are
  redacted and whose password is read through `.reveal()`;
- `CredentialStore`, with backends:
  - **ConfigStore**: today's storage, mode 0600. Mandatory fallback; the only
    backend for headless servers.
  - **KeyringStore**: an optional dependency on the `keyring` package, giving
    Secret Service on Linux, a generic Keychain item on macOS and a generic
    Credential Manager credential on Windows.

The config then stores `{"credential": {"store": "keyring", "id": "<uuid>"}}`
instead of the password. Removing or editing a source deletes or replaces the
item VizGui created.

**What this does and doesn't buy** (stated plainly, per the review brief):

- It protects against leaks of `config.json`: backups, dotfile repositories,
  copying the config for support, screenshots of the file.
- It does **not** protect against same-user malware, which can query an
  unlocked keyring.
- These are app-owned generic secrets, so the OS SMB stack does **not** use
  them automatically:
  - Python `keyring` writes Keychain *generic* passwords; Finder and NetFS
    look up *internet* passwords for `smb://`.
  - It writes Windows `CRED_TYPE_GENERIC`; the SMB redirector uses
    `CRED_TYPE_DOMAIN_PASSWORD`.

  VizGui still reads the secret and passes it in-process (S-A).
- On headless Linux (systemd user service, no login session) Secret Service
  is usually absent or locked. That is where most VizGui SMB credentials live
  today, so the server keeps ConfigStore.
- Flatpak needs `--talk-name=org.freedesktop.secrets` or the Secret portal.
  KDE needs a KWallet with Secret Service support. Both are **unverified**.

### Approach S-C: delegate to the OS's own SMB credential stores

These stores are:

- Windows: `CRED_TYPE_DOMAIN_PASSWORD`, target = server, written with
  `CredWriteW`;
- macOS: an internet password for protocol `smb`, written with `SecItemAdd`;
- GNOME: the gvfs `NetworkPassword` schema.

With the credential saved there, VizGui mounts without a password and the OS
supplies it.

- **Pros:** VizGui never holds or re-reads the secret, and Explorer and Finder
  benefit too.
- **Cons:**
  - The credential is keyed per server, not per share, and is shared with
    other apps, so deleting it may break the user's own setup. VizGui would
    need to track ownership.
  - Behaviour differs sharply across OSes and desktops.
  - Keychain access prompts are likely (**unverified**).
  - It doesn't work for headless Linux, and it is hard to test.
  - `cmdkey /pass:` and `security add-internet-password -w` would put the
    password back on a command line, so only the in-process APIs qualify.

**A cheap subset worth taking:** a per-source mode "**use the login already
saved in this computer**". VizGui stores no password and mounts without one,
leaving the OS to find a credential the user saved through Finder, Explorer
or the GNOME keyring. This is just S-A with an empty password, so it adds
almost no code.

### As implemented (Stages 1–4)

S-A was adopted with these refinements. S-B (OS keyring) is deferred, and
S-C is not used.

- **One validator** (`vizgui/smb.py`) runs in the share dialog, the server
  admin API (`validate_new_source`) and again at the top of every platform's
  `mount_share`:
  - Server: IPv4, IPv6 (stored canonical and unbracketed; zone IDs
    refused), or a name of letters (any script), digits and `- . _`.
  - Share: anything except control characters, `/`, `\`, `"`, `.` and
    `..`. Spaces, Unicode, `$`, `&`, `#` and `%` are kept and encoded per
    platform.
  - User name and domain: anything but control characters.
  - Password: anything but NUL, CR and LF. Linux `gio` reads one answer per
    line, and the native APIs take NUL-terminated strings.
  - Errors name the field, never the value.
- **macOS:** `osascript` is gone.
  - `NetFSMountURLSync` runs in a short-lived helper process
    (`platforms/_netfs_mount.py`, started as `python -I -S`, standard
    library only, no `site` or `.pth` code).
  - The request, including the password, goes over the helper's stdin.
  - The URL is built from percent-encoded parts and never contains the
    password.
  - At VizGui's deadline the helper is killed and reaped in the background,
    by `wait()` on the helper itself (a process NetFS starts can't hold the
    share claimed through an inherited pipe).
  - The helper never releases the returned mountpoints array (its ownership
    is undocumented; the process exits right after) and type-checks its
    first item before reading it.
- **Windows:** `net use` is gone. `WNetAddConnection2W` is called via
  `ctypes` with `CONNECT_TEMPORARY` and no drive letter:
  - the user name (`DOMAIN\user`) is a parameter;
  - the password goes in a native buffer that is zeroed after the call;
  - NULL and "" are distinguished per the API contract (NULL means Windows'
    default, "" means no password; guest sends `guest`/""). The buffer is
    sized in UTF-16 units, so non-BMP characters fit.
  - **A user name with no password is refused** before any network traffic:
    a NULL password makes Windows pick "the default password associated
    with" that user, undefined for accounts other than the signed-in one.
    (`net use` failed in this case too, prompting on a console VizGui doesn't
    have.)
  - No user name and no password sends NULL/NULL, exactly what `net use`
    without `/user` did.
  - Everything that touches the network runs on the bounded worker,
    including the `os.path.isdir` check for an existing connection, which
    opens an SMB session and can hang.
  - Error 1219 is explained and never resolved by disconnecting anything.
  - `lan_cidr` now runs a fixed PowerShell command and matches the address in
    Python.
- **Timeouts without cancellation:** neither native API can be cancelled
  reliably.
  - VizGui stops *waiting* at its deadline. The call itself continues until
    the OS gives up: in a killed helper on macOS, in a daemon thread on
    Windows.
  - Each share has at most one outstanding attempt (`smb.claim_attempt`),
    and at most `smb.MAX_ATTEMPTS` (8) across all shares. Later callers wait
    for one to end, within their own deadline, instead of stacking new calls
    behind a stuck one. That bounds threads (Windows) and helper processes
    (macOS) however many unreachable shares are configured. It does not make
    the OS operation finish sooner.
  - **A mount VizGui gave up on may still complete:** on Windows, the
    worker's call finishes when the server answers; on macOS, if the kernel
    mount call had started before the helper was killed. The next attempt
    finds and reuses it. Nothing VizGui-side treats a timeout as "definitely
    not mounted".
  - On exit, Windows ends the daemon worker threads with the process;
    killed macOS helpers are reaped by the OS if VizGui exits first.
  - The old `osascript` and `net use` timeouts had the same limit: killing
    the client process didn't cancel the mount in Finder or the SMB
    redirector.
- **Sign-in modes:** password and guest shares are saved exactly as before.
  - The only new field is `"auth": "system"` ("the login already saved on
    this computer"), written only when the user picks it.
  - **Not offered in the UI on any platform yet.** Windows
    (`SYSTEM_LOGIN_VALIDATED`) and macOS wait for W9/W9a and M15. Linux
    refuses it rather than substituting another login. A saved entry that
    already asks for it is honoured on Windows (NULL/NULL, as legacy
    `net use` without `/user`), refused on Linux, and attempted without a
    login on macOS.
  - The server's Sources dialog never offers it, because the server mounts
    the share.
  - An unknown `auth` value from a newer version is refused, not guessed.
- **Lifecycle:**
  - Mounting never writes configuration.
  - Editing keeps saved credentials for blank fields. Only an explicit
    switch to guest or saved-login clears them.
  - Removing a source never disconnects an existing mount.
  - No keyring or OS credential store is read or written.
- **Linux:** unchanged `gio` calls for every valid share; `find_mount` now
  parses the gvfs directory name into decoded fields and compares server
  and share exactly (A9).

### Verification status

| Behaviour | Status |
|---|---|
| Validation rules, error texts free of values, config round-trips, unknown `auth` refused | **Verified on Linux** (real code) |
| Linux `gio` input byte-identical to before for valid shares; exact gvfs matching | **Verified on Linux** with recorded `gio` and real directories; gvfs naming itself **unverified** (L4a) |
| macOS helper runs as `python -I -S`, reads stdin, never echoes the request | **Verified on Linux** (real subprocess; NetFS absent, so it reports `no-netfs`) |
| Arguments passed to `WNetAddConnection2W` (decoded from the real `ctypes` objects); password buffer wiped; non-BMP sizing | **Mocked**: VizGui's side only |
| Arguments and option dictionary passed to NetFS; CF objects released; mountpoints untouched | **Mocked** (fake CoreFoundation) |
| Timeouts, per-share and global caps, late completion, kill and reap, thread or reaper failure | **Mocked** (fakes that block) |
| Everything Windows or macOS does in response | **Partly verified on GitHub's runners** (2026-12-13), against a share the runner serves to itself; still **unverified** with a real NAS or a desktop session. Per assumption below |

**Native-platform assumptions** (each has a W/M/L check; "runners" means
GitHub's Windows Server 2022/2025 or macOS 15/26 runners, details in
[WINDOWS_CI.md](WINDOWS_CI.md), [MACOS_CI.md](MACOS_CI.md) and
[SMB_NATIVE_VALIDATION.md](SMB_NATIVE_VALIDATION.md)):

1. `NETRESOURCEW` layout and `WNetAddConnection2W` argument order through
   `ctypes` on x64 and ARM64 (from `winnetwk.h`). W1. **x64: verified** against
   the SDK headers and by real sign-ins on the runners; ARM64 unverified.
2. Which credential Windows uses for NULL user and password. W9, W9a. On the
   runner it used the signed-in account; Credential Manager unverified.
3. The Win32 code Windows returns for each failure (1326, 1219, 1272, 53,
   67, …). W3, W5, W6. **Seen on the runners:** 1326 wrong password, 1219
   another account, 1331 disabled guest, and 67 not only for a missing share
   but for a missing or silent server (the message now says so). 1272
   (guest blocked) not seen.
4. `CONNECT_TEMPORARY` leaves no persistent connection or saved credential.
   W15. No Credential Manager entry on the runners; sign-out unverified.
5. A call VizGui stopped waiting for completes or fails on its own, and
   process exit during it is clean. W11a, W14. **Verified on the runners.**
6. NetFS option keys `UIOption`=`NoUI` and `Guest`. M14. **Verified** against
   the SDK headers.
7. `NoUI` never shows a window, including when no password is saved. M5, M6.
   Refused with 80 on the runners, but nobody was watching a session there.
8. The URL form `smb://DOMAIN;user@host/share` carries the domain. M4
9. NetFS result codes (0, 17, 80, −128, −6003). M5, M6, M11. **Seen on the
   runners:** 0, 17 (already mounted), 80 (refused), 2 (unknown share); the
   SDK's "no shares" code is −5998, now mapped too.
10. The mountpoints array holds CFStrings. M13. **Verified on the runners.**
11. Killing a helper inside NetFS leaves no half-mounted volume, and
    whether NetFS starts child processes. M8a, M8b. No child processes seen
    on the runners (M8b); M8a unverified.
12. Keychain behaviour without a login (saved-login mode). M15
13. gvfs directory naming (`smb-share:` + percent-encoded `key=value`
    pairs), and gvfs's handling of `%23`, `%25` and `%3F` in share URLs.
    L3, L4a, L4b

### Integration readiness

Decision (2026-12-12): everything below was committed to `main` together, so
the native backends can be tested on real machines. The Windows and macOS
rows stay **experimental** until their checks pass; platform problems found
then are fixed on `main`.

| Patch | Ready? | Why |
|---|---|---|
| 0001 Validation | **Ready** | Platform-neutral; blocks the AppleScript injection by itself; Linux input unchanged |
| 0007 Linux gvfs matching | **Ready** | Removes false matches only; names without `,` or `=` in values match as before |
| 0002 + 0006 macOS NetFS | **Code-complete; needs M1–M8, M13, M14 on a Mac first** | No AppleScript fallback by design, so a wrong binding would break SMB on macOS entirely. Finding 4 (argv password) is local-only and lower severity than the injection 0001 already blocks |
| 0003 + 0006 Windows WNet | **Code-complete; needs W1–W8, W10a, W11–W11c, W14 on Windows first** | Same reasoning: no `net use` fallback, and Finding 3 is local-only |
| 0004 Sign-in modes | **Ready with 0002/0003** (patch order) | Config and UI logic verified on Linux; saved-login is not offered anywhere yet |
| 0005 + 0008 Docs | Committed with the code | §2 describes the injection; the fix is public with it |

### Recommendation

- **S-A now.** Required to remove all three code-level findings.
- **Add** a shared input validator, the `SmbCredential` type, and the
  "use the login already saved" mode.
- **S-B as a later, separate stage.** Desktop-only and opt-in, offered where
  an unlocked backend is detected, with the server always on ConfigStore.
  This needs your decision (§12).
- **Reject S-C as the default.** Its ownership and per-server conflicts
  outweigh the benefit, and the "already saved" mode covers the useful case.
- **Reject encrypting `config.json`** with a key stored beside it. That is
  obfuscation, not a security property.

**Input validation (part of S-A):**

- A server must be an IPv4 address, an IPv6 literal, or a hostname of LDH
  labels (IDNA-encoded if non-ASCII).
- A share is 1–80 characters with no control characters and none of
  `" / \ [ ] : | < > + = ; , ? *` (the Windows share-name restrictions, which
  Samba-served shares in practice satisfy; **plausible**).
- The validator runs at three points: the desktop dialog, the admin API, and
  again inside every `mount_share`, as defence in depth.
- Saved sources that now fail validation are shown as "invalid, edit to fix",
  never deleted.

---

## 5. Secure phone communication (revised 2026-12-12)

Revised after review. The first draft recommended a per-server private CA
(old P-B) as the default; that recommendation is **withdrawn**. The problem
isn't only encrypting traffic. The phone must also know it's talking to the
right VizGui server, and a first contact over the LAN must resist an active
attacker. This section compares four approaches against those requirements.
**Nothing here is implemented.** Token and pairing hardening that applies to
any transport is in [PHONE_TOKEN_HARDENING.md](PHONE_TOKEN_HARDENING.md).

### Facts that constrain every option

- **Documented:** `crypto.subtle` exists only in secure contexts, so a page on
  `http://192.168.x.x` has no WebCrypto. Script served over HTTP can be
  replaced by the attacker it is meant to stop. Application-layer encryption
  in page JavaScript therefore can't authenticate the server, and it is
  **rejected** in every option.
- **Documented:** Apple requires TLS server certificates to be valid ≤ 825
  days, name the host in the SAN, and carry the serverAuth EKU.
  Publicly trusted certificates are moving toward much shorter lifetimes.
- **Documented:** publicly trusted CAs don't issue for private IP addresses
  or `.local` names. Let's Encrypt now issues *public*-IP certificates, valid
  about six days. A LAN service can get a public certificate only under a
  real DNS name (DNS-01 validation needs no inbound connection).
- **Documented:** Certificate Transparency logs publish the **names** in each
  certificate, not the addresses those names resolve to. A LAN IP becomes
  public only if it is encoded *in the name* (the plex.direct style, e.g.
  `192-168-1-5.<id>.example`). Tailscale notes that `tailscale cert`
  publishes the machine and tailnet names in CT.
- **Documented:** on Android 11+, a user CA can be installed only from
  Settings. **Unverified:** whether Chrome on Android trusts user CAs (user
  reports say yes) and whether iOS or Chrome **enforce name constraints on
  user-installed roots**. No primary source was found; it needs device tests.
- **Documented:** Chrome 142+ asks permission before a *public* origin calls
  private addresses (Local Network Access). A page served from the LAN that
  calls its own origin isn't affected. **Unverified:** how LNA classifies a
  public hostname that resolves to a private IP (option B).
- **Documented:** HSTS doesn't apply to IP-address hosts, and `localStorage`
  is per origin. Every option therefore means each phone pairs again on the
  new origin, and the old HTTP origin stays available to a user who opens an
  old bookmark until HTTP is turned off.

### Option A: bring your own browser-trusted HTTPS endpoint

VizGui serves the phone remote with a certificate the user already has, or
behind a proxy that has one. Sources:

- `tailscale cert` (Let's Encrypt for `machine.tailnet.ts.net`, with the
  phone on the tailnet), or `tailscale serve`;
- the user's own domain plus an ACME client using DNS-01;
- an existing reverse proxy (Caddy, Traefik, nginx).

There are two ways to deploy it:

- **Direct termination:** VizGui loads a configured certificate and key and
  reloads them when they change (renewal is the user's tool's job).
- **Behind a proxy:** a dedicated listener bound to loopback or a configured
  address. The transport is decided by *which listener* accepted the
  connection, never by `X-Forwarded-Proto`. The public LAN plain listener can
  then be turned off so the proxy can't be bypassed. `X-Forwarded-For` is
  used only for rate limiting and display. Host and Origin checks use the
  configured public name, and the legacy shared token is never accepted on
  the proxy listener. A proxy is never trusted just because it connects
  locally: the user configures it explicitly.

| | |
|---|---|
| Strengths | Browser-validated TLS. VizGui holds no trust anchor that could hurt the phone if stolen. Small code change (a certificate source plus a listener) |
| Weaknesses | Only for users who already run, or will set up, Tailscale, a domain or a proxy. Tailscale and some domains depend on internet and DNS for renewal |

### Option B: a public DNS name with ACME DNS-01

There are two variants:

- **B1, user-owned domain.** This is a special case of A: the user's ACME
  client and DNS provider do the work, and VizGui can document it rather
  than implement it.
- **B2, a project-operated zone** (`<id>.vizgui-example.net`, with a
  wildcard certificate per server issued by a project service). This needs a
  domain, DNS hosting with an API, an issuance service that proves control of
  each server's subdomain, rate-limit management, and abuse handling. The
  project becomes security-critical infrastructure: a compromise of the
  issuance service lets an attacker obtain valid certificates for any
  VizGui server's name.

Further facts for B2:

- **Privacy (documented):** CT logs expose each server's subdomain. Encoding
  the LAN IP in the name, which is how the name resolves without per-server
  DNS updates, publishes the IP; without it, the DNS zone must track address
  changes.
- **Offline (documented):** the certificate keeps working until it expires,
  but renewal needs the internet. Lifetimes are shrinking, so offline time is
  bounded.
- **Reliability (plausible):** routers with DNS-rebinding protection refuse
  public names that resolve to private IPs, so the remote fails to resolve on
  those networks.

B2 is not appropriate for this project without a long-term hosting and
security commitment.

### Option C: per-server private CA (formerly P-B), re-evaluated

- **Trust scope:** the user installs a root that the phone trusts for every
  site, unless name constraints are enforced, which is **unverified**.
- **Constrained-root alternative:** a directly trusted, self-signed leaf
  (`CA:FALSE`) limits the scope to that one certificate. On iOS, full trust
  is a per-root toggle under Certificate Trust Settings, and whether a
  `CA:FALSE` self-signed certificate appears there is **unverified**. Even if
  it works, the leaf can't rotate without reinstalling, so IP changes and
  renewals (≤ 825 days) mean reinstalling it on every phone.
- **Bootstrap:** a QR containing the certificate fingerprint doesn't help
  unless something *other than the downloaded file* checks it, and the phone
  OS's profile installer won't compare against a QR. "Compare these digits"
  depends on users who rarely do. No browser-only flow authenticates the CA
  download against an active attacker: the download happens before any trust
  exists.
- **Key compromise:** the CA key sits on the server. If constraints aren't
  enforced, it is a key that can intercept every HTTPS site that phone
  visits. Recovery means removing the profile from every phone by hand;
  there's no revocation checking for user roots.
- **Uninstall:** VizGui can't remove a trusted root from a phone. Users must
  remember to delete it.
- **Browser behaviour on change:** a rotated leaf from the same CA is
  seamless. A new CA after reinstalling the server means a full warning
  until the user installs it again.

**Verdict: don't ship it.** Even with perfect name constraints, onboarding
can't be authenticated, and the failure mode (an interception root on a
family member's phone) is worse than the problem it fixes. Revisit only if
real-device tests show enforced constraints *and* an authenticated bootstrap
becomes possible.

### Option D: a different onboarding architecture

- **Native companion app (iOS and Android).** The app can do what a browser
  can't: pin the server certificate from a QR or SPAKE2 pairing, exactly as
  desktops already do (`securelink.py`). Among the options here, it is the
  one that gives users without their own domain or Tailscale
  active-attacker resistance with no infrastructure.
  - Costs: two store listings, an Apple developer account, review cycles and
    a second UI to maintain.
  - The browser remote would stay for casual use.
- **An established pairing standard:** none exists for "browser to LAN
  device" with server authentication. WebAuthn authenticates the *user* to a
  trusted origin, not the server. Web Bluetooth and WebUSB aren't on iOS.
- **Rejected:** custom JavaScript cryptography over HTTP, for the reason
  given above.

### Comparison

| Criterion | A: bring your own | B2: project DNS | C: private CA | D: native app |
|---|---|---|---|---|
| Passive attacker | Protected | Protected | Protected | Protected |
| Active attacker | Protected (public PKI) | Protected | **Bootstrap exposed**; afterwards protected | Protected (pinned via pairing) |
| Initial trust | Public CA plus the user's own name | Public CA plus project name | Unauthenticated download | SPAKE2 or QR pin, as desktops do |
| Usability | Easy if Tailscale or a domain already exists; otherwise hard | Easiest | 6–10 taps, vendor-specific, error-prone | Install an app |
| iOS / Android | Works | Works (unless DNS rebinding is blocked) | Unverified trust behaviour | Works |
| Offline LAN | Until expiry (or Tailscale's own path) | Until expiry | Works | Works |
| Dependencies | The user's Tailscale, domain or proxy | Project domain, DNS and issuance service | None | App stores, developer account |
| Maintenance | The user's renewal tool | Project operates PKI | Reissue leaves; CA backup | App releases |
| Migration | Re-pair on the new origin | Re-pair | Re-pair plus install the CA | Pair in the app |
| Compromise recovery | Revoke via the user's CA; re-pair | Project-wide incident | Manual root removal on each phone | Re-pair; per-device revocation |

### Recommendation

1. **No HTTPS option is ready to become the default for ordinary users.**
   The plain-HTTP remote stays the default for now, documented honestly.
2. **Now:** do the transport-independent hardening in
   [PHONE_TOKEN_HARDENING.md](PHONE_TOKEN_HARDENING.md). Order: last-used
   tracking, pairing limits, media-ticket and GET fixes; then inactivity
   expiry; then retiring the shared token.
3. **Next secure option to build: A (bring your own endpoint)**, starting with
   a direct certificate file (which covers `tailscale cert` and DNS-01
   users), then the proxy listener. It gives security-minded users real TLS
   at low cost, without VizGui holding a trust anchor.
4. **Keep a native companion app (D) open as a possible later option.** It
   is one route to active-attacker resistance for users who have neither a
   domain nor Tailscale, without project-run infrastructure. It isn't the
   only viable route: browser-trusted HTTPS (A) already covers users with
   their own name, and simpler ways to obtain such a name may appear (for
   example routers or NAS vendors issuing local certificates). Revisit after
   A ships and real usage is known. It's a product decision, not a code
   one.
5. **Don't build C.** Don't build B2 without a long-term infrastructure
   commitment.

### What can be reused from the desktop link

- **Reusable:**
  - the TLS listener (`securelink.start_secure_server`) for option A;
  - the device registry, revocation and generation counters;
  - `AttemptLimiter` (extended as proposed);
  - Host and Origin checks and security headers;
  - the whole SPAKE2 pairing, but **only for a native app (D)**.
- **Not reusable in a browser:**
  - SPAKE2 pinning (no page access to the peer certificate, and no WebCrypto
    over HTTP);
  - the desktop certificate (100-year validity, no SAN or EKU);
  - port 8951's certificate, which desktops pin and which must not change.

---

## 6. Architecture (SMB as implemented; phone as proposed)

```text
SmbDialog ───────────┐
Admin API (TLS/socket)┼─► smb.validate_* ─► saved entry {server, share, guest, user,
setupcheck / browse ─┘                       domain, password[, auth:"system"]}
                                                  │ smb.mount_arguments(entry)
                                                  ▼
             platforms.mount_share(server, share, user, domain, password|None,
                                   guest, timeout, system_login)
             │ validate again │ claim one attempt per share │
  Linux: gio + stdin    Windows: WNetAddConnection2W     macOS: helper process
  (unchanged)           (ctypes, worker thread)          (stdin JSON → NetFSMountURLSync)

Phone ─HTTP 8950 (default for now; hardened tokens, PHONE_TOKEN_HARDENING.md)
Phone ─HTTPS, bring-your-own certificate or proxy listener (proposed, §5 option A)
Desktop ─TLS 8951 (pinned, unchanged)
```

Why this design:

- It removes **all dynamic code generation and all credential-bearing
  arguments**. A test now fails if `osascript` appears anywhere in the
  package, and tests check that no password reaches argv. This is a
  structural guarantee, not an escaping rule.
- Linux is byte-for-byte unchanged for every previously valid share: the
  same `gio` URL and the same answers.
- Configuration stays backward and forward compatible: one optional field,
  and older versions ignore it safely.
- Native mistakes on macOS crash a helper process, not VizGui.

---

## 7. Compatibility and migration

**Implemented SMB changes:**

- **Saved sources:** load and save unchanged (round-trip tested, including
  unknown fields).
  - A saved value the validator now refuses (e.g. a share containing `"`)
    fails to mount with a message naming the field, and stays in the config
    untouched for the user to edit.
- **Linux:** no visible change for valid shares.
  - Shares with `#`, `%` or `?` now mount; their URLs were broken before.
  - IPv6 servers now get a bracketed URL; they were broken before.
- **Windows:**
  - A share with a user name but no saved password now asks Windows for
    that user's saved or default password. Before, `net use` would have
    prompted invisibly and failed.
  - Guest access is likely blocked by Windows 11 24H2 defaults (error 1272),
    and now says so.
  - IPv6 servers use `ipv6-literal.net` UNC names (previously broken).
- **macOS:** no migration burden (the backend was untested and unpackaged).
  Frozen macOS builds can't run the helper and say so.
- **Downgrade:** a `"system"` entry seen by an older VizGui behaves as a
  share with no saved login. That is the same request on Windows.

**Phones (proposed):** every phone pairs again on any new HTTPS origin and
re-adds its home-screen icon. HTTP keeps working until the user turns it off.
Desktops are unaffected.

---

## 8. Security invariants

SMB invariants 1–5 and 9–11 are enforced by tests in the SMB patches; test
files are named in brackets. Phone invariants 6–8 apply to future phone work.

1. No VizGui code constructs AppleScript, shell, PowerShell or other
   executable source from data. Subprocess calls take argv lists of fixed
   verbs plus validated values. [`test_smb_macos` no-osascript guard;
   `test_static_guards` fixed `-Command` text]
2. No secret appears in any subprocess argv or environment, exception
   message, log record, diagnostics report, library cache, admin or phone
   API response, or `repr()`. [sentinel tests in `test_smb_*`;
   `test_static_guards`. The AST guard sees only direct use of a
   secret-named variable; the platform tests cover indirect use]
3. SMB server and share values are validated at every entry point and again
   inside `mount_share`. [`test_smb_validation`]
4. Credentials reach the OS only through stdin (Linux `gio`, the macOS
   helper) or in-process API parameters (Windows).
5. Mounting never writes configuration. Editing keeps saved credentials
   unless the user switches mode. No OS credential store is read or written.
6. *(Phone)* Tokens are bound to the listener that issued them. A token that
   crossed plaintext never gains HTTPS trust. Transport is never taken from
   request headers.
7. *(Phone)* Desktop pins (8951) never change because of phone work.
8. *(Phone)* VizGui never asks a phone to trust a VizGui-held root
   certificate (option C is withdrawn).
9. Admin capability never implies code execution on the server host.
10. Any credential rotation takes effect in memory before it is saved and
    fails closed. This is existing behaviour and must be kept.
11. At most one native SMB connection attempt per share is outstanding.
    Callers wait within their own deadline and never stack calls.
    [`test_smb_macos`, `test_smb_windows`]

---

## 9. Tests

**Added with the SMB patches** (they run on Linux with fakes):

- `tests/test_smb_validation.py`:
  - a corpus of valid and invalid servers, shares and credentials (Unicode,
    IPv6, quotes, backslashes, control and bidi characters, lengths);
  - entry points (dialog, admin API);
  - each platform refusing before any process or native call.
- `tests/test_smb_macos.py`:
  - argv and stdin separation;
  - URL encoding;
  - error mapping without echo;
  - timeout, kill and background reap;
  - one helper per share under concurrency;
  - frozen builds;
  - the helper's own protocol, run for real as `python -I`;
  - the no-osascript guard.
- `tests/test_smb_windows.py`:
  - the real `NETRESOURCEW` and `ctypes` argument construction, read by a
    fake `mpr`;
  - NULL, empty and supplied passwords;
  - buffer wiping;
  - error 1219 without any disconnect;
  - timeout and busy handling;
  - one call per share under concurrency.
- `tests/test_smb_credentials.py`:
  - legacy entries keep their meaning;
  - explicit and unknown modes;
  - config round trip with unknown fields and file mode 0600;
  - dialog edits never erase credentials;
  - saved-login offered only where supported, and never hidden once saved;
  - what each platform sends per mode;
  - Unicode end to end;
  - a failed mount changes nothing;
  - projections are secret-free;
  - headless import without Qt or a keyring;
  - daemon workers.
- `tests/test_static_guards.py`: no secret-named value in any spawn argv or
  env; PowerShell `-Command` must be fixed text.

**Proposed for the phone work:**

- listener-bound token tests;
- loopback-only shared-token tests, including a forged `X-Forwarded-For`;
- per-client and global limiter tests;
- expiry and clock-skew tests;
- a loopback capture test asserting no PIN or token bytes in cleartext on
  any HTTPS listener.

---

## 10. Real-device validation

SMB: [SMB_NATIVE_VALIDATION.md](SMB_NATIVE_VALIDATION.md) (Windows W1–W16
with W9a, W10a and W11a–c; macOS M1–M15 with M8a–c; Linux L1–L6 with L4a–b).
None has been run yet.

Phone, before any HTTPS option ships:

| Platform | Must verify |
|---|---|
| iOS Safari (current and n-1) | Option A certificate accepted; home-screen web app; sleep and resume; server restart; IP change (with a DNS name); cookie session survives a week without visits |
| Android Chrome (Pixel, Samsung) | The same, plus Local Network Access behaviour for the page's own origin |
| Desktops | Pinned 8951 link unaffected |

---

## 11. Implementation stages and rollback points

| Stage | Status | Content | Rollback |
|---|---|---|---|
| **1** Validation | Implemented (patch 0001) | `smb.py` validators at every entry point and platform boundary; Linux newline hardening; IPv6 host forms | Revert the patch; no data migration |
| **2** macOS NetFS | Implemented (0002), unverified on macOS | Helper process; no `osascript`; per-share attempt tracking (`smb.claim_attempt`) | Revert to the Stage 1 state (validated `osascript`; Finding 4 returns) |
| **3** Windows WNet | Implemented (0003), unverified on Windows | `WNetAddConnection2W`; fixed-text `lan_cidr` | Revert to `net use` (Finding 3 returns; Stage 1 still protects) |
| **4** Sign-in modes and lifecycle | Implemented (0004) | `auth: "system"`, `mount_arguments`, dialog mode choice, lifecycle and leak tests | Revert. Configs stay readable; `"system"` entries then act as no-login shares |
| Review fixes | Implemented (0006, 0007) | 0006: bounded Windows probe, global attempt cap, Windows refuses user-without-password and hides saved-login, macOS `-I -S` and wait-based reaping, mountpoints untouched. 0007: exact gvfs matching | Revert either alone (0006 needs 0002–0004; 0007 needs only 0001) |
| VLC secret | Done (2026-12-27) | A10 | — |
| 5 Keyring | Deferred | Optional desktop KeyringStore | — |
| T1–T4 Phone tokens | Proposed | [PHONE_TOKEN_HARDENING.md](PHONE_TOKEN_HARDENING.md) §7 | Each one is switchable |
| A Phone HTTPS (bring your own) | Proposed | Certificate-file listener, then proxy listener | Turn it off; HTTP is unchanged |

Each stage is its own commit on `main` after `b015fd2`, in the order above,
and each was tested on its own.

---

## 12. Remaining risks and decisions needing approval

### Remaining risks

- **Windows and macOS SMB code is tested only against fakes.** Every
  native-API assumption is listed in the implementation report and in
  [SMB_NATIVE_VALIDATION.md](SMB_NATIVE_VALIDATION.md).
- **Uncancellable native calls:** a stuck connection keeps one thread
  (Windows) or helper process (macOS) per share alive until the OS times
  out, at most 8 in total; a mount VizGui gave up on may still complete.
- **UI thread:** adding a share in the desktop Setup dialog still mounts on
  the UI thread (as before), so an unreachable server freezes the dialog for
  up to the 30 s timeout. Pre-existing; worth moving to `run_async` later.
- **VLC control interface** (A10): other accounts on the same computer can read
  the running VLC's password in the process list.
- **SMB passwords at rest:** still plaintext in `config.json` (mode 0600).
  Removed sources may survive in backups and snapshots.
- **Phone remote:** still plaintext HTTP by default, with non-expiring
  tokens, until the token hardening and option A ship.
- **Same-user malware:** can read every secret. Out of scope by design.

### Decisions for you

1. **Commit and publication:** done; everything is on `main`, with Windows
   and macOS marked experimental until validated.
2. **Saved-login mode:** hidden on Windows and macOS until W9/W9a and M15
   pass (recommended). Then flip `SYSTEM_LOGIN_VALIDATED` (Windows) or
   `system_login_supported()` (macOS).
3. **Windows user name without password:** refused (recommended until W9a
   shows what Windows sends), or allowed as the API contract permits.
4. **Phone direction:** approve option A (bring-your-own certificate, then
   the proxy listener) as the next implementation candidate. Keep D open,
   to revisit after A.
5. **VLC secret** (A10): done.
6. **Phone token hardening:** approve T1–T3 and the specific choices in
   [PHONE_TOKEN_HARDENING.md](PHONE_TOKEN_HARDENING.md) §8 (absolute
   lifetime, retiring the shared token, limiter values, cookies on HTTPS).
7. **Keyring (S-B):** stays deferred until native mounting is validated
   (your instruction); revisit afterwards.

### Sources consulted

Revision 2 adds:

- [Let's Encrypt: IP address certificates](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability.html)
- [Tailscale: Enabling HTTPS (CT publication)](https://tailscale.com/kb/1153/enabling-https/)
- [Chrome: Local Network Access](https://developer.chrome.com/blog/local-network-access)
- [Apple: certificate management (user roots)](https://support.apple.com/guide/deployment/depb5eff8914)
- [Microsoft: WNetAddConnection2](https://learn.microsoft.com/windows/win32/api/winnetwk/nf-winnetwk-wnetaddconnection2w)
- [NetFS API diffs (async and cancel)](https://developer.apple.com/library/archive/releasenotes/General/APIDiffsMacOSX10_8/NetFS.html)
- [NetFS option keys (community sample)](https://gist.github.com/pudquick/1362a8908be01e23041d)
- [MacScripter: NoUI caveat](https://macscripter.net/t/problem-mounting-server-on-error-it-blocks-continuing/65601)

Revision 1:

- Apple: [Requirements for trusted certificates in iOS 13 and macOS 10.15](https://support.apple.com/103769)
  and [About upcoming limits on trusted certificates](https://support.apple.com/en-qa/102028)
- MDN: [Crypto.subtle (secure contexts)](https://developer.mozilla.org/docs/Web/API/Crypto/subtle)
- Android 11 CA installation: [HTTP Toolkit write-up](https://httptoolkit.com/blog/android-11-trust-ca-certificates/)
  and [Network security configuration](https://developer.android.com/training/articles/security-config)
- Chrome Root Store: [FAQ](https://chromium.googlesource.com/chromium/src/+/main/net/data/ssl/chrome_root_store/faq.md)
- NetFS: [API diffs, OS X 10.8](https://developer.apple.com/library/archive/releasenotes/General/APIDiffsMacOSX10_8/NetFS.html),
  [forum: Apple Silicon failure](https://developer.apple.com/forums/thread/716729),
  [forum: macOS 26.4 path change](https://developer.apple.com/forums/thread/821197)
- WNet credential conflicts: [KB 183366](https://mskb.pkisolutions.com/kb/183366)
- Windows process command-line auditing: [Microsoft Learn](https://learn.microsoft.com/windows-server/identity/ad-ds/manage/component-updates/command-line-process-auditing)
- AppleScript `mount volume` parameters: [O'Reilly, AppleScript: The Definitive Guide](https://www.oreilly.com/library/view/applescript-the-definitive/0596102119/re96.html)
