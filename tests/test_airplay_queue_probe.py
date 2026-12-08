"""Queue setup probe never submits media and keeps credentials out of output."""
import asyncio
import json
import plistlib
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

pytest.importorskip('pyatv')
from pyatv import exceptions
from vizgui import airplay_queue_probe as probe


def test_probe_config_must_be_temporary_and_have_one_paired_target(tmp_path, monkeypatch):
    temp_root = tmp_path / 'isolated'
    temp_root.mkdir()
    config_file = temp_root / 'config.json'
    target = {'type': 'airplay', 'name': 'TV', 'addr': '192.168.1.5',
              'identifier': 'private-id', 'airplay_credentials': '01:02:03:04'}
    config_file.write_text(json.dumps({'targets': [target]}))
    monkeypatch.setattr(probe.tempfile, 'gettempdir', lambda: str(temp_root))
    assert probe.load_test_target(str(config_file)) == target
    external = tmp_path / 'outside.json'
    external.write_text(json.dumps({'targets': [target]}))
    with pytest.raises(ValueError):
        probe.load_test_target(str(external))
    config_file.write_text(json.dumps({'targets': [target, target]}))
    with pytest.raises(ValueError):
        probe.load_test_target(str(config_file))


def test_probe_performs_only_setup_and_closes_owned_connection():
    events = []
    service = SimpleNamespace(port=7000)
    device = SimpleNamespace(address='192.168.1.5', get_service=lambda protocol: service)
    async def find(address, identifier):
        events.append('discover')
        return device
    class Session:
        def __init__(self, address, port, credentials, settings):
            self.rtsp = SimpleNamespace(record=AsyncMock(side_effect=lambda: events.append('record')))
        async def connect(self): events.append('connect')
        async def _setup_event_channel(self, address): events.append('event')
        def stop(self): events.append('close'); return set()
    class Transport:
        def __init__(self, rtsp, close): self.close_connection = close
        async def setup(self, body):
            events.append('queue setup')
            assert body['streams'][0]['type'] == 130
            return {'streams': [{'type': 130, 'streamID': 9}]}
        async def command(self, *args):
            raise AssertionError('probe must not send a command')
        async def close(self): await self.close_connection()
    target = {'addr': '192.168.1.5', 'identifier': 'secret-id',
              'airplay_credentials': '01:02:03:04'}
    result = asyncio.run(probe.probe_target(target, finder=find, session_factory=Session,
                                            transport_factory=Transport))
    assert result['ok'] is True
    assert result['separate_channel'] is False
    assert events == ['discover', 'connect', 'event', 'record', 'queue setup', 'close']
    assert 'secret-id' not in repr(result) and '01:02:03:04' not in repr(result)


def test_probe_failure_reports_type_and_closes_without_exposing_secrets():
    events = []
    device = SimpleNamespace(address='192.168.1.5', get_service=lambda protocol: SimpleNamespace(port=7000))
    async def find(*args): return device
    class Session:
        def __init__(self, *args): pass
        async def connect(self): pass
        async def _setup_event_channel(self, address):
            raise exceptions.HttpError('private-pairing-data', 400)
        def stop(self): events.append('close'); return set()
    target = {'addr': '192.168.1.5', 'identifier': 'secret-id',
              'airplay_credentials': '01:02:03:04'}
    result = asyncio.run(probe.probe_target(target, finder=find, session_factory=Session))
    assert result == {'ok': False, 'stage': 'opening the AirPlay event channel',
                      'error': 'HttpError HTTP 400'}
    assert events == ['close'] and 'private-pairing-data' not in repr(result)


