# Changelog

All notable changes to this project are documented here. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project aims to
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- **Play on another computer's VLC.** With VizGui as a server, turn on "Use this
  PC's VLC from your other devices" in Settings on a computer that's connected to
  it. It's then in the list of screens as "VLC on" and its name, for phones and
  other computers, while VizGui is open there. It works like any other screen:
  the next episode, subtitles, "Continue here", and asking before someone is
  taken over.
  Only that computer's owner can use it, until others are added under "Who can
  use it"; the server checks that for everything that's asked of it. With several
  people, it has to be said first whose computer it is. A video that someone
  opened in VLC there by hand is never shown to others or replaced while it plays.
  Needs this version on the server and on that computer.

### Fixed
- With several people, Play on a VLC where nothing is open can't start what
  someone else stopped on another one.
- A phone or computer that's given to someone else while the server is still
  answering it gets the new person's history, not the last one's.
- When a screen isn't for someone anymore, the next episode no longer starts
  for them there.
- "Continue here" is offered again when you go from a TV to the server's own
  VLC. Once a VLC had been open there, the server listed it as turned off while
  it was picked. This was new in 0.11.0.
- When the server refuses the screen you pick, the VLC on this PC stays picked,
  paused where it was.

## [0.11.1] - 2026-12-30

Fixes only: rows and pages that didn't fit the window, a TV that counted as two
screens, and skips, restarts and errors that lost track of what was playing.

**Updating:** if VizGui runs as a server, update it there and in the app on
every computer.

### Fixed
- **Rows on Home that don't fit the window can be moved.** Arrows at the edges show
  there's more, and there's a scrollbar under the row. Shift and the mouse wheel
  work too. Until now a mouse couldn't reach what was off the right side.
- **Pages aren't cut off at the right edge anymore.** One long episode or show name
  made Home and the page of a show or movie wider than the window. Long names are
  shortened now, and buttons go on in the next line. In a small window, Settings
  and the button for Now playing stay on screen too.
- **The last column of posters** in Shows and Movies isn't cut off beside the
  remote anymore.
- **Every season of a long show can be picked.** The seasons go on in the next
  line instead of off the side.
- **Rescan no longer flickers** between "Rescan" and "Scanning…" while it looks
  for new files. It says "Scanning…" until the scan has finished.
- **A TV that's in the list both as Cast and as AirPlay is one screen now.** Play
  asks first when someone is watching there by the other way, "Don't let others
  take over" counts for both, and what plays is stopped and its place saved
  before something else starts. "Who can use it" is one setting for the TV: if
  the two said different things, the stricter one counts.
- **AirPlay says right away** that it can't play a file or start halfway, before
  anything else is stopped for it.
- **Skips and jumps while something is still starting** aren't lost anymore. They
  wait until it plays; until now the TV ignored them, and VizGui could show a
  time the TV wasn't at. A converted video starts again from there at once.
- **Play pressed twice** starts it once, not over again.
- **When the next episode can't be played** (the file is empty or still
  downloading, say), the one that ended is over, and VizGui says which file it
  was. Until now it stayed on screen as playing, with the same error over and
  over.
- **When something can't be started while something else plays**, that's said
  once, and what plays stays on screen instead of "Playback stopped".
- **After a restart**, a TV that was behind no longer takes the place of an
  episode that was watched further, or finished, on another screen.
- **VLC on this PC, when you use VLC itself**: "Continue here" on another screen
  goes on from where VLC is by now and pauses it, and picking VLC again shows
  what it's playing instead of dropping it.

## [0.11.0] - 2026-12-28

A history for each person, two people watching different things at the same
time, screens that are only for some people, and keys for everything you do
while watching.

**Updating:** nothing changes until you add a second person. If VizGui runs as
a server, update it there and in the app on every computer. Phones that were
paired long ago have to pair once more when you add someone (see Changed).

**Known problem:** a TV that's in the list both as a Cast and as an AirPlay
screen counts as two, so a second person can start something on it without
being asked.

### Added
- **A history for each person.** Settings → People, in the app or on the phone:
  add someone, and each of you has your own history and Continue watching, with
  a name and a color. Every phone and computer asks "Who's watching?" once and
  remembers it; switch at the top. What plays counts for whoever started it,
  also the episodes that follow. What was watched so far stays the first
  person's, and with one person nothing changes. Needs this version on the
  server too.
- **Two people can watch different things at the same time**, each on their own
  screen, when VizGui runs as a server. Everyone has their own screen picked, on
  all their devices, and the screen list says who's watching what where. Play on
  a screen someone else is using asks first: pick another screen, or take over.
  Taking over saves their place, and they're told and can go on elsewhere. It
  also asks before replacing what someone left paused in the server's VLC. If
  you'd rather not be taken over, turn on "Don't let others take over" under
  Settings → People: it counts until your video has been paused for more than
  30 minutes.
- **Screens that are only for some people.** Your own computer isn't a TV for
  the whole home: with more than one person, VLC on the computer VizGui runs on
  is only for the first person, until you add others under Settings → TVs → "Who
  can use it". Every screen has that choice; TVs start open to everyone. For
  others a private screen isn't in the list, nor what plays on it, and they
  can't play, pause or stop anything there. The server sees to it, not the
  phone page.
- **Every phone and computer is someone's.** Pairing one asks whose it is first,
  then shows a code for that person, which works once. From then on nobody else
  can be picked on it, and it can't change other people. "Anyone" is for a
  shared tablet: it still asks who's watching, but doesn't get to private
  screens, and can't remove people. The list of paired devices shows whose each
  one is, and that can be changed there. Removing a person signs out their
  devices.
- **Play asks where, when no screen is picked.** The window and the phone page
  show the screens you can use, and it plays on the one you choose, instead of
  only saying "Pick a screen first".
- **Keys for everything you do while watching.** Space plays and pauses, the
  arrows go 10 seconds back or on (a minute with Shift) and change the volume,
  N and P are the next and previous episode, M mutes, X stops, S and A choose
  subtitles and audio, T where to play, F is full screen and Esc goes back.
  Press ? for the list. Every key can be changed under Settings → Keys. Several
  presses of an arrow make one jump. While you type they're letters again.
- **"VLC on this PC" is in Settings → TVs too** on a computer that uses another
  one's server, with "Play here".
- **Episode pictures from TMDB**, when there's a TMDB key in Settings. Without
  one, or for an episode TMDB has no picture of, it stays a frame of the file.

### Changed
- **The TV's menus have keys of their own** in the window: Ctrl with the arrows,
  Ctrl+Enter for OK and Ctrl+Backspace for back. The arrows alone are always for
  the video and the volume now, also after a click on the remote.
- **Phones paired long ago have to pair once more** when you add a second person.
  They share one key with the app on the computer, so VizGui can't tell whose
  they are. The phone says so, and how. Devices with a key of their own stay
  paired and are for anyone until you say whose they are.
- **Linux installs and updates get the newest release**, not whatever was last
  added to the development version: the install script, its `--update`, the
  Update button and pipx. A copy installed earlier moves over with its next
  update. For the development version, set `VIZGUI_BRANCH=main`.

### Fixed
- **The PIN also pairs only one computer.** For phones that was so already.
- **Settings left open on one computer** could undo what was changed elsewhere
  meanwhile: a TV added with a phone disappeared again. It's told to look again
  now.
- **Removing a TV from the list** while another one was starting could cancel
  that and leave it on "Starting". And a TV that was removed while it played
  went on to the next episode by itself.
- **Continue watching** could show an old place when the same video also played
  on another TV.
- **Places that got lost.** A computer that plays in its own VLC and is offline
  when the video ends tells the server once it's connected again. Play in VLC's
  own window after a Stop goes on where you stopped, not where you first
  started, also when you had gone back first. Starting something from the
  beginning that then never plays keeps its place, and so does a skip while VLC
  is still opening. What you removed from the history isn't put back.
- **Play on an empty or unreadable file** paused what VLC was playing. It's now
  refused before anything else changes.
- **A jump in the video** could reach another one, or another screen, picked
  just then.
- **Removing a TV above the one in use** could leave a start on "Starting", or
  VizGui no longer following the TV it had left playing.
- **Subtitles and Audio** were offered for a VLC you opened yourself, which
  doesn't take them. Its own menus do.
- **Subtitles "Off" works in the server's VLC** when a video turns its own on.
- **Stop right after Play** could miss a VLC that was still opening, which then
  played anyway.
- **Resume starts where you stopped.** A page that was still open from before
  you watched started at its old place again; it's looked up when you press it
  now (also on the phone), and the pages update once something stops.
- **An error stayed on the card under the remote** after it was over, such as
  "Pick a screen first" with a screen picked. It's gone once you pick a screen
  or something else starts; History keeps it.
- **The button that says whose a paired device is** ("For anyone") looked like a
  label. It has an arrow now, and the text above says what it's for.
- **A computer that's given to someone** kept showing the last person's Continue
  watching until something was played on it. And one that's for anyone again
  stayed with that person; it now asks who's watching, like a phone does.
- **The classic window said nothing** when Play was refused because someone else
  was watching there.
- **On a computer without the server's admin code**, Settings said it couldn't
  reach the server, and that the TV's remote wasn't paired. It says what's
  missing now, and entering the code fills in everything at once.
- **Turning off "Play VLC on the server computer"** paused what played there
  right away, not from the next start as it says.
- **Play on "VLC on this PC" right after picking it again** could start something
  VizGui then no longer controlled, if the server was slow to answer.
- **Covers from before the TMDB key was added** never changed: only shows and
  movies without any picture were looked up. The others now are too, when
  they're next shown. If TMDB has nothing or doesn't answer, the old one stays.
- **Play after Stop started from the beginning** in the server's VLC, and saved
  that over your place, if the server had restarted while VLC was paused.
- **Playing something in VLC** could save an old place over a newer one, in the
  video VLC had until then.
