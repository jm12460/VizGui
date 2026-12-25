# Headless server setup and recovery

The headless server owns one Cast playback session. Configure a Cast target and
turn on the phone remote in the desktop app before starting it.

Everything below is in the desktop's Settings (the default window since 0.8):
**Server and phone** has the background server, the admin code, servers on
other computers, VLC on the server and the phone remote; **Media sources** has
a connected server's folders and shares. In the classic window (Settings →
Appearance → Switch to classic) the same things are in Setup, on its Server,
Phone Remote and Sources tabs.

## Install from the app (recommended)

Settings → Server and phone → **Background server → Install and start** writes
`~/.config/systemd/user/vizgui-server.service` for the Python and VizGui the app
is running from, then enables and starts it with `systemctl --user` (no root).
The tab shows whether it is running and starts at login, and offers Restart,
Stop/Start and Remove. A unit VizGui did not write is labelled "custom service
file" and is only replaced after you confirm (drop-ins are kept); Remove never
deletes a custom unit. If the app is running when the server starts, the app
hands playback over (see below). The manual steps that follow remain available.

## Generate and check the service file

Use `packaging/render_server_service.py` from a checkout. It checks that the
selected Python can resolve `vizgui.server`, then prints a systemd user unit.
It does not import the server, read pairing credentials, install anything, call
systemd, or start playback. It checks module resolution, not device connectivity
or the validity of your playback configuration.

For an `install.sh` or source-checkout installation:

```bash
cd ~/Projects/vizgui
python packaging/render_server_service.py --checkout "$PWD" > /tmp/vizgui-server.service
```

For a package installed into a virtual environment, select that environment's
Python and omit `--checkout`:

```bash
python packaging/render_server_service.py --python /absolute/path/to/venv/bin/python > /tmp/vizgui-server.service
```

The default interpreter is the Python running the renderer. You can also use
`--python` with `--checkout` when running the source with a virtual environment.
A source unit includes its absolute `WorkingDirectory`; an installed-package
unit uses the selected Python's installed modules. This avoids relying on your
terminal's directory or `PYTHONPATH`. Spaces and literal `%` signs in paths are
escaped for systemd. Keep the source checkout at that location after installing
the service.

If generation reports an error, fix the path or Python environment before
continuing. Review and validate the generated file:

```bash
cat /tmp/vizgui-server.service
systemd-analyze --user verify /tmp/vizgui-server.service
```

The hand-editable `packaging/vizgui-server.service` template is intended for an
installed Python package. Copying it unchanged for a source-only installation
can produce `ModuleNotFoundError: No module named 'vizgui'`.

## Install or replace the service deliberately

These are manual steps, separate from the app installer/updater. Installing a
unit changes future service startup; restarting the server can interrupt Cast
playback. Wait until playback can be interrupted before applying a replacement.
Existing service customizations should be reviewed and retained as appropriate.

To install a unit for the first time:

```bash
install -Dm644 /tmp/vizgui-server.service ~/.config/systemd/user/vizgui-server.service
systemctl --user daemon-reload
systemctl --user start vizgui-server.service
systemctl --user status vizgui-server.service --no-pager
```

To start it automatically with your user session, run
`systemctl --user enable vizgui-server.service` separately. This does not enable
boot-time operation without a login; configuring user lingering is separate.

For an existing service, inspect its unit and drop-ins first with
`systemctl --user cat vizgui-server.service`. Back up customizations before
replacing the unit. Existing drop-ins may override the generated working
directory or command. After deliberately installing the replacement and
reloading systemd, restart it only when you are ready to interrupt playback:

```bash
systemctl --user restart vizgui-server.service
systemctl --user status vizgui-server.service --no-pager
```

A successful `start`/`restart` command alone does not prove that Python finished
starting the server. Check its status and, if needed, recent logs:

```bash
journalctl --user -u vizgui-server.service -n 30 --no-pager
```

Logs can contain media paths and device details; inspect them locally before
sharing. `--no-print-pin` suppresses the phone pairing PIN in startup output.
Neither `install.sh` nor `install.sh --update` installs, enables, reloads, or
restarts the headless service. Updating source only affects the server the next
time you deliberately start or restart it.

## Using the server from another computer

1. On the server machine, open Settings → Server and phone: **Pair a phone**
   shows the PIN, and **Admin code** (Show) the admin code, created the first
   time it's shown. The other computer must be able to reach the server on
   its port (8950 by default) **and the next one (8951)**, which is the
   encrypted port for desktops. Open both if the server has a firewall.
2. On the other computer, Settings → Server and phone → **Server on another
   computer → Connect**: enter the server's address and the phone PIN. The address,
   playback token and the server's certificate fingerprint are saved in that
   computer's config.
