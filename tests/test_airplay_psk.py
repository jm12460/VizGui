"""Exercise candidate TLS-PSK transport entirely in memory; no network."""
import ssl
import pytest

from vizgui.playback.airplay_psk import server_context

pytestmark = pytest.mark.skipif(not hasattr(ssl.SSLContext, 'set_psk_server_callback')
                                or not hasattr(ssl.SSLContext, 'set_psk_client_callback'),
                                reason='Python TLS-PSK support is unavailable')


def handshake(server, client):
    ci, co, si, so = ssl.MemoryBIO(), ssl.MemoryBIO(), ssl.MemoryBIO(), ssl.MemoryBIO()
    peer = client.wrap_bio(ci, co, server_side=False)
    host = server.wrap_bio(si, so, server_side=True)
    complete = [False, False]
    for _ in range(30):
        for i, obj in enumerate((peer, host)):
            if not complete[i]:
                try:
                    obj.do_handshake()
                    complete[i] = True
                except ssl.SSLWantReadError:
                    pass
        if co.pending:
            si.write(co.read())
        if so.pending:
            ci.write(so.read())
        if all(complete):
            return peer, host
    raise AssertionError('TLS handshake did not finish')


def client_context(identity, key):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    context.minimum_version = context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers('PSK-AES128-CBC-SHA256')
    context.set_psk_client_callback(lambda hint: (identity, key))
    return context


def test_authenticated_psk_handshake_requires_matching_identity_and_key():
    key = b'x' * 16
    try:
        server = server_context('test-identity', key)
        client = client_context('test-identity', key)
    except ssl.SSLError as exc:
        pytest.skip(f'OpenSSL PSK cipher unavailable: {type(exc).__name__}')
    peer, host = handshake(server, client)
    assert peer.version() == host.version() == 'TLSv1.2'
    assert peer.cipher()[0] == 'PSK-AES128-CBC-SHA256'
    with pytest.raises(ssl.SSLError):
        handshake(server_context('test-identity', key), client_context('wrong', key))
    with pytest.raises(ssl.SSLError):
        handshake(server_context('test-identity', key), client_context('test-identity', b'y' * 16))


def test_empty_identity_psk_handshake_rejects_other_identities():
    key = b'x' * 16
    seen = []
    peer, host = handshake(server_context(None, key, on_identity=seen.append), client_context(None, key))
    assert peer.version() == host.version() == 'TLSv1.2'
    assert seen == [True]
    with pytest.raises(ssl.SSLError):
        handshake(server_context(None, key, on_identity=seen.append), client_context('wrong', key))
    assert seen == [True, False]


def test_psk_server_accepts_a_gcm_client():
    key = b'x' * 16
    client = client_context(None, key)
    client.set_ciphers('PSK-AES128-GCM-SHA256')
    peer, host = handshake(server_context(None, key), client)
    assert peer.cipher()[0] == host.cipher()[0] == 'PSK-AES128-GCM-SHA256'


@pytest.mark.parametrize('identity,key', [('', b'x' * 16), ('bad\x00id', b'x' * 16),
                                          ('é', b'x' * 16), ('name', b'too-short')])
def test_invalid_psk_inputs_are_rejected(identity, key):
    with pytest.raises(ValueError):
        server_context(identity, key)


def test_media_server_is_tls_only_and_exposes_one_opaque_file(tmp_path, monkeypatch):
    import asyncio
    from aiohttp import web
    from vizgui.playback.airplay_psk import PskMediaServer

    source = tmp_path / 'private episode.mp4'
    source.write_bytes(b'video')
    captured = {}
    class Runner:
        def __init__(self, app, access_log):
            assert access_log is None
            captured['app'] = app
            self.addresses = [('192.0.2.3', 9876)]
        async def setup(self): pass
        async def cleanup(self): captured['cleanups'] = captured.get('cleanups', 0) + 1
    class Site:
        def __init__(self, runner, address, port, ssl_context):
            assert (address, port) == ('192.0.2.3', 0)
            assert isinstance(ssl_context, ssl.SSLContext)
        async def start(self): pass
    monkeypatch.setattr(web, 'AppRunner', Runner)
    monkeypatch.setattr(web, 'TCPSite', Site)
    async def exercise():
        server = PskMediaServer(str(source), '192.0.2.3', identity='test', key=b'x' * 16)
        url = await server.start()
        resources = list(captured['app'].router.resources())
        assert len(resources) == 1
        assert url == 'https://192.0.2.3:9876' + resources[0].canonical
        assert 'private' not in url and url.endswith('.mp4')
        assert not server.request_received
        handler = next(route.handler for route in resources[0] if route.method == 'GET')
        response = await handler(None)
        assert isinstance(response, web.FileResponse) and server.request_received
        await server.close()
        await server.close()
        assert captured['cleanups'] == 1 and server.url is None and source.exists()
    asyncio.run(exercise())


