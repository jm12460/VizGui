# Recovery hardware checks before v0.5.0

Automated tests use fake playback devices. These checks cover receiver timing,
media delivery, and desktop/phone rendering on real hardware. The matrix is not
complete; observations below record individual checks rather than a full pass.

Choose test media and a time when playback may be interrupted. Stopping the
server, disconnecting its network, or restarting it can stop Cast playback.
Run each action deliberately; do not automate service or network changes as a
side effect of installing/updating VizGui. Do not change pairing credentials.

Record the server/GUI commit, receiver model, desktop environment, media type,
initial saved position, observed request states, recovered position, and any
failure message for each case. Keep private media paths and tokens out of
shared reports.

Observations from October 30–31, 2026: a Linux headless server with NVIDIA
encoding, connected desktop and phone, and a Vizio 4K TV with built-in Cast.
The exact TV model and desktop environment were not recorded. Tests span
`038d03c` and subsequent local changes, so they are not all verification of one
identical build. Only one desktop and one phone participated in these checks.

| Scenario | H.264 MP4 direct | H.264 MKV remux | HEVC transcode |
| --- | --- | --- | --- |
| Resume an interrupted episode after the receiver buffer expires | Observed | Observed | Observed |
| Brief server restart while the receiver still reports playing | Observed | Observed | Observed |
| Server restart while receiver is paused | Observed | Observed | Observed |
| TV network interruption | Observed | Observed | Observed |
| Server network interruption | Not tested | Not tested | Observed |
| Launch failure or unavailable media | Not tested | Not tested | 4K black screen observed; 1080p fallback later played |

In the expired-buffer tests, the resume point was where the server stopped, not
where the receiver finished its remaining buffer. During later TV network-loss
checks, a guarded stream restart resumed at the receiver-reported position.
The desktop and phone both showed recovery prompts; Resume and Not now each
cleared the other prompt in a separate check. The 4K-to-1080p choice was tested
again through Continue Watching and after a server restart. These observations
do not establish results for different receivers, VAAPI, or every failure mode.

Additional HDR playback observations: the tone-mapping build was tested on the
same Vizio 4K TV. HDR playback worked, startup time was normal, and Continue
Watching resumed as before. A +30-second jump reloaded the video and resumed
after about five seconds. This confirms the tested HDR file and transcode path
on this receiver, not all HDR formats or Cast devices.

The early 1080p fallback was then exercised with a different 2160p HEVC HDR
movie. The TV spent about 15 seconds attempting the 4K stream, showed its
loading spinner during the retry, and began 1080p playback at about 35 seconds
from the request. The server log confirms the early-buffering fallback path
was used; playback confirmation followed the retry launch by about 8.6 seconds.
This is one test on this TV and media file; a merely slow 4K start still needs
testing to ensure it is not downgraded unnecessarily.

A separate temporary HLS prototype played on the same TV and sought into a
previously ungenerated section; it is not integrated into VizGui. Continue the
remaining checks with the actual application playback paths.

On November 1, the updated dev build was used to play two episodes in sequence.
Both retained separate Continue Watching entries with their own titles and
saved positions, and both appeared immediately. The exact target and media
formats were not recorded; this confirms that sequence only, not the recovery
matrix above.

For each playable case:

1. Keep two connected desktops and the phone remote available. Start the media
   and let a meaningful saved position accumulate.
2. Perform the chosen outage/restart action, then restore connectivity or start
   the server deliberately. Confirm it is actually running before judging GUI
   reconnection; see [server setup](SERVER_SETUP.md).
3. If the receiver remains playing, check the known-source reattachment path.
   If it is idle, check that an interrupted-playback prompt appears and nothing
   starts until Resume is clicked. Not now and closing the prompt must do nothing.
4. Verify the request is acknowledged as accepted, is shown as starting while
   preparing, and becomes playing only after playback confirmation. Very fast
   transitions may occur between UI polls; use the matching request ID in API
   status if examining timings. All clients should converge on the same result.
5. Confirm the saved timestamp refers to the original episode timeline. Remux
   and transcode must add the input offset once, including after a second restart.
6. Verify a paused receiver is not automatically unpaused. When playback is
   explicitly resumed, check that it recovers the correct source and position.
7. Try Resume from two clients. Only one recovery launch should be accepted.
   An older prompt must not replace playback already started by another client.
8. For failures, verify the error remains visible, the command is not replayed,
   and a checkpoint remains available for a deliberate retry. A confirmation
   timeout must not launch another player or interrupt another session.

Repeat the desktop-facing checks on both KDE and Hyprland/XWayland. Recovery
prompts should stay non-modal, without a bottom-right Qt resize grip.
Uninterrupted playback across server outages is outside the current release
behavior; buffering may run out while media serving is unavailable.
