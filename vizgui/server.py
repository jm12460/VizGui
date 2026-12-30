"""Headless VizGui: run the existing Engine and phone remote without Qt.

The owner thread runs all engine state transitions, of every screen (screens.py).
HTTP threads submit commands through a queue; blocking device calls run on a
worker for each screen and deliver their completion back to the owner thread. No
Qt event loop or QApplication required.
"""
import argparse
import contextlib
import errno
from concurrent.futures import ThreadPoolExecutor
import contextvars
from dataclasses import replace
import logging
import os
import queue
import signal
import sys
import threading
import time

try:
    from . import config
except RuntimeError as exc:
    raise SystemExit(f"VizGui server cannot start: {exc}") from None
from .attempts import AttemptLimiter
from .playback import TARGET_FACTORIES, TargetCapabilities, VlcTarget
from .net import local_ip
from .paths import log
from .screens import Screens, ScreenEngine
from .webremote import ServerStopping, start_secure_web_server, start_web_server
from . import access, computers, devices, history, profiles, source_admin, platforms, securelink, server_handoff


DEV_SERVER_VLC_ENV = "VIZGUI_DEV_SERVER_VLC"   # older opt-in, still honored


def _dev_server_vlc_enabled():
    """VLC on the server machine: Setup's "Play VLC on the server" option."""
    return (os.environ.get(DEV_SERVER_VLC_ENV) == "1"
            or (config.CFG.get("server") or {}).get("vlc") is True)


def _configure_dev_server_targets():
    """Expose VLC to this server only when it is turned on."""
    if not _dev_server_vlc_enabled():
        return
    if not platforms.has_vlc():
        log.warning("VLC on the server is on, but VLC is not installed")
        return
    targets = config.CFG.setdefault("targets", [])
    if not any(target.get("type") == "vlc" for target in targets):
        targets.append({"type": "vlc", "name": "VLC (server)"})
        log.info("VLC playback on the server enabled")
        try:
            # Keep disk and memory equal: local Setup refuses to save otherwise.
            config.save_config(config.CFG)
        except Exception:
            log.warning("Could not save the server VLC target")


def _server_managed_target(target, adapter, vlc=None):
    """Honor declared capabilities; keep legacy Cast adapters server-manageable.
    ``vlc``: whether VLC here was on when the server started."""
    is_vlc_adapter = adapter is VlcTarget or isinstance(adapter, VlcTarget)
    if target.get("type") == "vlc":
        return (_dev_server_vlc_enabled() if vlc is None else vlc) and is_vlc_adapter
    caps = getattr(adapter, "capabilities", None)
    if not isinstance(caps, TargetCapabilities):
        return target.get("type") == "cast"
    return bool(getattr(caps, "server_owned_session", False))


class Workers:
    """A thread for each screen, so one that waits for its TV holds up no
    other, and one for the rest."""
    def __init__(self):
        self._pools = []
        self.submit = self.another().submit

    def another(self):
        self._pools.append(ThreadPoolExecutor(max_workers=1, thread_name_prefix="vizgui-io"))
        return self._pools[-1]

    def shutdown(self, wait=True, cancel_futures=False):
        for pool in self._pools:                 # none starts anything new meanwhile
            pool.shutdown(wait=False, cancel_futures=cancel_futures)
        for pool in self._pools:
            pool.shutdown(wait=wait)


