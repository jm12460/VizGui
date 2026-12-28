# Whose place counts

The same episode can be open in several places: on the TV, paused in the VLC it
was started in, and in "VLC on this PC" on another computer. Each of them knows a
place in it. The one that is saved, and that Continue watching goes to, must be
the newest, not the one that was mentioned last. This is how `vizgui/places.py`
decides; `Engine` and the commands in `engine_phone.py` ask it.

Every start gets a name, its **writer**: `server:<run>:<n>` for what the server
(or an app on its own) plays, `player:<id>:<n>` for another computer's VLC. The
server has an engine for each screen, each with its own writer. Every
file has one **owner**: the writer whose place counts.

Everyone who watches has places of their own (`vizgui/profiles.py`), so all of
this is per person. A writer's name says whose start it was, unless it was the
first person's: `server:<run>:<n>:<who>`. That way it goes along into a paused
VLC, a TV that plays on, the next episode and a restart. A device says who is
picked on it with every request (`X-Viz-Profile`); what a computer's own VLC
reports is for whoever was picked when it was started there.

## A player says: "I'm at 12:40 in this episode"

```mermaid
flowchart TD
    say["A writer reports a place (record)"] --> own{"Does it own the file,<br>or does nobody?"}
    own -- yes --> save["Save it, also when it's further back"]
    own -- no --> on{"Did it play on since<br>its last report?"}
    on -- "no: still paused there" --> drop["Leave the saved place alone"]
    on -- yes --> far{"Is it further than<br>the saved place?"}
    far -- no --> drop
    far -- yes --> take["It becomes the owner"] --> save
```

## Who becomes the owner

```mermaid
flowchart LR
    start["Starts the file<br>(new_turn, claim)"] --> owner(("owner"))
    skip["Skips or jumps in it by hand<br>(moved_by_hand)"] --> owner
    further["Plays on past the saved place<br>(record)"] --> owner
```

## Going on after a pause or a stop

A player that was left paused may be behind: the episode was watched further on
another screen in the meantime.

```mermaid
flowchart TD
    play["Play is pressed on a player<br>left at 5:00"] --> mine{"Does it still own the file?"}
    mine -- yes --> here["Goes on at 5:00"]
    mine -- no --> fin{"Watched to its end<br>somewhere else?"}
    fin -- no --> there["Goes on at the newest place<br>(go_on_from, moved_on)"]
    fin -- "yes, and it was stopped" --> zero["Starts again from 0:00"]
    fin -- "yes, and it was only paused" --> here
```

## What is kept

`playback_state.json`, beside the history, holds the owners, the last place each
writer told, which file each computer started last, the screen that was picked
last, what VLC was stopped at, and for each screen its writer and for whom
something was last started there. A server that restarts reads it back, since a
paused player doesn't notice the restart. A connected app that only watches the server keeps
its own in memory. Clearing the watch history, or taking a file out of it, clears
its traces here too.
