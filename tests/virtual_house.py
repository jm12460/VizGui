"""A simulated house: two TVs, a server with its own VLC, two computers with
theirs and a phone, all on one simulated clock.

What's real: the Engine, watch history, RemoteController, RemoteBackend,
LocalPlayer ("VLC on this PC"), and the banners and play buttons of the
window. What's simulated: the TVs, the VLCs, the network and the people.

Nothing here answers at once, because nothing in a real house does. The
server has one worker for its devices, which does one job at a time, in
order; a window's commands each travel on their own. TVs take as long to
start as the one they were measured on (see STARTS).

The simulated devices know what they really play and where. The rules
compare that with what VizGui saved, showed and did. A person's actions are
plain tuples, so a run that breaks a rule can be repeated and shortened.
"""
import collections
import dataclasses
import heapq
import inspect
import itertools
import json
import os
import random
import time as real_time
from types import SimpleNamespace

from PySide6.QtCore import QObject
from pytest import MonkeyPatch

from vizgui import access, engine as E, history, remote_controller
from vizgui.paths import log as app_log
from vizgui.screens import Screens, ScreenEngine
from vizgui.server_client import ServerConnectionError
from vizgui.playback.base import PlaybackTarget
from vizgui.playback import targets as targets_module
from vizgui.playback.targets import LAUNCH_FAILED, PATIENCE_S, CastTarget, VlcTarget
from vizgui.qmlbridge import backend as backend_module, localplay
from vizgui.qmlbridge.localplay import LocalPlayer
from vizgui.qmlbridge.notices import NoticesModel
from vizgui.qmlbridge.playback import PlaybackModel
from vizgui.qmlbridge.watching import InUseModel
from house_rules import Rules
from engine_parts import patch_engine

# Seconds from launching the stream to the TV playing: 107 starts on a real
# Vizio TV, at each tenth. VizGui looked only after 5 s and then every 3 s, so
# a TV may have been up to about 3 s quicker than it says here (start_delay).
STARTS = (5.6, 6.3, 6.4, 6.5, 6.6, 6.7, 6.8, 7.0, 7.3, 10.1, 15.2)
UNREACHABLE_S = 3.0        # go-chromecast gives up on a TV that's gone after this (measured: 3.007)
KEYFRAMES_S = 10           # a repackaged video begins at one of these, not in between
TV_BUFFER_S = 20           # what a TV plays on with when its stream is cut off
ELSEWHERE = "/not/ours/holiday.mp4"
SHOWS = {"Show A": (1310, 1295, 1320, 1302), "Clips": (240, 95, 260, 310)}


class Clock:
    def __init__(self, now=100_000.0):
        self.now, self._due, self._n = now, [], itertools.count()

    def at(self, delay, fn):
        heapq.heappush(self._due, (self.now + max(0.0, delay), next(self._n), fn))

    def run(self, seconds):
        until = self.now + seconds
        while self._due and self._due[0][0] <= until:
            self.now, _, fn = heapq.heappop(self._due)
            fn()
        self.now = max(self.now, until)

    def until(self, ready):
        """Wait in the middle of something, as a call that blocks does."""
        while not ready():
            self.now, _, fn = heapq.heappop(self._due)
            fn()


class Timer:
    """Stands in for a QTimer."""
    def __init__(self, clock, seconds, fn):
        self._clock, self._s, self._fn, self._on, self._turn = clock, seconds, fn, False, 0

    def start(self):
        self._on = True
        self._turn += 1
        turn = self._turn
        self._clock.at(self._s, lambda: self._fire(turn))

    def _fire(self, turn):
        if self._on and turn == self._turn:
            self.start()
            self._fn()

    def stop(self):
        self._on = False

    def isActive(self):                       # noqa: N802 - Qt's name
        return self._on

    def interval(self):
        return int(self._s * 1000)

    def setInterval(self, ms):                # noqa: N802 - Qt's name
        self._s = ms / 1000


def work(house, fn, delay, done):
    """Run ``fn`` as a worker would. A device call that takes time is a
    generator: it yields how long, and returns its result."""
    def step(gen, wrap):
        try:
            wait = next(gen)
        except StopIteration as stop:
            return finish(wrap(stop.value))
        house.clock.at(wait, lambda: step(gen, wrap))

    def finish(result):
        house.clock.at(delay, lambda: done(result))
    try:
        result = fn()
    except ServerConnectionError as exc:      # offline
        return finish({"error": str(exc)})
    except Exception as exc:                  # noqa: BLE001 - as the real runners do
        house.rules.broken("crash", f"{type(exc).__name__}: {exc}")
        return finish({"error": str(exc)})
    if inspect.isgenerator(result):
        return step(result, lambda value: value)
    if isinstance(result, tuple) and result and inspect.isgenerator(result[-1]):
        return step(result[-1], lambda value: (*result[:-1], value))
    finish(result)


