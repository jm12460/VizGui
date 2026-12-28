"""Multiple desktop/phone clients sharing one isolated headless session.

Uses the real HTTP handler, ServerClient, HeadlessController queue, and Engine.
Only playback-device I/O is fake. No serve() timers, discovery, real devices,
services, or user configuration are involved.
"""
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer
import json
import queue
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock
import urllib.request

import pytest
from PySide6.QtWidgets import QApplication

from vizgui import config, engine, history, remote_controller, server, server_identity, webremote
from vizgui.attempts import AttemptLimiter
from vizgui.server_client import ServerClient, ServerConnectionError
from engine_parts import patch_engine


TOKEN = "multi-client-test-token"


class PlaybackDevice:
    """Thread-safe in-memory device; never launches a process or opens a socket."""
    name = "Test Cast device"

    def __init__(self):
        self.lock = threading.Lock()
        self.position = 30
        self.state = "PLAYING"
        self.operations = []

    def status(self):
        with self.lock:
            return {"idle": False, "state": self.state, "pos": self.position,
                    "dur": 600, "file": "test-movie.mp4"}

    def available(self):
        return True, ""

    def start(self, path, items, auto_next, resume, audio, sub):
        with self.lock:
            self.operations.append(("start", path, resume))
            self.position = resume
            self.state = "PLAYING"
        return "playing"

    def pause(self):
        with self.lock:
            self.operations.append("playpause")
            self.state = "PAUSED" if self.state == "PLAYING" else "PLAYING"
        return True, ""

    def seek_to(self, seconds):
        with self.lock:
            self.operations.append(("seek", seconds))
            self.position = seconds
        return True, ""

    def stop(self):
        with self.lock:
            self.operations.append("stop")
        return True, ""

    def shutdown(self):
        with self.lock:
            self.operations.append("shutdown")