def test_video_probe_submits_once_waits_for_request_and_closes():
    events = []
    device = SimpleNamespace(address='192.168.1.5', get_service=lambda protocol: SimpleNamespace(port=7000))
    async def find(*args): return device
    class Session:
        def __init__(self, *args):
            self.rtsp = SimpleNamespace(record=AsyncMock())
        async def connect(self): pass
        async def _setup_event_channel(self, address): pass
        def stop(self): events.append('session closed'); return set()
    class Transport:
        def __init__(self, rtsp, close): self.close_connection = close
        async def setup(self, body): return {'streams': [{'type': 130, 'streamID': 9}]}
        async def command(self, stream, payload):
            message = plistlib.loads(plistlib.loads(payload)['params']['data'])
            events.append(message['type'])
            if message['type'] == 'setRate':
                assert message['rate'] == 1.0
        async def close(self): await self.close_connection()
    class Media:
        def __init__(self, receiver, path):
            self.requested = asyncio.Event()
        async def start(self):
            self.requested.set()
            return 'http://192.168.1.2:1234/secret.mp4'
        async def close(self): events.append('media closed')
        def summary(self): return {'get': 1, 'head': 0, 'statuses': [206], 'transfers_completed': 1,
                                   'tls': False, 'tls_empty_identity': 0, 'tls_other_identity': 0,
                                   'tls_connections': 0, 'tls_psk_cipher_offered': 0,
                                   'tls_hello_unrecognized': 0, 'tls_cipher_names': []}
    target = {'addr': '192.168.1.5', 'identifier': 'id', 'airplay_credentials': '01:02:03:04'}
    result = asyncio.run(probe.probe_target(target, finder=find, session_factory=Session,
        transport_factory=Transport, video='/private/video.mp4', media_factory=Media, watch_seconds=0))
    assert result == {'ok': True, 'stage': 'waiting for a media request', 'requested': True,
                      'media_summary': {'get': 1, 'head': 0, 'statuses': [206], 'transfers_completed': 1,
                                        'tls': False, 'tls_empty_identity': 0, 'tls_other_identity': 0,
                                        'tls_connections': 0, 'tls_psk_cipher_offered': 0,
                                        'tls_hello_unrecognized': 0, 'tls_cipher_names': []},
                      'feedback_error': None, 'events': [], 'event_timing': []}
    assert events == ['insertPlayQueueItem', 'setRate', 'session closed', 'media closed']
    assert 'secret' not in repr(result) and '/private' not in repr(result)


def test_video_event_setup_disables_remote_only_and_registers_connection(monkeypatch):
    from pyatv.auth import hap_channel
    settings = SimpleNamespace(os_name='os', model='model', device_id='id',
        os_version='1', os_build='build', mac='mac', name='name')
    session = SimpleNamespace(_info=settings, verifier=object(), _channels=[],
                              _setup=AsyncMock(return_value={'eventPort': 1234}))
    transport = object()
    setup_channel = AsyncMock(return_value=(transport, object()))
    monkeypatch.setattr(hap_channel, 'setup_channel', setup_channel)
    asyncio.run(probe.setup_video_event_channel(session, '192.168.1.5'))
    body = session._setup.await_args.args[0]
    assert body['isRemoteControlOnly'] is False
    assert body['timingProtocol'] == 'None'
    assert session._channels == [transport]
    assert setup_channel.await_args.args[3] == 1234


def test_video_event_setup_can_advertise_ntp(monkeypatch):
    from pyatv.auth import hap_channel
    settings = SimpleNamespace(os_name='os', model='model', device_id='id',
        os_version='1', os_build='build', mac='mac', name='name')
    session = SimpleNamespace(_info=settings, verifier=object(), _channels=[],
                              _setup=AsyncMock(return_value={'eventPort': 1234}))
    monkeypatch.setattr(hap_channel, 'setup_channel', AsyncMock(return_value=(object(), object())))
    asyncio.run(probe.setup_video_event_channel(session, '192.168.1.5', timing_port=54321))
    body = session._setup.await_args.args[0]
    assert body['timingProtocol'] == 'NTP' and body['timingPort'] == 54321
    assert body['isRemoteControlOnly'] is False