- **When the server refuses something**, a connected app now says why, instead
  of "HTTP Error 409".
- **A TV that was still starting** something when you picked another screen had
  it cancelled. On a server it now goes on, as a TV that already plays does.
- **"Continue here" for the last person** stayed on a phone or computer after
  someone else was picked there.
- **A folder with several movies**, such as a trilogy, showed only the largest
  one. Each now has its own place in Movies.
- **Your place wasn't saved** when VizGui restarted while VLC played on: it
  still showed as playing, but VizGui no longer knew which file it was.
- **Stop halfway through a converted video** could mark it as watched, if the
  TV didn't say how long it is.
- **Skipping while paused** wasn't saved until it played again.
- **A TV that got a new address from the router** was added a second time, and
  its remote had to be paired again. "Find TVs", the phone and adding it by
  address now update the one that's there.
- **A phone or window that had an older list of screens** could pick or play on
  the wrong one after a TV was removed. It says which one it means now.
- **Changing a TV's name after the connection dropped** could lose its paired
  remote. The settings that were loaded before now stay until they can be read
  again.
- **Removing the only TV** left the server playing on it. It now says that
  there's no screen, until you add one.
- **A failed AirPlay start** could save the place of the video before it in the
  new one.
- **The phone's Library and the page of a show or movie** update when something
  starts or stops, as in the window. The Continue watching row stays where you
  scrolled it.
- **A Play that was refused** (the file is missing, the screen can't be used)
  could still switch screens or lose the place of what played there.
- **A converted video that played to its end** stayed in Continue watching, if
  only the TV said how long it is.
- **A jump while paused** wasn't saved if VizGui had restarted since the pause.
- **"Continue here" pressed on two devices** could play the video on both.
- **A server without any TV** didn't start. It does now, so one can be added.
- **A setting that couldn't be saved** ("Play VLC on the server computer") was
  saved later anyway, together with the next change.
- **Settings on a computer without the server's admin code:** "Find TVs", adding
  by address and AirPlay ask for the code first, as adding what they find does.

### Security
- **A phone or computer that's signed out** while its request is still arriving
  gets no answer to it anymore.
- **VLC's control password** was the same for everyone. Each VLC that VizGui
  opens now gets a random one, and if another program already uses its port,
  VizGui picks another instead of talking to that program.

## [0.10.2] - 2026-12-27

The right time and sound in converted videos, a phone page that fits its
screen, and subtitles and audio tracks for VLC on a connected computer.

**Known problems:** Stop within about 2 seconds of Play can miss VLC, and Play
in VLC's own window after a Stop can save over your place (both since 0.10.0).

### Added
- **Subtitles and Audio for "VLC on this PC":** the same two buttons as for a
  TV, with the same tracks, subtitle files next to the video included. Needs
  this version on the server too. (A VLC you opened yourself doesn't take
  them; use its own menus.)
- **Go to any time from the phone:** tap or drag the position bar.
- **The time you'd go to** shows in a bubble over the position bar: on the
  phone while you drag it, in the window also when you point at it. On the
  dot it shows the current time, and clicking the dot no longer jumps.

### Changed
- **The phone's Remote tab fits the screen:** all its buttons show without
  scrolling. They and the wheel share the room there is, and on a small phone
  the buttons move beside the wheel.
- **Stop** is in the same place on Now playing as on every other page: last in
  the row of playback buttons.

### Fixed
- **The time shown for converted videos ran ahead** after resuming or skipping,
  by up to about 10 seconds, so an episode seemed to go on past its end. Such a
  stream can only begin at certain points in the video, and VizGui now counts
  from the real one. The time shown also never goes past the video's length.
- **Silence after resuming or skipping** in a converted video: the picture
  began up to about 10 seconds before the sound. They now begin together.
- The position bar no longer shifts from side to side as the time counts.
- The desktop app's skip buttons were greyed out while a video was being
  converted for the TV, though they work.
- Skipping past the end of a converted video left the TV waiting on an empty
  stream. It now goes to 5 seconds before the end.
- On iPhones, the end of each tab of the phone page, such as the TV's status
  line, stayed hidden behind the tab bar.
- The phone page showed a full bar and "live" for a video that's converted for
  the TV. It now shows how far along it is, and its length.
- Tracks picked for one video no longer carry over to the next one in a VLC
  that VizGui had just opened for it.

## [0.10.1] - 2026-12-27

Fixes for playback and subtitles, from an independent review of 0.10.0 and
more testing on a real TV.

**Known problems:** the two listed under 0.10.0 (Stop within about 2 seconds of
Play can miss VLC; Play in VLC's own window after a Stop) are still there.

### Fixed
- **A long pause in "VLC on this PC":** playing from a server on another
  computer, a film paused for more than about 15 seconds froze a little after
  it went on. It now plays on however long it was paused, and through a short
  loss of the network. If the server can't go on with it, VLC stops, with your
  place kept, instead of waiting forever.
- **Text subtitles on a TV** showed the lines from the beginning whenever the
  video didn't start there: resumed, skipped ahead in a converted video, or
  with subtitles turned on part way.
- **A black screen when a cast comes right after another**, such as when
  turning on subtitles: some TVs take the video and never start it. When a
  start takes longer than any normal one (25 seconds, or 40 without a hardware
  encoder), VizGui now stops it and sends it once more from the same place. If
  that gets stuck too, it says to turn the TV off and on.
- If subtitles can't be loaded (a very large file on a slow drive can take too
  long), VizGui now says that it plays without them.
- With a server and a desktop app without a server connection on the same
  computer, a setting changed in one could undo what the other had just saved,
  such as a newly paired phone or a removed one.
- **Security:** removing a phone, or New PIN & QR, now also ends its video
  links and what it's playing. They went on working for up to 6 hours.

## [0.10.0] - 2026-12-27

Playback reliability. Move between the TV, VLC and your computers without
losing your place: "Continue here" goes on from the same spot on the new
screen, a computer can watch the server's library in its own VLC, and every
screen, window and phone keeps to the newest place. Tried on a Vizio TV with
Linux, a Windows 11 virtual machine and a phone, and in hundreds of simulated
evenings with two TVs, two computers and a phone at once.

**After updating:** if a computer's Vizio remote keys stop working, pair it once
more (each computer now has its own name on the TV). Windows is still
experimental.

**Known problems:** in the desktop app without a server, Stop pressed within
about 2 seconds of Play can miss VLC, which then plays anyway (press Stop
again). Play in VLC's own window after a Stop starts the episode where it was
first opened and saves over your place; Play in VizGui goes on from the right
one.

### Added
- **Continue on the new screen:** pick another TV or player while something
  is playing and a banner offers to continue it there, from the same place,
  in the window and on the phone page. VLC is paused when you switch away
  from it; a TV plays on, since someone may be watching it. "Continue here"
  stops the TV and carries on from where it is by then; "Not now" leaves it
  playing.
- **Watch the server's library on any computer:** a desktop connected to a
  VizGui server on another computer gets **VLC on this PC** as a target. The
  file streams from the server (any format VLC plays) through a relay that
  only this computer can reach, over the same encrypted, pinned link the
  desktop already uses, so the stream never crosses the network
  unencrypted. Seeking, next/previous and auto-play work, and the place is
  kept in the server's history, so Continue watching is shared by the TV,
  phones and every computer. The server's own VLC is now named after its
  computer ("VLC on cachyos") instead of "VLC (this PC)", which meant the
  wrong PC from another computer. Not offered on the server's own computer.
- **Seeks, skips, play/pause and Stop are logged:** the log says what was asked
  for and where the player ended up, and when VLC went on to the next episode
  by itself, so a skip that got lost can be told from one that worked.
- **A frozen window leaves a trace:** if the window stops responding for 5
  seconds, every thread's stack is written to `ui-stalls.log` in the logs
  folder every 5 seconds until it recovers, with how much CPU time VizGui
  used meanwhile (file names and line numbers only, never values). The log
  also records which graphics API and adapter draw the window (a real GPU,
  or software rendering), when windows
  are shown and first drawn, and how long each setup step takes.
- **Show and movie details from your own files, no TMDB key needed:** the
  library reads the `.nfo` files Kodi, Jellyfin, Emby, Sonarr and Radarr write
  (`tvshow.nfo`, `movie.nfo`, `<video name>.nfo`) for titles, years,
  descriptions and episode names. A movie with no `.nfo` can use the
  description tag stored in the video file. An `.nfo` title comes before
  TMDB's name, and TMDB lookups search by it. Release-group `.nfo` text files
  are ignored. Nothing is sent anywhere.
- **Episode descriptions** on the show page and the phone's show page (from
  an `.nfo` file or TMDB): two lines on each episode, and clicking the
  episode on the desktop shows all of it.
- **Add a TV by its IP address** (Settings → TVs and first-run setup; classic
  window: Setup → Playback targets → Add by address…), for networks where a
  scan can't see the TV. VizGui checks that a Cast device answers there and
  asks it for its name first, and saves it like a scanned TV, so remote
  pairing works.

### Fixed
- **Scrubbing a converted video could make VizGui let go of it** (the desktop
  app on Windows and macOS). Scrubbing restarts the stream, and the new one was
  sometimes taken for another device's: "Another device started casting", no
  title or controls while the TV played on, and no next episode afterwards.
  VizGui now lets go only when the stream clearly comes from somewhere else,
  twice in a row, and the log says from where.