@pytest.fixture
def session(tmp_path, monkeypatch, request):
    device = PlaybackDevice()
    monkeypatch.setattr(engine, "CastTarget", lambda: device)
    monkeypatch.setattr(engine, "VlcTarget", PlaybackDevice)
    monkeypatch.setattr(config, "CFG", {
        "targets": [{"type": "cast", "name": "Test TV", "addr": "test-device"}],
        "sources": [], "web": {"token": TOKEN}, "auto_next": False,
    })
    patch_engine(monkeypatch, "save_config", Mock())
    monkeypatch.setattr(engine.probe, "probe", lambda _: {"chapters": []})
    monkeypatch.setattr(history, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    monkeypatch.setattr(server_identity, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(server_identity, "IDENTITY_PATH", str(tmp_path / "identity.json"))
    # Initialize once before concurrent requests so identity creation is not
    # confused with the client-coordination behavior under test.
    server_identity.server_identity()
    # Allocate the socket before starting threads; failed setup must leave no
    # engine owner running in the background.
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), webremote._WebHandler)
    request.addfinalizer(httpd.server_close)
    controller = server.HeadlessController()
    request.addfinalizer(lambda: controller.workers.shutdown(wait=True, cancel_futures=True))
    dispatched = []
    web_do = controller.engine.web_do

    def record_dispatch(kind, payload):
        dispatched.append((threading.get_ident(), kind, dict(payload)))
        return web_do(kind, payload)

    monkeypatch.setattr(controller.engine, "web_do", record_dispatch)

    def owner_loop():
        while not controller.stop_event.is_set():
            try:
                fn, args, response = controller.events.get(timeout=0.1)
            except queue.Empty:
                continue
            controller._process(fn, args, response)

    owner = threading.Thread(target=owner_loop, name="test-engine-owner", daemon=True)
    owner.start()

    def stop_owner():
        controller.stop()
        owner.join(timeout=3)
        assert not owner.is_alive()

    request.addfinalizer(stop_owner)

    def seed():
        controller.engine._now_path = str(tmp_path / "test-movie.mp4")
        controller.engine.now_title = "Test Movie"

    controller.call(seed)
    # Bind only loopback and a kernel-selected port. Never use the user's port.
    httpd.win = controller
    httpd.daemon_threads = True
    listener = threading.Thread(target=httpd.serve_forever, daemon=True)
    listener.start()

    def stop_listener():
        httpd.shutdown()
        listener.join(timeout=3)
        assert not listener.is_alive()

    request.addfinalizer(stop_listener)
    port = httpd.server_port

    def client():
        return ServerClient(host="127.0.0.1", port=port, token=TOKEN, timeout=2)

    def phone(path="/api/status", payload=None):
        data = None if payload is None else json.dumps(payload).encode()
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", data=data,
            headers={"X-Viz-Token": TOKEN, "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=2) as response:
            return json.load(response)

    rig = SimpleNamespace(controller=controller, device=device, owner=owner,
                          first=client(), second=client(), client=client,
                          phone=phone, dispatched=dispatched)
    yield rig


def wait_for(client, **expected):
    deadline = time.monotonic() + 3
    while True:
        status = client.connection_status()
        if all(status["now"][key] == value for key, value in expected.items()):
            return status
        assert time.monotonic() < deadline, (expected, status)


@pytest.fixture
def desktops(session, monkeypatch):
    app = QApplication.instance() or QApplication([])
    pending = []
    monkeypatch.setattr(remote_controller, "run_async",
                        lambda fn, done: pending.append((fn, done)))

    def complete():
        fn, done = pending.pop(0)
        try:
            result = fn()
        except Exception as exc:
            result = {"error": str(exc)}
        done(result)

    first = remote_controller.RemoteController(session.first)
    second = remote_controller.RemoteController(session.second)
    for desktop in (first, second):
        desktop.start()
        desktop.timer.stop()  # responses are advanced explicitly, not by wall clock
        complete()
    yield first, second, pending, complete
    first.close()
    second.close()
    assert app is not None


def test_two_desktops_and_phone_observe_one_session(session):
    a, b = session.first.connection_status(), session.second.connection_status()
    phone = session.phone()
    assert a == b == phone
    assert a["now"]["title"] == "Test Movie"
    assert session.first.sessions()["sessions"] == [
        {"id": "default", "name": "Default", "active": True}]
    assert session.dispatched == []
    assert session.device.operations == []


def test_commands_from_each_client_refresh_all_three_views(session):
    identity = session.first.connection_status()["server"]
    session.first.command_for_server(identity, "transport", action="playpause")
    paused = wait_for(session.second, state="PAUSED")
    assert session.phone()["now"] == paused["now"]
    session.phone("/api/cmd", {"kind": "jump", "secs": 120})
    sought = wait_for(session.first, pos=120)
    assert session.second.status()["now"] == sought["now"]
    session.second.command_for_server(identity, "transport", action="playpause")
    playing = wait_for(session.first, state="PLAYING")
    assert session.phone()["now"] == playing["now"]
    assert session.device.operations == ["playpause", ("seek", 120), "playpause"]
    assert {thread for thread, _, _ in session.dispatched} == {session.owner.ident}


def test_closing_one_desktop_does_not_stop_or_disconnect_others(session, desktops):
    first, second, pending, complete = desktops
    assert first.connected and second.connected
    first.close()
    first.transport("stop")
    first.refresh()
    assert pending == []
    assert session.device.operations == []
    session.phone("/api/cmd", {"kind": "jump", "secs": 90})
    wait_for(session.second, pos=90)
    second.refresh()
    complete()
    assert second.connected
    assert second.snapshot["now"]["pos"] == 90
    assert not first.connected
    assert session.device.operations == [("seek", 90)]
    assert session.controller.stop_event.is_set() is False


def test_one_client_outage_does_not_affect_others_and_reconnect_gets_fresh_state(
        session, desktops, monkeypatch):
    first, second, pending, complete = desktops
    before = dict(first.snapshot["now"])
    original = session.first.connection_status
    monkeypatch.setattr(session.first, "connection_status",
                        Mock(side_effect=ServerConnectionError("simulated client outage")))
    first.refresh()
    complete()
    assert not first.connected
    assert first.snapshot["now"] == before
    first.transport("stop")
    assert pending == []
    session.phone("/api/cmd", {"kind": "jump", "secs": 180})
    wait_for(session.second, pos=180)
    second.refresh()
    complete()
    assert second.connected and second.snapshot["now"]["pos"] == 180
    monkeypatch.setattr(session.first, "connection_status", original)
    first.refresh()
    complete()
    assert first.connected
    assert first.snapshot["now"] == second.snapshot["now"]
    assert session.device.operations == [("seek", 180)]


def test_late_response_to_closed_desktop_cannot_restore_old_state(session, desktops):
    first, second, pending, complete = desktops
    first.refresh()
    fn, done = pending.pop()
    old = fn()  # HTTP response arrives, but its GUI callback hasn't run yet
    first.close()
    session.phone("/api/cmd", {"kind": "jump", "secs": 210})
    wait_for(session.second, pos=210)
    first.start()
    first.timer.stop()
    complete()
    done(old)
    assert first.connected
    assert first.snapshot["now"]["pos"] == 210
    assert session.device.operations == [("seek", 210)]


def test_stale_instance_command_does_not_affect_another_client(session):
    identity = session.first.connection_status()["server"]
    stale = {**identity, "instance_id": "previous-test-process"}
    with pytest.raises(ServerConnectionError):
        session.first.command_for_server(stale, "transport", action="stop")
    assert session.dispatched == []
    session.second.command_for_server(identity, "jump", secs=240)
    status = wait_for(session.first, pos=240)
    assert session.phone()["now"] == status["now"]
    assert session.device.operations == [("seek", 240)]


def test_simultaneous_clients_dispatch_once_on_owner_thread(session):
    barrier = threading.Barrier(3)
    identity = session.first.connection_status()["server"]

    def desktop(client):
        barrier.wait(timeout=3)
        return client.command_for_server(identity, "transport", action="playpause")

    def phone():
        barrier.wait(timeout=3)
        return session.phone("/api/cmd", {"kind": "transport", "action": "playpause"})

    with ThreadPoolExecutor(max_workers=3) as pool:
        requests = [pool.submit(desktop, session.first),
                    pool.submit(desktop, session.second), pool.submit(phone)]
        assert all(request.result(timeout=5)["ok"] for request in requests)
    status = wait_for(session.first, state="PAUSED")  # three toggles from PLAYING
    assert session.second.status()["now"] == session.phone()["now"] == status["now"]
    assert len(session.dispatched) == 3
    assert {thread for thread, _, _ in session.dispatched} == {session.owner.ident}
    assert session.device.operations == ["playpause"] * 3


def test_conflicting_seek_commands_follow_owner_dispatch_order(session):
    """Concurrent arrival has no fixed winner; the last accepted seek wins."""
    barrier = threading.Barrier(3)
    identity = session.first.connection_status()["server"]

    def seek(client, position):
        barrier.wait(timeout=3)
        return client.command_for_server(identity, "jump", secs=position)

    def phone_seek():
        barrier.wait(timeout=3)
        return session.phone("/api/cmd", {"kind": "jump", "secs": 150})

    with ThreadPoolExecutor(max_workers=3) as pool:
        requests = [pool.submit(seek, session.first, 60),
                    pool.submit(seek, session.second, 90), pool.submit(phone_seek)]
        assert all(request.result(timeout=5)["ok"] for request in requests)
    positions = [payload["secs"] for _, kind, payload in session.dispatched if kind == "jump"]
    assert sorted(positions) == [60, 90, 150]
    status = wait_for(session.first, pos=positions[-1])
    assert session.second.status()["now"] == session.phone()["now"] == status["now"]
    assert session.device.operations == [("seek", position) for position in positions]
    assert {thread for thread, _, _ in session.dispatched} == {session.owner.ident}


def test_queued_command_from_closed_client_cannot_interrupt_other_client(session, desktops):
    first, second, pending, complete = desktops
    first.transport("stop")
    send, done = pending.pop()
    first.close()
    second.jump_to(270)
    complete()  # dispatch second client's command; callback schedules its refresh
    wait_for(session.second, pos=270)
    complete()  # fresh desktop snapshot
    done(send())  # first client's worker finally starts after its window closed
    assert not first.connected
    assert second.connected
    assert second.snapshot["now"]["pos"] == 270
    assert session.device.operations == [("seek", 270)]
    assert len(session.dispatched) == 1


def prepare_interrupted_session(session, tmp_path):
    path = tmp_path / "interrupted.mp4"
    path.write_bytes(b"fake media")

    def interrupted():
        config.CFG["sources"] = [{"path": str(tmp_path), "name": "Test media"}]
        history.record(str(path), 120, 600, "Interrupted episode")
        history.set_current(str(path), "Interrupted episode", 0)
        session.controller.engine._now_path = None
        session.controller.engine._saw_playing = False
        session.controller.engine._poll_done({"idle": True, "busy": False})

    session.controller.call(interrupted)
    return path, session.first.connection_status()["interrupted"]


def test_two_clients_cannot_resume_same_checkpoint_twice(session, tmp_path):
    path, checkpoint = prepare_interrupted_session(session, tmp_path)
    identity = session.first.connection_status()["server"]
    assert session.second.connection_status()["interrupted"] == checkpoint
    assert session.device.operations == []
    barrier = threading.Barrier(2)

    def resume(client):
        barrier.wait(timeout=3)
        try:
            return client.command_for_server(identity, "resume_interrupted",
                                             id=checkpoint["id"], target_index=0)
        except ServerConnectionError:
            return {"ok": False}

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [pool.submit(resume, client) for client in (session.first, session.second)]
        assert sorted(result.result(timeout=5)["ok"] for result in results) == [False, True]
    wait_for(session.first, pos=120)
    assert session.device.operations == [("start", str(path), 120)]
    assert session.phone()["interrupted"] is None
    assert history.interrupted() is None


def test_stale_checkpoint_is_rejected_by_http_without_device_io(session, tmp_path):
    _, checkpoint = prepare_interrupted_session(session, tmp_path)
    identity = session.first.connection_status()["server"]
    with pytest.raises(ServerConnectionError):
        session.first.command_for_server(identity, "resume_interrupted", id="stale", target_index=0)
    assert session.device.operations == []
    assert session.second.connection_status()["interrupted"] == checkpoint


@pytest.mark.parametrize("first_choice", ["dismiss_interrupted", "resume_interrupted"])
def test_recovery_choice_propagates_to_phone_and_desktops(session, tmp_path, first_choice):
    path, checkpoint = prepare_interrupted_session(session, tmp_path)
    identity = session.first.connection_status()["server"]
    payload = {"id": checkpoint["id"], "target_index": 0}
    assert session.phone()["interrupted"] == checkpoint
    assert session.first.command_for_server(identity, first_choice, **payload)["ok"]
    assert session.second.connection_status()["interrupted"] is None
    assert session.phone()["interrupted"] is None
    other = "resume_interrupted" if first_choice == "dismiss_interrupted" else "dismiss_interrupted"
    with pytest.raises(ServerConnectionError):
        session.second.command_for_server(identity, other, **payload)
    if first_choice == "dismiss_interrupted":
        assert session.device.operations == []
        assert str(path) in history.load()
    else:
        wait_for(session.first, pos=120)
        assert session.device.operations == [("start", str(path), 120)]


def test_simultaneous_resume_and_dismiss_have_one_winner(session, tmp_path):
    path, checkpoint = prepare_interrupted_session(session, tmp_path)
    identity = session.first.connection_status()["server"]
    barrier = threading.Barrier(2)

    def choose(client, kind):
        barrier.wait(timeout=3)
        try:
            return kind, client.command_for_server(identity, kind, id=checkpoint["id"], target_index=0)["ok"]
        except ServerConnectionError:
            return kind, False

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(choose, session.first, "resume_interrupted"),
                   pool.submit(choose, session.second, "dismiss_interrupted")]
        results = dict(f.result(timeout=5) for f in futures)
    assert sum(results.values()) == 1
    assert session.phone()["interrupted"] is None
    if results["resume_interrupted"]:
        wait_for(session.first, pos=120)
        assert session.device.operations == [("start", str(path), 120)]
    else:
        assert session.device.operations == []