class Worker:
    """The server's one worker thread: jobs in order, one at a time. The
    desktop app has ``threads`` of them, so it asks the TV what it plays while
    a start is still under way."""
    def __init__(self, house, threads=1):
        self._house, self._jobs, self._busy, self.stopped = house, collections.deque(), 0, False
        self._threads = threads

    def run(self, fn, on_done=None):
        self._jobs.append((fn, on_done, self._house.clock.now))
        self._house.clock.at(0, self._next)

    def _next(self):
        if self._busy >= self._threads or not self._jobs or self.stopped:
            return
        self._busy += 1
        fn, on_done, asked = self._jobs.popleft()
        self._house.slowest = max(self._house.slowest, self._house.clock.now - asked)

        def done(result):
            self._busy -= 1
            if not self.stopped and on_done is not None:
                on_done(result)
            self._next()
        work(self._house, fn, self._house.draw("device", 0.005, 0.01), done)


class Player:
    """What a screen plays, and where it really is."""
    def __init__(self, house, name):
        self.house, self.name = house, name
        self.path, self.state, self._pos, self._at, self._turn = None, "", 0.0, 0.0, 0
        self.last = None                      # (path, pos, how, when) of what ended last
        self.since = 0.0                      # playing on undisturbed since

    @property
    def pos(self):
        moving = self.house.clock.now - self._at if self.state == "PLAYING" else 0
        return min(self._pos + moving, self.length)

    @property
    def length(self):
        return self.house.lengths.get(self.path, 0)

    def set(self, state, pos=None):
        pos = self.pos if pos is None else max(0.0, min(pos, self.length))
        self._pos, self._at, self.state = pos, self.house.clock.now, state
        self._turn += 1
        self.since = self.house.clock.now
        if state == "PLAYING":
            turn = self._turn
            self.house.clock.at(self.length - pos, lambda: turn == self._turn and self.ended())
        self.house.log(f"{self.name}: {state} {self.house.label(self.path)} at {pos:.0f}")

    def finish(self, how):
        """The item is over: "end", "stop", "replaced", "lost"..."""
        if self.path:
            self.last = (self.path, self.pos, how, self.house.clock.now)
            self.house.log(f"{self.name}: {how} of {self.house.label(self.path)} at {self.pos:.0f}")
        self.path, self.state, self._pos = None, "", 0.0
        self._turn += 1

    def ended(self):
        path = self.path
        self.finish("end")
        self.house.rules.ended(self, path)


class Tv(Player):
    """A Chromecast-like TV. ``caster`` is the go-chromecast that feeds it."""
    def __init__(self, house, name, addr):
        super().__init__(house, name)
        self.addr, self.caster, self.content, self.base, self.live = addr, None, None, 0, False
        self.reachable, self.foreign, self._cut = True, False, None
        self._opened = -1e9
        self.stuck_after = None              # got stuck: what was last before that

    def open(self, caster, path, live, resume, delay):
        """The stream arrives: idle, then buffering, then playing."""
        self.finish("replaced")
        self.caster, self.live, self.foreign, self.stuck_after = caster, live, False, None
        self.content = f"http://192.0.2.9:{30000 + caster.pid}/?media_file={os.path.basename(path)}"
        turn = self._turn
        soon, self._opened = self.house.clock.now - self._opened < 60, self.house.clock.now
        stuck = soon and self.house.chance("stuck", self.house.stuck)

        def buffer():
            if turn == self._turn and caster.alive:
                begins = resume // KEYFRAMES_S * KEYFRAMES_S if live else resume
                self.path, self.base = path, begins if live else 0
                self.set("BUFFERING", begins)
                again = self._turn
                if stuck:
                    self.stuck_after = (self.last,)
                    return self.house.disturb(f"{self.name}: gets stuck starting it")
                self.house.clock.at(delay * 0.25, lambda: again == self._turn and play())

        def play():
            if not self.reachable:           # nothing more comes in
                again = self._turn
                return self.house.clock.at(1, lambda: again == self._turn and play())
            self.set("PLAYING")
            self.house.started(self, path, resume)
        self.house.clock.at(delay * 0.75, buffer)

    def finish(self, how):
        super().finish(how)
        if self.stuck_after:                 # it never played, so that still is what was last
            self.last, self.stuck_after = self.stuck_after[0], None
        caster, self.caster, self.content = self.caster, None, None
        self.foreign = False
        if caster is not None and how != "replaced":     # it notices, and quits, a moment later
            self.house.clock.at(self.house.draw("quit", 0.2, 1.5), caster.terminate)

    def feed_gone(self, caster):
        """The program feeding this TV ended: it plays what it has buffered."""
        if self.caster is caster and self.path and not self.foreign:
            self.house.clock.at(TV_BUFFER_S, lambda: self.caster is caster and self.finish("lost"))

    def paused(self):
        """A TV drops something left paused, after a while."""
        self.set("PAUSED")
        turn = self._turn
        self.house.clock.at(self.house.draw("drop", 400, 1500),
                            lambda: turn == self._turn and self.finish("dropped while paused"))

    def toggle(self):
        if self.state == "PLAYING":
            self.paused()
        elif self.state == "PAUSED":
            self.set("PLAYING")

    def go_to(self, pos):
        if self.path and self.state in ("PLAYING", "PAUSED"):
            self.set(self.state, pos)

    def unreachable(self, seconds):
        """The TV drops off the network. A short gap is played through; after
        a longer one it buffers for a while before it plays on."""
        self.reachable = False
        self.house.disturb(f"{self.name}: off the network for {seconds:.0f}s")

        def dry():
            if self.state == "PLAYING":
                self.set("BUFFERING")

        def back():
            self.reachable = True
            self.house.disturb(f"{self.name}: back on the network")
            if self.state == "BUFFERING" and self.path and not self.stuck_after:
                again = self._turn
                self.house.clock.at(self.house.draw("refill", 1, 25),
                                    lambda: again == self._turn and self.set("PLAYING"))
        if seconds > TV_BUFFER_S:
            self.house.clock.at(TV_BUFFER_S, dry)
        self.house.clock.at(seconds, back)


