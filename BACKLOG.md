# VizGui backlog

A lightweight place to capture bugs, friction, and ideas from real use. The
[roadmap](ROADMAP.md) tracks larger milestones. Add a short note when something
feels wrong; details can be filled in later. Priorities and reproduction details
are optional. Move items to Resolved after a fix has been verified, or mark them
deferred if they are not worth pursuing.

## Bugs

- **Direct 4K Cast showed a black screen** — Partially mitigated. HDR tone mapping
  now plays successfully on the tested Vizio 4K receiver, and its 1080p fallback
  works. Direct 4K H.264 and HEVC samples previously failed to show picture.
  Next: investigate receiver codec/profile limits for direct playback; do not
  assume every 4K TV accepts the same formats.

## Friction / UX

- **First 4K compatibility fallback is slow** — In progress. A guarded early
  retry now starts after 12 seconds of repeated buffering from the verified
  sender; uncertain cases keep the 45-second confirmation timeout. Automated
  tests pass. On the Vizio, the new retry triggered about 24 seconds after the
  initial launch and playback was confirmed about 8.6 seconds later (roughly
  35 seconds total by stopwatch). Next: investigate time before the first
  verified buffering poll and the receiver's loading delay after the retry.
- **Live transcode seeks reload** — Observed. A 30-second jump took about five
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
- **Remembered compatibility has no reset control in main** — Improvement. A
  learned choice is per target and file; older targets without UUIDs use address
  and port. An address change may lose the choice, and a receiver update may
  make it stale. The dev checkout has an experimental reset control. Next:
  decide whether a polished reset option belongs in a future release.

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

## Ideas

- **Unified device discovery and virtual compatibility lab** — Idea. Long term,
  discover supported playback endpoints across protocols and show their known
  capabilities, while matching multiple endpoints to one physical device only
  when identity evidence is strong. Next: map the current discovery interfaces
  and design an isolated simulated receiver for discovery and control regression
  tests. Simulations cannot verify a TV's real codec support, firmware behavior,
  or playback performance.
- **Investigate device capabilities before retrying** — Idea. A TV's screen
  resolution alone does not establish which Cast codecs and profiles it accepts.
  Next: research a safe device-capability check; keep the existing guarded retry
  when capabilities are uncertain.
- **Separate playback state from command failures** — Investigate. A failed
  request may compete with the now-playing display even if another item remains
  active. Next: reproduce with a fake receiver, then consider a separate result
  notification if both facts can occur together.

## Resolved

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