3. Reopen VizGui and choose **Connect to the server**. Then Settings → Server
   and phone → **Manage this server → Enter admin code**, once; the admin token
   is saved.

**Encryption.** A desktop on another computer talks to the server only over
TLS on the encrypted port. The server makes its own certificate on first start
(`server-cert.pem` / `server-key.pem` in its config folder; needs the
`cryptography` Python package). Pairing proves the certificate is the real
server's without sending the PIN or admin code at all: both sides run SPAKE2
with the code and the certificate fingerprint they see, which only succeeds if
the codes match and nobody is in between. Someone pretending to be the server
gets one guess per try. After that, the desktop trusts only that certificate,
and shows "This server's identity changed" if another one answers. If you
reinstall the server (or delete those files), Forget it on the other computer
and connect again.

Phones keep using plain HTTP on the main port, because browsers would warn
about a certificate they don't know. Someone watching your Wi-Fi could see a
phone's playback token and control playback or browse the library until you
remove that phone (or press New PIN & QR); they can't manage the server or see
share passwords.

**New code** (on the server machine) un-pairs every other computer. After five
wrong admin codes (or phone PINs), each further try has to wait longer: one
minute, doubling up to an hour; New code (or New PIN & QR) clears the wait.
Administration is refused on the plain port and to phone tokens, and the admin
code itself is only available through the server machine's private local
channel.

The server only answers requests addressed to its IP address, `localhost`, or
its own host name (also with `.local`, `.lan`, `.home`, `.home.arpa`,
`.internal` or `.localdomain`), and refuses posts from other web pages. This
stops a web site you visit from reaching the server through your browser. If
you open the remote by another name (for example a DNS name set on your
router), add it to `"allowed_hosts": ["tv.example.lan"]` in the `web` section
of `config.json`.

The background-service controls only manage the local machine.

## Managing server sources

A connected desktop running on the server computer as the same Linux user can
open **Sources** to add an absolute server folder or SMB share, edit one, or
remove a source. When editing an SMB share, the saved username, domain and
password are not shown; fields left blank keep the saved values. Changes apply to the running server and appear in connected clients
without a restart. Removing a source does not delete its files, unmount a share,
or stop current playback. A folder path is interpreted and checked on the
server; it is not a path on a separate desktop. The folder picker browses the
local desktop filesystem because administration requires the same machine and
OS user. The path remains editable and the server validates it before saving,
including when containers or mount namespaces differ. A blank name defaults to
the selected folder name.

Source administration uses a private Unix socket in the user's runtime
directory, verifies the connecting OS user and current server instance, and
rejects stale source-list revisions. The phone playback token cannot authorize
these changes, and stored SMB credentials and unknown configuration fields are
not returned in source lists. New SMB credentials enter over the local socket;
the share is mounted on demand when browsing, not when it is added. Source
management is currently unavailable from a remote machine or a different OS
user; playback controls and browsing remain available as before. Use a local
same-user desktop to manage sources.

If the server configuration was changed externally while it was running, the
server refuses to overwrite those changes. Review the external changes and
restart the server deliberately when playback can be interrupted. Configuration
save failures leave the existing file and in-memory sources unchanged. An older
server must be deliberately restarted onto the updated code before source
management becomes available; installing or updating VizGui never does this.

## Managing playback targets

In a connected desktop, Settings → **TVs** and the **TMDB key** under Library
change the server's TVs and key, over the same private socket as sources (or
the encrypted link from another computer, after its admin code), with the
same instance, revision and on-disk configuration checks. Each change is
saved to the server as you make it (the classic window's Setup collects them
and sends them on **Save**). Scanning and remote-key pairing run in the
desktop. Changes apply without a restart. If the selected receiver moves in
the list it stays selected; if it is re-paired its new settings are applied;
if it is removed, the first server-manageable target is selected. Settings →
**Server and phone** shows the server's pairing PIN and QR (**Pair a phone**,
with **New code**) and its **Paired phones and computers**.
Each phone that pairs (by PIN, or by scanning the QR, which carries the PIN)
and each desktop on another computer gets its own key, listed with when it was
added and last used; **Remove** signs out just that device. Only a hash of each
key is saved. **New code** (classic window: **New PIN & QR**) rotates the PIN
and the shared key, removes every
paired device, and switches the connected desktop to the new key. The shared
key is still used by the desktop app on the server machine and by phones
paired before per-device keys. The phone remote port and enable switch stay in the server's
`config.json`. `python -m vizgui.server --show-pin` prints the address and PIN
without starting a server.