class Caster:
    """A go-chromecast process."""
    pids = itertools.count(1)

    def __init__(self, tv):
        self.tv, self.pid, self.alive = tv, next(self.pids), True

    def poll(self):
        return None if self.alive else 0

    def terminate(self):
        if self.alive:
            self.alive = False
            self.tv.feed_gone(self)


class SimCast(PlaybackTarget):
    """CastTarget's side of it: the same steps, in the same order, each time
    asking the address that's configured by then."""
    name = "Cast"
    capabilities = CastTarget.capabilities
    supports_compatibility_learning = True         # it's told what the file is, in one go

    def __init__(self, house):
        self._house, self.handle, self.live, self.began_at = house, None, False, None
        self.start_patience, self._caster_launched_at = PATIENCE_S, None

    device = {}                          # the TV: Engine.use_tv
    tv = property(lambda self: self._house.tvs[self.device["addr"]])

    def available(self):
        return True, ""

    def shutdown(self):
        handle, self.handle = self.handle, None
        if handle is not None:
            handle.terminate()

    def start_guarded(self, path, items, auto_next, resume=0, audio=None, sub=None, *, current,
                      rest=0, **_):
        house, self._caster_launched_at = self._house, None
        if not current():
            return {"error": "Playback request superseded"}
        self.live = house.is_converted(path)
        self.began_at = int(resume) // KEYFRAMES_S * KEYFRAMES_S if self.live and resume else None
        self.shutdown()
        yield from self._ask("stop")
        yield house.draw("idle", 0.45, 0.9) + rest
        if not current():
            return {"error": "Playback request superseded"}
        tv = self.tv
        if not tv.reachable or house.chance("bad start", house.bad_starts):
            house.disturb(f"{tv.name}: the start of {house.label(path)} fails")
            house.rules.failed(tv)
            yield UNREACHABLE_S
            return LAUNCH_FAILED
        self.handle = handle = Caster(tv)
        house.log(f"{tv.name}: launching {house.label(path)} at {resume}")
        self._caster_launched_at = house.clock.now
        tv.open(handle, path, self.live, int(resume), house.start_delay())
        for _ in range(20):
            yield 0.25
            if not current():
                return {"error": "Playback request superseded", "handle": handle}
            if not handle.alive or tv.state == "PLAYING":
                break
        return "playing" if handle.alive else LAUNCH_FAILED

    def _ask(self, what, *args, tv=None):
        tv = tv or self.tv
        if not tv.reachable:
            yield UNREACHABLE_S
            return False, "i/o timeout"
        yield self._house.draw("gc", 0.05, 0.4)
        if what == "stop":
            tv.finish("stop")
        elif what == "pause":
            tv.toggle()
        elif tv.live:
            pass                             # a live stream can't seek
        elif what == "seek":
            tv.go_to(tv.pos + args[0])
        elif what == "seek_to":
            tv.go_to(args[0])
        return True, ""

    def stop(self):
        self.shutdown()
        return self._ask("stop")

    def end_start(self, device, handle=None):
        if handle is not None and self.handle is handle:
            self.shutdown()
        elif handle is not None:
            handle.terminate()
        return self._ask("stop", tv=self._house.tvs[device["addr"]])

    def pause(self):
        return self._ask("pause")

    def seek(self, secs):
        return self._ask("seek", secs)

    def seek_to(self, secs):
        return self._ask("seek_to", secs)

    def needs_advance_on_end(self):
        return True

    def sender_matches_content(self, content_id):
        handle = self.handle
        if handle is None or not handle.alive:
            return None
        if self._house.on_windows and "192.0.2.9:" in (content_id or ""):
            return None                        # which program it comes from can't be looked up
        return f":{30000 + handle.pid}/" in (content_id or "")

    def not_ours(self, content_id):
        if "192.0.2.9:" not in content_id:
            return True
        ours = self.sender_matches_content(content_id)
        return None if ours is None else not ours

    def lost_to(self, content_id):
        return self.handle is not None and not self.handle.alive and "192.0.2.9:" not in content_id

    def owns_buffering_content(self, content_id):
        return self.sender_matches_content(content_id) is True

    def _status(self, tv):
        file = "pipe_output" if tv.live and not tv.foreign else os.path.basename(tv.path)
        return {"state": tv.state, "pos": int(tv.pos - tv.base), "file": file, "idle": False,
                "dur": int(min(tv.pos + TV_BUFFER_S, tv.length) - tv.base) if file == "pipe_output"
                else tv.length, "content_id": tv.content}      # a stream: what has arrived

    def status(self):
        tv = self.tv
        if not tv.reachable:
            yield UNREACHABLE_S
            return {"idle": True, "busy": True, "error": "i/o timeout"}
        yield self._house.draw("gc", 0.05, 0.4)
        if not tv.path:
            return {"idle": True, "busy": bool(self.handle and self.handle.alive
                                               and self.handle.tv is tv)}
        st = self._status(tv)
        return dict(st, live=self.live or st["file"] == "pipe_output")

    def stop_left(self, device, content_id=None, handle=None):
        tv = self._house.tvs[device["addr"]]
        if not tv.reachable:
            yield UNREACHABLE_S
            return {"stopped": False, "error": "i/o timeout"}
        yield self._house.draw("gc", 0.05, 0.4)
        if not tv.path or (content_id and tv.content != content_id):
            return {"stopped": False}
        st = self._status(tv)
        if handle is not None and self.handle is handle:
            self.shutdown()
        tv.finish("stop")
        return {"stopped": True, "pos": st["pos"], "live": st["file"] == "pipe_output"}


