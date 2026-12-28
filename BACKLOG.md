# VizGui backlog

A lightweight place to capture bugs, friction, and ideas from real use. The
[roadmap](ROADMAP.md) tracks larger milestones. Add a short note when something
feels wrong; details can be filled in later. Priorities and reproduction details
are optional. Move items to Resolved after a fix has been verified, or mark them
deferred if they are not worth pursuing.

## Bugs

- **Stop right after Play can miss VLC** — Open (found 2026-12-27 by the
  simulated house, not seen for real). In the desktop app, Stop pressed within
  about 2 seconds of Play, while VLC is still opening, can be overtaken by it:
  VLC then plays anyway. The server isn't affected, as it does one thing at a
  time. To see it: `VIZGUI_HOUSE_FROM=1003 VIZGUI_HOUSE_EVENINGS=1 python -m
  pytest tests/test_virtual_house.py`.
- **Play in VLC itself forgets the place** — Open (found 2026-12-27 by the
  simulated house). After Stop in VizGui, VLC's own Play button starts the
  item where it was first opened, and that is saved over the place it was
  stopped at. VizGui's Play goes on from the right place. Perhaps: when VLC
  starts what was just stopped, move it on to that place.
- **Simulated evening 5039** — To look into (2026-12-27, the same on 0.10.0).
  Hours after an episode ended, play/pause from a computer starts another one
  in the server's VLC, and the rules count that as starting by itself. Either
  the rule is too strict or VLC goes on with the wrong item. To see it:
  `VIZGUI_HOUSE_FROM=5039 VIZGUI_HOUSE_EVENINGS=1 python -m pytest
  tests/test_virtual_house.py`.
- **Simulated evenings 21056 and 21091** — To look into (2026-12-27, the same
  before `engine.py` was split). An episode starts at the wrong place: at 1:01
  on a computer's VLC instead of 4:39, and at 12:12 on a TV instead of 5:54. To
  see them: `VIZGUI_HOUSE_FROM=21056 VIZGUI_HOUSE_EVENINGS=1 python -m pytest
  tests/test_virtual_house.py`.
- **More simulated evenings** — To look into (2026-12-28, all the same before
  the server had an engine for each screen; about 2 in 100). 60036 and 67052
  (the app on Windows: VLC plays on after Stop), 61015, 61026, 61030, 61077,
  66017 (a TV or VLC stopped by hand just before Play), 66050, 67041, 67047,
  70057, 71027, 73049; 82078 and 83036 (Windows app: "Continue here" after a
  restart goes on from the last place it knew, not where the TV has got to),
  82141 (no next episode on a computer's own VLC), 81059, 81151, 81156 and
  82072 (Stop right after Play misses VLC), and to look into: 84005, 84019, 84094, 85017,
  86067, 86488 (Windows app: VLC plays on after Stop), 86470 (a place
  goes back to the start), 88008, 88047, 88054, 89034, and with a private screen 88526
  (nothing saved yet after 50 seconds on a TV that nobody has picked anymore).
  89760 (a place goes back from the end), and with a
  private screen 89360, 89379 and 89556 (a place goes back), all four the same
  before the fixes for two people at once. 89970 (a place goes back to the
  start), and with a private screen 90398 (a TV starts something by itself
  after a takeover) and 90594 (starts at 0 instead of 0:23), all three the same
  before what the second review found was fixed.
- **A place that couldn't be sent is lost** — Open (2026-12-28, evenings 87084
  and 89234 with a private screen). A computer that plays in its own VLC and loses its
  connection until after the video ended never tells the server where it got to:
  up to then is saved, the rest isn't. It could send the last one again once
  it's connected.
- **The same TV as Cast and as AirPlay counts as two screens** — Open
  (2026-12-28). Two people can each start something on it, and the second one
  replaces the first without being asked.
- **A TV that someone left** — As meant (2026-12-28). It plays on, and VizGui
  keeps saving their place there. If someone uses the TV's own remote to go on
  with it, that counts for whoever started it.
