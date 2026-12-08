"""Experimental TLS-PSK context for offline AirPlay transport development.

Not wired into playback: the Vizio's PSK derivation and identity are unknown.
Callers must obtain a key through a verified receiver session; never log it.
"""
import secrets
import ssl
import asyncio


def server_context(identity, key, *, on_identity=None):
    """Build a TLS 1.2 PSK-only server context for one identity and 128-bit key."""
    if identity is not None and (not isinstance(identity, str) or not identity or not identity.isascii() or '\x00' in identity):
        raise ValueError('Invalid TLS-PSK identity')
    if not isinstance(key, bytes) or len(key) != 16:
        raise ValueError('TLS-PSK key must be 16 bytes')
    if not hasattr(ssl.SSLContext, 'set_psk_server_callback'):
        raise RuntimeError('This Python build does not support TLS-PSK')
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.maximum_version = ssl.TLSVersion.TLSv1_2
    context.set_ciphers('PSK-AES128-CBC-SHA256:PSK-AES128-GCM-SHA256:'
                        'PSK-AES256-GCM-SHA384:PSK-AES256-CBC-SHA384:'
                        'PSK-CHACHA20-POLY1305')

    def select_key(provided_identity):
        if on_identity is not None:
            on_identity(provided_identity in (None, ''))
        if identity is None:
            return key if provided_identity in (None, '') else b''
        if (isinstance(provided_identity, str) and provided_identity.isascii()
                and secrets.compare_digest(provided_identity, identity)):
            return key
        return b''

    context.set_psk_server_callback(select_key)
    return context


class PskMediaServer:
    """Serve exactly one local file over TLS-PSK with an opaque URL.

    The caller supplies a verified session identity and key. This class does not
    derive, persist or log either value and is not wired into live playback.
    """
    def __init__(self, path, bind_address, *, identity, key):
        import ipaddress
        import os
        if not isinstance(path, str) or not os.path.isfile(path):
            raise ValueError('Media file is not available')
        address = ipaddress.IPv4Address(bind_address)
        if address.is_unspecified or address.is_multicast:
            raise ValueError('A specific unicast address is required')
        self._path = os.path.realpath(path)
        self._address = str(address)
        self._ssl = server_context(identity, key)
        self._runner = None
        self._closed = False
        self._lock = asyncio.Lock()
        self.url = None
        self.request_received = False

    async def start(self):
        async with self._lock:
            return await self._start_locked()

    async def _start_locked(self):
        import os
        from aiohttp import web
        if self._closed or self._runner is not None:
            raise RuntimeError('Media server cannot be started')
        extension = os.path.splitext(self._path)[1].lower()
        if extension not in ('.mp4', '.m4v', '.mov'):
            extension = '.mp4'
        route = '/' + secrets.token_urlsafe(32) + extension
        app = web.Application()
        async def serve_file(request):
            self.request_received = True
            return web.FileResponse(self._path, headers={'Cache-Control': 'no-store'})
        app.router.add_get(route, serve_file)
        runner = web.AppRunner(app, access_log=None)
        self._runner = runner
        try:
            await runner.setup()
            site = web.TCPSite(runner, self._address, 0, ssl_context=self._ssl)
            await site.start()
            port = runner.addresses[0][1]
            self.url = f'https://{self._address}:{port}{route}'
        except BaseException:
            self._closed = True
            await runner.cleanup()
            self._runner = None
            raise
        return self.url

    async def close(self):
        async with self._lock:
            if self._closed and self._runner is None:
                return
            self._closed = True
            self.url = None
            if self._runner:
                await self._runner.cleanup()
                self._runner = None