class Vlc(Player):
    """A VLC, and VlcTarget's side of it. It opens an item, says 0:00 for a
    moment, and only then is where it was asked to start."""
    capabilities = VlcTarget.capabilities

    def __init__(self, house, name):
        super().__init__(house, name)
        self.closed, self._items, self._index, self._first, self._ready = True, [], 0, 0, 0.0
        self._url = {}

    def available(self):
        return True, ""

    def start(self, path, items, auto_next, resume=0, audio=None, sub=None):
        yield self.house.draw("vlc", 0.6, 3.0) if self.closed else 0.05
        self.closed = False
        self.finish("replaced")
        self._items, self._index, self._first = [self._file(i) for i in items], 0, int(resume or 0)
        self._play()
        return "playing"

    def _file(self, url):
        path = url.replace("http://127.0.0.1:5555", "")
        self._url[path] = url
        return path

    def _play(self):
        self.path = self._items[self._index]
        first = self._first if self._index == 0 else 0
        self._ready = self.house.clock.now + self.house.draw("open", 0.1, 3.0)
        self.set("PLAYING", first)
        self.house.started(self, self.path, first)

    def ended(self):
        super().ended()
        if self._index + 1 < len(self._items):
            self._index += 1
            self._play()

    def status(self):
        if self.closed:
            return {"idle": True, "busy": False, "closed": True}
        if not self.path:
            return {"idle": True, "busy": False}
        opening = self.house.clock.now < self._ready
        return {"idle": False, "state": self.state, "pos": 0 if opening else int(self.pos),
                "dur": 0 if opening else self.length, "live": False,
                "path": self._url.get(self.path, self.path), "file": os.path.basename(self.path)}

    def pause(self):
        if self.path:
            self.set("PAUSED" if self.state == "PLAYING" else "PLAYING")
        elif self._items and not self.closed:            # VLC plays its item again
            self._play()

    def pause_only(self):
        if self.path:
            self.set("PAUSED")

    def seek(self, secs):
        self.seek_to(self.pos + secs)

    def seek_to(self, secs):
        if self.path:
            self.set(self.state, secs)

    def stop(self):
        self.finish("stop")
        return True, ""

    def close(self):
        self.finish("closed")
        self.closed, self._items = True, []

    def shutdown(self):
        pass

    def volume(self, action):
        return {"volume": 1.0, "muted": False}

    def native_skip(self):
        return True

    def skip(self, direction):
        return True, ""

    def needs_advance_on_end(self):
        return False


class Server:
    """The headless server: an engine and a worker for each screen, and its
    polling. The desktop app on Windows has one engine that goes from screen
    to screen, and several threads."""
    count = itertools.count(1)

    def __init__(self, house):
        self.house, self.id, self.workers = house, next(self.count), []
        self.stopped, self.screens = False, None
        if house.on_windows:
            self._app = self._new_engine(E.Engine, threads=4)
            self._app.start_on([0, 1, 2])
        else:
            self.screens = Screens(lambda screens: self._new_engine(ScreenEngine, screens),
                                   clock=lambda: house.clock.now)
            self.screens.start([0, 1, 2])
        house.clock.at(1, self._tick)
        house.clock.at(0, self._poll)

    def _new_engine(self, kind, *args, threads=1):
        self.workers.append(Worker(self.house, threads))
        e = kind(*args, run_async=self.workers[-1].run)
        e.targets = {"cast": SimCast(self.house), "vlc": self.house.server_vlc}
        e.headless = True
        return e

    @property
    def engine(self):
        return self.of()

    def of(self, who=history.FIRST):
        """The engine of the screen that ``who`` has picked."""
        return self._app if self.screens is None else self.screens.of(who)

    def _tick(self):
        if not self.stopped:
            (self.screens or self._app).tick()
            self.house.clock.at(1, self._tick)

    def _poll(self):
        if not self.stopped:
            if self.screens is None:
                self._app.poll_cast(routine=True)
            else:
                self.screens.poll()
            self.house.clock.at(3, self._poll)

    def stop(self):
        (self.screens or self._app).shutdown()
        self.stopped = True
        for worker in self.workers:
            worker.stopped = True

    @property
    def screen(self):
        """What the engine's target really is."""
        target = E.config.CFG["targets"][self.engine.target_index]
        return self.house.server_vlc if target["type"] == "vlc" else self.house.tvs[target["addr"]]


