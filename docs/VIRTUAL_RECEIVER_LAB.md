# Virtual receiver lab

The first lab slice is an in-process `PlaybackTarget` simulator in
[`tests/virtual_receiver.py`](../tests/virtual_receiver.py). It drives the real
playback engine with a controllable clock and repeatable receiver profiles:

- delayed receiver setup followed by successful source-resolution playback;
- sustained buffering followed by a 1080p retry;
- a confirmed retry teaching a reversible development-only preference that
  matches a second file with the same endpoint/output/pipeline signature;
- unrelated output profiles staying on their normal source-resolution path;
- receiver disconnect windows, pause, and seek controls.

Run the focused lab with:

```sh
python -m pytest -q tests/test_virtual_receiver.py
```

Cross-file preference application is disabled unless the server process is
started with `VIZGUI_DEV_CROSS_FILE_COMPAT=1`. The experiment uses only a recent
confirmed lower-resolution retry for the same Cast endpoint and an exact
matching source/output, delivery, and encoder-pipeline signature. The preference
expires after 90 days and can be reset from active playback controls; resetting
it immediately retries that media at source resolution. Ambiguous launch
errors, timeouts, and ordinary buffering do not create a preference. Existing
per-file compatibility memory remains separate.

To expose the development computer's local VLC as a selectable playback target,
install VLC and add `VIZGUI_DEV_SERVER_VLC=1` to the lab server environment. This
is an opt-in for the development server; it does not enable VLC targets in normal
server runs. The target controls VLC on the computer running the server (or an
already running local VLC instance), not a VLC installation on another device.
Selecting it can replace media in that local VLC instance.

The simulator does not sleep, open sockets, discover devices, implement Google
Cast, or emulate a television decoder. It tests how VizGui's playback engine
responds to reported receiver states and timing. The existing multi-client tests
continue to cover real loopback HTTP between VizGui clients and the server.

A later lab phase can add protocol-level endpoints for a specific adapter, such
as SSDP/UPnP or AirPlay, when VizGui has an adapter worth validating. A virtual
receiver cannot establish codec support, firmware behavior, Wi-Fi throughput, or
startup performance on physical hardware; those remain real-device checks. Cast
`PLAYING` status is engine-side confirmation and does not report the first
visible frame on a TV.

## Deliberate Vizio comparison

This procedure is documented for a later, deliberate hardware test; it was not
run while preparing this lab. Run it only after confirming that no other VizGui
server or client currently owns playback on the Vizio. A Cast launch sends a
receiver stop before starting its stream, so a second server can interrupt the
first server's session.

The lab needs a fresh config/cache directory, a web port set to 8951 in that
config, and the same port passed to the server. The connected desktop reads the
port and token from its config, so `--port 8951` alone is not sufficient. A
namespaced source-admin socket prevents collision with the normal fixed socket;
the suffix must match in the server and desktop environments. Keep the current
`XDG_RUNTIME_DIR` unchanged so the desktop's Wayland, Qt, and D-Bus connections
remain available. Do not copy normal pairing tokens, history, compatibility
records, or SMB credentials.

```sh
LAB_DIR="$(mktemp -d /tmp/vizgui-vizio-lab.XXXXXX)"
mkdir -p "$LAB_DIR/config/vizgui" "$LAB_DIR/cache"
echo "$LAB_DIR"
$EDITOR "$LAB_DIR/config/vizgui/config.json"
cd /home/yukari/Projects/vizgui-dev
ss -ltn '( sport = :8951 )'   # stop here if another process already owns it
XDG_CONFIG_HOME="$LAB_DIR/config" \
XDG_CACHE_HOME="$LAB_DIR/cache" \
VIZGUI_SOURCE_ADMIN_SUFFIX=vizio-lab \
VIZGUI_DEV_CROSS_FILE_COMPAT=1 \
VIZGUI_DEV_SERVER_VLC=1 \
python -m vizgui.server --port 8951
```

Use a minimal config with a local media source, the Vizio Cast address and
port, `web.enabled: true`, `web.port: 8951`, and `auto_next: false`. The first
run generates a fresh phone token/PIN in this isolated config. Verify the
server's startup line says it is listening on 8951. Connect the desktop/phone
to `http://<server-address>:8951`; do not use 8950 for this experiment.

In a second terminal, set `LAB_DIR` to the exact path printed above, then launch
the development desktop with the same temporary XDG directories and choose
**Connect to Server** when prompted:

```sh
XDG_CONFIG_HOME="$LAB_DIR/config" \
XDG_CACHE_HOME="$LAB_DIR/cache" \
VIZGUI_SOURCE_ADMIN_SUFFIX=vizio-lab \
python -m vizgui
```

When finished, stop only the foreground lab server with `Ctrl-C` in its own
terminal. Do not use a broad `pkill` or stop a system service. The temporary
config/cache can then be removed manually after confirming `LAB_DIR` points to
the lab directory; keep it if you want to inspect its test results first.

The development desktop uses `ServerClient` at `127.0.0.1` and the configured
web port/token. It does not search other ports for the production server. Both
processes can share the normal user runtime directory because source admin uses
the opt-in `vizgui-source-admin-vizio-lab.sock` and its own lock file; without
the suffix, the production-compatible fixed socket name would collide. The
socket remains same-user-only with private permissions. Config-derived identity,
history, phone credentials, compatibility observations, logs, and cached or
prepared media are separated by the temporary XDG config/cache paths.

Example temporary config (replace the Cast IP with the current receiver
address):

```json
{
  "sources": [{"name": "Media", "path": "/tank/media"}],
  "targets": [{"type": "cast", "name": "Vizio test", "addr": "<CAST_IP>", "cast_port": "8009"}],
  "web": {"enabled": true, "port": 8951},
  "auto_next": false
}
```

For a useful A/B comparison, select two different 4K HEVC files with matching
codec profile/level, dimensions, frame rate, bit depth/HDR, audio format, and
the same delivery/encoder path. First play file B with no observations in the
fresh config and record click-to-first-visible-picture with a stopwatch. Then
play file A and wait for an owned 1080p fallback to confirm, or explicitly use
the 1080p retry if the receiver reports PLAYING while showing black. After
confirmation, replay B. Its log should include `Cast dev compatibility
preference applied`; compare the physical first-frame time and the engine's
separate PLAYING timestamp. If B itself learned a per-file fallback during the
baseline, use its “Try original resolution next time” control before replaying
it, so the test exercises the cross-file rule. The learned-playback control
“Retry original resolution now” also verifies that the preference can be
cleared and source quality retried.

Repeat each run where practical, alternating baseline and learned playback to
reduce the effect of receiver warm-up and network variation. Record source and
planned output profile, delivery mode, encoder, whether tone mapping/subtitle
burning occurred, request ID, engine-confirmation time, and stopwatch first-
picture time. Record only a media label and technical profile; omit private
paths, receiver address, tokens, and PIN. Also test a materially different
profile and verify it starts without the learned preference, then reset and
verify the matching file again attempts source resolution. A log entry saying
the preference was applied is required before counting a faster trial.

The signature is intentionally conservative about codec/profile, resolution,
frame rate, bit depth/HDR, audio, endpoint, and encoding path. A mismatch means
the files will not share a preference. A successful virtual test is not proof
of real device support, and this opt-in should remain off outside the isolated
development server until the Vizio measurements justify any change.
