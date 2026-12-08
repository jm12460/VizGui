"""AirPlay discovery is read-only and does not require pyatv at import time."""
import asyncio
import sys
import types

from vizgui import airplay


def test_discover_filters_receivers_and_reports_identity(monkeypatch):
    monkeypatch.setattr(airplay, 'dependency_error', lambda: None)
    protocol = object()
    calls = []
    class Device:
        name = 'Living room'
        address = '192.0.2.1'
        identifier = 'airplay-id'
        def get_service(self, kind):
            assert kind is protocol
            return object()
    async def scan(loop, **kwargs):
        assert loop is asyncio.get_running_loop()
        calls.append(kwargs)
        return [Device()]
    monkeypatch.setitem(sys.modules, 'pyatv', types.SimpleNamespace(scan=scan))
    monkeypatch.setitem(sys.modules, 'pyatv.const', types.SimpleNamespace(Protocol=types.SimpleNamespace(AirPlay=protocol)))
    assert airplay.discover(timeout=2) == {'devices': [{'name': 'Living room', 'address': '192.0.2.1', 'identifier': 'airplay-id'}], 'error': None}
    assert calls == [{'timeout': 2, 'protocol': protocol}]


def test_discover_reports_network_error(monkeypatch):
    monkeypatch.setattr(airplay, 'dependency_error', lambda: None)
    async def scan(*args, **kwargs):
        raise OSError('network unavailable')
    monkeypatch.setitem(sys.modules, 'pyatv', types.SimpleNamespace(scan=scan))
    monkeypatch.setitem(sys.modules, 'pyatv.const', types.SimpleNamespace(Protocol=types.SimpleNamespace(AirPlay=object())))
    result = airplay.discover()
    assert result['devices'] == []
    assert 'network unavailable' in result['error']


def test_known_incompatible_srp_is_blocked_before_discovery(monkeypatch):
    versions = {'pyatv': '0.18.0', 'srptools': '2.0.0'}
    monkeypatch.setattr(airplay.metadata, 'version', lambda name: versions[name])
    result = airplay.discover()
    assert result['devices'] == []
    assert 'srptools==1.0.1' in result['error']
    versions['srptools'] = '1.0.1'
    assert airplay.dependency_error() is None


def test_pairing_session_preserves_handler_and_returns_credentials():
    class Handler:
        device_provides_pin = True
        has_paired = False
        service = types.SimpleNamespace(credentials=None)
        closed = False
        async def begin(self):
            pass
        def pin(self, pin):
            self.code = pin
        async def finish(self):
            self.has_paired = True
            self.service.credentials = 'test-credential'
        async def close(self):
            self.closed = True
    async def exercise():
        handler = Handler()
        session = airplay.PairingSession(handler)
        assert await session.begin() is True
        assert await session.finish('0123') == 'test-credential'
        assert handler.code == 123
        await session.close()
        await session.close()
        assert handler.closed
    asyncio.run(exercise())


def test_pairing_failure_never_returns_credentials():
    import pytest
    class Handler:
        device_provides_pin = True
        has_paired = False
        service = types.SimpleNamespace(credentials='stale')
        async def begin(self): pass
        def pin(self, pin): pass
        async def finish(self): pass
        async def close(self): pass
    async def exercise():
        session = airplay.PairingSession(Handler())
        await session.begin()
        with pytest.raises(ValueError):
            await session.finish('bad')
        with pytest.raises(RuntimeError, match='did not complete'):
            await session.finish('1234')
        await session.close()
    asyncio.run(exercise())


def test_playback_session_waits_for_stream_and_releases_connection():
    class Stream:
        def __init__(self):
            self.started = asyncio.Event()
            self.finished = False
        async def play_url(self, path, **kwargs):
            assert path == '/media/video.mp4'
            assert kwargs['position'] == 12
            self.started.set()
            try:
                await asyncio.Future()
            finally:
                self.finished = True
    class Device:
        def __init__(self):
            self.stream = Stream()
            self.closed = False
        def close(self):
            self.closed = True
            return set()
    async def exercise():
        device = Device()
        session = airplay.PlaybackSession(device)
        session._play = lambda path, position: device.stream.play_url(path, position=position)
        task = session.start('/media/video.mp4', position=12)
        await device.stream.started.wait()
        assert not task.done()
        await session.close()
        assert task.cancelled() and device.stream.finished and device.closed
        await session.close()
    asyncio.run(exercise())


def test_pairing_diagnostic_never_includes_exception_messages():
    class HttpError(Exception):
        status_code = 403
    try:
        try:
            raise HttpError('private-token and PIN 1234')
        except HttpError as exc:
            raise RuntimeError('secret credential') from exc
    except RuntimeError as exc:
        result = airplay.pairing_error(exc, 'finishing')
    assert result == 'AirPlay pairing failed during finishing (RuntimeError → HttpError HTTP 403).'
    assert '1234' not in result and 'secret' not in result and 'private-token' not in result


def test_only_timeout_errors_are_retryable():
    try:
        try:
            raise TimeoutError('private details')
        except TimeoutError as inner:
            raise RuntimeError('wrapped') from inner
    except RuntimeError as error:
        assert airplay.is_timeout(error)
    assert not airplay.is_timeout(ValueError('invalid pairing code'))


def test_timeout_diagnostic_shows_only_known_endpoint():
    safe = TimeoutError('no response to POST /pair-verify (HTTP/1.1)')
    assert airplay.error_details(safe) == 'TimeoutError POST /pair-verify'
    secret = TimeoutError('no response to POST /play?token=private (HTTP/1.1)')
    assert airplay.error_details(secret) == 'TimeoutError'