- **Whoever picks a name on a device for anyone sees that person's history** —
  As meant (2026-12-28): that's what "Anyone" is. Pair a device for someone to
  keep theirs apart.
- **Subtitles "Off" doesn't stick in the server's own VLC** — Open (found
  2026-12-27 while adding the choice to "VLC on this PC"). VLC shows a video's
  default subtitles by itself, and VizGui's Off then changes nothing: it
  already counts as off. `VlcTarget._item_opts` can turn them off (`sub`
  False, `:no-spu`); the engine doesn't ask for it yet.
- **README's install command runs `main`'s `install.sh`** — Open (2026-12-27).
  It installs the newest release, but the script itself is the development one:
  the one in 0.10.2 would still install `main`. Once 0.10.3 is out, change
  `main` to `stable` in the command (README, docs/BETA_TESTING.md).
- **Direct 4K Cast showed a black screen** — Partially mitigated. HDR tone mapping
  now plays successfully on the tested Vizio 4K receiver, and its 1080p fallback
  works. Direct 4K H.264 and HEVC samples previously failed to show picture.
  A 4K HEVC Main 10 HDR10 sample (3840x2076, EAC3 5.1) also produced audio with
  black video during an HDR to SDR NVENC transcode. The receiver reported
  `PLAYING` after 12.6 seconds, so the buffering-only automatic fallback did not
  run. A request-guarded 1080p retry action is now available in the desktop and
  phone interfaces. On the Vizio, the retry worked and restarted from where the
  cast request began, replaying time elapsed during the black screen. Automated
  coverage passes, and a later cast of the sample reused the remembered 1080p
  choice. Next: investigate whether a reliable signal can detect black video
  when the receiver reports `PLAYING`; keep the retry control as the recovery.

## Friction / UX

- **First 4K compatibility fallback is slow** — In progress. A guarded early
  retry now starts after 8 seconds of repeated buffering from the verified
  sender; uncertain cases keep the 45-second confirmation timeout. Automated
  tests pass. On the Vizio, the new retry triggered about 24 seconds after the
  initial launch and playback was confirmed about 8.6 seconds later (roughly
  35 seconds total by stopwatch). The instrumented Vizio trace found the first
  verified buffering report at 10.66s, followed by 12.78s of buffering across
  six polls; confirmation took 7.85s after the retry and 31.3s total. The
  repeated-buffer window is now 8s. On a 2160p HDR HEVC transcode over the
  usual Wi-Fi, verified buffering first appeared at 11.71s; retry followed
  after 8.42s across five polls, and playback was confirmed 8.92s later (29.05s
  total). The user confirmed normal picture and playback. This does not show
  whether 4K would eventually have succeeded or how a weaker link behaves. A
  regression test now models 18 seconds of receiver setup followed by confirmed
  4K playback just before the sustained-buffer threshold; the focused playback
  request suite passes (35 tests). Because confirmed 1080p fallback is remembered
  per target and file, temporary network congestion may make later casts skip
  4K. Cast logs now separate the combined media probe, media preparation,
  receiver stop/idle handoff, caster launch, first owned BUFFERING, compatibility
  retry, and engine-confirmed PLAYING. Cast status cannot measure the first
  visible TV frame, so hardware timing still needs a stopwatch or recording.
  A bounded, private endpoint/output-signature observation store distinguishes
  confirmed playback from ambiguous network/launch/timeout outcomes and a
  confirmed lower-resolution retry. Cross-file application is off by default;
  `VIZGUI_DEV_CROSS_FILE_COMPAT=1` enables the development experiment only.
  The development-only matcher now groups aspect-ratio variants into the same
  resolution class while preserving receiver output traits and coarse sender
  video workload. Offline profiles show Fellowship (3840x2160) and V for
  Vendetta (3840x1608) share the planned 4K H.264/SDR/AAC-stereo NVENC class.
  The Vizio showed a black picture at source resolution for both; manual 1080p
  retry restored picture for V for Vendetta. Existing hashed observations use
  the earlier exact key and are not migrated, so new-key learning needs fresh
  evidence. Next: restart the dev server deliberately, verify this pair shares
  the new key, then compare startup on a distinct matching file. Keep default
  behavior unchanged until that hardware result and sender-speed attribution
  are convincing.
