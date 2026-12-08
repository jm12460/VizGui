# Experimental AirPlay video queue

The E60-E3 used for development advertised AirPlay 2 video, video play queue,
and TLS-PSK; it did not advertise AirPlay 1 video. An authenticated pyatv
0.18.0 session returned HTTP 404 for its `POST /play` request before the TV
fetched the media. This establishes that this request failed in that session;
it does not establish why, or prove which alternative the TV requires.

An independently documented CarPlay receiver investigation describes a
candidate video-control stream (type 130) and nested binary-plist queue commands:
https://github.com/maxim-smirnov/mhi2-carplay-cluster/blob/main/docs/altscreen-and-video/CARPLAY_VIDEO_PLAYBACK.md
This is evidence about a different receiver and must not be treated as proof of
Vizio compatibility. The TV's TLS-PSK flag advertises a capability; it does not
by itself prove that every video URL must use TLS-PSK. The derivation and identity
for this TV's TLS-PSK are not established. Do not log credentials, PINs, session
keys, media URLs, or raw encrypted payloads while investigating.

An idle E60-E3 accepted the candidate type-130 setup in a user-run probe. That
does not establish that its queue command or media transport works. The probe
can optionally submit one explicitly selected MP4 over temporary plain HTTP to
the selected idle TV. This is an experiment, not an assumption that the TV
accepts HTTP or that acknowledgement confirms playback.
An initial candidate queue insertion over the main RTSP connection returned
HTTP 400. Its setup response was not recorded, so whether it supplied a
dedicated data port is unknown. A type-130 response can include a data port
for a separate encrypted channel; the probe now reports its presence without
exposing the port and refuses to submit on the main connection in that case.
The following setup-only probe reported no separate data port. The initial
attempt also used pyatv's remote-control-only initial setup; the optional
`--video-session` probe changes that flag to false while retaining the other
settings. The effect on this receiver, and any other video-specific setup
requirements, remain unverified.
With remote-control-only disabled, the E60-E3 returned success for the queue
request and fetched the test video; visible playback was not observed. The
probe now also sends one candidate `setRate` command after insertion, based on
the separately documented CarPlay video flow. Whether it starts this TV's video
remains to be tested.
With `setRate`, the user reported no visible video. The receiver issued one
GET and received HTTP 200 response headers. This alone does not show the full
file transfer completed. The probe now sends periodic RTSP feedback after the
start request and reports completed server transfers and allowlisted playback
events; neither proves that the TV displayed a frame.
The next user-run probe completed one server-side GET transfer and observed
`playbackState:loading` followed by an error event, with no visible video.
The initial event summary did not retain the error category or code. The probe
now reports allowlisted error categories and bounded numeric codes only, so a
repeat can distinguish receiver decoding, transport, and other failures without
printing raw receiver messages.
The error was reported as an unrecognized domain with code -12269; its meaning
is unknown. The earlier queue item encoded `Start-Position` as a float, whereas
the independently implemented DiPlay receiver interprets that field as a time
dictionary and accepts a numeric `Start-Position-Seconds`. The candidate now
uses the latter, but the Vizio's expectations and the cause of its error remain
unverified: https://github.com/yashvardhan-techie/DiPlay-fixes/blob/main/shared/src/main/java/com/shilapi/xcertplay/airplay/VideoInCar.kt
The same error recurred after changing the starting-position field and when
testing a separate constrained-baseline H.264 MP4 with AAC audio. In both
tests the user saw the AirPlay waiting screen, followed by the TV home screen
when the probe ended, without visible video. Neither result identifies the
underlying error domain, establishes an unsupported codec, or proves that
the receiver successfully parsed the file.

`vizgui.playback.airplay_queue` contains candidate message builders and
strict response validation. Its optional queue transport requires an already
authenticated, caller-owned RTSP connection; it is not wired into the GUI or
target. It frames candidate commands over RTSP with a sequence number and gives
each media item its own UUID, based on the separate receiver investigation above.
Neither behavior has yet been confirmed on the Vizio. The session does not retry
uncertain submissions, infer playback from an acknowledgement, or send a
receiver-wide stop when closing. Unit tests use
fake transports and do not prove that a TV accepts these messages. The existing
AirPlay target remains experimental.