- **"Nothing playing" while an episode played, and Stop did nothing:** picking
  the TV or player VizGui was already on (as when a computer goes back from
  its own VLC to the server's) cleared the title in every window and on the
  phone. The same happened to a VLC that played on while the server
  restarted, and after Play in VLC itself. The title now stays, so Stop works.
- **When another device does take over the TV,** the window and the phone page
  say so instead of "Nothing playing", and no longer offer to seek its video.
- **Beta and test installs are told about new releases.** A copy such as
  0.10.0b1 or 0.9.1.dev16 was never offered an update. It's now offered any
  newer finished release, including the finished version of the one it's
  testing (0.10.0b1 → 0.10.0). Beta and test versions themselves are still
  never offered to anyone.
- **Switching screens while something is still loading** lost track of it: the
  TV began a moment later with no title and no saved place, and "Continue
  here" started at 0:00. A TV that hasn't started yet is now cancelled (one
  that already plays still plays on), VLC is paused even while it's opening,
  and either can be continued on the new screen from the right place.
- **"Continue here" goes along to the next screen** if you switch again
  without answering it, and still stops the TV it was playing on.
- **Play after Stop in VLC** went back to where the episode had been opened,
  and saved that over your place. It now goes on from where you stopped, or
  from a newer place if you watched it elsewhere since.
- **When VLC went on to the next episode by itself,** VizGui kept the length,
  chapters and tracks of the one before, so a longer episode was marked
  watched too early.
- **A server restart** forgot whose place in a file is the newest, so a player
  left paused could save its old one over it, and forgot which screen was
  picked, so VLC on the server played on unfollowed.
- **A player that's only paused no longer takes the place back** from where
  the episode is being watched again.
- **Playing the episode that's already on** started it over without asking. It
  now offers to resume, as for any other episode.
- **A TV that's slow or gone from the network** no longer makes everything
  else wait behind it, and a Stop that reaches the TV late no longer cancels
  what you started since, or acts on the screen picked since.
- **After a start that failed, or that someone else's cast replaced,** what the
  TV really showed was taken for your episode: its place was saved over yours,
  and its end could start your next episode.
- **A TV that goes off the network as an episode ends** (switched off during
  the credits, say) started the next one whenever it came back. It now only
  does within a minute.
- **When the next pick can't start in VLC on this PC,** because the server is
  restarting for example, what VLC still plays is followed again instead of
  being forgotten. Stop also stops it while the next one loads.
- **Commands pressed quickly on a slow network** could arrive in the wrong
  order, so an episode started on the screen picked before. Windows and the
  phone page now send them one at a time, and drop one that had to wait for
  several seconds.
- **VLC on this PC no longer plays the wrong thing after quick changes.**
  Picking an episode, then another before the first opened, could start the
  first anyway; Next, Stop or another target picked while something was still
  opening could start it later regardless; and the old episode's place could
  be saved against the new one while it opened. Only the latest choice plays
  now, commands reach VLC in the order given, and returning to VLC on this PC
  shows what VLC is doing now. Stop near the end no longer plays the next
  episode, and a stream VLC never starts says so after a minute.
- **Up Next could suggest another show's episode.** It looked for the playing
  file's name in whichever show was open, so two shows with an `S01E01.mkv`
  were mixed up, a second release of an episode was listed as the next one,
  and nothing was shown unless the show's page was open. It now lists exactly
  what Next would play, from any page, files opened from Files included.
- **"Continue here" from a TV played the episode on both screens.** The TV
  is now stopped first, including when continuing on VLC on this PC. If it
  doesn't answer, a banner names the TV that may still be playing.
- **Starting and seeking on a TV show as playing sooner.** VizGui waited a
  fixed 5 seconds after launching before looking at the TV; it now watches and
  goes on as soon as the TV plays. Skipping again no longer waits behind the
  first skip.
- **Seeking in a converted video was taken for a network failure** when the TV
  didn't answer between the two streams, and noted against the format. Saved
  places no longer run past the end, and the log says when an episode
  finished with nothing next, and what a seek does.
- **Standalone: VLC on this PC couldn't be picked again after a TV.** A rule
  meant for the background server, which may have no screen for VLC, was
  applied to the desktop app too, in the top picker, in Settings → TVs and on
  a phone paired with it. A target that really can't be picked now says why.
- **Standalone beside a running server: casting failed with only "Playback
  not allowed".** The server has the TVs then. VizGui now says so, with where
  the server is, and offers to connect or to play on VLC here instead. The
  startup question says it before you choose, TVs are marked "Controlled by
  the server" in the picker, and it starts on VLC. Every refused play is
  logged with its reason. The diagnostics report no longer claims a phone
  remote this app isn't serving.
- **The next episode could start after you had stopped.** Stop in the last
  seconds, closing VLC during the credits, or stopping the TV with its own
  remote there counted as reaching the end. The next one now starts only when
  an episode really plays to its end; it's still marked watched as before.
- **Phone page: the same video now plays on the screen you chose, from where
  you left off, wherever you pick it.** With Phone / AirPlay chosen, Resume
  started from the beginning and Recent cast to the TV anyway; Browse and its
  search ignored the saved place everywhere. Each now says which screen it
  will play on, and a file the phone can't play offers the TV by name.
- **Phone page: a slow folder, show or search could replace the one opened
  after it,** and so could a late error. The latest one counts.
- **Phone page: scanning for TVs gave up after 6 seconds,** before the server
  had finished. It now waits long enough and can be cancelled.
- **Going back to a paused player resumed its old place, and could save it
  over newer progress.** Watched on a computer, continued on the server's
  screen and taken back, a file went on from where the first player had been
  paused, and its old place replaced the newer one in Continue watching. A
  file's place now belongs to whoever last started it or took it further;
  a player left behind is moved on to the newest place, or dropped if
  another episode was played since. The server's VLC also pauses when the
  computer that started it goes back to its own VLC.
- **Resuming could erase the saved place.** For the first moments VLC says
  0:00, which was saved as "start from the beginning"; closing it right then
  lost the place.
- **Switching from VLC on this PC to one of the server's screens** lost the
  "Continue here" banner on the computer that switched, while VizGui on the
  server's computer could offer an old place, from where a TV had been
  stopped earlier. The place now goes along with the switch, so every open
  window offers the right one, and something stopped on a screen is no longer
  offered from there later.
- **Switching away from a playing target confused it with the new one:** a
  false "The TV stopped playback before the end", the first TV's stream cut
  off when switching to a second TV, and, close to an episode's end, the next
  one starting by itself on the new target. Going back to a TV that still
  plays now picks it up again.
- **An update no longer restarts the server under someone watching on
  another computer.** With two computers playing from the server, one
  stopping made the server forget the other, and if the update couldn't
  read the server's status it restarted it anyway. Every computer is now
  counted on its own (paused counts too), and the server restarts only when
  it clearly isn't playing anything; otherwise it keeps the old version until
  you restart it.