def test_video_sender_profile_advertises_video_session_fields(monkeypatch):
    from pyatv.auth import hap_channel
    settings = SimpleNamespace(os_name='os', model='model', device_id='id',
        os_version='1', os_build='build', mac='mac', name='name')
    session = SimpleNamespace(_info=settings, verifier=object(), _channels=[],
                              _setup=AsyncMock(return_value={'eventPort': 1234}))
    monkeypatch.setattr(hap_channel, 'setup_channel', AsyncMock(return_value=(object(), object())))
    asyncio.run(probe.setup_video_event_channel(session, '192.168.1.5', sender_profile=True))
    body = session._setup.await_args.args[0]
    assert 'isRemoteControlOnly' not in body
    assert body['isMultiSelectAirPlay'] is True
    assert body['groupContainsGroupLeader'] is False
    assert body['sourceVersion'] == '690.7.1' and body['timingProtocol'] == 'None'


def test_ptp_video_setup_builds_one_local_timing_peer(monkeypatch):
    from pyatv.auth import hap_channel
    from pyatv.support import net
    settings = SimpleNamespace(os_name='os', model='model', device_id='id',
        os_version='1', os_build='build', mac='mac', name='name')
    session = SimpleNamespace(_info=settings, verifier=object(), _channels=[],
                              _setup=AsyncMock(return_value={'eventPort': 1234}))
    monkeypatch.setattr(hap_channel, 'setup_channel', AsyncMock(return_value=(object(), object())))
    monkeypatch.setattr(net, 'get_local_address_reaching', lambda address: '192.168.1.2')
    asyncio.run(probe.setup_video_event_channel(session, '192.168.1.5', timing_ptp=True))
    body = session._setup.await_args.args[0]
    assert body['timingProtocol'] == 'PTP' and body['isMultiSelectAirPlay'] is False
    assert 'isRemoteControlOnly' not in body and 'timingPort' not in body
    assert body['timingPeerList'] == [body['timingPeerInfo']]
    assert body['timingPeerInfo']['Addresses'] == ['192.168.1.2']
    assert body['timingPeerInfo']['ID'] == body['sessionCorrelationUUID']


def test_timing_service_responds_only_to_selected_tv(monkeypatch):
    from pyatv.protocols.raop.packets import TimingPacket
    from pyatv.support import net
    responses = []
    class Socket:
        def getsockname(self): return ('192.168.1.2', 12345)
    class Transport:
        def get_extra_info(self, key): return Socket()
        def sendto(self, data, addr): responses.append((data, addr))
        def close(self): pass
    async def exercise():
        async def endpoint(factory, local_addr):
            assert local_addr == ('192.168.1.2', 0)
            protocol = factory()
            transport = Transport()
            protocol.connection_made(transport)
            return transport, protocol
        monkeypatch.setattr(net, 'get_local_address_reaching', lambda addr: '192.168.1.2')
        monkeypatch.setattr(asyncio.get_running_loop(), 'create_datagram_endpoint', endpoint)
        server = await probe.start_timing_server('192.168.1.5')
        request = TimingPacket.encode(0x80, 0x52, 7, 0, 0, 0, 0, 0, 1, 2)
        server.datagram_received(request, ('192.168.1.6', 5555))
        server.datagram_received(b'bad', ('192.168.1.5', 5555))
        server.datagram_received(request, ('192.168.1.5', 5555))
        assert server.port == 12345 and server.requests == 1 and len(responses) == 1
        assert responses[0][1] == ('192.168.1.5', 5555)
        server.close()
    asyncio.run(exercise())


def test_video_session_requires_explicit_file(capsys):
    assert probe.main(['--config', '/not-used', '--tv-idle', '--video-session']) == 2
    assert 'requires --video' in capsys.readouterr().out


def test_feedback_task_reports_failure_without_leaking_error_text():
    async def exercise():
        rtsp = SimpleNamespace(feedback=AsyncMock(side_effect=exceptions.HttpError('private', 501)))
        errors = []
        await probe.send_feedback(rtsp, errors, interval=0)
        assert errors == ['HttpError HTTP 501']
        rtsp.feedback.assert_awaited_once()
    asyncio.run(exercise())


