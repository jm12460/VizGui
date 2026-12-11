"""Tests for the desktop-to-headless API client."""
import json
from unittest import mock

import pytest

from vizgui.server_client import ServerClient, ServerConnectionError


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def read(self, *args):
        return b'{"ok": true}'


def test_status_is_authenticated():
    client = ServerClient(port=8950, token="secret")

    with mock.patch(
        "vizgui.server_client._PLAIN.open", return_value=FakeResponse()
    ) as urlopen:
        assert client.status() == {"ok": True}

    request = urlopen.call_args.args[0]
    assert request.full_url == "http://127.0.0.1:8950/api/sessions/default/status"
    assert request.get_header("X-viz-token") == "secret"


def test_command_sends_json():
    client = ServerClient(port=8950, token="secret")

    with mock.patch(
        "vizgui.server_client._PLAIN.open", return_value=FakeResponse()
    ) as urlopen:
        assert client.command("transport", action="playpause")["ok"]

    request = urlopen.call_args.args[0]
    assert json.loads(request.data) == {
        "kind": "transport",
        "action": "playpause",
    }


def test_unavailable_server():
    client = ServerClient(port=8950, token="secret")

    with mock.patch(
        "vizgui.server_client._PLAIN.open",
        side_effect=ConnectionRefusedError("offline"),
    ):
        assert client.available() is False

        with pytest.raises(ServerConnectionError):
            client.status()



def test_remote_server_and_session():
    client = ServerClient(
        host="192.168.1.101",
        port=9000,
        token="remote-secret",
        session_id="living-room",
    )

    with mock.patch(
        "vizgui.server_client._PLAIN.open", return_value=FakeResponse()
    ) as urlopen:
        client.status()

    request = urlopen.call_args.args[0]
    assert request.full_url == (
        "http://192.168.1.101:9000"
        "/api/sessions/living-room/status"
    )
    assert request.get_header("X-viz-token") == "remote-secret"


def test_server_metadata_endpoint():
    client = ServerClient(token="secret")

    with mock.patch(
        "vizgui.server_client._PLAIN.open", return_value=FakeResponse()
    ) as urlopen:
        client.server_info()

    assert urlopen.call_args.args[0].full_url.endswith("/api/server")


def test_reject_invalid_session_id():
    with pytest.raises(ValueError):
        ServerClient(session_id="../other")


def test_connection_status_uses_atomic_status_identity():
    client = ServerClient(token="test")
    status = {"ok": True, "server": {"id": "a", "instance_id": "b"}}
    with mock.patch.object(client, "status", return_value=status), \
         mock.patch.object(client, "server_info") as info:
        assert client.connection_status() == status
        info.assert_not_called()


def test_connection_status_supports_older_servers():
    client = ServerClient(token="test")
    with mock.patch.object(client, "status", return_value={"ok": True}), \
         mock.patch.object(client, "server_info", return_value={"ok": True, "id": "a"}):
        assert client.connection_status() == {
            "ok": True, "server": {"ok": True, "id": "a"}}


def test_bound_command_sends_server_preconditions():
    client = ServerClient(token="test")
    with mock.patch("vizgui.server_client._PLAIN.open", return_value=FakeResponse()) as open_url:
        client.command_for_server({"id": "a", "instance_id": "b"},
                                  "transport", action="stop")
    request = open_url.call_args.args[0]
    assert request.get_header("X-viz-server-id") == "a"
    assert request.get_header("X-viz-instance-id") == "b"
    assert json.loads(request.data) == {"kind": "transport", "action": "stop"}


def test_parse_server_address():
    import pytest
    from vizgui.server_client import parse_address
    assert parse_address("192.168.1.20") == ("192.168.1.20", 8950)
    assert parse_address(" http://nas.local:9000/ ") == ("nas.local", 9000)
    assert parse_address("[fd00::5]:8951") == ("fd00::5", 8951)
    for bad in ("", "host:notaport", "two words"):
        with pytest.raises(ValueError):
            parse_address(bad)


def test_saved_remote_server_round_trip(monkeypatch):
    from unittest import mock
    from vizgui import config, server_client
    cfg = {"web": {"token": "local"}}
    monkeypatch.setattr(config, "CFG", cfg)
    saves = mock.Mock()
    monkeypatch.setattr(config, "save_config", saves)
    assert server_client.saved_remote() is None
    client = server_client.ServerClient(host="10.0.0.9", port=8951, token="phone",
                                        admin_token="admin", cert="ab" * 32)
    assert not client.local and not client.needs_admin
    assert client._url("/api/status") == "https://10.0.0.9:8952/api/status"
    server_client.remember_remote(client)
    assert cfg["remote_server"] == {"host": "10.0.0.9", "port": 8951, "token": "phone",
                                    "cert": "ab" * 32, "admin_token": "admin"}
    again = server_client.saved_remote()
    assert (again.host, again.port, again.token, again.admin_token, again.cert) == (
        "10.0.0.9", 8951, "phone", "admin", "ab" * 32)
    # Saved before the encrypted link existed: connect again.
    cfg["remote_server"] = {"host": "10.0.0.9", "port": 8951, "token": "phone"}
    assert server_client.saved_remote() is None
    server_client.remember_remote(again)
    server_client.forget_remote()
    assert "remote_server" not in cfg and saves.call_count == 3
    assert server_client.ServerClient(host="10.0.0.9").needs_admin
    assert server_client.ServerClient(host="10.0.0.9", admin_token="a").needs_admin  # no pin
    assert not server_client.ServerClient().needs_admin          # server machine: socket
