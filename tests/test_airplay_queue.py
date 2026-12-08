"""Offline validation of candidate AirPlay queue messages; no device I/O."""
import plistlib
import uuid
import pytest

from vizgui.playback import airplay_queue as queue


def test_setup_and_response_require_one_valid_control_stream():
    setup = queue.stream_setup('11c4a812-85aa-4f3b-9cf0-0436e4de745d',
                               'c123a812-85aa-4f3b-9cf0-0436e4de745d')
    assert setup['streams'][0]['type'] == 130
    assert setup['streams'][0]['clientTypeUUID'] == queue.VIDEO_CLIENT_TYPE
    assert queue.stream_id({'streams': [{'type': 130, 'streamID': 17}]}) == 17
    for response in ({}, {'streams': [{'type': 130, 'streamID': True}]},
                     {'streams': [{'type': 130, 'streamID': 0}]},
                     {'streams': [{'type': 130, 'streamID': 1}, {'type': 130, 'streamID': 2}]}):
        with pytest.raises(ValueError):
            queue.stream_id(response)


def test_sender_style_video_control_channel_uses_matching_sender_identity():
    setup = queue.stream_setup('11c4a812-85aa-4f3b-9cf0-0436e4de745d',
                               'AA:BB:CC:DD:EE:FF', sender_style=True)
    stream = setup['streams'][0]
    assert stream['channelID'] == 'AA:BB:CC:DD:EE:FF-RCS-1'
    assert stream['type'] == 130 and stream['controlType'] == 1
    assert 'sessionType' not in stream and 'wantsDedicatedSocket' not in stream
    with pytest.raises(ValueError):
        queue.stream_setup(uuid.uuid4(), 'bad-id', sender_style=True)


def test_queue_message_contains_only_requested_url_and_nested_plist():
    url = 'http://192.0.2.1:1234/opaque-token.mp4'
    outer = plistlib.loads(queue.queue_insert(url, tls_enabled=False))
    inner = plistlib.loads(outer['params']['data'])
    assert inner['type'] == 'insertPlayQueueItem'
    assert inner['item']['Content-Location'] == url
    assert inner['item']['IsTLSEnabled'] is False
    assert inner['item']['Start-Position-Seconds'] == 0.0
    assert 'Start-Position' not in inner['item']
    assert str(uuid.UUID(inner['item']['uuid'])).upper() == inner['item']['uuid']


def test_queue_items_get_unique_identifiers_and_reject_invalid_ids():
    def identifier():
        outer = plistlib.loads(queue.queue_insert('http://example.test/a.mp4', tls_enabled=False))
        return plistlib.loads(outer['params']['data'])['item']['uuid']
    assert identifier() != identifier()
    with pytest.raises(ValueError):
        queue.queue_insert('http://example.test/a.mp4', tls_enabled=False, item_id='bad')


@pytest.mark.parametrize('url,tls', [
    ('file:///home/user/video.mp4', False), ('http://user:secret@example.com/v', False),
    ('http://example.com/v#fragment', False), ('http://example.com/v', True),
    ('http://example.com:99999/v', False),
])
def test_queue_rejects_invalid_or_mismatched_urls(url, tls):
    with pytest.raises(ValueError):
        queue.queue_insert(url, tls_enabled=tls)


def test_standard_https_can_use_no_airplay_psk():
    outer = plistlib.loads(queue.queue_insert('https://example.test/video.mp4', tls_enabled=False))
    item = plistlib.loads(outer['params']['data'])['item']
    assert item['Content-Location'].startswith('https://')
    assert item['IsTLSEnabled'] is False


def test_video_intent_is_explicit_only_when_requested():
    outer = plistlib.loads(queue.queue_insert('http://example.test/test.m3u8',
                                             tls_enabled=False, audio_only=False))
    assert plistlib.loads(outer['params']['data'])['item']['audioOnly'] is False
    outer = plistlib.loads(queue.queue_insert('http://example.test/test.m3u8', tls_enabled=False))
    assert 'audioOnly' not in plistlib.loads(outer['params']['data'])['item']
    with pytest.raises(ValueError):
        queue.queue_insert('http://example.test/test.m3u8', tls_enabled=False, audio_only='false')