def test_watch_time_starts_only_after_playing_and_skips_on_error(monkeypatch):
    async def exercise():
        sleep = AsyncMock()
        monkeypatch.setattr(probe.asyncio, 'sleep', sleep)
        outcome = asyncio.Event()
        session = SimpleNamespace(_vizgui_playback_outcome=outcome, _vizgui_events=[])
        def start_playing():
            session._vizgui_events.append('playbackState:playing')
            outcome.set()
        asyncio.get_running_loop().call_soon(start_playing)
        query = AsyncMock()
        await probe.wait_for_playback(session, 40, on_playing=query)
        sleep.assert_awaited_once_with(40)
        query.assert_awaited_once()
        sleep.reset_mock()
        query.reset_mock()
        session._vizgui_events[:] = ['error:other-domain:-1']
        await probe.wait_for_playback(session, 40, on_playing=query)
        sleep.assert_not_awaited()
        query.assert_not_awaited()
    asyncio.run(exercise())


def test_candidate_media_key_is_16_byte_hkdf_from_verifier():
    from pyatv.auth.hap_srp import hkdf_expand
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    secret = b'fictional-pair-verification-secret'
    verifier = SimpleNamespace(encryption_keys=lambda salt, output, incoming:
        (hkdf_expand(salt, output, secret), hkdf_expand(salt, incoming, secret)))
    expected = HKDF(algorithm=hashes.SHA512(), length=16,
                    salt=b'Pair-TLS-PSK', info=b'').derive(secret)
    assert probe.derive_candidate_media_key(verifier) == expected


def test_tls_probe_submits_https_and_never_exposes_key():
    calls = []
    device = SimpleNamespace(address='192.168.1.5', get_service=lambda protocol: SimpleNamespace(port=7000))
    async def find(*args): return device
    async def event(*args): pass
    class Session:
        def __init__(self, *args):
            self.rtsp = SimpleNamespace(record=AsyncMock())
            self.verifier = SimpleNamespace(encryption_keys=lambda *args: (b'k' * 32, b'k' * 32))
        async def connect(self): pass
        def stop(self): return set()
    class Transport:
        def __init__(self, rtsp, close): self.close_connection = close
        async def setup(self, body): return {'streams': [{'type': 130, 'streamID': 9}]}
        async def command(self, stream, payload):
            calls.append(plistlib.loads(plistlib.loads(payload)['params']['data']))
        async def close(self): await self.close_connection()
    class Media:
        def __init__(self, receiver, path, *, tls_key):
            assert tls_key == b'k' * 16
            self.requested = asyncio.Event()
        async def start(self):
            self.requested.set()
            return 'https://192.168.1.2:1234/private.mp4'
        async def close(self): pass
        def summary(self): return {'get': 1, 'head': 0, 'statuses': [200], 'transfers_completed': 1,
                                   'tls': True, 'tls_empty_identity': 1, 'tls_other_identity': 0,
                                   'tls_connections': 1, 'tls_psk_cipher_offered': 1,
                                   'tls_hello_unrecognized': 0, 'tls_cipher_names': ['PSK-AES128-CBC-SHA256']}
    target = {'addr': '192.168.1.5', 'identifier': 'id', 'airplay_credentials': '01:02:03:04'}
    result = asyncio.run(probe.probe_target(target, finder=find, session_factory=Session,
        transport_factory=Transport, video='/private/video.mp4', media_factory=Media,
        watch_seconds=0, video_session=True, event_setup=event, tls_psk=True))
    assert result['ok'] and calls[0]['item']['IsTLSEnabled'] is True
    assert calls[0]['item']['Content-Location'].startswith('https://')
    assert 'kkkk' not in repr(result) and 'private' not in repr(result)