def wait_for_request(client, state):
    deadline = time.monotonic() + 3
    while True:
        request = client.connection_status()["playback_request"]
        if request and request["state"] == state:
            return request
        assert time.monotonic() < deadline, request


def test_recovery_acknowledgement_is_separate_from_confirmed_playback(session, tmp_path):
    path, checkpoint = prepare_interrupted_session(session, tmp_path)
    identity = session.first.connection_status()["server"]
    reply = session.first.command_for_server(identity, "resume_interrupted",
                                            id=checkpoint["id"], target_index=0)
    assert reply["ok"] is True
    assert reply["state"] == "accepted"
    request = wait_for_request(session.second, "playing")
    assert request["id"] == reply["request_id"]
    assert request["title"] == path.name
    assert request == session.phone()["playback_request"]
    assert session.device.operations == [("start", str(path), 120)]


def test_accepted_http_launch_failure_is_visible_to_all_clients_without_retries(
        session, tmp_path, monkeypatch):
    path, _ = prepare_interrupted_session(session, tmp_path)
    launch = Mock(return_value="Test device launch failed")
    monkeypatch.setattr(session.device, "start", launch)
    reply = session.phone("/api/cmd", {"kind": "cast", "path": str(path), "resume": 120})
    assert reply["ok"] is True
    assert reply["state"] == "accepted"
    request = wait_for_request(session.first, "failed")
    assert request["id"] == reply["request_id"]
    assert request["error"] == "Test device launch failed"
    assert request == session.second.connection_status()["playback_request"]
    assert request == session.phone()["playback_request"]
    launch.assert_called_once()