- **Live transcode seeks reload** — Observed; measured again 2026-12-24 (6.2 to
  6.6 s per seek on Windows, of which 5 s was a fixed wait, now replaced by
  watching the TV; the log's "the TV says PLAYING" gives the TV's own share). A 30-second jump took about five
  seconds on the latest test and reloaded the video. A temporary HLS prototype
  sought into a previously ungenerated section and felt faster; it is not a
  VizGui playback path. Next:
  test backward/repeated seeks, audio sync, subtitles, and interruption handling
  before considering integration.
- **Prepared-copy startup and storage** — Investigate. Seekable copies improve
  compatible H.264 seeking, but preparation can delay playback and consume disk.
  One roughly 330 MB episode prepared in about 1.25 seconds; larger and slower
  sources have not been measured. Next: measure time to first picture and disk
  use across representative files and decide whether a user choice is needed.

- **Windows-hosted server has no admin code in Setup** — Open (found
  2026-12-13 by the Windows full-suite run). The admin code comes from the
  local source-administration socket, which is Linux-only, so a server running
  on Windows can't show it and remote administration needs a hand-edited
  `config.json`. Next: decide whether the headless server is meant to run on
  Windows at all; if so, give Setup another local way to read the code.

## Technical Debt

- **Verify encoder choices on real hardware** — Pending. NVENC worked on the
  test machine; AMD/Intel VAAPI and real subtitle-burn paths remain unverified.
  Next: test HEVC and subtitle casting on an AMD/Intel machine, including the
  software fallback. A successful small probe cannot guarantee every video works.
- **Confirm the requested Cast session** — Partially addressed. Verifiably
  unrelated sender URLs no longer confirm a launch, and 1080p fallback requires
  positive ownership. Some platforms or receiver responses cannot be verified,
  so ordinary launches can still lack definitive identity. Next: test missing
  identifiers and multi-client takeovers without interrupting another session.
- **Document release checks** — Ongoing. The roadmap's test snapshot and the
  hardware checklist can drift from the current checkout. Next: refresh verified
  results and the changelog when preparing a release.

- **Test suite on Windows and macOS** — Open. On Windows 62 full-suite tests
  fail, all Linux/POSIX test assumptions or Linux-only features except four
  window-size checks that need a real Windows screen (docs/WINDOWS_CI.md); on
  macOS nine need a look (docs/MACOS_CI.md). The SMB and platform tests pass
  on both. Next: make the tests express their platform (skip Linux-only
  features, build paths with `os.path`), then look at the window sizes.
- **Other secrets on Windows rely on the profile's permissions** — Open. Since
  0.7.0 the encrypted link's TLS key gets its own ACL on Windows; `config.json`
  (SMB passwords, tokens), the server identity file and the Android TV client
  key still just inherit `%APPDATA%`'s, which is private in a normal profile
  but not if it's redirected or changed. Next: write them through the same
  protected-ACL helper.
- **Real-device SMB validation** — Open. Windows and macOS SMB pass on GitHub's
  runners; the rest of docs/SMB_NATIVE_VALIDATION.md (a NAS, File Explorer,
  domain accounts, saved logins, real-network timing) needs a Windows 11 PC,
  a Mac and a NAS before the "experimental" label comes off.

## Ideas

- **Media keys on Windows while another program is in front** — Open
  (2026-12-28). The keyboard's play and next keys work in VizGui's own window.
  On Linux they always do (MPRIS); Windows has its own way for that (SMTC).