def test_public_video_probe_uses_fixed_https_url_without_local_server():
    calls = []
    device = SimpleNamespace(address='192.168.1.5', get_service=lambda protocol: SimpleNamespace(port=7000))
    async def find(*args): return device
    async def event(*args): pass
    class Session:
        def __init__(self, *args): self.rtsp = SimpleNamespace(record=AsyncMock())
        async def connect(self): pass
        def stop(self): return set()
    class Transport:
        def __init__(self, rtsp, close): self.close_connection = close
        async def setup(self, body): return {'streams': [{'type': 130, 'streamID': 9}]}
        async def command(self, stream, payload):
            calls.append(plistlib.loads(plistlib.loads(payload)['params']['data']))
        async def close(self): await self.close_connection()
    def forbidden_media(*args, **kwargs):
        raise AssertionError('Public video must not start a local media server')
    target = {'addr': '192.168.1.5', 'identifier': 'id', 'airplay_credentials': '01:02:03:04'}
    result = asyncio.run(probe.probe_target(target, finder=find, session_factory=Session,
        transport_factory=Transport, media_factory=forbidden_media, watch_seconds=0,
        video_session=True, event_setup=event, public_video=True))
    assert result['ok'] and result['events'] == []
    assert calls[0]['item']['Content-Location'] == probe.PUBLIC_TEST_VIDEO
    assert calls[0]['item']['IsTLSEnabled'] is False


def test_hls_sample_is_confined_and_rejects_remote_resources(tmp_path, monkeypatch):
    monkeypatch.setattr(probe.tempfile, 'gettempdir', lambda: str(tmp_path))
    sample = tmp_path / 'sample'
    sample.mkdir()
    playlist = sample / 'index.m3u8'
    (sample / 'segment-000.ts').write_bytes(b'test')
    playlist.write_text('#EXTM3U\n#EXT-X-VERSION:3\n#EXTINF:2.0,\nsegment-000.ts\n#EXT-X-ENDLIST\n')
    files = probe.validate_hls_sample(str(playlist))
    assert set(files) == {'index.m3u8', 'segment-000.ts'}
    playlist.write_text('#EXTM3U\nhttps://example.test/private\n')
    with pytest.raises(ValueError): probe.validate_hls_sample(str(playlist))
    playlist.write_text('#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI="http://example.test"\nsegment-000.ts\n')
    with pytest.raises(ValueError): probe.validate_hls_sample(str(playlist))
    playlist.write_text('#EXTM3U\nsegment-001.ts\n')
    (sample / 'segment-001.ts').symlink_to(tmp_path / 'outside.ts')
    (tmp_path / 'outside.ts').write_bytes(b'test')
    with pytest.raises(ValueError): probe.validate_hls_sample(str(playlist))


def test_hls_fragmented_mp4_requires_confined_init_and_segments(tmp_path, monkeypatch):
    monkeypatch.setattr(probe.tempfile, 'gettempdir', lambda: str(tmp_path))
    playlist = tmp_path / 'index.m3u8'
    playlist.write_text('#EXTM3U\n#EXT-X-MAP:URI="init.mp4"\n#EXTINF:3.0,\nsegment-000.m4s\n')
    (tmp_path / 'init.mp4').write_bytes(b'init')
    (tmp_path / 'segment-000.m4s').write_bytes(b'fragment')
    assert set(probe.validate_hls_sample(str(playlist))) == {'index.m3u8', 'init.mp4', 'segment-000.m4s'}
    playlist.write_text('#EXTM3U\n#EXT-X-MAP:URI="../init.mp4"\nsegment-000.m4s\n')
    with pytest.raises(ValueError): probe.validate_hls_sample(str(playlist))