def test_local_source_admin_updates_clients_without_playback_commands(session, tmp_path, monkeypatch):
    from vizgui import source_admin
    import copy
    import json

    runtime = tmp_path / "runtime"
    runtime.mkdir(mode=0o700)
    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
    monkeypatch.setattr(config, "CONFIG_DIR", str(config_dir))
    monkeypatch.setattr(config, "CONFIG_PATH", str(config_dir / "config.json"))
    original = copy.deepcopy(config.CFG)
    config.save_config(original)
    identity = session.first.connection_status()["server"]
    handle = source_admin.start(session.controller)
    try:
        folder = tmp_path / "new media"
        folder.mkdir()
        listed = session.first.manage_sources(identity, "list")
        added = session.first.manage_sources(identity, "add", revision=listed["revision"],
                                             source={"path": str(folder), "name": "New media"})
        assert added["ok"]
        first = session.first.connection_status()
        second = session.second.connection_status()
        phone = session.phone()
        assert first["sources"] == second["sources"] == phone["sources"]
        assert first["sources"][0]["name"] == "New media"
        assert first["sources_revision"] == second["sources_revision"] == 1
        assert session.device.operations == []
        assert session.dispatched == []
        persisted = json.loads((config_dir / "config.json").read_text())
        assert persisted["web"] == original["web"]
        assert persisted["targets"] == original["targets"]
    finally:
        source_admin.close(handle)