class Client:
    """A device's connection to the server, as ServerClient gives it."""
    local = False

    def __init__(self, house):
        self._house, self.online, self.profile = house, True, None

    def _server(self):
        return self._house.server if self.online else None

    @property
    def _who(self):
        return E.profiles.resolve(self.profile)

    def connection_status(self):
        server = self._server()
        if server is None:
            return {"error": "Cannot communicate with VizGui"}
        status = access.shown(server.of(self._who).web_status(self._who), self._who,
                              {"who": "", "sure": True})
        self._house.rules.heard(self._who, status)
        return dict(json.loads(json.dumps(status)), server={
            "ok": True, "id": "house", "instance_id": str(server.id), "name": "nas"})

    def command_for_server(self, server, kind, **payload):
        now = self._server()
        if now is not None and server["instance_id"] != str(now.id):
            return {"ok": False, "error": "Server connection changed"}
        return self.command(kind, **payload)

    def command(self, kind, **payload):
        server = self._server()
        if server is None:
            raise ServerConnectionError("Cannot communicate with VizGui")
        payload = json.loads(json.dumps(payload))
        who = payload.get("who") or self.profile      # as webremote does it
        if who:
            payload["who"] = E.profiles.resolve(who)
        payload.update(sure=True, locked=False)
        answer = server.of(payload.get("who") or history.FIRST).web_do(kind, payload)
        return answer if isinstance(answer, dict) else {"ok": True}

    def take(self, path, index, screen=""):
        server, answer = self._server(), []
        if server is None:
            return {"error": "Cannot communicate with VizGui"}
        gone = self._house.clock.now + 12
        server.of(self._who).take_left(server.of(self._who).named(
            {"path": path, "index": index, "screen": screen, "who": self._who})[0], answer.append)
        self._house.clock.until(lambda: answer or self._house.clock.now >= gone)
        return answer[0] if answer else {"ok": True}

    def history(self):                         # as webremote gives it
        server = self._server()
        if server is None:
            return {"error": "offline"}
        items = server.of(self._who).web_history(self._who)
        return {"ok": True, "items": [i for i in items if not i.get("playing")],
                "playing": next((i for i in items if i.get("playing")), None)}

    def request_media(self, path):
        return {"error": "offline"} if self._server() is None else {"ok": True, "url": path}


class Relay:
    def add(self, path):
        return "http://127.0.0.1:5555" + path

    def stop(self):
        pass


class Computer:
    """A window connected to the server, with its own VLC."""
    def __init__(self, house, name, own_vlc=True):
        self.house, self.name = house, name
        self.client = Client(house)
        self.vlc = Vlc(house, f"{name}'s VLC") if own_vlc else None
        self.link = remote_controller.RemoteController(self.client)
        self.link.timer = Timer(house.clock, 2.0, self.link.refresh)
        self.local = None
        if own_vlc:
            self.local = LocalPlayer(self.client, run=house.send, vlc=self.vlc, relay=Relay(),
                                     clock=lambda: house.clock.now)
            self.local._timer = Timer(house.clock, 2.0, self.local.poll)
            self.local._again = Timer(house.clock, 15.0, self.local._send_again)
        self.backend = backend_module.RemoteBackend(self.link, local=self.local,
                                                    clock=lambda: house.clock.now)
        self.window = PlaybackModel(self.backend, clock=lambda: house.clock.now)
        self.window.resumeOffer.connect(lambda path, pos, _: self.window.play(path, pos))
        self.notices = NoticesModel(self.backend, self.window, run=lambda fn, done=None: None,
                                    updates=SimpleNamespace(), appearance=SimpleNamespace())
        self.in_use = InUseModel(self.backend)
        self.backend.refused.connect(lambda result: self.house.rules.refused(self, result))
        self.backend.start()

    @property
    def person(self):
        """Who's picked on it."""
        return self.client.profile or history.FIRST

    @property
    def status(self):
        return self.backend.status or {}

    @property
    def target(self):
        return self.status.get("target_index", -1)

    @property
    def on_own_vlc(self):
        return self.vlc is not None and self.backend._local_on

    @property
    def screen(self):
        """The screen this window says it's controlling."""
        targets = E.config.CFG["targets"]
        if self.on_own_vlc:
            return self.vlc
        if not 0 <= self.target < len(targets):
            return None
        target = targets[self.target]
        return self.house.server_vlc if target["type"] == "vlc" else self.house.tvs[target["addr"]]

    @property
    def offer(self):
        return self.notices._handoff