def test_hls_server_exposes_only_validated_playlist_and_segments(tmp_path, monkeypatch):
    from aiohttp import web
    from pyatv.support import net
    monkeypatch.setattr(probe.tempfile, 'gettempdir', lambda: str(tmp_path))
    playlist = tmp_path / 'index.m3u8'
    playlist.write_text('#EXTM3U\n#EXTINF:2.0,\nsegment-000.ts\n#EXT-X-ENDLIST\n')
    (tmp_path / 'segment-000.ts').write_bytes(b'test')
    captured = {}
    class Runner:
        def __init__(self, app, access_log):
            captured['app'] = app
            self.addresses = [('192.168.1.2', 1234)]
        async def setup(self): pass
        async def cleanup(self): pass
    class Site:
        def __init__(self, *args, **kwargs): pass
        async def start(self): pass
    monkeypatch.setattr(web, 'AppRunner', Runner)
    monkeypatch.setattr(web, 'TCPSite', Site)
    monkeypatch.setattr(net, 'get_local_address_reaching', lambda address: '192.168.1.2')
    async def exercise():
        server = probe.TestMediaServer('192.168.1.5', str(playlist), hls=True, hls_master=True,
                                       hls_cors=True)
        url = await server.start()
        assert url.endswith('/master.m3u8')
        handler = next(route.handler for route in captured['app'].router.routes() if route.method == 'GET')
        def request(name):
            return SimpleNamespace(remote='192.168.1.5', method='GET', headers={'Origin': 'private-origin'},
                                   match_info={'filename': name})
        master_response = await handler(request('master.m3u8'))
        assert 'CODECS="avc1.42c01e,mp4a.40.2"' in master_response.text
        assert 'index.m3u8' in master_response.text
        manifest_response = await handler(request('index.m3u8'))
        segment_response = await handler(request('segment-000.ts'))
        assert manifest_response.content_type == 'application/vnd.apple.mpegurl'
        assert segment_response.content_type == 'video/mp2t'
        assert segment_response.headers['Access-Control-Allow-Origin'] == '*'
        preflight = request('index.m3u8')
        preflight.method = 'OPTIONS'
        preflight_response = await handler(preflight)
        assert preflight_response.status == 204 and server.preflight_requests == 1
        assert preflight_response.headers['Access-Control-Allow-Headers'] == 'Range'
        forbidden = request('index.m3u8')
        forbidden.remote = '192.168.1.6'
        with pytest.raises(web.HTTPForbidden): await handler(forbidden)
        with pytest.raises(web.HTTPNotFound): await handler(request('other.ts'))
        assert server.playlist_requests == 2 and server.segment_requests == 1
        await server.close()
    asyncio.run(exercise())


def test_event_diagnostics_record_only_allowlisted_labels():
    events = []
    def wrap(message):
        inner = plistlib.dumps(message, fmt=plistlib.FMT_BINARY)
        return plistlib.dumps({'params': {'data': inner}}, fmt=plistlib.FMT_BINARY)
    assert probe.record_event(events, wrap({'type': 'playbackState', 'name': 'playing', 'url': 'secret'})) == 'playbackState:playing'
    probe.record_event(events, wrap({'type': 'error', 'error': {'domain': 'NSURLErrorDomain',
                                                                 'code': -1004, 'detail': 'secret'}}))
    probe.record_event(events, wrap({'type': 'error', 'error': {'domain': 'private-secret', 'code': 12}}))
    probe.record_event(events, wrap({'type': 'private-secret'}))
    probe.record_event(events, b'not a plist')
    assert events == ['playbackState:playing', 'error:NSURLErrorDomain:-1004', 'error:other-domain:12']


def test_property_diagnostics_do_not_retain_receiver_payloads():
    def wrap(message):
        inner = plistlib.dumps(message, fmt=plistlib.FMT_BINARY)
        return plistlib.dumps({'params': {'data': inner}}, fmt=plistlib.FMT_BINARY)
    properties = {}
    probe.record_property(properties, wrap({'type': 'property', 'kind': 'response',
        'messageID': 31001, 'value': True, 'private': 'do-not-record'}))
    probe.record_property(properties, wrap({'type': 'property', 'kind': 'response',
        'messageID': 31002, 'value': [{'url': 'private', 'code': -1}]}))
    probe.record_property(properties, wrap({'type': 'property', 'kind': 'response',
        'messageID': 999, 'value': 'private'}))
    assert properties == {'video_enabled': 'true', 'error_log': 'contains entries', 'error_codes': [-1]}
    assert 'private' not in repr(properties)