@pytest.fixture
def tls(session, tmp_path, request):
    """The encrypted desktop port, on loopback and a kernel-chosen port."""
    httpd = webremote.start_secure_web_server(
        session.controller, 0, str(tmp_path / "tls"), bind="127.0.0.1")

    def stop():
        httpd.shutdown()
        httpd.server_close()

    request.addfinalizer(stop)
    return httpd


def _remote(session, tls, **kw):
    """A client acting like a desktop on another computer."""
    return ServerClient(host="127.0.0.1", port=session.client().port, timeout=3,
                        secure_port=tls.server_port, **{"token": "", **kw})


def test_desktop_pairs_over_encrypted_port_with_the_pin(session, tls, monkeypatch):
    from vizgui import server_client
    monkeypatch.setattr(server_client, "LOCAL_HOSTS", ())
    monkeypatch.setitem(config.CFG["web"], "pin", "123456")
    remote = _remote(session, tls)
    assert remote.secure_pair("pin", "654321") == {"ok": False}
    assert remote.cert is None and remote.token == ""
    assert remote.secure_pair("pin", "123456") == {"ok": True}
    assert remote.token not in ("", TOKEN) and remote.cert == tls.fingerprint
    from vizgui import devices
    assert [d["kind"] for d in devices.listing()] == ["desktop"]
    assert devices.listing()[0]["name"].startswith("Desktop · ")
    assert remote._url("/x").startswith("https://")
    assert remote.connection_status()["ok"] is True          # over TLS
    assert remote.needs_admin                                # PIN alone can't administer


def test_a_desktop_pairs_only_once_its_said_whose_it_is(session, tls, monkeypatch):
    from vizgui import devices, server_client
    monkeypatch.setattr(server_client, "LOCAL_HOSTS", ())
    monkeypatch.setitem(config.CFG["web"], "pin", "123456")
    monkeypatch.setitem(config.CFG, "profiles", [{"id": "main", "name": "Ann"}, {"id": "b0b", "name": "Bob"}])
    remote, engine = _remote(session, tls), session.controller.engine
    try:
        answer = remote.secure_pair("pin", "123456")
    except ServerConnectionError as exc:
        answer = {"error": str(exc)}
    assert devices.WHOSE in answer["error"] and devices.listing() == []
    engine.pair_for("b0b")
    assert remote.secure_pair("pin", config.CFG["web"]["pin"]) == {"ok": True}
    assert devices.listing()[0]["who"] == "b0b"
    remote.profile = "main"
    assert remote.connection_status()["device"] == {"who": "b0b", "sure": True}


def test_pinned_certificate_refuses_an_impostor(session, tls, tmp_path):
    other = webremote.start_secure_web_server(
        session.controller, 0, str(tmp_path / "impostor"), bind="127.0.0.1")
    try:
        assert other.fingerprint != tls.fingerprint
        remote = _remote(session, tls, token=TOKEN, cert=tls.fingerprint)
        assert remote.connection_status()["ok"] is True
        remote._secure_port = other.server_port               # someone else answers
        with pytest.raises(ServerConnectionError) as err:
            remote.connection_status()
        assert "identity changed" in str(err.value)
    finally:
        other.shutdown()
        other.server_close()