class House(QObject):
    """Everything together. ``do(action)`` is one thing a person does.
    ``on_windows``: the desktop app on Windows has the TVs, not a server.
    ``people``: how many live there; the second one sits at the Desk PC.
    ``private``: the VLC on the server is only for the first one."""
    def __init__(self, folder, seed=0, auto_next=True, bad_starts=0.02, on_windows=False,
                 stuck=0.1, people=1, private=False):
        super().__init__()
        self.on_windows, self.people = on_windows, [history.FIRST, "b0b"][:people]
        self.clock, self.seed, self.bad_starts = Clock(), seed, bad_starts
        self.private = private
        self.stuck = stuck               # share of casts soon after another that never start
        self._draws = collections.Counter()
        self.trace, self.broken, self.slowest = [], [], 0.0
        self.acted = self.disturbed = -1e9      # when, and how often altogether
        self.happened = 0
        self.lengths, self.order = {}, []
        for show, lengths in SHOWS.items():
            files = []
            for n, length in enumerate(lengths, 1):
                file = folder / show / f"S01E0{n}.{'mkv' if n % 2 else 'mp4'}"
                file.parent.mkdir(exist_ok=True)
                file.write_bytes(b"x")
                self.lengths[str(file)] = length
                files.append(str(file))
            self.order.append(files)
        self.files = [f for files in self.order for f in files]
        self.lengths[ELSEWHERE] = 3000
        self._patches = MonkeyPatch()
        self._patch(self._patches, folder, auto_next)
        self.tvs = {a: Tv(self, n, a) for n, a in (("Den TV", "192.0.2.1"), ("Bedroom TV", "192.0.2.2"))}
        self.server_vlc = Vlc(self, "Server VLC")
        self.server_vlc.capabilities = dataclasses.replace(     # "Play VLC on the server computer" is on
            VlcTarget.capabilities, server_owned_session=True)
        self.rules = Rules(self)
        self.server = Server(self)
        self.computers = [Computer(self, "Laptop"), Computer(self, "Desk PC"),
                          Computer(self, "Phone", own_vlc=False)]
        if len(self.people) > 1:               # each computer has asked who's there
            for c, who in zip(self.computers, (history.FIRST, self.people[-1], history.FIRST)):
                c.client.profile = who
        self.clock.run(5)

    def _patch(self, monkeypatch, folder, auto_next):
        clock = self.clock
        fake = SimpleNamespace(monotonic=lambda: clock.now, time=lambda: 1.7e9 + clock.now,
                               strftime=real_time.strftime)
        patch_engine(monkeypatch, "time", fake)
        monkeypatch.setattr(history, "time", fake)
        monkeypatch.setattr(targets_module, "time", SimpleNamespace(
            monotonic=lambda: clock.now, sleep=lambda seconds: None))
        for name, file in (("CONFIG_DIR", ""), ("HISTORY_PATH", "history.json"),
                           ("CURRENT_PATH", "current.json")):
            monkeypatch.setattr(history, name, str(folder / file))

        def write_json(path, data):            # without waiting for a real disk
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f)
        monkeypatch.setattr(history, "write_json", write_json)
        # (Also outside pytest, where conftest.py doesn't keep the real settings safe.)
        monkeypatch.setattr(E.config, "CONFIG_DIR", str(folder))
        monkeypatch.setattr(E.config, "CONFIG_PATH", str(folder / "config.json"))
        real_record = history.record

        def record(path, pos, dur, title="", now=None, who=history.FIRST):
            before = history.load(who).get(path)
            real_record(path, pos, dur, title, now, who)
            self.rules.saved(path, before, history.load(who).get(path), who)
        monkeypatch.setattr(history, "record", record)
        monkeypatch.setattr(E.config, "CFG", {"auto_next": auto_next, "targets": [
            {"type": "cast", "name": "Den TV", "addr": "192.0.2.1"},
            {"type": "cast", "name": "Bedroom TV", "addr": "192.0.2.2"},
            {"type": "vlc", "name": "VLC (server)", **({} if self.private else {"people": "everyone"})}],
            "profiles": [{"id": who, "name": who} for who in self.people]})

        patch_engine(monkeypatch, "web_path_ok", lambda path: path in self.files)
        monkeypatch.setattr(E.cast_compatibility, "remembered", lambda key: False)
        monkeypatch.setattr(E.cast_compatibility, "consume_original_retry", lambda key: False)
        monkeypatch.setattr(E.cast_compatibility, "record_observation", lambda *a, **k: False)
        monkeypatch.setattr(E.cast_compatibility, "cross_file_learning_enabled", lambda: False)

        def probe(path):
            length = self.lengths.get(path, 0)
            return {"audio": [], "subs": [], "duration": length, "chapters": [
                {"start": length * n // 6, "title": f"Part {n + 1}"} for n in range(6)]}
        monkeypatch.setattr(E.probe, "probe", probe)
        monkeypatch.setattr(E.probe, "probe_with_profile", lambda path: {
            "tracks": probe(path), "profile": None, "plot": "", "elapsed": 0.05})
        monkeypatch.setattr(E.media, "folder_queue", lambda path: self.following(path, 50))
        monkeypatch.setattr(E.media, "next_file", self.next_file)
        monkeypatch.setattr(E.media, "prev_file", self.prev_file)
        monkeypatch.setattr(remote_controller, "run_async", self.send)
        monkeypatch.setattr(remote_controller, "time", fake)
        monkeypatch.setattr(backend_module, "run_async", self.send)
        monkeypatch.setattr(localplay, "offered", lambda client: False)    # a phone has no VLC

    # ── what the parts need ────────────────────────────────────────────────

    def draw(self, what, low, high):
        """The next random number for ``what``. Each kind has its own row of
        them, so leaving out one action hardly changes the rest."""
        self._draws[what] += 1
        return random.Random(f"{self.seed}/{what}/{self._draws[what]}").uniform(low, high)

    def chance(self, what, share):
        return self.draw(what, 0, 1) < share

    def start_delay(self):
        at = self.draw("start", 0, len(STARTS) - 1.001)
        seen = STARTS[int(at)] + (STARTS[int(at) + 1] - STARTS[int(at)]) * (at % 1)
        return max(2.5, seen - self.draw("start seen late", 0, 3))

    def is_converted(self, path):
        return path.endswith(".mkv")           # goes out as a live stream

    def following(self, path, count):
        files = next(f for f in self.order if path in f)
        i = files.index(path)
        return files[i:i + count]

    def next_file(self, path):
        return (self.following(path, 2) + [None])[1]

    def prev_file(self, path):
        files = next(f for f in self.order if path in f)
        i = files.index(path)
        return files[i - 1] if i else None

    def send(self, fn, on_done=None):
        """A window's own work: over the network to the server and back."""
        slow = self.chance("slow network", 0.03)
        there = self.draw("net", 0.3, 1.5) if slow else self.draw("net", 0.005, 0.06)
        back = self.draw("net", 0.005, 0.06)
        self.clock.at(there, lambda: work(self, fn, back,
                                          lambda result: on_done(result) if on_done else None))

    def label(self, path):
        if path not in self.files:
            return "someone else's video" if path else "nothing"
        show = next(i for i, files in enumerate(self.order) if path in files)
        return f"{'AC'[show]}{self.order[show].index(path) + 1}"

    def log(self, text):
        self.trace.append(f"{self.clock.now - 100_000:8.1f}  {text}")

    def disturb(self, text):
        """Something no one pressed: what was expected may not happen now."""
        self.disturbed = self.clock.now
        self.happened += 1
        self.log("~ " + text)

    def started(self, screen, path, pos):
        self.log(f"{screen.name}: PLAYS {self.label(path)} from {pos:.0f}")
        self.rules.started(screen, path, pos)

    def saved(self, path):
        return history.load().get(path) or {}

    @property
    def screens(self):
        return [*self.tvs.values(), self.server_vlc, *(c.vlc for c in self.computers if c.vlc)]

    # ── what people do ─────────────────────────────────────────────────────

    def do(self, action):
        """Apply (name, *args). One that isn't possible right now is skipped."""
        name, *args = action
        if getattr(self, "do_" + name)(*args) is False:
            return False
        if name != "wait":
            self.clock.run(0.3)                # nobody is quicker than that
        return True

    def _say(self, text):
        self.rules._previous = self.acted
        self.acted = self.clock.now
        self.happened += 1
        self.log(f"> {text}")

    def do_wait(self, seconds):
        left = seconds
        while left > 0:
            self.clock.run(min(1.0, left))
            left -= 1.0
            self.rules.watch()
            if self.broken:
                return

    def do_pick(self, who, target):
        c = self.computers[who]
        if target == c.target or (target == 3 and c.vlc is None) or not c.link.connected:
            return False
        if self.private and target == 2 and c.person != history.FIRST:    # not in the window's list:
            if self.server is None:
                return False
            answer = c.client.command("target", index=2)                  # asked for all the same
            self.log(f"> {c.name} asks for screen 2, {c.person} doesn't get to it")
            return answer.get("ok") is True and self.rules.broken("private", "it was picked")
        self._say(f"{c.name} picks screen {target}")
        self.rules.picked(c, target)
        c.window.selectTarget(target)

    def do_person(self, who):
        """Someone else sits down at this computer, or takes the phone."""
        c = self.computers[who]
        if len(self.people) < 2:
            return False
        self.clock.run(2)                      # (what was pressed before has been sent by then)
        c.client.profile = next(p for p in self.people if p != c.person)
        for one in (c.notices.someone_else, c.in_use.leave, c.link.refresh):     # as app.py does it
            one()
        self._say(f"{c.name} is {c.person}'s now")

    def do_play(self, who, episode, over=False):
        c, path = self.computers[who], self.files[episode]
        if not c.link.connected or c.screen is None:
            return False
        self._say(f"{c.name} plays {self.label(path)}{' from the start' if over else ''}")
        self.rules.asked_play(c, path, over)
        c.window.play(path, 0) if over else c.window.requestPlay(path)

    def do_button(self, who, button):
        c = self.computers[who]
        w = c.window
        works = ((w.canSeek or c.vlc is None) if button in ("rewind", "forward") else   # as the window
                 w.canPause if button == "playpause" else                               # enables them
                 w.hasMedia and w.canStop if button == "stop" else True)
        if not c.link.connected or c.screen is None or not works:
            return False
        self._say(f"{c.name} presses {button}")
        self.rules.pressed(c, button)
        w.transport(button)

    def do_jump(self, who, share):
        """On the seek bar, or in the chapter list where there's no bar."""
        c = self.computers[who]
        w, path = c.window, (c.status.get("now") or {}).get("path")
        if not c.link.connected or c.screen is None or not path:
            return False
        if w.canSeek and w.duration > 0:
            pos, go = int(share * w.duration), lambda: w.seekTo(share)
        elif w.chapters:
            pos = min((ch["start"] for ch in w.chapters),
                      key=lambda start: abs(start - share * self.lengths[path]))
            go = lambda: w.jumpTo(pos)         # noqa: E731
        else:
            return False
        self._say(f"{c.name} jumps to {pos} in {self.label(path)}")
        self.rules.moved(c, path, pos)
        go()

    def do_banner(self, who, action):
        c = self.computers[who]
        if c.offer is None or not c.link.connected:
            return False
        self._say(f"{c.name}: {'Continue here' if action == 'continue' else 'Not now'}")
        if action == "continue":
            self.rules.continued(c, dict(c.offer))
        c.notices.act("handoff", action)

    def do_in_use(self, who, target):
        """Someone else watches there: take over (target None), or play it on
        another screen."""
        c = self.computers[who]
        if not c.in_use.asking or not c.link.connected:
            return False
        asked = c.in_use._asked
        if target is None and not c.in_use.canTakeOver or target is not None and target not in [
                o["index"] for o in c.in_use.others]:
            c.in_use.leave()
            return False
        self._say(f"{c.name}: " + ("takes over" if target is None else f"plays it on screen {target}"))
        self.rules.instead(c, asked["screen"]["i"] if target is None else target,
                           asked["play"]["path"], asked["play"]["resume"], target is None)
        c.in_use.takeOver() if target is None else c.in_use.playOn(target)

    def do_keep(self, who):
        """The switch "Don't let others take over"."""
        c = self.computers[who]
        if len(self.people) < 2 or not c.link.connected:
            return False
        on = not E.profiles.person(c.person)["no_takeover"]
        self._say(f"{c.person}: don't let others take over: {on}")
        c.backend.command("profile_edit", id=c.person, no_takeover=on)

    def do_by_hand(self, screen, what):
        """Someone uses the TV's own remote, or the VLC window itself."""
        s = self.screens[screen]
        if what == "play" and not s.path and getattr(s, "_items", None) and not s.closed:
            self._say(f"by hand on {s.name}: play")      # after a stop: its item again
            self.rules.by_hand(s, "play")
            return s.pause()
        if not s.path or getattr(s, "foreign", False):
            return False
        what = "pause" if what == "close" and isinstance(s, Tv) else what
        self._say(f"by hand on {s.name}: {what}")
        self.rules.by_hand(s, what)
        if what == "stop":
            s.finish("stop")
        elif what == "close" and isinstance(s, Vlc):
            s.close()
        elif isinstance(s, Tv):
            s.toggle()
        else:
            s.pause()

    def do_someone_else_casts(self, tv):
        s = list(self.tvs.values())[tv]
        if not s.reachable:
            return False
        self._say(f"someone else casts to {s.name}")
        self.rules.by_hand(s, "foreign")
        s.before_foreign = (s.last, self.clock.now) if not s.path else None
        s.finish("taken over")
        if s.before_foreign is None:
            s.before_foreign = s.last, self.clock.now
        s.path, s.foreign, s.content = ELSEWHERE, True, f"http://192.0.2.77:1/{self.clock.now}"
        s.set("PLAYING", 5)

    def do_tv_drops_out(self, tv, seconds):
        s = list(self.tvs.values())[tv]
        if not s.reachable:
            return False
        s.unreachable(seconds)

    def do_offline(self, who, seconds):
        c = self.computers[who]
        c.client.online = False
        self.rules.offline(c)
        self.disturb(f"{c.name} is offline for {seconds:.0f}s")

        def back():
            c.client.online = True
            self.disturb(f"{c.name} is online again")
        self.clock.at(seconds, back)

    def do_restart(self):
        if self.server is None:
            return False
        self.disturb("the server restarts")
        self.rules.restarted()
        self.server.stop()
        self.server = None

        def up():
            self.server = Server(self)
            self.disturb("the server is back")
        self.clock.at(self.draw("restart", 2, 5), up)

    def close(self):
        """Only one house at a time: it stands in for parts of VizGui."""
        self._patches.undo()
        app_log.removeHandler(self.rules)
        for c in self.computers:
            c.link.close()
            c.window._ticker.stop()