- **Switching from VLC to another target left VLC playing,** unwatched and no
  longer tracked, so the place saved was where you switched, not where you
  stopped. VLC is now paused at the saved place (the server's VLC and "VLC
  on this PC" alike).
- **A refused TV key was logged every 5 seconds;** it's logged once per change.
- **An update could restart the background server while a computer was
  watching from it** ("VLC on this PC"), since the server only knew about
  its own casts. A desktop playing from it now counts as playing for a
  minute after each report, so the update leaves the server for later.
- **Windows and macOS showed the Linux-only "Display backend" setting**
  (native Wayland or X11). It's now only offered on Linux, and a saved
  Linux choice is ignored elsewhere instead of stopping VizGui starting.
- **Resume started from 0:00 when VLC was already open:** VizGui reused it,
  started the item at 0:00 and sent the seek a second later, which was lost
  whenever the item took longer to open (a stream from a server). The start
  position now goes with the item.
- **Adding a TV from a connected desktop could make it vanish:** without the
  server's admin code its settings couldn't be read, the scan offered TVs
  the server already had, and Add hid the TV before a save that never
  happened. The server's TVs are now listed (read-only) without the code,
  Add asks for the code first and then adds the TV, a TV is marked added
  only once it's saved, and pairing its remote keys is offered right after.
  A failed save keeps its reason on screen.
- **Pairing a Vizio TV on one computer broke the remote keys on another:**
  every VizGui paired under the same device name, and the TV keeps one key
  per name, so the newest pairing cancelled the others (the TV then
  answered 403). Each computer now pairs under its own name ("VizGui on
  cachyos"). Computers paired before this need pairing once more.
- **Settings cost CPU all the time, even when closed:** every row rebuilt
  every other row on each read, and they were rebuilt on every playback
  update. Rows are now built once per change and redrawn only when one
  really changed.
- **The window froze for up to 20 seconds at startup on Windows** while the
  phone remote's server started: Python's web server looked up this
  computer's full network name, which VizGui never uses.
- **VizGui kept checking a VLC that isn't installed** every few seconds when
  VLC was the selected target on Windows, each check taking about 2 seconds.
- **Updating VizGui while it runs** (Windows): the installer now closes a
  VizGui or go-chromecast that doesn't respond, instead of stopping at
  Abort/Retry/Ignore, and go-chromecast and ffmpeg always end with VizGui,
  even when it's forced closed. VLC still keeps playing.
- **"active transcode source unknown" filled the log**, once every few
  seconds while the TV played a stream another computer started. It's now
  logged once per stream.
- **TVs weren't found from some networks**, such as a Windows VM on a
  macvtap adapter, where the TV's multicast replies never arrive. When
  go-chromecast finds nothing, VizGui now asks each network adapter again
  for direct (unicast) replies.
- **"No Cast devices found" named the wrong button** in the new interface
  ("Scan for Cast devices" instead of **Find TVs**), and now also points to
  Add by address.
- **A TV added after "VLC (this PC)" stayed inactive** even where VLC isn't
  installed. VizGui now starts on the first target that can work on this
  computer.
- **The TV chip blamed the TV when its remote key was out of date:** after
  pairing again while another target was active, VizGui kept checking the
  TV with the old key and called it unreachable. It now re-reads the key and
  says which it is: "remote keys need pairing again" or "not answering". The
  chip's tooltip and screen-reader name give that reason.
- **The "a VizGui server is running" window opened stretched** on tiling
  window managers (Hyprland, Sway), with part of it black until it redrew.
  It now has a fixed size, so they float it at that size.
- **Refresh library left removed shows on the Shows page** in the new
  interface: it showed the results from before the rescan and never asked
  again. The page now checks back until a rescan finishes, and a rescan that
  ends while the answer is put together is never reported as done beside the
  old results.
- **Messages still pointed at the classic Setup window**: the phone page's
  pairing and empty-library hints, the "TV remote keys need a paired TV",
  "PIN already used", "server identity changed", "no admin code yet" and
  "the server keeps the old version until it restarts" messages now name
  where it is in Settings.
- **Anime-style episode numbers** are read: `[Erai-raws] One Piece - 1170
  [1080p]`, `Show - 05v2`, `[GyroSubs] One Piece 843 (BD 1080p)`. Episodes
  from different release groups now play in episode order instead of
  sorting by group name, and loose files join their show. Movie names with
  a number, such as `Rocky - 2 (1979)` or `Apollo 13 (1995)`, are left alone.

## [0.9.0] - 2026-12-22

Every setting is now in the new interface's Settings, and nothing there opens
the classic Setup window. Step-by-step setup (pairing, shares, connecting to
another computer) opens a small window of its own, and **Find a setting**
searches all of it.

### Added
- **TVs** (Settings → TVs):
  - **Pair remote** for every brand: it asks what kind of TV it is (Vizio
    SmartCast, Google TV / Android TV, Samsung, LG) and walks through it:
    the TV's address, Allow on the TV, or the code it shows. A wrong code
    asks again; a Vizio that doesn't answer on the current SmartCast port is
    tried on the older one.
  - **Add AirPlay**: find the TV, type its code; if pairing fails and the TV
    also speaks AirPlay 1, it offers to try that for the same TV.
  - The TV in use stands out: its row is tinted and carries a **✓ Playing
    here** badge.
- **Media sources**:
  - **Network share** and **Edit**: a form (server, share, sign-in, login)
    that tests the connection and offers to save anyway if it can't connect;
    an edit shows no saved password and keeps it unless a new one is typed.
  - Connected to a server, its **folders and shares** are listed natively
    with Browse, Edit and Remove, plus **Add a server folder** and **Network
    share**. Changes carry the list's revision, so one made elsewhere
    meanwhile is refused and the list reloaded.
  - A **source menu at the top left**: with more than one source, pick All
    sources or one, and Home, Shows and Movies show only that source. The
    choice is kept for the next start.
- **Server and phone**:
  - The phone remote: **on/off**, its **port** (a new one applies at once),
    the **firewall** command with **Copy command**, and the **paired phones
    and computers** with Remove for each (the server's, when connected).
  - The **background server**: Install and start, Start/Stop, Restart,
    Remove; anything that would stop playback asks first.
  - Its **admin code** (Show, New code; only on the server's computer),
    **Server on another computer** (Connect with its phone PIN, Forget),
    **Manage this server** (a remote server's admin code, once), and **Play
    VLC on the server computer**.
  - The **"a server is running" question** at start is in the new style,
    with **Remember my choice**; change it under **When a VizGui server is
    running** (Ask each time, Connect, Run standalone).
- **Library**: the **TMDB key** (this PC's or the server's).
- **Appearance**: **Text size** and **Display backend** (Automatic, native
  Wayland, X11), each with Restart now when it changes.
- **About**: **Diagnostics** in its own window: **Test connection** lists
  every TV and source with what to do about anything that fails (connected,
  the server's TVs are checked from here, and it says the server's folders
  aren't), and the redacted **report** can be read, copied or saved;
  **Open logs folder**. Also **Tell me when a new version is out**.
- **Play an episode from the start**: a partly watched episode on a show's
  page has a restart button next to Play (which resumes).
- **What the classic window had and the new one didn't**: the remote's
  **Input, Exit, Info** and **Mute** keys, **Stop** in the player bar,
  **Start over** on a show's page, an **Add a folder** button on an empty
  Shows or Movies page, and buttons the TV can't use (pause and seeking on
  AirPlay, seeking a live stream) greyed out instead of answering "not
  supported".

### Changed
- **The remote's keys** are one even grid with a tall volume rocker, labelled
  VOL (Back, Home, Menu / + Input Exit / − Mute Info); collapsed, it keeps
  a side-by-side volume rocker and Mute.
- **Settings sections** are easier to tell apart: an icon and a larger
  heading over a hairline, with their options indented beneath.
- **Documentation** follows the new interface (README, beta-testing guide,
  manual checks, server guide, security policy), with new screenshots,
  including Settings; release pages show what changed, from this changelog.

### Security
- **Names from the network can't inject markup into the window.** Every
  text in the new interface is plain text now. Before, a TV that advertised
  a name like `<img src="http://…">` (anyone on the network can), a paired
  phone's name, or a share or file name was shown as rich text, and an image
  in it was fetched, so VizGui contacted that address. (Since 0.8.0; the
  phone page was never affected.)
- The share window forgets a typed password as soon as it closes, not when
  the next form opens.

### Fixed
- **The pointer vanished in the new extra windows** (pairing, shares,
  Diagnostics) on Hyprland, except over buttons. They now set an arrow
  cursor everywhere, like the main window.
- **A QML warning on Qt 6.11** (the Flatpak's runtime): the on/off switches
  redeclared their button's own `toggled` signal. They worked anyway; they
  now use the built-in signal.
- **A network share showed "None/media"** in the media list of a desktop
  without a server.
- **Esc** cancels the pairing and share windows (nothing is saved) and
  closes Diagnostics.
- **The extra windows opened at the top-left corner** under X11 / XWayland
  and on Windows. They open in the middle of the main window now, and the
  startup question in the middle of the screen.
- **A stale "no such source" warning** stayed under the remote after a
  folder was removed and added again. Files no longer reports the brief
  gap while the list changes (it opens a source that exists), and a change
  that worked in Settings ("Added Videos") is said in the status card,
  which retires older warnings.
- **The install script installs the new interface's Qt packages**: Qt Quick
  and its QML modules on Debian and Ubuntu (which split them into separate
  packages), the SVG plugin for the icons everywhere. Without them Debian
  and Ubuntu silently got the classic window. A release missing one still
  installs, and says which. The container check now fails if the new
  interface doesn't open.

## [0.8.1] - 2026-12-21

### Fixed
- **A colored square instead of artwork** next to what's playing (player bar
  and Now playing). It now shows the show's or movie's poster, or a TV icon
  when the file doesn't match anything in the library.

## [0.8.0] - 2026-12-21

The new interface is the default; the classic window stays available
(Settings → Appearance, or `--ui=classic`). The Windows installer with the
new interface has passed GitHub's build checks but hasn't been tried on a
Windows PC yet.

### Added
- **A new interface, now the default.** VizGui opens it however it's started
  (app launcher, `vizgui`); Settings → Appearance switches back to the
  classic window (and the classic Setup → Appearance to the new one), and
  `--ui=classic` / `VIZGUI_UI=classic` picks it for one start. Built with Qt
  Quick from the designs in `docs/design/`, with the Manrope typeface:
  Home with Continue watching, Shows and Movies grids with sorting, a show
  page with seasons and episode frames, Now playing with its controls across
  the window, Files, Search (Ctrl+F) and Settings, with the TV remote, a
  status card and Up next always beside them and a full-width player bar.
  Titles read "King of the Hill · S5 E5", never the file name. A movie opens
  its own page (description, length, picture and audio, Resume / Play from
  the start / Open folder) like a show. It works with a VizGui server or on
  its own.
  - Settings finds and adds TVs, pairs a Vizio's remote keys, renames and
    removes TVs, adds and removes media folders, and shows the phone
    remote's QR code and PIN. Samsung / LG / Google TV pairing, network
    shares and the server's folders open the classic windows.
  - A fresh install gets first-run steps: Welcome, Pick your TV, Add your
    media.
  - Media keys and the desktop's media controls (MPRIS, Linux) control
    playback and show what's playing.
  - Banners for a new version, interrupted playback, missing tools and a
    reset watch history, each with its own buttons; a file with a saved
    position asks Resume / Start over; Chapters on Now playing; Rename for
    shows and movies; Keep watching → Manage to forget items.
  - A show's page glows in its poster's color; Glass effects can be turned
    off for slower computers.
- **The phone remote matches the new look**: the same dark glow, glass
  cards and orange accent, line icons instead of symbols, and Now playing
  reads "King of the Hill · S5 E5" instead of the file name (the server's
  status now carries that name).
- **Episode frames.** Each episode can show a frame grabbed from its file
  (cached; the server serves them to the desktop, for files inside its
  sources only).
- **Episode names from TMDB.** With a TMDB key, show pages fill in episode
  names and descriptions where the file names have none.

### Changed
- **Updating asks before restarting.** After "Update", VizGui says a restart
  is needed and offers Restart now or Later (warning first if that would stop
  playback on this PC), instead of restarting at once.

### Fixed
- **4K H.264 that only buffered never fell back to 1080p.** A 2160p H.264
  file is sent without re-encoding, so the 1080p safety net was off and a TV
  that can't decode it buffered until "Playback was not confirmed by the
  receiver in time". It now retries at 1080p after verified buffering, as
  re-encoded 4K always did.
- **A cast restarted itself after a server restart.** A session the server
  recovered at startup was reattached once the receiver played, even when a
  new cast had started meanwhile, which restarted that cast from its first
  seconds.
- **One Pace and other arc-named fan edits** showed as one unnumbered list.
  Each arc is now a season (Romance Dawn, Orange Town, …) in story order.
- **Unnumbered specials** (Family Guy's Star Wars parodies) join the show's
  Specials instead of a group called "Other".
- **Windows: console windows flashed.** Programs VizGui runs (go-chromecast,
  ffmpeg, ffprobe, git…) opened a console window from the installed app; with
  a TV set up, the playback check made one blink every 3 seconds. Every
  process now starts hidden, and a source check keeps it that way.
- **Windows: hardware encoding on AMD and Intel PCs.** The bundled ffmpeg
  lists NVIDIA, Intel and AMD encoders on every PC, and VizGui picked NVIDIA's
  from that list, so every transcode failed without an NVIDIA GPU. It now
  test-encodes each one (NVENC, Quick Sync, AMF) and uses the first that
  works, or software x264. Video is decoded on the CPU and converted to 8-bit
  first, which 10-bit HEVC needs. `VIZGUI_HW_ENCODER=nvenc|qsv|amf|none`
  forces a choice.
- **Linux: VLC on the server failed after a reboot.** A server started at
  boot, before the desktop login, has no `DISPLAY`/`WAYLAND_DISPLAY`, so the
  VLC it opened quit at once ("VLC failed to start"). It now borrows the
  logged-in desktop's display from the systemd user manager when launching
  VLC, and says "No desktop to show VLC on" when no one is logged in.
- **"Plays on" drop-down cut off.** Next to Cast selected, the box stayed
  sized for an empty list when the targets arrived from the server, showing
  "VLC (this". It now fits its names, up to a cap past which they're elided.
  Its list also opened on top of the box and, with little room above, shrank
  to one row behind scroll arrows; drop-down lists now open below their box.
  Their rows use the app's blue highlight instead of the system style's
  (Kvantum painted a purple gradient).

## [0.7.0] - 2026-12-13

Native SMB mounting on Windows and macOS is **experimental**: it passes checks
on GitHub's Windows Server 2022/2025 and macOS 15/26 runners, but hasn't yet
been tried on a Windows 11 PC, a Mac or a real NAS.

### Fixed
- **Next and Previous restarted the episode** when each episode is in its own
  folder (common for downloads): VLC's playlist held only that episode. Next,
  Previous, auto-play and the playlist now follow the show's episode order in
  the library, across folders; elsewhere the folder's order as before.
- **Windows: the encrypted desktop link didn't start.** A Windows server
  couldn't create its certificate (`os.fchmod` is missing in Windows Python
  before 3.13), so desktops on other computers couldn't pair with it.
- **Windows: VLC lost track of the playing file:** VLC's `file:///D:/...`
  addresses were read back as `/D:/...`, so Continue watching saved progress
  against the wrong path and Next/Previous lost the episode.
- **Windows: a missing server said "no share by that name".** Windows reports
  a server that doesn't exist or doesn't answer with the same error as a
  missing share; the message is now "The server or share wasn't found".
- **macOS SMB:** NetFS's own "no shares available" code (-5998) gets its
  message, and an already-mounted share whose name has a space or non-ASCII
  letters is recognised instead of failing with "Mounted, but the /Volumes
  folder wasn't found".
- **Debian/Ubuntu install:** the installer asked for a `python3-pyside6`
  package that doesn't exist. It now installs the split PySide6 packages. On
  releases without them (Debian 12, Ubuntu 22.04/24.04) it stops before
  installing anything and explains the Flatpak and pipx routes.
- **Missing tools are shown at startup:** a missing go-chromecast, ffmpeg or
  VLC now stays visible in the status bar with how to fix it.
- **Setup no longer drops a found or paired TV:** Cancel, Esc or closing the
  window with unsaved changes asks Save / Discard / Cancel.
- **Cast scan errors say what went wrong:** go-chromecast missing, timed out
  or failed is reported as such, not as "no TVs found". This applies on the
  desktop and on the phone.
- **Damaged watch history is kept, not replaced:** it's renamed to
  `history.json.damaged-<time>`, and saves are atomic.
- **Large libraries load fast:** each load re-read the artwork metadata once
  per item (21 s for 4,000 titles); it's now read once (0.04 s).
- **First library scans survive restarts:** progress is saved as the scan
  goes, titles appear as they're found, and after a crash, a NAS disconnect
  or closing VizGui the scan resumes where it stopped. A source that stops
  answering is reported.
- **Small screens and high scaling:** the main window fits 1366×768 and
  1080p at 150–200%. The TV keys scroll when space is short; Play/Pause and
  the rest of the transport always stay on screen.
- **Phone remote connection feedback:**
  - It says when it can't reach VizGui, and recovers by itself.
  - It explains an expired pairing.
  - It reports failed commands and pairing errors.
  - It polls less while disconnected and stops while the tab is hidden.

- **Installer:**
  - A failed Fedora `dnf install` now stops the installer instead of
    reporting success.
  - RPM Fusion's ffmpeg is kept.
  - go-chromecast is downloaded for the machine's processor and checked
    against its published checksum.
  - A folder that isn't a VizGui install is refused before anything is
    installed.
- **A damaged settings file no longer leaves you stuck:** the error offers to
  open its folder, or to set it aside (kept) and start fresh. A damaged watch
  history is explained in the app.
- **Windows:** Setup says the firewall command needs an Administrator
  terminal.
- **Rare desktop freezes:** Python's garbage collector could run on a
  background thread and deadlock with the window over Qt's signal lock.
  Collection now runs only on the GUI thread. Found by CI, confirmed with gdb.
- **File browser crash:** the file browser's model could be freed from a
  background thread; it now belongs to the window.
- **Memory growth:** every background task leaked about 3 KB, and closed
  Setup dialogs stayed in memory. A desktop connected to a server grew by
  about 135 MB a day. Background tasks are now freed, on the GUI thread.
- **Installer success with an unusable Python:** if the first `python3` on
  PATH (conda, pyenv…) can't load PySide6, the installer now says so and
  exits with an error instead of "Done!".
- **Diagnostics:** public IPv6 addresses are now removed too.

### Added
- **Native checks on real Windows and macOS:** manually started GitHub
  workflows run VizGui's SMB code on Windows Server 2022/2025 and macOS 15/26,
  including sign-ins to a throwaway share on the runner itself, judged by the
  server's own logs (docs/WINDOWS_CI.md, docs/MACOS_CI.md).
- **Pre-release versions:** a version like `0.8.0b1` (tag `v0.8.0b1`) would be
  published as a GitHub pre-release, leaving "latest" and the stable Flatpak
  channel alone. Release tags must now match `vizgui.__version__`.
- **Beta documents:** a beta-testing guide (`docs/BETA_TESTING.md`), manual
  release checklists (`docs/MANUAL_TESTS.md`) and a feature-request form.
- `install.sh --uninstall`: removes the menu entry, launcher, icons and
  background server, and keeps the app folder and settings (with the commands
  to delete them).
- README **Troubleshooting**, **Reporting a problem** and **Uninstall**
  sections. `SECURITY.md` and a bug-report form that asks for the
  diagnostics.
- An installer check that runs `install.sh` in clean Debian, Ubuntu, Fedora
  and Arch containers (weekly in CI).

### Changed
- **SMB sign-in choice:** the share dialog has a "Sign in" choice (user name
  and password, or guest) in place of the guest check box, and shows what's
  wrong with a share's settings before saving.
- **Accessibility:**
  - Visible keyboard focus everywhere, and the D-pad works from the keyboard.
  - Check boxes are drawn the same on every platform.
  - Text contrast meets WCAG AA.
  - The phone page allows pinch-zoom, labels its icon buttons, and has
    44 px touch targets.
- **Rescan runs in the background** and says it's scanning, instead of
  greying out.
- **Polish:**
  - "VizGui" everywhere the name is shown.
  - No dark boxes behind labels.
  - An empty library offers **Add a media folder…**.
  - "New PIN & QR" shows its ampersand.

### Security
- **SMB share settings are validated everywhere.** On macOS, a share or server
  name containing `"` could break out of the AppleScript VizGui built to
  mount it; that code is gone, and names VizGui can't use safely (quotes,
  path separators, control characters) are refused with the reason. Linux
  refuses line breaks in SMB passwords. Shares containing `#`, `%` or `?`
  and IPv6 servers now work.
- **SMB passwords are no longer in command lines.** Windows connects with
  `WNetAddConnection2W` instead of `net use`, and macOS mounts with NetFS in a
  helper process that reads the password from a pipe instead of `osascript`.
  **Experimental:** both now pass checks on GitHub's Windows and macOS runners
  against the runner's own SMB server (docs/WINDOWS_CI.md, docs/MACOS_CI.md),
  but not yet on a Windows 11 PC, a Mac or a real NAS
  (docs/SMB_NATIVE_VALIDATION.md). On Windows, a share
  with a user name but no saved password now asks for the password instead of
  failing obscurely.
- **Linux SMB sources open the right share:** share `media` could resolve to
  a mounted `media2` (and server `nas` to `mynas`).
- **Tokens never follow a redirect.** Python's urllib copied the playback and
  admin tokens onto any redirected request, even to plain HTTP or another
  host. Desktop requests to a VizGui server now refuse every redirect (VizGui
  servers never send one), and the encrypted link can no longer make plain
  HTTP requests at all.
- **Hand-edited pairing codes:** pairing reduced codes to their digits, so a
  code edited to contain none (e.g. `secret`) paired with any digit-free
  guess. Codes now ignore only spaces and dashes. Digit codes derive exactly
  what they did before, so existing pairings and older desktops are
  unaffected, and full-width digits now count as digits.
- **Non-ASCII tokens, PINs and confirmations** are refused instead of crashing
  the request (`compare_digest` raises for non-ASCII text).
- **Windows: the server's private key gets its own permissions.** It's
  readable only by the user VizGui runs as, SYSTEM and Administrators, whatever
  the folder allows (a redirected or changed `%APPDATA%` included); on Linux
  and macOS it stays mode 0600. A failed write no longer leaks a file handle
  or leaves a half-written key.
- **Pairing timing:** exponents that depend on the code are blinded with a
  random multiple of the group order, so their running time no longer depends
  only on the code (RFC 9382 section 7).

## [0.6.1] - 2026-12-11

Headline: **security fixes** for phone and desktop pairing, an experimental
**Windows installer**, a signed **Flatpak repository** (with working subtitles
and HDR), **Setup → Test connection**, and fixes from a full real-TV recovery
test.

### Added
- **Windows installer (experimental):** `VizGui-Setup-<version>.exe` on each
  release, built by GitHub Actions with PyInstaller and Inno Setup. It installs
  per user, bundles ffmpeg 9.1 and go-chromecast (checksums pinned), and uses an
  installed VLC. The packaged app looks for tools in its own `tools` folder
  first, and its update notice points to the new installer.

- **Flatpak repository:** `https://jm12460.github.io/VizGui/`, built, signed
  and published by GitHub Actions on each release, so Flatpak users get
  updates through `flatpak update`. The release's single-file `.flatpak` comes
  from the same build.

- **Setup → Test connection** checks that each TV answers and each folder or
  NAS share opens and has videos, with a plain-English fix for each failure
  (TV off or in standby, address changed, wrong share password, drive asleep,
  missing VLC or go-chromecast). It tests what's in Setup, saved or not.

- **Logs within reach:** the diagnostics report (Setup → Copy diagnostics…)
  can be saved as a text file, and **Open logs folder** opens the logs. The
  report now names how VizGui was installed and where its logs are, checks the
  ffmpeg VizGui actually uses (bundled or not), and says whether it can burn in
  text subtitles and tone-map HDR. The Windows installer adds a **VizGui logs**
  Start-menu shortcut that works even if the app won't start.

### Changed
- The Flatpak uses the KDE 6.11 runtime, builds go-chromecast from source, and
  has Flathub-ready metadata with new screenshots.

### Fixed
- **Flatpak: burned-in subtitles and HDR tone mapping.** The Flatpak now builds
  its own ffmpeg 8.1 (with libass, zimg, x264, NVENC and VAAPI); the runtime's
  ffmpeg has no subtitles filter or zscale, so turning on a text subtitle made
  the stream fail and HDR looked washed out. Found by a real cast from the
  Flatpak.
- **Security: New PIN & QR and New admin code now revoke encrypted desktop
  pairings already in progress.** Before, a pairing started with the old code
  could still finish within its 60-second window and get a working token. Each
  rotation now bumps a credential generation that finishing re-checks, including
  when the rotation lands mid-pairing (the new device is removed) and when a
  code is changed and then changed back.
- **Security: a paired phone can add only a Cast device the server's own scan
  found in the last 10 minutes,** with the address, port and ID from that scan.
  Before, any paired phone could save an arbitrary address and port as a
  playback target.
- **Security: the phone PIN changes after each phone pairs.** Phones pair over
  plain HTTP, so someone watching the Wi-Fi could see the PIN and pair their
  own device later. A used PIN now pairs nothing else; the QR window and Setup
  show the new one, and a stale QR says so instead of counting as a wrong try.
- **Security: other web sites can't frame the phone remote** (clickjacking),
  and every response sets `nosniff` and `no-referrer`.
- **Security: release signing key exposure.** GitHub Actions are pinned to
  commit hashes, and the Flatpak signing key is on the build runner only for
  the signing steps, removed before any other action runs.
- With any ffmpeg built without libass, choosing a text subtitle now says so
  before casting, instead of the stream failing after it starts.
- **Empty or unreadable files are refused before the current show stops.**
  Before, casting a 0-byte file stopped what was playing and then failed.
- Launch failures say what happened in plain English instead of
  "go-chromecast exited (rc=N)".
- **When the TV stops early, every client says so** ("Stopped early" with the
  time and a note that the place was saved). Before, the message was cleared by
  the next status poll. The playback request no longer stays "playing" after
  playback ends, is stopped, or stops early.
- Requests that arrive while the server is shutting down get a clean "server is
  restarting" reply instead of logging a traceback.

## [0.6.0] - 2026-12-10

Headline: **TV remote keys for Samsung, LG and Google TV** as well as Vizio, an
**encrypted link** for desktops that use a server on another computer, a
**Flatpak**, and volume keys that work with every target.

### Added
- **Flatpak:** `packaging/flatpak/` builds VizGui with VLC, go-chromecast and
  ffmpeg included. In the Flatpak the background server starts at login through
  the desktop's Background portal instead of systemd, and stops over its local
  socket.
- **Servers on another computer:** a desktop pairs with a server by address and
  phone PIN, is offered it at startup, and manages its sources, targets, Library
  names and phone pairing after entering the server's admin code once. The code
  is shown only on the server machine (Setup → Server, with New code), and
  phones can never administer.
- **Encrypted link for desktops on other computers:** the server has its own
  certificate and a TLS port (web port + 1). Desktops pair with the PIN or admin
  code using SPAKE2, so the code never crosses the network and an impostor in
  the middle is detected; the certificate is then pinned. Administration only
  works over this link, so share passwords typed on another computer are
  encrypted. Phones keep the plain port. Adds the `cryptography` dependency.
- Setup → **Server** installs the background server as a systemd user service
  (no root) and shows its state, with Restart, Stop/Start and Remove. Custom
  service files are never replaced or deleted without asking.
- **Play VLC on the server machine** is now a Setup option (standalone and
  connected) instead of the `VIZGUI_DEV_SERVER_VLC=1` environment flag, which
  still works.
- After repeated mid-stream failures, VizGui suggests unplugging the TV for 30
  seconds (receivers can get stuck after an interrupted stream).
- Connected Setup has a **Phone Remote** tab: the server's PIN (hold to
  reveal), pairing QR, and New PIN & QR (the desktop switches to the new token).
- Library title overrides: **✎ Rename…** on a show or movie page sets a custom
  title and year (or resets to automatic). Overrides are keyed by folder/file
  path, stored in the playback-owning machine's config (via the local admin
  socket when connected), take precedence over TMDB names, and re-fetch the
  poster. Renaming a show to another show's title combines them.
- **Edit…** for media sources, in standalone Setup and the connected Sources
  window: change a folder's name or path, or an SMB share's details. SMB
  username, domain and password are still never sent to clients; fields left
  blank keep the saved values. The Library rescans when sources change.
- The Library shows where things come from: a source filter next to search
  (desktop and phone; "Source: name" with a single source) and the source name
  on each show and movie page.
- Library sorting (desktop and phone): title A–Z / Z–A, recently added (file
  dates), recently watched, and year newest/oldest. Each device remembers its
  choice; Continue watching keeps its most-recent order.
- The Library opens instantly after the first scan: the last scan is saved to
  disk (no SMB credentials in it) and shown at once on start, and stale scans
  refresh in the background — desktop and phone update when it finishes. Only
  the very first scan, a source change, or ⟳ Rescan waits.

- **Paired devices:** each phone (and each desktop on another computer) gets
  its own key, listed in Setup → Phone Remote with when it was added and last
  used; **Remove** signs out one device without un-pairing the rest. The pairing
  QR now carries the PIN instead of the shared key. Keys are saved as hashes.

- **Copy diagnostics…** in Setup: a troubleshooting report (versions, tools
  found, setup summary without names or paths, background service state,
  recent log) shown for review, then copied. Secrets, user and computer names,
  e-mail and public IP addresses are removed. Connected desktops include the
  server's report.

- **Updates:** once a day VizGui asks GitHub for the latest release and, if
  it's newer, shows a small "⬆ VizGui x.y" button. **Update and restart**
  updates a git clone (`git pull --ff-only`, only without local changes, and
  rolled back if the new code would not start) or a pipx install, then restarts
  the app and the background service (unless the server is playing). System
  packages get instructions instead. Also "What's new" and "Skip this version".
  Nothing about you is sent; turn it off in Setup → Appearance (desktop) or with
  `"updates": {"check": false}` (headless server, which logs one line per new
  release).

- **Volume keys for every target:** with VLC, Vol +/−/Mute control VLC itself
  (its web interface, or MPRIS for a VLC opened by hand), even with a TV paired.
  With a Cast device and no paired TV, they control the Cast device (any
  Chromecast, Google TV or Cast-enabled TV). The phone hides TV keys that have
  no paired TV to go to instead of showing buttons that do nothing.

- **TV remote keys for Google TV / Android TV, Samsung and LG**, not just Vizio:
  Setup → Playback targets → **Pair TV remote…** asks the TV brand, then pairs
  (a code shown on the TV for Google TV; "Allow" on the TV for Samsung and
  LG). Power, input, arrows, OK, Back/Home/Menu/Exit, Info and volume then
  control that TV from the desktop and phone remotes, and Power wakes a Samsung
  or LG TV from standby (Wake-on-LAN). Samsung and LG need nothing extra; Google
  TV needs the optional `androidtvremote2` package. Pairing details travel with
  the target, so pairing on a connected desktop works for the server.

### Security
- The web server refuses requests from other web sites: posts must be JSON
  from the remote's own page, and requests must name the server by IP address,
  `localhost` or its own host name (`web.allowed_hosts` adds others). A page you
  visit can no longer burn pairing tries or reach the server through DNS
  rebinding.
- Request bodies are limited to 64 KB, so nobody on the network can make the
  server buffer huge (or hang on negative-length) requests.
- Wrong phone PINs and admin codes no longer lock pairing until a restart: after
  five wrong tries each further try waits longer (1 minute, doubling, up to an
  hour), which still makes guessing hopeless.

### Fixed
- **Live remux/transcode on Windows:** go-chromecast now runs the ffmpeg command
  directly instead of through a bash script, so it works without bash, and file
  or folder names with spaces, quotes, `&` or `%` are passed through untouched
  on every OS. Burned-in subtitles no longer depend on the path of the app's
  data folder.
- Wake-on-LAN finds a TV's MAC address from `/proc/net/arp` too, so it works
  where `ip` isn't installed.
- Running the test suite no longer writes to the real log, cache or config.
- A source folder at a filesystem or drive root (`/`, `D:\`) no longer blocks
  the phone remote from browsing into it or casting from it.
- A desktop app opened while the server was down no longer blocks the server
  until it closes: the server waits for the port, and the app hands playback
  over (immediately when idle, otherwise when its Cast playback ends) and keeps
  showing the server's playback.
- When another computer or phone casts to the TV during playback, VizGui now
  saves your place and lets go instead of recording the other video's progress
  into your episode (which could lose your place or mark it watched) and then
  casting your next episode over it when the other video ended.
- When the TV stops a stream well before the end (e.g. "Something went wrong"
  after a resume), VizGui keeps your place and reports it instead of treating
  the episode as finished and auto-playing the next one.
- Transcoded episodes watched to the end are now marked watched: progress is
  saved with the file's real length (from ffprobe) instead of an unknown one.
- The phone remote address and QR use the home-network address instead of a
  VPN tunnel address when a VPN owns the default route.
- After Stop (or when the TV closes the Cast app), the server's status no
  longer keeps reporting the last "PLAYING" position.

### Changed
- **Faster Library for big collections:** the poster grids only draw and fetch
  artwork for the tiles on screen, so searching, sorting and refreshing stay
  instant with thousands of titles (about 1.3 s → 0.03 s with 7,500), a
  connected desktop no longer asks the server for every poster at once, and
  posters are kept at tile size instead of full size.
- Setup's firewall command also opens the next port (8951 by default), the
  server's encrypted port for desktops on other computers.
- The Library's Shows grid always shows each show's episode count; next-up
  episodes appear in Continue watching and on the show page.

## [0.5.0] - 2026-12-09

Headline: a streaming-style **Library** on the desktop and phone, with posters,
per-show progress and next-up episodes. Connected desktops can now manage the
server's playback targets and TMDB key from Setup.

### Added
- Setup in connected mode: the desktop GUI connected to a local headless
  server now opens the full Playback targets and Library tabs (scan, pair
  SmartCast/AirPlay, add VLC, TMDB key) and saves them to the server through
  the same-user local admin socket. The server keeps the selected receiver.
- Streaming-style Library on the desktop and phone: a Continue watching row,
  show and movie poster grids, and show pages with seasons, per-episode
  progress and a next-up episode that skips specials and moves across seasons.
  Shows and episodes are grouped from folder and file names (S01E02, 1x02,
  EP12, Season folders); progress comes from the existing local watch history.
  Posters come from TMDB when a key is entered in Setup → Library (only titles
  are sent), otherwise from folder images or a frame of the video, cached in
  the VizGui cache directory.
- Recent watching retains finished episodes alongside unfinished progress on the
  desktop and phone; selecting a finished item starts it again from the beginning.
- Experimental AirPlay playback prepares bounded H.264 MKV files as temporary
  MP4s and converts the first audio track to stereo AAC when necessary.
- Experimental AirPlay TV discovery, PIN pairing and direct video playback in
  desktop setup and the playback target picker. Receiver confirmation and
  transport capabilities vary; hardware validation remains outstanding.
- Experimental phone video playback for MP4, M4V and MOV files, with an
  AirPlay-capable player and temporary, file-specific media links. Requires
  compatible codecs and a receiver that can reach the VizGui computer.
- Monotonic Cast startup timings for the combined media probe, preparation,
  receiver handoff, caster launch, first owned buffering, compatibility retry,
  and engine-confirmed PLAYING. Logs state that physical first-frame time is
  not observable through Cast status.
- Bounded, private Cast observations scoped to endpoint, actual planned output
  format, delivery route, and sender pipeline. Only a confirmed 1080p retry can
  produce a reversible cross-file preference, and application is opt-in with
  `VIZGUI_DEV_CROSS_FILE_COMPAT=1`; defaults remain unchanged.
- Development-only cross-file matching groups aspect-ratio variants within the
  same output-resolution tier while retaining receiver format, frame-rate,
  delivery, encoder, HDR, and coarse source-video workload distinctions.
- A one-time “try original resolution next time” choice now bypasses a learned
  cross-file preference for that media item on its next available Cast request.
- Cast startup now captures audio/subtitle metadata and one compact
  source-format profile in a single ffprobe call, then builds a separate
  receiver-output profile (for example, HEVC/HDR to H.264/SDR). Preparation
  reuses the probe; incomplete format fields remain unknown.
- Remember a confirmed 1080p compatibility choice per Cast target and media
  file, so later resumes and stream restarts skip the failed 4K attempt.
- Desktop and phone controls can clear the saved 1080p choice for the currently
  playing Cast target and file; active playback continues uninterrupted.
- Desktop and phone can retry eligible, confirmed high-resolution Cast playback
  at 1080p from the start position of the current cast request when the receiver
  reports playing but the picture is unusable, replaying any missed video.
- Compatible, bounded H.264/AAC-LC mono or stereo files are prepared as temporary seekable MP4s
  for direct Cast seeking; other media keeps the existing streaming path.
- The phone remote offers explicit interrupted Cast playback recovery, with
  server-instance and target checks; dismissing the prompt leaves playback idle.
- Recovery choices are shared across desktops and phones, so a dismissal or
  accepted resume closes other clients' prompts and stale choices are rejected.
- The connected server-folder dialog opens wider and includes a non-modal folder
  picker alongside the editable path field; the server still validates the path.
- Connected desktops on the server computer can add local and SMB sources or
  remove sources through a same-user Linux Unix socket without restarting playback.
  Phone tokens cannot administer sources, saved SMB credentials are not returned,
  and stale or externally changed configurations are rejected.
- Playback request IDs and explicit accepted/starting/playing/failed feedback in
  the API, desktop, and phone remote. Playing requires fresh receiver confirmation;
  launch errors persist and confirmation timeouts never retry commands.
- A real-hardware recovery checklist for direct Cast, remux, transcode, and paused
  receivers before v0.5.0.
- Connected desktops offer explicit recovery of known interrupted Cast playback
  after server outages, with persisted checkpoints and stale-request protection
  across multiple clients. Dismissing the non-modal prompt never starts playback.
- A service-file renderer validates Python/module paths for source-checkout and
  installed-package setups without installing or controlling a service.
- Server setup/recovery instructions and isolated restart-recovery tests for
  direct Cast, remux, and transcode, including pause, failure, and shutdown safety.
- Isolated multi-client integration tests for two desktops and the phone API
  sharing one headless playback session, including concurrent commands,
  disconnect/reconnect behavior, and client shutdown safety.

### Fixed
- **Cast selected** plays the episode or movie highlighted in the Library;
  previously it read only the file browser and reported "Select a video file
  first".
- Continue Watching now saves the previous VLC playlist item before adopting a
  newly reported path, so native episode changes keep the correct title and
  last known position. Paused items remain visible in Continue Watching; only
  the actively playing item is hidden.
- HDR (HDR10/PQ and HLG) sources cast through a live transcode are now
  tone-mapped to SDR BT.709 instead of looking washed out. In the 1080p
  compatibility mode the video is scaled before tone mapping, and image
  subtitles are scaled with it. Needs ffmpeg's zscale filter (zimg); without
  it, playback continues untone-mapped and the log says so.
- Cancel a pending Cast launch as soon as Stop is requested, including while
  media preparation or the receiver handoff is still in progress.
- Reject receiver playback confirmation when it can be identified as a
  different Cast sender; require a verified sender for 1080p fallback success.
- Retry an unconfirmed 4K Cast transcode once at 1080p when the same receiver
  stream remains buffering. A guarded early retry follows 8 seconds of
  repeated buffering from the verified sender; uncertain starts retain the
  normal confirmation timeout. Unrelated, paused, and disconnected sessions are
  not retried automatically, and successful compatibility is remembered per
  Cast target and file.
- Live transcodes no longer fail on AMD/Intel machines whose ffmpeg build lists
  NVENC without an NVIDIA GPU. Hardware encoders are now verified with a short
  test encode (NVENC, then VAAPI on each GPU render node) before use, falling
  back to software x264; `VIZGUI_HW_ENCODER=nvenc|vaapi|none` forces a choice.
- Software transcodes of 10-bit sources now output 8-bit H.264 instead of
  High 10, which Cast receivers cannot decode.
- After a Cast network outage, reopen the same still-buffering stream once at
  the receiver's reported position, while preserving paused and changed sessions.
- Freeze the displayed position and show when the Cast receiver is unreachable
  rather than advancing a stale playback clock during network outages.
- Limit desktop reconnect retries to five seconds and show recovery prompts
  without requesting focus, with Not now as the safe default action.
- Show the episode's absolute position after seeking or resuming a live Cast
  stream, instead of resetting the displayed timer to the stream's start.
- Forward and rewind on remuxed or transcoded Cast playback reopen the stream
  at the requested absolute position rather than seeking within a live stream.
- Preserve resumed transcoded playback in history when the receiver reports a
  stream-relative duration, and discard stale duration when launching a file.
- Preserve a known playback position on shutdown even if the receiver has not
  reported the duration yet, so it remains available for interrupted recovery.
- Configuration saves create private, uniquely named temporary files before
  atomically replacing the configuration, protecting SMB credentials during saves.
- Superseded launch callbacks, queued launches after cancellation, and stale
  status responses cannot overwrite the latest playback request result.
- Interrupted recovery checkpoints are retained until playback is confirmed.
- Failed Cast status requests no longer count as confirmed idle playback.
- Failed startup reattachment preserves a checkpoint for explicit manual recovery.
- Direct Cast resumes now include the saved position in the initial load
  request, avoiding a follow-up seek that could fail before media initialization
  and silently start playback at the beginning.
- Connected desktops clear stale browsing/search selections when the server's
  source list changes, including removal of the last source. Late responses
  from the previous source cannot restore obsolete results.
- Resuming an episode in VLC no longer applies its saved timestamp to later
  playlist entries. Queued episodes start at zero, including when reusing a VLC
  instance launched with the old global resume option.
- Disabled the bottom-right Qt resize grip across all shared popup dialogs,
  including after showing them, matching the Appearance window fix.
- Setup, pairing, resume, confirmation, input, and error dialogs now use
  non-modal callbacks to avoid XWayland cursor trapping. Track/chapter menus
  no longer start nested event loops. Cancelling Resume leaves playback alone,
  and closing Setup cancels its pending prompts without applying their results.
- Continue Watching opens non-modally in connected and standalone mode to avoid
  X11/XWayland cursor trapping, matching the Appearance window behavior.
- Connected desktops verify server installation identity and detect process
  restarts from fresh status responses. Updated servers reject commands intended
  for a previous process; a different installation is not trusted automatically.
- Connected desktops retain the last playback display during temporary server
  outages and retry with a delay capped at 30 seconds.
- Remote commands are blocked while disconnected and queued commands are
  discarded after connection changes. Late callbacks from a closed controller
  cannot update a reopened connection; commands are never automatically retried.

## [0.4.1] - 2026-10-29

### Added
- **Desktop appearance preferences** — persistent interface scaling from
  100–200% or system default, with automatic, Wayland, and XWayland backends.
- **Connected-mode Appearance settings** — change local GUI preferences
  without modifying server-owned media settings.
- **Application icon** — new TV/play/casting artwork for Qt windows,
  application menus, and Linux desktop launchers.
- Appearance and dialog regression tests.

### Fixed
- Saved XWayland preferences now take precedence over inherited Qt platform
  lists such as `wayland;xcb`.
- Replaced the modal restart notification with an inline warning.
- Made connected-mode Appearance non-modal to avoid cursor trapping.
- Removed the unwanted Qt resize grip from the Appearance dialog.

### Compatibility
- On some Qt/Wayland setups, application scaling can misplace dropdown
  menus. XWayland is available as a compatibility option.
- Headless server and playback behavior remain unchanged.

## [0.4.0] - 2026-10-29

### Added
- **Safe standalone observer mode** — displays server-owned Chromecast
  playback without taking ownership or interrupting playback when closing.
- Regression tests for observer-mode playback ownership and shutdown safety.
- **Headless server mode** — run VizGui's playback engine without launching
  the desktop GUI, including as a persistent systemd user service.
- **Connected desktop mode** — the full desktop GUI can connect to an existing
  VizGui server and control playback remotely.
- **Server-backed media browsing** — navigate configured media sources through
  the connected GUI, including nested folders, search, and Continue Watching.
- **Startup mode selection** — when a server is detected, choose Connect to
  Server, Run Standalone, or Quit.
- Automated regression tests covering startup modes and safe handling of
  invalid configuration in both desktop and headless-server startup.

### Changed
- **Playback architecture** — extracted a Qt-independent engine shared by
  standalone desktop operation and headless server operation.
- Polished the desktop file browser with themed folder/video icons, uniform
  selection, roomier rows, hover feedback, and single-click folder expansion.
- **Configuration loading** — existing configuration values and unknown fields
  are preserved while missing supported defaults are filled in.

### Fixed
- **Configuration safety** — invalid JSON, unreadable configurations, and
  invalid configuration structures now stop startup without replacing the
  original configuration.
- Desktop startup displays a configuration error dialog instead of silently
  resetting settings.
- Headless-server startup reports configuration errors clearly without a
  Python traceback.

### Compatibility
- Standalone desktop mode remains supported; running a headless server is
  optional.
- Existing configurations do not require a manual migration for this release.
- Multiple independent simultaneous playback sessions are not yet supported.

## [0.3.0] - 2026-10-28

### Added
- **Media search** — a search box in both the desktop browser and the phone
  Browse tab finds videos anywhere under a source, no clicking through folders.
  Words match independently (so "family guy pilot" narrows), and a matching
  folder is returned as one entry you open rather than listing every file inside
  it.

### Fixed
- VLC now applies the chosen audio/subtitle track when reusing an already-open
  VLC, not only on a fresh launch.
- Sidecar-subtitle matching no longer grabs a similarly-named file (e.g.
  `Aliens.srt` was picked up for `Alien.mkv`).
- A failed subtitle conversion no longer leaves a stale subtitle to be burned in.
- **Security:** the phone remote can only cast files inside a configured source;
  a paired device can no longer request arbitrary local paths.
- A corrupted/unreadable `config.json` is backed up (to `config.json.corrupt`)
  instead of being silently overwritten — preserving SMB passwords and phone
  pairings. Only a genuinely missing config starts the first-run wizard.
- The phone status snapshot no longer reads a Qt widget off the HTTP thread.
- Continue-watching now records against the right file when VLC advances to the
  next episode (via the app's Next or VLC's own controls); the app reads the
  current item's path from VLC's playlist instead of only its filename.

## [0.2.0] - 2026-10-27

### Added
- **Continue watching** — resumes where you stopped, per file, locally; a
  header button (desktop) / overlay (phone) lists recent items with progress.
  Resume works across direct cast, remux, live transcode, and VLC.
- **Audio track selection** — pick a track (desktop menu / phone overlay);
  Cast re-maps it through the wrapper, VLC uses `--audio-track`.
- **Subtitles** — embedded and sidecar `.srt`/`.ass`; burned in on Cast (text
  via `-vf subtitles`, image/PGS via `overlay`), native on VLC.
- **Chapters** — jump to a chapter from a menu (desktop) / overlay (phone).
- **Cast-session restore** — reconnect to and reattach an active cast after the
  app restarts (persists the current source; never guesses a transcode episode).
- **Windows and macOS platform backends** (experimental, untested on hardware).
- `install.sh` now supports Debian/Ubuntu (apt) and Fedora (dnf), not just Arch.

### Changed
- Pairing QR uses the pure-Python `qrcode` lib (painted with Qt) instead of the
  `qrencode` binary — one fewer external dependency, works cross-platform.

### Fixed
- **Security:** the phone remote built UI from filenames/device names with
  `innerHTML`; a crafted name could run script in a paired browser. All dynamic
  UI is now built with DOM APIs (no HTML injection).
- Setup → Save no longer drops the phone-remote token/PIN or the auto-next
  setting (which unpaired phones and reset auto-next on reload).
- 10-bit HEVC now transcodes to H.264 for Chromecast (CPU-decode + 8-bit).
- Switching audio/subs on a live cast no longer races the old session
  ("context deadline exceeded"); waits for the receiver to go idle first.
- A paused Cast session going idle no longer triggers false auto-next.

## [0.1.0] - 2026-10-27

First tagged release.

### Added
- Cast local media to a SmartCast TV / Chromecast, or play it in VLC.
- Plays anything on the TV: H.264 mp4 served directly, H.264-in-mkv live-remuxed
  (no re-encode), HEVC live-transcoded to H.264 (hardware-accelerated where
  available, software fallback otherwise).
- On-screen SmartCast remote (power, input, volume rocker, D-pad, menu/back/home,
  media transport) with a custom-painted clickpad.
- Phone web-remote: a persistent now-playing/transport bar over Remote and Browse
  tabs, plus a settings sheet (auto-next, Cast rescan/switch, source picker);
  token-gated and paired by QR scan or PIN (per-device, revocable).
- Media sources: local folders, mounted drives, and on-demand SMB shares (no
  root, no manual mounting).
- Auto-play-next through a folder, with Prev/Next skip.
- Setup wizard (tabbed: Sources / Cast & VLC / Phone Remote) with background
  Cast auto-discovery — a single found TV is added automatically; several are
  listed to pick from.
- Zero-config first run: seeds the user's Videos/Music/Downloads as sources and
  opens the wizard automatically.
- Firewall-aware phone-remote setup: shows the allow command matching the running
  firewall (ufw/firewalld), or says none is needed.
- In-app status bar and startup health check for missing tools; network/IO paths
  time out and report clearly instead of hanging.
- Packaging: `pyproject.toml` (pip-installable, `viz-gui` entry point), an AUR
  `PKGBUILD` (`vizgui-git`), desktop entry, and app icon.
- Continuous integration (GitHub Actions) running the test suite on push/PR.

### Architecture
- Modular package with a platform-abstraction layer (`vizgui/platforms/`) and a
  playback-target contract (`vizgui/playback/`), so new OSes and playback targets
  are additive rather than rewrites.
- Pure-logic test suite (85 tests, no GUI/network/hardware).

[Unreleased]: https://github.com/jm12460/VizGui/compare/v0.10.2...HEAD
[0.10.2]: https://github.com/jm12460/VizGui/compare/v0.10.1...v0.10.2
[0.10.1]: https://github.com/jm12460/VizGui/compare/v0.10.0...v0.10.1
[0.10.0]: https://github.com/jm12460/VizGui/compare/v0.9.0...v0.10.0
[0.9.0]: https://github.com/jm12460/VizGui/compare/v0.8.1...v0.9.0
[0.8.1]: https://github.com/jm12460/VizGui/compare/v0.8.0...v0.8.1
[0.8.0]: https://github.com/jm12460/VizGui/compare/v0.7.0...v0.8.0
[0.7.0]: https://github.com/jm12460/VizGui/compare/v0.6.1...v0.7.0
[0.6.1]: https://github.com/jm12460/VizGui/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/jm12460/VizGui/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/jm12460/VizGui/compare/v0.4.1...v0.5.0
[0.4.1]: https://github.com/jm12460/VizGui/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/jm12460/VizGui/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/jm12460/VizGui/releases/tag/v0.3.0
[0.2.0]: https://github.com/jm12460/VizGui/releases/tag/v0.2.0
[0.1.0]: https://github.com/jm12460/VizGui/releases/tag/v0.1.0