def test_remote_administration_needs_the_admin_code(session, tls, tmp_path, monkeypatch):
    """A desktop on another computer manages the server over the encrypted
    port only after pairing with the admin code shown on the server machine."""
    import copy
    import urllib.error
    from vizgui import server_client, source_admin

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    monkeypatch.setattr(config, "CONFIG_DIR", str(config_dir))
    monkeypatch.setattr(config, "CONFIG_PATH", str(config_dir / "config.json"))
    monkeypatch.setitem(config.CFG["web"], "pin", "123456")
    config.save_config(copy.deepcopy(config.CFG))
    identity = session.first.connection_status()["server"]
    handle = source_admin.start(session.controller)
    try:
        monkeypatch.setattr(server_client, "LOCAL_HOSTS", ())   # act as another computer
        remote = _remote(session, tls)
        assert remote.secure_pair("pin", "123456")["ok"] is True
        assert remote.needs_admin
        with pytest.raises(server_client.AdminPairingRequired):
            remote.manage_sources(identity, "list")
        # No code exists until someone looks on the server machine.
        missing = remote.secure_pair("admin", "0000-0000")
        assert missing["ok"] is False and "Admin code on the server machine" in missing["error"]
        local = source_admin.request("127.0.0.1", identity, "admin_code_get")
        code = local["code"]
        assert local["ok"] and len(code) == 9
        assert json.loads((config_dir / "config.json").read_text())["web"]["admin_code"] == code
        admin_token = config.CFG["web"]["admin_token"]

        # Administration is refused on the plain port, even with the admin token,
        # and phones (playback token) can't administer on either port.
        for url, headers, status in (
                (f"http://127.0.0.1:{remote.port}/api/admin", {"X-Viz-Admin": admin_token}, 403),
                (f"https://127.0.0.1:{tls.server_port}/api/admin", {"X-Viz-Token": TOKEN}, 401)):
            req = urllib.request.Request(url, data=b'{"action": "list"}',
                                         headers={"Content-Type": "application/json", **headers})
            with pytest.raises(urllib.error.HTTPError) as denied:
                remote._open(req, 2, pinned=tls.fingerprint) if url.startswith("https") \
                    else urllib.request.urlopen(req, timeout=2)
            assert denied.value.code == status
        # Pairing only exists on the encrypted port.
        req = urllib.request.Request(f"http://127.0.0.1:{remote.port}/api/secure/pair",
                                     data=b'{"step": "start"}',
                                     headers={"Content-Type": "application/json"})
        with pytest.raises(urllib.error.HTTPError) as missing_plain:
            urllib.request.urlopen(req, timeout=2)
        assert missing_plain.value.code == 404

        assert remote.secure_pair("admin", code.replace("-", "")) == {"ok": True}
        assert remote.admin_token == admin_token and not remote.needs_admin
        listed = remote.manage_sources(identity, "list")
        assert listed["ok"]
        added = remote.manage_sources(identity, "add", revision=listed["revision"], source={
            "kind": "smb", "name": "NAS", "smb": {"server": "nas", "share": "tv",
                                                  "user": "u", "password": "hunter2"}})
        assert added["ok"] and "hunter2" not in json.dumps(added)
        assert "hunter2" not in json.dumps(remote.manage_sources(identity, "list"))
        refused = remote.manage_sources(identity, "admin_code_get")
        assert refused["ok"] is False and "server machine" in refused["error"]

        # A new code on the server machine un-pairs other computers.
        assert source_admin.request("127.0.0.1", identity, "admin_code_new")["ok"]
        with pytest.raises(server_client.AdminPairingRequired):
            remote.manage_sources(identity, "list")
        assert remote.admin_token is None and remote.needs_admin
        assert session.device.operations == [] and session.dispatched == []
    finally:
        source_admin.close(handle)


def test_admin_pairing_waits_after_repeated_wrong_codes(session, tls, monkeypatch):
    monkeypatch.setitem(config.CFG["web"], "admin_code", "1234-5678")
    monkeypatch.setitem(config.CFG["web"], "admin_token", "admin-secret")
    remote = _remote(session, tls)
    for _ in range(AttemptLimiter.FREE):
        assert remote.secure_pair("admin", "9999-9999")["ok"] is False
    refused = remote.secure_pair("admin", "1234-5678")
    assert refused["ok"] is False and refused["locked"] is True and refused["retry_after"] > 0
    session.controller.reset_admin_lockout()
    assert remote.secure_pair("admin", "1234 5678")["ok"] is True
    assert remote.admin_token == "admin-secret"
    assert session.controller._admin_attempts.fails == 0