class HeadlessController:
    """Single-owner engine driver; call serve() on the main thread."""
    PORT_RETRY = 2   # seconds between attempts while a desktop app holds the port

    def __init__(self):
        _configure_dev_server_targets()
        self.vlc_on = _dev_server_vlc_enabled()  # turned on or off since: from the next start
        self.events = queue.Queue()
        self.stop_event = threading.Event()
        self.workers = Workers()
        self.screens = Screens(self._new_engine, self._managed)
        # One manager (and revision) for local-socket and network administration.
        self.source_manager = source_admin.SourceManager(self)
        self._admin_attempts = AttemptLimiter()
        remote_targets = self._managed()
        if not remote_targets:               # (it runs, so that one can be added)
            log.warning("There's no screen the server can play on yet. Add a TV with the app or a phone")
        # Preserve original config indexes used by phone and connected desktop clients.
        self.screens.start(remote_targets)
        self.httpd = None
        self.secure_httpd = None
        self.source_admin = None

    @property
    def engine(self):
        """The engine of the screen the first person picked."""
        return self.screens.of()

    def _new_engine(self, screens):
        worker = self.workers.another()
        engine = ScreenEngine(screens, on_status=self.on_status,
                              run_async=lambda fn, done=None: self._run_on(worker, fn, done))
        engine.headless = True
        vlc = engine.targets.get("vlc")
        if self.vlc_on and isinstance(vlc, VlcTarget):
            vlc.capabilities = replace(vlc.capabilities, server_owned_session=True)
        return engine

    def _managed(self):
        """The targets this server can play on."""
        return [i for i, target in enumerate(config.CFG.get("targets", []))
                if _server_managed_target(target, TARGET_FACTORIES.get(target.get("type")), self.vlc_on)]

    def on_status(self, message):
        log.info("headless: %s", message)

    def _run_on(self, worker, fn, on_done=None):
        """Run device I/O off the engine thread, return results on owner thread.
        Who asked for it goes along (computers.ASKED)."""
        done = contextvars.copy_context()
        def task():
            try:
                result = fn()
            except Exception as exc:
                log.exception("headless device operation failed")
                result = {"error": str(exc)}
            if on_done is not None and not self.stop_event.is_set():
                self.events.put((done.run, (on_done, result), None))
        worker.submit(contextvars.copy_context().run, task)

    def call(self, fn, *args, timeout=15):
        """Run a short engine action on its owner thread; propagate errors."""
        if self.stop_event.is_set():
            raise ServerStopping("Server is stopping")
        result = queue.Queue(maxsize=1)
        self.events.put((fn, args, result))
        try:
            ok, value = result.get(timeout=timeout)
        except queue.Empty as exc:
            raise TimeoutError("Engine command timed out") from exc
        if not ok:
            raise value
        return value

    # ---- administration from another computer (HTTP threads) ----
    def pairing_secret(self, kind):
        """(code, secret, attempt limiter) for encrypted desktop pairing:
        the phone PIN gives the playback token, the admin code (shown only on
        the server machine) gives the admin token. None if not set up."""
        web = config.CFG.get("web") or {}
        if kind == "pin":
            # Each desktop gets its own token, made only when pairing succeeds.
            code, limiter = web.get("pin"), self.screens.common.pair_attempts
            secret = lambda name: self.call(lambda: self.engine.pair_desktop(name, str(code)))
        elif kind == "admin":
            code, secret, limiter = (web.get("admin_code"), web.get("admin_token"),
                                     self._admin_attempts)
        else:
            return None
        if not code or not secret:
            return None
        return str(code), secret if callable(secret) else str(secret), limiter

    def pairing_refused(self, kind):
        """Why nothing can pair with the PIN right now, or ""."""
        return (devices.WHOSE if kind == "pin" and self.call(lambda: self.engine.pairing_for()) is None
                else "")

    def reset_admin_lockout(self):
        self._admin_attempts.reset()

    def admin_authed(self, token):
        want = (config.CFG.get("web") or {}).get("admin_token", "")
        return (isinstance(token, str) and bool(token) and isinstance(want, str)
                and bool(want) and securelink.same_secret(token, want))

    def admin_request(self, request):
        return source_admin.dispatch(self, self.source_manager, request, local=False)

    # ---- the VLC on another computer, as a screen here (computers.py) ----
    def computer_offers(self, device, name, session):
        """The app on it lets its VLC be used. -> its answer (HTTP thread)."""
        def join():
            refused = computers.refusal(device)
            if refused:
                return {"ok": False, "reason": "whose", "error": refused}
            self._screens_were(computers.add(device, name))
            computers.LINKS.join(device["id"], session)
            self.screens.is_back(device["id"])
            return {"ok": True, "screen": device["id"]}
        return self.call(join)

    def computer_withdraws(self, device, session):
        """It doesn't anymore, unless it was turned on again by now."""
        def leave():
            if computers.LINKS.leave(device["id"], session):
                self._screens_were(computers.remove(device["id"]))
        self.call(leave)

    def _screens_were(self, before):
        if before is not None:
            self.targets_updated(before)

    def _forget_computers(self):
        try:
            self._screens_were(computers.forget_removed())
        except (OSError, ValueError, TypeError) as exc:
            log.warning("couldn't take a removed computer's VLC off the list: %s", exc)

    # Interface consumed by the existing HTTP handler.
    def web_status(self, who=history.FIRST):
        return self.call(lambda: self.screens.of(who).web_status(who))

    def web_history(self, who=history.FIRST, sure=True):
        return self.call(lambda: self.screens.of(who).web_history(who, sure))

    def web_place(self, path, who=history.FIRST, sure=True):
        return self.call(lambda: self.screens.of(who).saved_place(path, who, sure))

    def web_pair(self, pin, name="Phone"):
        return self.call(lambda: self.engine.web_pair(pin, name))

    def web_dispatch(self, kind, payload):
        # Commands may schedule device I/O, but never block the HTTP thread on it.
        if kind == "take":
            return self._take(payload)
        return self.call(self._do, kind, payload)

    def _do(self, kind, payload):
        payload, gone = ScreenEngine.named(payload)
        if gone:
            return {"ok": False, "error": gone}
        if kind == "target" or kind == "cast" and payload.get("index") is not None:
            try:
                index = int(payload.get("index", -1))
            except (ValueError, TypeError):
                index = -1
            if index not in self._managed():
                return {"ok": False, "error": "The server can't play on that screen"}
        with self._asked_by(payload):
            return self._screen_for(payload).web_do(kind, payload)

    @contextlib.contextmanager
    def _asked_by(self, payload):
        """What's started meanwhile is done on another computer's VLC only
        while this device is still theirs, and that screen is for them."""
        who = profiles.resolve(payload.get("who"))

        def may(device):
            target = computers.screen(device)
            return (target is not None and access.still(payload)
                    and access.open_to(target, who, access.sure(payload)))
        before = computers.ASKED.set(may)
        try:
            yield
        finally:
            computers.ASKED.reset(before)

    def _screen_for(self, payload):
        return self.screens.of(profiles.resolve(payload.get("who")))

    TAKE_S = 12       # a TV that's gone takes a while to say so

    def _take(self, payload):
        """The one command whose answer comes from a device: the TV is stopped,
        and says where it had got to. Only this request's thread waits."""
        answer = queue.Queue(maxsize=1)

        def take():
            asked, gone = ScreenEngine.named(payload)
            screen = self._screen_for(asked)
            if gone or screen.kept_from("take", asked):
                return answer.put({"ok": True})  # (nothing is stopped there)
            with self._asked_by(asked):
                screen.take_left(asked, answer.put)
        self.call(take)
        try:
            return answer.get(timeout=self.TAKE_S)
        except queue.Empty:
            return {"ok": True}

    def targets_updated(self, previous_targets):
        """Keep the screens in use after Setup edits targets (owner thread)."""
        self.screens.targets_updated(previous_targets, self._managed())

    def _process(self, fn, args, response):
        try:
            value = fn(*args)
        except Exception as exc:
            log.exception("engine event failed")
            if response is not None:
                response.put((False, exc))
        else:
            if response is not None:
                response.put((True, value))

    def _bind(self, port, wait_for_port):
        """Start the HTTP server. A port held by a desktop app that owns
        playback is waited for (announced so the app hands over) rather than
        treated as fatal. Returns None if stopped while waiting."""
        announced = False
        try:
            while True:
                try:
                    return start_web_server(self, port)
                except OSError as exc:
                    if not wait_for_port or exc.errno != errno.EADDRINUSE:
                        raise
                    if not announced:
                        announced = True
                        server_handoff.announce(port)
                        log.warning("port %s is in use (a VizGui desktop app owning "
                                    "playback?); waiting for it to hand over", port)
                if self.stop_event.wait(self.PORT_RETRY):
                    return None
        finally:
            if announced:
                server_handoff.clear(port)

    def serve(self, port, print_pin=True, wait_for_port=False):
        self.httpd = self._bind(port, wait_for_port)
        if self.httpd is None:
            self.workers.shutdown(wait=True, cancel_futures=True)
            self.screens.shutdown()
            log.info("headless server stopped before it could start")
            return
        try:
            self.source_admin = source_admin.start(self)
        except Exception:
            log.warning("Local source administration unavailable")
        try:
            self.secure_httpd = start_secure_web_server(
                self, port + securelink.SECURE_PORT_OFFSET, config.CONFIG_DIR)
        except Exception as exc:
            # Phones still work; desktops on other computers can't pair.
            log.warning("Encrypted desktop link unavailable: %s", exc)
        log.info("headless server listening on port %s", port)
        print(f"VizGui headless remote: http://{local_ip()}:{port}", flush=True)
        # PIN is printed for initial setup; journal access should be restricted.
        if print_pin:
            print(f"Pairing PIN: {config.CFG['web']['pin']}", flush=True)
        next_tick = next_cast = next_tv = time.monotonic()
        next_update = next_tick + 60
        try:
            while not self.stop_event.is_set():
                now = time.monotonic()
                if now >= next_tick:
                    self.screens.tick()
                    next_tick = now + 1
                if now >= next_cast:
                    self._forget_computers()
                    self.screens.poll()
                    next_cast = now + 3
                if now >= next_tv:
                    self.screens.poll_tv()
                    next_tv = now + 5
                if now >= next_update:
                    self.workers.submit(self._check_updates)
                    next_update = now + 3600       # updates.latest asks at most daily
                wait = min(next_tick, next_cast, next_tv) - time.monotonic()
                try:
                    fn, args, response = self.events.get(timeout=max(0, min(wait, 0.5)))
                except queue.Empty:
                    continue
                self._process(fn, args, response)
        finally:
            self.stop_event.set()
            computers.LINKS.close()
            if self.source_admin is not None:
                try:
                    source_admin.close(self.source_admin)
                except Exception:
                    log.warning("Could not close local source administration")
            for httpd in (self.secure_httpd, self.httpd):
                if httpd is not None:
                    httpd.shutdown()
                    httpd.server_close()
            self.workers.shutdown(wait=True, cancel_futures=True)
            self.screens.shutdown()
            log.info("headless server stopped")

    def _check_updates(self):
        """Log once per new release (worker thread). Off with
        "updates": {"check": false} in config.json."""
        if (config.CFG.get("updates") or {}).get("check", True) is False:
            return
        from . import updates
        found = updates.latest()
        if found and found["version"] != getattr(self, "_update_logged", None):
            self._update_logged = found["version"]
            log.info("VizGui %s is available: %s", found["version"], found["url"])

    def stop(self):
        self.stop_event.set()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run VizGui without a desktop")
    parser.add_argument("--port", type=int, default=None, help="override configured remote port")
    parser.add_argument("--show-pin", action="store_true",
                        help="show pairing PIN and exit")
    parser.add_argument("--no-print-pin", action="store_true",
                        help="hide PIN in startup logs")
    args = parser.parse_args(argv)
    if args.show_pin:
        web = config.CFG.get("web", {})
        print(f"VizGui headless remote: http://{local_ip()}:{web.get('port', 8950)}")
        print(f"Pairing PIN: {web['pin']}")
        return
    if not config.CFG.get("web", {}).get("enabled", True):
        parser.error("Phone remote disabled in config.json; enable it first")
    try:
        platforms.contain_children()      # Windows: casters end with the server
    except Exception:                     # noqa: BLE001 - never stop the server starting
        log.exception("contain_children failed")
    _configure_dev_server_targets()
    # Preserve the full configuration: filtering it in memory could cause a later
    # save (e.g. auto-next or add-cast) to delete the user's VLC targets.
    port = args.port if args.port is not None else int(config.CFG["web"].get("port", 8950))
    if not 1 <= port <= 65535:
        parser.error("Port must be between 1 and 65535")
    logging.getLogger("viz-gui").addHandler(logging.StreamHandler(sys.stdout))
    controller = HeadlessController()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda _sig, _frame: controller.stop())
    try:
        controller.serve(port, print_pin=not args.no_print_pin, wait_for_port=True)
    except OSError as exc:
        log.error("Could not start headless HTTP server: %s", exc)
        raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