def test_clienthello_cipher_diagnostic_uses_real_openssl_clienthello():
    import ssl
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers('PSK-AES128-CBC-SHA256')
    context.set_psk_client_callback(lambda hint: (None, b'x' * 16))
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = context.wrap_bio(incoming, outgoing, server_side=False)
    with pytest.raises(ssl.SSLWantReadError):
        client.do_handshake()
    record = outgoing.read()
    assert record[0] == 22
    assert 0x00ae in probe.clienthello_cipher_ids(record[5:])
    assert probe.clienthello_cipher_ids(record[5:20]) is None
    altered = record[5:].replace(b'\x00\xae', b'\x00\x2f')
    assert 0x00ae not in probe.clienthello_cipher_ids(altered)


def test_tls_relay_only_accepts_selected_tv_and_forwards_hello(monkeypatch):
    import ssl
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers('PSK-AES128-CBC-SHA256')
    context.set_psk_client_callback(lambda hint: (None, b'x' * 16))
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = context.wrap_bio(incoming, outgoing, server_side=False)
    with pytest.raises(ssl.SSLWantReadError): client.do_handshake()
    record = outgoing.read()
    class Writer:
        def __init__(self, peer=None): self.peer, self.data, self.closed = peer, bytearray(), False
        def get_extra_info(self, key): return self.peer
        def write(self, data): self.data.extend(data)
        async def drain(self): pass
        def close(self): self.closed = True
    async def exercise():
        backend_reader = asyncio.StreamReader()
        backend_reader.feed_eof()
        backend = Writer()
        connector = AsyncMock(return_value=(backend_reader, backend))
        monkeypatch.setattr(asyncio, 'open_connection', connector)
        server = probe.TestMediaServer('192.168.1.5', '/not-opened.mp4', tls_key=b'k' * 16)
        reader = asyncio.StreamReader()
        reader.feed_data(record)
        reader.feed_eof()
        writer = Writer(('192.168.1.5', 1234))
        await server._relay_tls(reader, writer, 12345)
        assert backend.data == record and backend.closed and writer.closed
        assert server.tls_connections == 1 and server.tls_psk_cipher_offered == 1
        connector.assert_awaited_once_with('127.0.0.1', 12345)
        unwanted = Writer(('192.168.1.6', 1234))
        await server._relay_tls(asyncio.StreamReader(), unwanted, 12345)
        assert unwanted.closed and server.tls_connections == 1
        assert connector.await_count == 1
    asyncio.run(exercise())


def test_probe_requires_idle_confirmation_before_reading_configuration(capsys):
    assert probe.main(['--config', '/not-used']) == 2
    assert 'idle TV' in capsys.readouterr().out


def test_cli_reports_only_sanitized_result(tmp_path, monkeypatch, capsys):
    config_file = tmp_path / 'config.json'
    config_file.write_text(json.dumps({'targets': [{'type': 'airplay', 'addr': '192.168.1.5',
        'identifier': 'secret-id', 'airplay_credentials': '01:02:03:04'}]}))
    monkeypatch.setattr(probe.tempfile, 'gettempdir', lambda: str(tmp_path))
    monkeypatch.setenv('XDG_CACHE_HOME', str(tmp_path / 'cache'))
    monkeypatch.setattr(probe, 'dependency_error', lambda: None)
    monkeypatch.setattr(probe.logging, 'disable', lambda *args: None)
    async def failure(target):
        return {'ok': False, 'stage': 'setting up the candidate video control stream',
                'error': 'HttpError HTTP 400'}
    monkeypatch.setattr(probe, 'probe_target', failure)
    assert probe.main(['--config', str(config_file), '--tv-idle']) == 1
    output = capsys.readouterr().out
    assert 'HttpError HTTP 400' in output
    for sensitive in ('192.168.1.5', 'secret-id', '01:02:03:04', str(config_file)):
        assert sensitive not in output
