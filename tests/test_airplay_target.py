"""Target state must be based on the stream this session actually owns."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
DeviceState = pytest.importorskip('pyatv.const').DeviceState
from vizgui.playback.airplay_target import AirPlayTarget


def test_airplay_confirms_only_own_content():
    async def run():
        target = AirPlayTarget()
        task = asyncio.create_task(asyncio.sleep(60))
        metadata = SimpleNamespace(playing=AsyncMock(return_value=SimpleNamespace(
            device_state=DeviceState.Playing, content_identifier='http://other/video',
            position=8, total_time=30)))
        target._task = task
        target._session = SimpleNamespace(url='http://own/token', _device=SimpleNamespace(metadata=metadata))
        assert await target._read_status() == {'idle': True, 'busy': True}
        metadata.playing.return_value.content_identifier = 'http://own/token'
        status = await target._read_status()
        assert status['state'] == 'PLAYING' and status['pos'] == 8
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    asyncio.run(run())


def test_ended_before_confirmation_reports_failure():
    async def run():
        target = AirPlayTarget()
        target._task = asyncio.create_task(asyncio.sleep(0))
        await target._task
        result = await target._read_status()
        assert result['idle']
        assert 'before playback was confirmed' in result['error']
    asyncio.run(run())


def test_stream_serves_only_an_opaque_single_file_url(tmp_path, monkeypatch):
    from aiohttp import web
    from pyatv.support import net
    from vizgui.airplay import PlaybackSession

    path = tmp_path / 'private movie.mp4'
    path.write_bytes(b'test')
    captured = {}
    class Runner:
        def __init__(self, app, access_log):
            assert access_log is None
            captured['app'] = app
            self.addresses = [('192.0.2.3', 9000)]
        async def setup(self): pass
        async def cleanup(self): captured['cleaned'] = True
    class Site:
        def __init__(self, runner, address, port):
            assert (address, port) == ('192.0.2.3', 0)
        async def start(self): pass
    class Stream:
        async def play_url(self, url, **kwargs):
            captured['url'] = url
            captured['kwargs'] = kwargs
    monkeypatch.setattr(web, 'AppRunner', Runner)
    monkeypatch.setattr(web, 'TCPSite', Site)
    from ipaddress import IPv4Address
    def local_address(address):
        assert address == IPv4Address('192.0.2.10')
        return IPv4Address('192.0.2.3')
    monkeypatch.setattr(net, 'get_local_address_reaching', local_address)
    async def run():
        session = PlaybackSession(SimpleNamespace(stream=Stream()), '192.0.2.10')
        await session._play(str(path), 0)
        route = list(captured['app'].router.resources())
        assert len(route) == 1
        assert captured['url'] == 'http://192.0.2.3:9000' + route[0].canonical
        assert 'private' not in captured['url']
        assert captured['cleaned']
    asyncio.run(run())


def test_web_status_never_contains_airplay_credentials(monkeypatch):
    import json
    from vizgui import config
    from vizgui.engine import Engine
    monkeypatch.setattr(config, 'CFG', {'targets': [{'type': 'airplay', 'name': 'TV',
        'addr': '192.0.2.1', 'identifier': 'id', 'airplay_credentials': 'secret-value'}],
        'sources': [], 'auto_next': False})
    engine = Engine()
    engine.init_target()
    snapshot = engine.web_status()
    assert snapshot['targets'][0]['selectable']
    assert 'secret-value' not in json.dumps(snapshot)
    assert not snapshot['capabilities']['pause']


def test_stream_timeout_reports_request_evidence_without_url():
    async def run():
        target = AirPlayTarget()
        async def fail():
            raise TimeoutError('no response to POST /play (HTTP/1.1)')
        target._task = asyncio.create_task(fail())
        await asyncio.sleep(0)
        target._session = SimpleNamespace(url='http://local/private-token.mp4',
                                          phase='sending video to the TV', media_requested=False,
                                          metrics={'receiver': '192.0.2.1', 'timing_received': False})
        result = await target._read_status()
        assert 'POST /play' in result['error']
        assert 'No media request was received' in result['error']
        assert 'No timing packets observed' in result['error']
        assert 'private-token' not in result['error']
    asyncio.run(run())


def test_extended_timeout_is_limited_to_airplay_playback_context(monkeypatch):
    from pyatv.support import http
    from vizgui import airplay
    calls = []
    def original(seconds):
        calls.append(seconds)
        return seconds
    monkeypatch.setattr(http, 'async_timeout', original)
    airplay._install_playback_timeout()
    wrapper = http.async_timeout
    airplay._install_playback_timeout()
    assert http.async_timeout is wrapper
    assert wrapper(10) == 10
    marker = airplay._airplay_playback_timeout.set(True)
    try:
        assert wrapper(10) == 35
        assert wrapper(4) == 4
    finally:
        airplay._airplay_playback_timeout.reset(marker)
    assert wrapper(10) == 10
    assert calls == [10, 35, 4, 10]


def test_http_501_reports_request_without_address_or_token(monkeypatch):
    from pyatv import exceptions
    from pyatv.support import http
    from vizgui import airplay
    async def original(connection, method, uri, *args, **kwargs):
        raise exceptions.HttpError('sensitive response', 501)
    monkeypatch.setattr(http.HttpConnection, 'send_and_receive', original)
    airplay._install_playback_timeout()
    async def exercise():
        marker = airplay._airplay_playback_timeout.set(True)
        try:
            with pytest.raises(exceptions.HttpError) as result:
                await http.HttpConnection.send_and_receive(
                    object(), 'SETUP', 'rtsp://192.0.2.10/private-token?pin=1234', protocol='RTSP/1.0')
            detail = airplay.error_details(result.value)
            assert detail == 'HttpError HTTP 501 RTSP SETUP'
            assert 'private-token' not in detail and '192.0.2.10' not in detail
        finally:
            airplay._airplay_playback_timeout.reset(marker)
        with pytest.raises(exceptions.HttpError) as result:
            await http.HttpConnection.send_and_receive(object(), 'POST', '/pair-verify')
        assert not hasattr(result.value, '_vizgui_airplay_request')
    asyncio.run(exercise())


def test_timing_diagnostic_only_records_selected_receiver(monkeypatch):
    from pyatv.protocols.airplay import player
    from vizgui import airplay
    class FakeTimingServer:
        def datagram_received(self, data, addr):
            return 'forwarded'
    monkeypatch.setattr(player, 'TimingServer', FakeTimingServer)
    airplay._install_playback_timeout()
    metrics = {'receiver': '192.0.2.1', 'timing_received': False}
    token = airplay._airplay_playback_metrics.set(metrics)
    try:
        server = player.TimingServer()
    finally:
        airplay._airplay_playback_metrics.reset(token)
    assert server.datagram_received(b'data', ('192.0.2.2', 1000)) == 'forwarded'
    assert not metrics['timing_received']
    assert server.datagram_received(b'data', ('192.0.2.1', 1000)) == 'forwarded'
    assert metrics['timing_received']


def test_legacy_mode_is_consistent_for_pairing_and_playback(monkeypatch):
    import ipaddress
    import pyatv
    from pyatv.conf import AppleTV
    from pyatv.const import PairingRequirement, Protocol
    from pyatv.core import MutableService
    from pyatv.settings import AirPlayVersion
    from vizgui.airplay import PairingSession, PlaybackSession

    device = AppleTV(ipaddress.IPv4Address('192.0.2.1'), 'TV')
    service = MutableService('device-id', Protocol.AirPlay, 7000, {})
    service.pairing = PairingRequirement.Mandatory
    device.add_service(service)
    seen = []
    async def pair(config, protocol, loop, storage=None):
        settings = await storage.get_settings(config)
        seen.append(('pair', settings.protocols.raop.protocol_version))
        return SimpleNamespace()
    async def connect(config, loop, storage=None):
        settings = await storage.get_settings(config)
        seen.append(('connect', settings.protocols.raop.protocol_version,
                     settings.protocols.airplay.credentials))
        return SimpleNamespace()
    monkeypatch.setattr(pyatv, 'pair', pair)
    monkeypatch.setattr(pyatv, 'connect', connect)
    async def run():
        await PairingSession.create(device, '1')
        await PlaybackSession.connect(device, 'private-credential', '1')
    asyncio.run(run())
    assert seen == [('pair', AirPlayVersion.V1),
                    ('connect', AirPlayVersion.V1, 'private-credential')]


def test_diagnostic_lists_only_safe_advertised_capabilities(monkeypatch):
    import ipaddress
    import json
    import pyatv
    from pyatv.conf import AppleTV
    from pyatv.const import Protocol
    from pyatv.core import MutableService
    from vizgui import airplay
    device = AppleTV(ipaddress.IPv4Address('192.0.2.1'), 'TV')
    service = MutableService('secret-device-id', Protocol.AirPlay, 7000,
                             {'model': 'Example', 'features': '0x00000001,0x0003000A'},
                             credentials='private-pairing-key')
    device.add_service(service)
    async def scan(*args, **kwargs):
        return [device]
    monkeypatch.setattr(pyatv, 'scan', scan)
    monkeypatch.setattr(airplay, 'dependency_error', lambda: None)
    result = airplay.diagnose_receivers()
    assert result['error'] is None
    assert result['devices'][0]['video_v1'] is True
    assert result['devices'][0]['video_v2'] is True
    assert result['devices'][0]['video_queue'] is True
    assert result['devices'][0]['tls_psk'] is True
    assert result['devices'][0]['automatic_mode'] == 'AirPlayV2'
    output = json.dumps(result)
    assert 'private-pairing-key' not in output
    assert '192.0.2.1' not in output and 'secret-device-id' not in output


def test_discovery_reports_known_video_versions(monkeypatch):
    import ipaddress
    import pyatv
    from pyatv.conf import AppleTV
    from pyatv.const import Protocol
    from pyatv.core import MutableService
    from vizgui import airplay
    device = AppleTV(ipaddress.IPv4Address('192.0.2.1'), 'TV')
    device.add_service(MutableService('device-id', Protocol.AirPlay, 7000,
                                     {'features': '0x00000000,0x00020000'}))
    async def scan(*args, **kwargs): return [device]
    monkeypatch.setattr(pyatv, 'scan', scan)
    monkeypatch.setattr(airplay, 'dependency_error', lambda: None)
    result = airplay.discover()
    assert result['devices'][0]['video_v1'] is False
    assert result['devices'][0]['video_v2'] is True


def test_optional_airplay_properties_can_return_501_but_rate_is_still_sent(monkeypatch):
    from pyatv import exceptions
    from pyatv.protocols.raop.protocols.airplayv2 import AirPlayV2
    from pyatv.support import rtsp
    from vizgui import airplay
    calls = []
    async def original(session, method, uri=None, *args, **kwargs):
        sequence = session.cseq
        session.cseq += 1
        session.requests[sequence] = 'pending'
        calls.append((method, uri))
        if uri in airplay._OPTIONAL_AIRPLAY_PROPERTIES:
            raise exceptions.HttpError('not implemented', 501)
        session.requests.pop(sequence)
        return SimpleNamespace(code=200)
    monkeypatch.setattr(rtsp.RtspSession, 'exchange', original)
    airplay._install_playback_timeout()
    async def exercise():
        session = object.__new__(rtsp.RtspSession)
        session.cseq = 0
        session.requests = {}
        session.record = AsyncMock()
        response = SimpleNamespace(code=200)
        session.connection = SimpleNamespace(post=AsyncMock(return_value=response))
        protocol = object.__new__(AirPlayV2)
        protocol.rtsp = session
        protocol.uuid = 'test-id'
        protocol._setup_base = AsyncMock()
        protocol.start_feedback = AsyncMock()
        marker = airplay._airplay_playback_timeout.set(True)
        try:
            assert await protocol.play_url(1234, 'http://example.invalid/file.mp4') is response
        finally:
            airplay._airplay_playback_timeout.reset(marker)
        assert ('POST', '/rate?value=1.000000') in calls
        assert len(calls) == 5 and session.requests == {}
        # The same 501 outside the VizGui playback context is still an error.
        with pytest.raises(exceptions.HttpError):
            await session.exchange('PUT', uri='/setProperty?actionAtItemEnd')
    asyncio.run(exercise())


def test_non_optional_or_non_501_rtsp_errors_are_not_suppressed(monkeypatch):
    from pyatv import exceptions
    from pyatv.support import rtsp
    from vizgui import airplay
    async def original(session, method, uri=None, *args, **kwargs):
        raise exceptions.HttpError('failure', 400 if method == 'PUT' else 501)
    monkeypatch.setattr(rtsp.RtspSession, 'exchange', original)
    airplay._install_playback_timeout()
    async def exercise():
        session = object.__new__(rtsp.RtspSession)
        session.cseq, session.requests = 0, {}
        marker = airplay._airplay_playback_timeout.set(True)
        try:
            with pytest.raises(exceptions.HttpError):
                await session.exchange('PUT', uri='/setProperty?actionAtItemEnd')
            with pytest.raises(exceptions.HttpError):
                await session.exchange('POST', uri='/rate?value=1.000000')
        finally:
            airplay._airplay_playback_timeout.reset(marker)
    asyncio.run(exercise())


def test_rate_404_falls_back_to_http_only_after_play_accepted(monkeypatch):
    from pyatv import exceptions
    from pyatv.support import rtsp
    from vizgui import airplay
    async def original(session, method, uri=None, *args, **kwargs):
        session.requests[session.cseq] = 'pending'
        session.cseq += 1
        raise exceptions.HttpError('not found', 404)
    monkeypatch.setattr(rtsp.RtspSession, 'exchange', original)
    airplay._install_playback_timeout()
    async def exercise():
        session = object.__new__(rtsp.RtspSession)
        session.cseq, session.requests = 0, {}
        session.connection = SimpleNamespace(post=AsyncMock(return_value=SimpleNamespace(code=200)))
        active = airplay._airplay_playback_timeout.set(True)
        state = airplay._airplay_playback_metrics.set({'play_response': 200})
        try:
            response = await session.exchange('POST', uri='/rate?value=1.000000')
            assert response.code == 200
            session.connection.post.assert_awaited_once()
            assert session.connection.post.call_args.args[0] == '/rate?value=1.000000'
            assert session.requests == {}
            session.connection.post.reset_mock()
            airplay._airplay_playback_metrics.set({'play_response': 403})
            with pytest.raises(exceptions.HttpError) as rejected:
                await session.exchange('POST', uri='/rate?value=1.000000')
            assert rejected.value.status_code == 403
            assert 'HTTP POST /play' in airplay.error_details(rejected.value)
            session.connection.post.assert_not_awaited()
            assert session.requests == {}
        finally:
            airplay._airplay_playback_metrics.reset(state)
            airplay._airplay_playback_timeout.reset(active)
    asyncio.run(exercise())


def test_play_response_is_recorded_only_in_our_playback_context(monkeypatch):
    from pyatv.support import http
    from vizgui import airplay
    async def original(connection, method, uri, *args, **kwargs):
        return SimpleNamespace(code=200)
    monkeypatch.setattr(http.HttpConnection, 'send_and_receive', original)
    airplay._install_playback_timeout()
    async def exercise():
        metrics = {}
        state = airplay._airplay_playback_metrics.set(metrics)
        try:
            await http.HttpConnection.send_and_receive(object(), 'POST', '/play')
            assert metrics == {}
            active = airplay._airplay_playback_timeout.set(True)
            try:
                await http.HttpConnection.send_and_receive(object(), 'POST', '/play')
                assert metrics == {'play_response': 200}
            finally:
                airplay._airplay_playback_timeout.reset(active)
        finally:
            airplay._airplay_playback_metrics.reset(state)
    asyncio.run(exercise())


def test_http_rate_failure_is_not_hidden_and_unknown_play_is_not_retried(monkeypatch):
    from pyatv import exceptions
    from pyatv.support import rtsp
    from vizgui import airplay
    async def original(session, method, uri=None, *args, **kwargs):
        session.requests[session.cseq] = 'pending'
        session.cseq += 1
        raise exceptions.HttpError('not found', 404)
    monkeypatch.setattr(rtsp.RtspSession, 'exchange', original)
    airplay._install_playback_timeout()
    async def exercise():
        session = object.__new__(rtsp.RtspSession)
        session.cseq, session.requests = 0, {}
        session.connection = SimpleNamespace(post=AsyncMock(return_value=SimpleNamespace(code=404)))
        active = airplay._airplay_playback_timeout.set(True)
        state = airplay._airplay_playback_metrics.set({'play_response': 200})
        try:
            with pytest.raises(exceptions.HttpError) as failed:
                await session.exchange('POST', uri='/rate?value=1.000000')
            assert failed.value.status_code == 404
            assert 'HTTP POST /rate' in airplay.error_details(failed.value)
            assert session.requests == {}
            session.connection.post.reset_mock()
            airplay._airplay_playback_metrics.set({})
            with pytest.raises(exceptions.HttpError):
                await session.exchange('POST', uri='/rate?value=1.000000')
            session.connection.post.assert_not_awaited()
        finally:
            airplay._airplay_playback_metrics.reset(state)
            airplay._airplay_playback_timeout.reset(active)
    asyncio.run(exercise())


def test_play_404_fails_immediately_without_masking_by_rate(monkeypatch):
    from pyatv import exceptions
    from pyatv.support import http
    from vizgui import airplay
    async def original(connection, method, uri, *args, **kwargs):
        return SimpleNamespace(code=404)
    monkeypatch.setattr(http.HttpConnection, 'send_and_receive', original)
    airplay._install_playback_timeout()
    async def exercise():
        active = airplay._airplay_playback_timeout.set(True)
        metrics = {}
        state = airplay._airplay_playback_metrics.set(metrics)
        try:
            with pytest.raises(exceptions.HttpError) as result:
                await http.HttpConnection.send_and_receive(object(), 'POST', '/play', allow_error=True)
            assert result.value.status_code == 404
            assert 'HTTP POST /play' in airplay.error_details(result.value)
            assert metrics['play_response'] == 404
        finally:
            airplay._airplay_playback_metrics.reset(state)
            airplay._airplay_playback_timeout.reset(active)
    asyncio.run(exercise())


def test_queue_only_tv_gets_explanation_after_its_play_endpoint_is_rejected():
    from pyatv.exceptions import HttpError
    target = AirPlayTarget()
    target._queue_advertised = True
    error = HttpError('response may contain private details', 404)
    error._vizgui_airplay_request = 'HTTP POST /play'
    message = target._playback_failure(error, 'sending video')
    assert 'video queue' in message and 'not support' in message
    assert 'private details' not in message
    # Other failures do not get misreported as an unsupported queue.
    error._vizgui_airplay_request = 'RTSP POST /rate'
    assert 'video queue' not in target._playback_failure(error, 'sending video')