The phone address is this machine's home-network address: the one that
reaches a configured TV, otherwise a private address on a non-VPN, non-virtual
interface. A VPN that owns the default route (for example ProtonVPN's
`proton0`) is no longer offered as the phone address.

VLC plays on the server computer, so connected clients can select a VLC target
only when **Play VLC on the server computer** is on (Settings → Server and
phone; `"server": {"vlc": true}` in config.json) and the server has restarted.
The older `VIZGUI_DEV_SERVER_VLC=1` environment opt-in still works. The server must
have access to the graphical session for VLC's window to appear. VLC launched
this way is a child of the server and closes if the server restarts.

## What recovery does today

- Closing a connected GUI leaves the server and playback running. A GUI network
  outage preserves its last view, blocks commands while disconnected, and
  retries automatically. This does not restart the server or media stream.
- If the desktop app was opened while the server was down, the app owns
  playback and holds the remote port. The server then waits instead of failing,
  and the app hands over on its own: at once when idle, or when its Cast
  playback ends. The app keeps watching the server's playback; reopen it and
  choose Connect to Server for full control.
- Another device casting to the TV releases the server's item with its place
  saved; the server never records that session or auto-advances past it.
- Stopping the server also removes its media-serving process. The TV may keep
  playing buffered data briefly, then stop. Seamless playback through a server
  outage is not currently provided.
- On startup, if the receiver still reports a playing source that VizGui can
  identify from its saved state, the server attempts one reattachment. Direct
  Cast uses the receiver's absolute position; remux/transcode adds the saved
  input offset to the receiver's stream-relative position.
- The server starts on the screen it was on last, so a VLC that kept playing
  is followed again. That, and which player has the newest place in each file,
  is kept in `playback_state.json` beside the watch history. Clearing the
  history clears it too.
- A paused receiver is not automatically unpaused. Reattachment is deferred
  until it reports playing again.
- If the receiver has gone idle, the server preserves the known interrupted
  source and its last recorded position in `interrupted_playback.json` beside
  the other playback state. Connected desktops offer **Resume interrupted
  playback** once for that checkpoint. **Not now** or closing the prompt leaves
  playback alone; the normal Continue Watching list remains available.
- Clicking Resume sends a checkpoint ID and expected target, not a client-chosen
  file or timestamp. The server rechecks that the receiver is idle, the target
  is unchanged, and the file still belongs to a configured source. Two clients
  cannot launch the same recovery simultaneously. Failed requests are never
  replayed automatically. A failed launch retains the checkpoint for manual
  retry; confirmed Cast playback, Stop, or removing its server history clears it.
- A TV status failure is treated as unknown, not confirmed idle, so it cannot
  itself trigger the recovery prompt. A checkpoint is created only from the
  saved current-session identity and its unfinished history entry, never by
  choosing an arbitrary episode from history. The checkpoint survives repeated
  server restarts until resumed or explicitly cleared.
- Missing files and live streams without a saved source identity are not
  guessed. A failed reattachment reports an error rather than repeatedly
  launching playback. Saved history remains available for a manual retry.

Automated recovery tests use temporary history files, fake Cast processes, and
no TV or live service. Receiver timing, codecs, SMB availability, and recovery
across real server outages still require hardware validation.

## Playback request feedback

Playback commands and interrupted-session recovery return `ok`, `request_id`,
and `state: "accepted"` when queued successfully. Acceptance does not mean the
TV has started playing. The status API exposes the latest launch under
`playback_request`, with its ID, title, state, and any error:

| State | Meaning |
| --- | --- |
| `accepted` | The command reply acknowledges the request. |
| `starting` | Launch is queued/running, or awaiting playback confirmation. |
| `playing` | A fresh receiver/player status confirmed playback after launch. |
| `failed` | Availability/launch failed, a pending launch was cancelled, or playback was not confirmed in time. |

Desktop and phone interfaces display starting and failure details. Failure
information persists through later polls until another request replaces it.
The last request's result is separate from current transport state: pausing or
ending a successfully launched episode does not retroactively fail its launch.

After a launcher reports success, VizGui allows 45 seconds for playback
confirmation. A timeout reports `error_code: "confirmation_timeout"`; it never
retries the command or restarts playback automatically. If that same request is
subsequently confirmed playing, status is updated to reflect the actual result.
Recovery checkpoints are cleared only after playback is confirmed, not merely
because a launcher process is alive. Superseded launch callbacks and status
responses from before launch completion cannot overwrite the current result.

Older clients can continue checking `ok`; older servers without
`playback_request` remain supported by updated desktop and phone renderers.
See [the hardware recovery checklist](RECOVERY_HARDWARE_TESTS.md) for validation
that still needs a real TV and desktop/phone clients.