def test_media_server_cleans_up_if_listener_fails(tmp_path, monkeypatch):
    import asyncio
    from aiohttp import web
    from vizgui.playback.airplay_psk import PskMediaServer
    source = tmp_path / 'movie.mp4'
    source.write_bytes(b'video')
    cleaned = []
    class Runner:
        def __init__(self, app, access_log): pass
        async def setup(self): pass
        async def cleanup(self): cleaned.append(True)
    class Site:
        def __init__(self, *args, **kwargs): pass
        async def start(self): raise OSError('listener error')
    monkeypatch.setattr(web, 'AppRunner', Runner)
    monkeypatch.setattr(web, 'TCPSite', Site)
    async def exercise():
        server = PskMediaServer(str(source), '192.0.2.3', identity='test', key=b'x' * 16)
        with pytest.raises(OSError): await server.start()
        assert cleaned == [True] and server.url is None
        with pytest.raises(RuntimeError): await server.start()
        await server.close()
        assert cleaned == [True]
    asyncio.run(exercise())


def test_close_during_start_cannot_leave_listener_running(tmp_path, monkeypatch):
    import asyncio
    from aiohttp import web
    from vizgui.playback.airplay_psk import PskMediaServer
    source = tmp_path / 'movie.mp4'
    source.write_bytes(b'video')
    async def exercise():
        started = asyncio.Event()
        release = asyncio.Event()
        cleaned = []
        class Runner:
            def __init__(self, app, access_log): self.addresses = [('192.0.2.3', 1234)]
            async def setup(self): pass
            async def cleanup(self): cleaned.append(True)
        class Site:
            def __init__(self, *args, **kwargs): pass
            async def start(self):
                started.set()
                await release.wait()
        monkeypatch.setattr(web, 'AppRunner', Runner)
        monkeypatch.setattr(web, 'TCPSite', Site)
        server = PskMediaServer(str(source), '192.0.2.3', identity='test', key=b'x' * 16)
        starting = asyncio.create_task(server.start())
        await started.wait()
        closing = asyncio.create_task(server.close())
        await asyncio.sleep(0)
        assert not closing.done()
        release.set()
        await starting
        await closing
        assert cleaned == [True] and server.url is None
        with pytest.raises(RuntimeError): await server.start()
    asyncio.run(exercise())


def test_close_can_retry_after_cleanup_failure(tmp_path, monkeypatch):
    import asyncio
    from aiohttp import web
    from vizgui.playback.airplay_psk import PskMediaServer
    source = tmp_path / 'movie.mp4'
    source.write_bytes(b'video')
    attempts = []
    class Runner:
        def __init__(self, app, access_log): self.addresses = [('192.0.2.3', 1234)]
        async def setup(self): pass
        async def cleanup(self):
            attempts.append(1)
            if len(attempts) == 1: raise OSError('temporary cleanup failure')
    class Site:
        def __init__(self, *args, **kwargs): pass
        async def start(self): pass
    monkeypatch.setattr(web, 'AppRunner', Runner)
    monkeypatch.setattr(web, 'TCPSite', Site)
    async def exercise():
        server = PskMediaServer(str(source), '192.0.2.3', identity='test', key=b'x' * 16)
        await server.start()
        with pytest.raises(OSError): await server.close()
        assert server.url is None
        await server.close()
        assert len(attempts) == 2
    asyncio.run(exercise())