def test_web_server_refuses_other_sites_and_huge_bodies(session):
    """Web pages elsewhere can't post to the server (no JSON without CORS, foreign
    Origin/Host refused), and nobody can make it buffer an oversized body."""
    import http.client
    port = session.client().port

    def post(path, body=b"{}", **headers):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            conn.request("POST", path, body=body, headers=headers)
            response = conn.getresponse()
            return response.status, response.read()
        finally:
            conn.close()

    json_type = {"Content-Type": "application/json"}
    # A plain form/text post (what any page can send without asking) is refused.
    assert post("/api/pair", b'{"pin": "000000"}', **{"Content-Type": "text/plain"})[0] == 403
    assert post("/api/pair", b'{"pin": "000000"}',
                Origin="http://evil.example", **json_type)[0] == 403
    assert post("/api/pair", b'{"pin": "000000"}', Host="evil.example", **json_type)[0] == 403
    assert post("/api/pair", b'{"pin": "000000"}', Host="evil.example:8950",
                Origin="http://evil.example:8950", **json_type)[0] == 403
    # None of those counted as a wrong PIN.
    attempts = session.controller.engine._pair_attempts
    assert attempts.fails == 0
    # Same-origin posts from the page still work.
    status, _ = post("/api/pair", b'{"pin": "000000"}', Origin=f"http://127.0.0.1:{port}",
                     **json_type)
    assert status == 200 and attempts.fails == 1
    # Oversized or negative bodies are refused without reading them.
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        conn.putrequest("POST", "/api/pair")
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", str(webremote.MAX_BODY + 1))
        conn.endheaders()
        assert conn.getresponse().status == 400
    finally:
        conn.close()
    assert post("/api/cmd", b"", **{"Content-Length": "-1", "X-Viz-Token": TOKEN,
                                    **json_type})[0] == 400


def test_each_phone_gets_its_own_removable_token(session, monkeypatch):
    """Removing one paired phone stops only that phone; New PIN & QR stops all."""
    from vizgui import devices
    monkeypatch.setitem(config.CFG["web"], "pin", "123456")

    def pair(agent, pin=None):
        pin = pin or config.CFG["web"]["pin"]
        request = urllib.request.Request(
            f"http://127.0.0.1:{session.client().port}/api/pair",
            data=json.dumps({"pin": pin}).encode(),
            headers={"Content-Type": "application/json", "User-Agent": agent})
        with urllib.request.urlopen(request, timeout=2) as response:
            result = json.load(response)
        return result.get("token") or result

    first = pair("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Safari/604.1")
    # The PIN changes after each pairing; the used one pairs nothing else.
    assert config.CFG["web"]["pin"] != "123456"
    reused = pair("Mozilla/5.0 (X11; Linux) Firefox/140.0", "123456")
    assert reused["ok"] is False and reused["used"] is True
    assert session.controller.engine._pair_attempts.fails == 0
    second = pair("Mozilla/5.0 (Linux; Android 15) Chrome/140.0 Mobile Safari/537.36")
    assert first != second
    listed = devices.listing()
    assert [d["name"] for d in listed] == ["iPhone · Safari", "Android · Chrome"]
    # Saved as hashes only.
    assert first not in json.dumps(config.CFG) and second not in json.dumps(config.CFG)

    def status(token):
        port = session.client().port
        return ServerClient(host="127.0.0.1", port=port, token=token, timeout=2).available()

    assert status(first) and status(second) and status(TOKEN)
    assert devices.listing()[0]["last_seen"] is not None
    assert devices.remove(listed[0]["id"]) is True
    assert not status(first) and status(second)
    assert devices.remove(listed[0]["id"]) is False
    session.controller.call(session.controller.engine.new_pairing)
    assert not status(second) and devices.listing() == []


def test_server_diagnostics_over_admin_channel(session, monkeypatch):
    from vizgui import source_admin
    monkeypatch.setitem(config.CFG["web"], "pin", "482913")
    identity = session.first.connection_status()["server"]
    handle = source_admin.start(session.controller)
    try:
        result = source_admin.request("127.0.0.1", identity, "diagnostics")
        assert result["ok"] is True and "## VizGui diagnostics" in result["report"]
        assert "server" in result["report"].splitlines()[1]
        assert TOKEN not in result["report"] and "482913" not in result["report"]
        stale = {**identity, "instance_id": "old"}
        assert source_admin.request("127.0.0.1", stale, "diagnostics")["ok"] is False
    finally:
        source_admin.close(handle)


def test_hand_edited_non_digit_pin_is_not_an_empty_pin(session, tls, monkeypatch):
    """Pairing once reduced codes to their digits, so a hand-edited PIN with
    none ("secret") paired with any digit-free guess on the first try."""
    from vizgui import server_client
    monkeypatch.setattr(server_client, "LOCAL_HOSTS", ())
    monkeypatch.setitem(config.CFG["web"], "pin", "secret")
    assert _remote(session, tls).secure_pair("pin", "x") == {"ok": False}
    assert _remote(session, tls).secure_pair("pin", "letmein") == {"ok": False}
    assert _remote(session, tls).secure_pair("pin", "secret") == {"ok": True}