def test_hls_streaming_item_is_explicit_and_validated():
    outer = plistlib.loads(queue.queue_insert('http://example.test/master.m3u8',
                                             tls_enabled=False, media_type='streaming'))
    assert plistlib.loads(outer['params']['data'])['item']['mediaType'] == 'streaming'
    with pytest.raises(ValueError):
        queue.queue_insert('http://example.test/master.m3u8', tls_enabled=False, media_type='other')


def test_diagnostic_property_command_is_read_only_and_bounded():
    outer = plistlib.loads(queue.property_command('playbackErrorLog', 31002))
    inner = plistlib.loads(outer['params']['data'])
    assert inner == {'type': 'property', 'kind': 'request', 'property': 'playbackErrorLog',
                     'messageID': 31002}
    with pytest.raises(ValueError): queue.property_command('stop', 1)
    with pytest.raises(ValueError): queue.property_command('hasEnabledVideo', True)


def test_session_orders_setup_and_one_submission_without_claiming_playback():
    import asyncio
    class Transport:
        def __init__(self): self.events = []
        async def setup(self, body):
            self.events.append(('setup', body))
            return {'streams': [{'type': 130, 'streamID': 17}]}
        async def command(self, stream, payload):
            self.events.append(('command', stream, plistlib.loads(payload)))
        async def close(self): self.events.append(('close',))
    async def exercise():
        transport = Transport()
        session = queue.QueueSession(transport, '11c4a812-85aa-4f3b-9cf0-0436e4de745d',
                                     'c123a812-85aa-4f3b-9cf0-0436e4de745d')
        with pytest.raises(RuntimeError):
            await session.submit('https://example.test/file', tls_enabled=True)
        await session.open()
        assert session.state == 'ready'
        await session.submit('https://example.test/file', tls_enabled=True)
        assert session.state == 'submitted'  # not a claim of receiver playback
        with pytest.raises(RuntimeError):
            await session.submit('https://example.test/file', tls_enabled=True)
        await session.close()
        await session.close()
        assert [item[0] for item in transport.events] == ['setup', 'command', 'close']
        assert transport.events[1][1] == 17
    asyncio.run(exercise())


def test_cancelled_queue_submission_is_never_automatically_retried():
    import asyncio
    class Transport:
        def __init__(self): self.started = asyncio.Event(); self.count = 0; self.closed = 0
        async def setup(self, body): return {'streams': [{'type': 130, 'streamID': 2}]}
        async def command(self, stream, payload):
            self.count += 1
            self.started.set()
            await asyncio.Future()
        async def close(self): self.closed += 1
    async def exercise():
        transport = Transport()
        session = queue.QueueSession(transport, '11c4a812-85aa-4f3b-9cf0-0436e4de745d',
                                     'c123a812-85aa-4f3b-9cf0-0436e4de745d')
        await session.open()
        task = asyncio.create_task(session.submit('http://example.test/media', tls_enabled=False))
        await transport.started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert session.state == 'uncertain'
        with pytest.raises(RuntimeError):
            await session.submit('http://example.test/media', tls_enabled=False)
        await session.close()
        assert transport.count == 1 and transport.closed == 1
    asyncio.run(exercise())


def test_candidate_transport_sends_control_stream_without_assuming_playback():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    async def exercise():
        setup_reply = plistlib.dumps({'streams': [{'type': 130, 'streamID': 5}]},
                                     fmt=plistlib.FMT_BINARY)
        rtsp = SimpleNamespace(setup=AsyncMock(return_value=SimpleNamespace(code=200, body=setup_reply)),
                               exchange=AsyncMock(return_value=SimpleNamespace(code=200)))
        close = AsyncMock()
        session = queue.QueueSession(queue.QueueTransport(rtsp, close),
                                     '11c4a812-85aa-4f3b-9cf0-0436e4de745d',
                                     'c123a812-85aa-4f3b-9cf0-0436e4de745d')
        await session.open()
        await session.submit('http://example.test/video.mp4', tls_enabled=False)
        args = rtsp.exchange.call_args
        assert args.args == ('POST',)
        assert args.kwargs['uri'] == '/command'
        assert args.kwargs['headers']['X-Apple-StreamID'] == '5'
        command = plistlib.loads(plistlib.loads(args.kwargs['body'])['params']['data'])
        assert command['type'] == 'insertPlayQueueItem'
        assert session.state == 'submitted'
        await session.close()
        close.assert_awaited_once()
        assert rtsp.exchange.await_count == 1  # close sends no receiver-wide stop
    asyncio.run(exercise())