- **Window stuck for 6.4 s in the Windows VM** — Open, cause unknown (dev13,
  2026-12-24 03:26, connected, about 5 s before closing). No CPU used and the
  interface thread waiting inside Qt; the host PC ran normally. Either the
  whole VM stopped or a wait inside Qt, such as the display driver. The relay
  thread writing to a paused VLC is normal and can't hold up the window. The
  stall log now says whether VizGui's other threads stopped too, which tells
  the two apart next time.
- **Save the place while a video plays on the phone** — Open. Phone / AirPlay
  resumes from the saved place but doesn't report progress, so Continue
  watching stays where it was. The report that desktops send ("progress")
  would fit; do it with profiles, so it counts for the right person.
- **Play on another computer's VLC** — Requested 2026-12-24. "VLC on this PC"
  is known only to the app on that computer; every window should be able to
  pick it by the computer's name ("VLC on laptop"). Rules agreed so far:
  registered only while that app is connected and has VLC, gone or offline
  when it disconnects; a stable random id per installation, never the name,
  tells computers apart; the server passes play, pause, seek and stop over
  the app's existing authenticated connection, and VLC's own HTTP port stays
  on 127.0.0.1; each computer opts in to being controlled; the same rules for
  places and "Continue here" as every other screen.

- **Unified device discovery and virtual compatibility lab** — In progress.
  The first in-process receiver simulator now drives the real playback engine
  through delayed starts, buffering, 1080p retry, outages, pause, and seek. It
  does not speak Cast V2, advertise on the LAN, or model a TV decoder. Next:
  evaluate a protocol-level virtual endpoint when VizGui has a non-Cast adapter
  or discovery path to exercise. Simulations cannot verify real codec support,
  firmware behavior, Wi-Fi throughput, or playback performance.
- **Learn receiver compatibility by output format** — In progress. The Cast
  path now builds an in-memory source profile (codec/profile/level, dimensions,
  frame rate, pixel format/bit depth, HDR, container, and audio) separately from
  the planned receiver-facing output (for example, 4K HEVC HDR to H.264 SDR, or
  H.264 remux plus AAC audio). A privacy-safe, bounded observation store now
  records confirmed playback, ambiguous outcomes, and confirmed lower-resolution
  retries by endpoint/output/pipeline signature. Unknown remains distinct from
  ambiguous; buffering alone never records incompatibility. Cross-file use is
  development-only and requires an exact matching alternate output signature;
  learned playback has an explicit “retry original resolution now” control.
  Discovery exposes a Cast UUID but no codec matrix, and receiver-side Web
  Receiver capability APIs are not available to this controller. Next: compare
  same-file startup before/after learning on the Vizio; keep default behavior
  unchanged until measured gains and failure attribution justify enabling it.
- **Separate playback state from command failures** — Investigate. A failed
  request may compete with the now-playing display even if another item remains
  active. Next: reproduce with a fake receiver, then consider a separate result
  notification if both facts can occur together.

## Resolved

- **Beta installs weren't offered updates** — Fixed, covered by automated tests;
  not yet seen on a real beta install. A pre-release install (e.g. `0.10.0b1`
  or `0.9.1.dev16`) is now offered any newer final release, including the final
  release of its own version. Pre-releases are still never offered.
- **Remembered compatibility reset and manual retry** — Verified on the Vizio
  using the dev server from both desktop and phone: clearing Napoleon Dynamite's
  choice left playback alone; the sample tried original resolution, then the
  1080p retry replayed from the cast start and its successful choice was
  remembered for the next cast.
- **Continue Watching lost episode titles or hid saved items** — Fixed in main
  with regression coverage for VLC playlist path changes and stopped/paused
  entries. During dev playback, two episode entries retained their own titles
  and saved positions and appeared immediately.
- **Shared recovery prompts** — Verified on desktop and phone: Resume or Not now
  cleared the other prompt; Not now left the TV idle.
- **Receiver outage clock** — Verified on the test TV: the desktop indicated an
  unreachable receiver, froze its clock, and updated after reconnection.
- **Slow jumps on a compatible H.264 MKV** — Verified on the test TV: a prepared
  seekable copy reduced the observed jump from roughly 11–13 seconds to about 2.