def test_a_code_pairs_one_computer_and_only_for_whom_it_was_made(session, tls, monkeypatch):
    from vizgui import devices, profiles, securelink
    monkeypatch.setitem(config.CFG["web"], "pin", "123456")
    monkeypatch.setitem(config.CFG, "profiles", [{"id": "main", "name": "Ann"}, {"id": "b0b", "name": "Bob"}])
    refused = _remote(session, tls).secure_pair("pin", "123456")
    assert not refused["ok"] and refused["error"] == devices.WHOSE
    session.controller.engine.pair_for("b0b")
    pin = config.CFG["web"]["pin"]
    pinned = securelink.opener(tls.fingerprint)

    def post(**body):
        req = urllib.request.Request(f"https://127.0.0.1:{tls.server_port}/api/secure/pair",
                                     data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with pinned.open(req, timeout=3) as response:
            return json.loads(response.read())
    slower = securelink.ClientExchange("pin", pin, tls.fingerprint)
    started = post(step="start", **slower.start())           # with the same code, not done yet
    assert _remote(session, tls).secure_pair("pin", pin)["ok"]
    assert [d["who"] for d in devices.listing()] == ["b0b"] and config.CFG["web"]["pin"] != pin
    late = post(step="finish", id=started["id"], confirm=slower.finish(started))
    assert not late["ok"] and "code changed" in late["error"]
    assert not _remote(session, tls).secure_pair("pin", pin)["ok"]
    assert session.controller.web_pair(pin)["used"] and len(devices.listing()) == 1
    assert session.controller.engine.pairing_for() is None and profiles.known("b0b")


def test_non_ascii_secrets_are_refused_not_crashed_on(session, tls, monkeypatch):
    """compare_digest raises TypeError for non-ASCII str: every check that sees
    a client-chosen value must still answer, and answer no."""
    import urllib.error
    from vizgui import securelink
    monkeypatch.setitem(config.CFG["web"], "pin", "123456")
    pinned = securelink.opener(tls.fingerprint)

    def post(url, body, headers=None):
        req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={
            "Content-Type": "application/json", **(headers or {})})
        with (pinned.open(req, timeout=3) if url.startswith("https")
              else urllib.request.urlopen(req, timeout=3)) as response:
            return json.loads(response.read())

    secure = f"https://127.0.0.1:{tls.server_port}"
    plain = f"http://127.0.0.1:{session.client().port}"
    exchange = securelink.ClientExchange("pin", "123456", tls.fingerprint)
    for confirm in ("é", "\ud800"):
        started = post(secure + "/api/secure/pair", {"step": "start", **exchange.start()})
        assert started["ok"] is True
        assert post(secure + "/api/secure/pair", {"step": "finish", "id": started["id"],
                                                  "confirm": confirm}) == {
            "ok": False, "error": "Pairing failed"}
    for pin in ("é", "\ud800"):
        assert post(plain + "/api/pair", {"pin": pin})["ok"] is False
    with pytest.raises(urllib.error.HTTPError) as denied:
        urllib.request.urlopen(urllib.request.Request(
            plain + "/api/server", headers={"X-Viz-Token": "é"}), timeout=3)
    assert denied.value.code == 401
    with pytest.raises(urllib.error.HTTPError) as denied:
        post(secure + "/api/admin", {"action": "list"}, {"X-Viz-Admin": "é"})
    assert denied.value.code == 401


def test_each_desktop_playing_from_the_server_is_tracked_over_http(session, monkeypatch, tmp_path):
    """R3 over the real handler: two desktops' VLC on this PC report through
    their own ServerClient; one stopping, or a report arriving late, never
    hides the other from the post-update restart check."""
    from vizgui import service, updates
    patch_engine(monkeypatch, "web_path_ok", lambda p: p.startswith(str(tmp_path)))
    a, b = str(tmp_path / "a.mkv"), str(tmp_path / "b.mkv")
    identity = session.first.connection_status()["server"]

    def report(client, player, path, pos, playing, seq):
        return client.command_for_server(identity, "progress", path=path, pos=pos, dur=3000,
                                         title=path.rsplit("/", 1)[-1], playing=playing,
                                         player=player, seq=seq)
    assert report(session.first, "desk-a", a, 100, True, 1)["ok"]
    assert report(session.second, "desk-b", b, 200, True, 1)["ok"]
    assert report(session.second, "desk-b", b, 205, False, 2)["ok"]
    assert session.phone()["remote_playing"]["title"] == "a.mkv"
    late = report(session.first, "desk-a", a, 90, True, 0)    # an older report, late
    assert late == {"ok": True, "stale": True}
    assert history.resume_pos(a) == 100                      # not wound back to 90

    monkeypatch.setattr(service, "supported", lambda: True)
    monkeypatch.setattr(service, "status", lambda: {"active": "active"})
    restarted = []
    monkeypatch.setattr(service, "control", lambda action: restarted.append(action) or (True, ""))
    assert "A computer is playing" in updates.restart_server_if_idle(connect=session.client)
    assert restarted == []