def test_candidate_transport_rejects_malformed_response_and_sends_no_command():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    async def exercise():
        rtsp = SimpleNamespace(setup=AsyncMock(return_value=SimpleNamespace(code=200, body=b'bad')),
                               exchange=AsyncMock())
        close = AsyncMock()
        session = queue.QueueSession(queue.QueueTransport(rtsp, close),
                                     '11c4a812-85aa-4f3b-9cf0-0436e4de745d',
                                     'c123a812-85aa-4f3b-9cf0-0436e4de745d')
        with pytest.raises(ValueError):
            await session.open()
        assert session.state == 'uncertain'
        rtsp.exchange.assert_not_awaited()
        await session.close()
        close.assert_awaited_once()
    asyncio.run(exercise())


def test_transport_does_not_send_commands_on_wrong_channel():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    async def exercise():
        body = plistlib.dumps({'streams': [{'type': 130, 'streamID': 5, 'dataPort': 12345}]},
                              fmt=plistlib.FMT_BINARY)
        rtsp = SimpleNamespace(setup=AsyncMock(return_value=SimpleNamespace(code=200, body=body)),
                               exchange=AsyncMock())
        transport = queue.QueueTransport(rtsp, AsyncMock())
        session = queue.QueueSession(transport, uuid.uuid4(), uuid.uuid4())
        await session.open()
        assert transport.dedicated_port == 12345
        with pytest.raises(RuntimeError, match='separate control channel'):
            await session.submit('http://example.test/video.mp4', tls_enabled=False)
        rtsp.exchange.assert_not_awaited()
        await session.close()
    asyncio.run(exercise())


def test_start_playback_is_only_sent_once_after_queue_insert():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    async def exercise():
        setup = AsyncMock(return_value={'streams': [{'type': 130, 'streamID': 5}]})
        command = AsyncMock()
        transport = SimpleNamespace(setup=setup, command=command, close=AsyncMock())
        session = queue.QueueSession(transport, uuid.uuid4(), uuid.uuid4())
        await session.open()
        with pytest.raises(RuntimeError):
            await session.start_playback()
        await session.submit('http://example.test/video.mp4', tls_enabled=False)
        await session.start_playback()
        body = command.await_args.args[1]
        assert plistlib.loads(plistlib.loads(body)['params']['data']) == {'type': 'setRate', 'rate': 1.0}
        with pytest.raises(RuntimeError):
            await session.start_playback()
        assert command.await_count == 2
        await session.close()
    asyncio.run(exercise())


def test_queue_close_can_retry_failed_cleanup_without_sending_stop():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    async def exercise():
        setup_reply = plistlib.dumps({'streams': [{'type': 130, 'streamID': 5}]},
                                     fmt=plistlib.FMT_BINARY)
        rtsp = SimpleNamespace(setup=AsyncMock(return_value=SimpleNamespace(code=200, body=setup_reply)),
                               exchange=AsyncMock())
        close = AsyncMock(side_effect=[OSError('cleanup failed'), None])
        session = queue.QueueSession(queue.QueueTransport(rtsp, close),
                                     '11c4a812-85aa-4f3b-9cf0-0436e4de745d',
                                     'c123a812-85aa-4f3b-9cf0-0436e4de745d')
        await session.open()
        with pytest.raises(OSError): await session.close()
        assert session.state == 'close_failed'
        with pytest.raises(RuntimeError):
            await session.submit('http://example.test/media', tls_enabled=False)
        await session.close()
        assert session.state == 'closed' and close.await_count == 2
        rtsp.exchange.assert_not_awaited()
    asyncio.run(exercise())