`vizgui.playback.airplay_psk` provides an experimental TLS-PSK context and
single-file media server. Its tests exercise matching and mismatching keys using
in-memory TLS and mock the server lifecycle. Neither is connected to GUI playback.
An independent receiver documents a candidate media PSK derived with
HKDF-SHA512 from the pair-verification secret, using salt `Pair-TLS-PSK`, empty
info and 16 output bytes, and uses an empty TLS identity:
https://github.com/bestinepayyappilly/tv-airplay/blob/main/app/src/main/kotlin/com/castbay/service/HapChannelCipher.kt
https://github.com/bestinepayyappilly/tv-airplay/blob/main/app/src/main/cpp/hap/psk_proxy.c
The probe's explicit `--tls-psk` experiment derives a key through pyatv's
session verifier and serves a single selected file with TLS 1.2 PSK. The key is
held only in memory and never printed. Its derivation and the identity have not
been validated on this Vizio, and an HTTP loading error does not prove that TLS
is required. Test only on an idle TV; do not use this experimental path as the
normal GUI playback implementation until actual receiver behavior is verified.
The first Vizio TLS-PSK probe returned success for the queue and start requests,
but no HTTP request arrived; the receiver reported an unknown-domain error
`-60009`. This does not prove whether TCP connected, whether the TV offered a
compatible TLS cipher or identity, or whether both sides derived the same key.
The probe now counts TLS-PSK callbacks and reports only empty versus nonempty
identities. It never records or displays their contents.
The next Vizio run also showed zero PSK callbacks. The diagnostic now places a
temporary local TCP relay in front of its test TLS listener, restricts access to
the selected TV, and counts connections and compatible cipher offers in a bounded
TLS ClientHello. It forwards the greeting without logging or saving it. No
callback can mean no connection or a failure before PSK selection; it does not
by itself determine the reason. The relay is probe-only and is closed with the
test session.
The Vizio connected four times and sent parseable ClientHellos, but did not
offer the original PSK-AES128-CBC-SHA256 suite. The probe now recognizes a
fixed list of standard cipher-suite names and permits several authenticated
TLS 1.2 PSK suites. This is an interoperability experiment; the Vizio's
supported suites and the correctness of the candidate key remain unverified.
The subsequent run showed only recognized conventional certificate-based TLS
suites and no recognized TLS 1.2 PSK suites; no media request arrived. A new
explicit `--public-video` experiment queues a fixed public W3C HTTPS MP4 with
the candidate AirPlay PSK flag disabled. The TV fetches it directly from W3C;
the probe cannot count those requests, and success or failure alone cannot
distinguish an unavailable public URL from receiver or session issues.
The public HTTPS MP4 produced the same unknown-domain -60009 error as the
local HTTPS test. A new explicit `--hls` probe serves a generated H.264/AAC
HLS sample over local HTTP and reports playlist and segment requests. Its
temporary playlist and segment names are validated and confined to one folder;
the probe does not expose a user media directory. HLS is a candidate format,
not a confirmed explanation for the preceding MP4 loading error.
The first idle-TV HLS test fetched the playlist and three segment requests,
completed four server-side transfers, and produced loading followed by playing
events. The user saw a 12-second progress bar; picture and audio remain to be
confirmed. The user reported that the television then returned to its home
screen. The sample itself decodes locally and contains visible color bars and
AAC audio. A receiver playing event does not prove video frames were displayed.
The user later confirmed that the progress bar advanced but no picture or sound
was perceived. An optional `--video-intent` test marks the queued item with
`audioOnly: false`, a field recognized by independently documented receivers.
This may not control the display on the Vizio; it is not a validated fix.
The video-intent test fetched all sample segments and reported `playing` about
23.5 seconds after event-channel setup, but the user saw a loading spinner on
a black screen and no picture or sound. The probe previously closed 30 seconds
after the first media request, so it may have stopped while the TV was still
starting or early in the clip. The probe now waits for a playing or error event,
then keeps the server and control session alive for 40 seconds after playing;
this is a timing experiment, not proof that premature shutdown caused the issue.
In the longer test the TV reported playing for 30 seconds and the user heard
the sample tone, but did not see its expected color bars; a snowy image appeared.
The probe now has an optional HLS master playlist that explicitly advertises
the prepared sample's H.264 and AAC codecs and resolution. This is another
unverified format/receiver experiment, not proof of a fix for video display.
The user tested the explicit HLS master and again heard audio without video.
The probe can now also serve a confined, generated HLS sample with fragmented
MP4 segments. Both test variants contain the same H.264/AAC content; the new
one decodes locally, but receiver behavior remains unverified.
The fragmented MP4 HLS sample was fetched and reported playing for its full
duration, but the user again saw no color bars. The probe optionally sends
bounded read-only `hasEnabledVideo` and `playbackErrorLog` property requests
after `playing`. Receiver implementations may not support these names or reply;
the probe reports only a Boolean, the existence of log entries, and bounded
numeric error codes, never raw
logs, paths, URLs, or identifiers. An unavailable property is not a negative
answer, and the requests are not part of the normal GUI playback path.
The Vizio returned `unavailable` for the video-enabled property and an empty
playback error log. The existing probe initialized the video session with
`timingProtocol: None`, inherited from pyatv's remote-control setup, whereas
pyatv's AirPlay URL playback setup uses a temporary NTP timing responder. The
opt-in `--timing-ntp` experiment advertises such a responder, restricts it to
the selected TV, counts requests, and closes it with the probe. Whether the TV
uses it or whether it affects video presentation is unverified.
The Vizio sent no timing requests during the NTP experiment. A separate
sender tested on an LG AirPlay receiver identifies HLS queue items with
`mediaType: streaming`; our earlier tests omitted that field. The probe's
optional `--hls-streaming` flag tests that specific difference without
claiming that the LG behavior is confirmed on the Vizio:
https://github.com/aivanyuk/airkast/blob/main/docs/compatibility.md#formats
The Vizio still played only audio with `mediaType: streaming`. The optional
`--sender-profile` probe omits `isRemoteControlOnly` and supplies source-version
and capability fields used by pyatv's AirPlay URL setup and that independent
sender. It leaves the pairing untouched. Their exact necessity for this TV and
their effect on its video display are unverified.
The sender-profile test still produced audio without visible video. Another
sender serving local media includes cross-origin HTTP headers; `--hls-cors`
tests that difference on the isolated sample, includes preflight handling,
and reports only whether an Origin header was present, never its value. It
still restricts requests to the selected TV. The prior successful HLS GETs do
not establish whether CORS caused the missing picture.
The CORS test produced audio only and the TV sent no Origin or preflight
headers. An independently hardware-tested Apple TV sender documents a PTP
video-session SETUP with timing-peer and correlation fields:
https://github.com/Doridian/foxCast/blob/main/docs/05-video-url-playback.md
The probe's optional `--timing-ptp` tests that SETUP on the Vizio without
starting a PTP daemon. This is unverified on the Vizio; unsupported receivers
may reject it or require a clock implementation.
The PTP setup also played audio without visible video. The independent Airkast
sender registers a type-130 video control channel using the sender device ID
followed by `-RCS-1`, without the optional `sessionType` or
`wantsDedicatedSocket` fields. The probe's `--sender-channel` option tests
that registration using the same temporary sender ID as the session; the
identifier is not displayed. It is unverified on the Vizio.
The sender-channel test again produced audio without visible video. The user
also reports that video from their phone does not appear on this Vizio. The
phone's casting method and the TV's behavior with a known-working Apple AirPlay
video sender have not yet been established, so this is evidence of a possible
receiver or TV configuration problem, not proof that the desktop sender works.
The intended Sony TV is on a separate network and has not been tested with this
experimental desktop implementation. The development checkout and the real
installation remain separate; the queue probe is not GUI playback.

Next steps: obtain a trustworthy description or a permitted, redacted protocol
trace for a compatible AirPlay 2 video sender and this receiver; build isolated
receiver fixtures for the actual setup, command responses, failure and ownership
lifecycle; determine how local-file transport and TLS-PSK work; then integrate a
versioned adapter and validate it with explicit real-device testing. Never stop
or take over server-owned Chromecast playback for a test.
