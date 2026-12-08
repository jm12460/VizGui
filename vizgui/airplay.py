"""AirPlay device discovery for the experimental desktop integration.

Import pyatv lazily so existing Cast and VLC installations do not require it.
Discovery never connects to, pairs with, or controls a receiver.
"""
import asyncio
import contextvars
from importlib import metadata
import threading


_airplay_playback_timeout = contextvars.ContextVar('vizgui_airplay_playback_timeout', default=False)
_airplay_playback_metrics = contextvars.ContextVar('vizgui_airplay_playback_metrics', default=None)
_timeout_install_lock = threading.Lock()
_OPTIONAL_AIRPLAY_PROPERTIES = frozenset({
    '/setProperty?isInterestedInDateRange', '/setProperty?actionAtItemEnd',
    '/setProperty?forwardEndTime', '/setProperty?reverseEndTime',
})


def _install_playback_timeout():
    """Scope longer waits and safe request diagnostics to our playback task.

    pyatv's HttpConnection uses a 10-second timeout that cannot be configured
    through its public streaming API. Its module-level timeout helper is shared,
    so the wrapper changes behavior only in the opted-in asyncio context.
    """
    from pyatv.support import http
    from pyatv.support import rtsp
    from pyatv import exceptions
    from pyatv.protocols.airplay import player
    with _timeout_install_lock:
        original = http.async_timeout
        if not getattr(original, '_vizgui_airplay_timeout', False):
            def scoped_timeout(seconds):
                if _airplay_playback_timeout.get() and seconds == 10:
                    seconds = 35
                return original(seconds)
            scoped_timeout._vizgui_airplay_timeout = True
            http.async_timeout = scoped_timeout
        original_request = http.HttpConnection.send_and_receive
        if not getattr(original_request, '_vizgui_airplay_request', False):
            async def scoped_request(connection, method, uri, *args, **kwargs):
                try:
                    response = await original_request(connection, method, uri, *args, **kwargs)
                    metrics = _airplay_playback_metrics.get()
                    if (_airplay_playback_timeout.get() and metrics is not None
                            and method == 'POST' and uri == '/play'
                            and type(response.code) is int):
                        metrics['play_response'] = response.code
                        if response.code == 404:
                            # pyatv normally checks /play only after sending
                            # several controls, masking the original failure.
                            raise exceptions.HttpError('AirPlay play endpoint not found', 404)
                    return response
                except Exception as exc:
                    if _airplay_playback_timeout.get():
                        label = _safe_request_label(method, uri, kwargs.get('protocol', 'HTTP/1.1'))
                        try:
                            exc._vizgui_airplay_request = label
                        except Exception:
                            pass
                    raise
            scoped_request._vizgui_airplay_request = True
            http.HttpConnection.send_and_receive = scoped_request
        original_exchange = rtsp.RtspSession.exchange
        if not getattr(original_exchange, '_vizgui_airplay_optional', False):
            async def scoped_exchange(session, method, uri=None, *args, **kwargs):
                sequence = session.cseq
                try:
                    return await original_exchange(session, method, uri, *args, **kwargs)
                except exceptions.HttpError as exc:
                    if (_airplay_playback_timeout.get() and method == 'PUT'
                            and uri in _OPTIONAL_AIRPLAY_PROPERTIES and exc.status_code == 501):
                        # pyatv ignores the return values of these optional
                        # properties. Its exchange leaves the sequence entry
                        # behind when the HTTP layer raises; remove only ours.
                        session.requests.pop(sequence, None)
                        return None
                    if (_airplay_playback_timeout.get() and method == 'POST'
                            and uri == '/rate?value=1.000000' and exc.status_code == 404):
                        metrics = _airplay_playback_metrics.get() or {}
                        code = metrics.get('play_response')
                        # pyatv defers checking /play until after /rate. Report
                        # a rejected /play first instead of masking it with 404.
                        if type(code) is int and 400 <= code <= 599:
                            session.requests.pop(sequence, None)
                            rejected = exceptions.HttpError('AirPlay play request rejected', code)
                            rejected._vizgui_airplay_request = 'HTTP POST /play'
                            raise rejected from exc
                        if type(code) is int and 200 <= code <= 299:
                            # Some receivers expose video control via HTTP rather
                            # than RTSP. Try it only after our /play was accepted.
                            from pyatv.protocols.raop.protocols.airplayv2 import HEADERS
                            session.requests.pop(sequence, None)
                            response = await session.connection.post(uri, headers=HEADERS,
                                                                     allow_error=True)
                            if 200 <= response.code < 300:
                                return response
                            rejected = exceptions.HttpError('AirPlay HTTP rate request rejected',
                                                            response.code)
                            rejected._vizgui_airplay_request = 'HTTP POST /rate'
                            raise rejected from exc
                    raise
            scoped_exchange._vizgui_airplay_optional = True
            rtsp.RtspSession.exchange = scoped_exchange
        original_timing = player.TimingServer
        if not getattr(original_timing, '_vizgui_airplay_timing', False):
            class ObservedTimingServer(original_timing):
                _vizgui_airplay_timing = True

                def __init__(self):
                    super().__init__()
                    self._vizgui_metrics = _airplay_playback_metrics.get()

                def datagram_received(self, data, addr):
                    metrics = self._vizgui_metrics
                    if metrics is not None and addr[0] == metrics['receiver']:
                        metrics['timing_received'] = True
                    return super().datagram_received(data, addr)
            player.TimingServer = ObservedTimingServer


def _safe_request_label(method, uri, protocol):
    """Return only known protocol terms, never an address, path token or query."""
    from urllib.parse import urlsplit
    method = method if method in {'GET', 'POST', 'PUT', 'SETUP', 'RECORD', 'OPTIONS', 'TEARDOWN'} else 'request'
    protocol = 'RTSP' if isinstance(protocol, str) and protocol.startswith('RTSP/') else 'HTTP'
    path = urlsplit(uri).path if isinstance(uri, str) else ''
    allowed = {'/play', '/pair-verify', '/pair-setup', '/pair-pin-start',
               '/pair-setup-pin', '/playback-info', '/info', '/setup',
               '/rate', '/setProperty', '/feedback'}
    return f'{protocol} {method}' + (f' {path}' if path in allowed else '')


def dependency_error():
    """Reject the known incompatible pairing dependency before contacting a TV."""
    try:
        pyatv_version = metadata.version('pyatv')
        srp_version = metadata.version('srptools')
    except metadata.PackageNotFoundError:
        return 'AirPlay requires pyatv and srptools; install VizGui with its airplay extra.'
    if (pyatv_version.split('.')[:2] == ['0', '18']
            and srp_version.split('.')[0].isdigit()
            and int(srp_version.split('.')[0]) >= 2):
        return ('AirPlay pairing needs srptools 1.x with pyatv 0.18. '
                'Install srptools==1.0.1 in the VizGui Python environment.')
    return None


def error_details(exc):
    """Describe exception types and HTTP status only, never messages or secrets."""
    chain = []
    seen = set()
    while exc is not None and id(exc) not in seen and len(chain) < 5:
        seen.add(id(exc))
        name = type(exc).__name__
        name = ''.join(c for c in name if c.isascii() and (c.isalnum() or c == '_'))[:80]
        status = getattr(exc, 'status_code', None)
        if type(status) is int and 100 <= status <= 599:
            name += f' HTTP {status}'
        request = getattr(exc, '_vizgui_airplay_request', None)
        if isinstance(request, str):
            name += f' {request}'
        if isinstance(exc, TimeoutError):
            # pyatv identifies an endpoint in its timeout message. Only expose
            # fixed protocol paths: arbitrary exception text may contain secrets.
            message = str(exc)
            for method in ('GET', 'POST'):
                for endpoint in ('/play', '/pair-verify', '/playback-info',
                                 '/pair-pin-start', '/pair-setup-pin', '/setup'):
                    if f'no response to {method} {endpoint} (' in message:
                        name += f' {method} {endpoint}'
                        break
        chain.append(name or 'Error')
        exc = exc.__cause__ or exc.__context__
    return ' → '.join(chain)


def pairing_error(exc, stage):
    return f"AirPlay pairing failed during {stage} ({error_details(exc)})."


def is_timeout(exc):
    """Recognize wrapped timeouts without treating other pairing failures as retryable."""
    seen = set()
    while exc is not None and id(exc) not in seen:
        if isinstance(exc, TimeoutError):
            return True
        seen.add(id(exc))
        exc = exc.__cause__ or exc.__context__
    return False


def advertised_video_versions(service):
    """Return advertised video flags, or None where discovery is inconclusive."""
    props = getattr(service, 'properties', {}) or {}
    features = props.get('ft') or props.get('features')
    if not features:
        return None
    try:
        from pyatv.protocols.airplay.utils import AirPlayFlags, parse_features
        flags = parse_features(features)
        return (bool(flags & AirPlayFlags.SupportsAirPlayVideoV1),
                bool(flags & AirPlayFlags.SupportsAirPlayVideoV2))
    except (ImportError, TypeError, ValueError):
        return None


def advertised_video_queue(service):
    """Return the queue capability, or None if its advertisement is unavailable."""
    props = getattr(service, 'properties', {}) or {}
    features = props.get('ft') or props.get('features')
    if not features:
        return None
    try:
        from pyatv.protocols.airplay.utils import AirPlayFlags, parse_features
        return bool(parse_features(features) & AirPlayFlags.SupportsAirPlayVideoPlayQueue)
    except (ImportError, TypeError, ValueError):
        return None


def discover(timeout=5):
    """Return AirPlay receivers and any discovery error without changing them."""
    error = dependency_error()
    if error:
        return {"devices": [], "error": error}
    try:
        import pyatv
        from pyatv.const import Protocol
    except ImportError:
        return {"devices": [], "error": "AirPlay support requires pyatv."}

    async def scan():
        devices = await pyatv.scan(asyncio.get_running_loop(), timeout=timeout,
                                   protocol=Protocol.AirPlay)
        result = []
        for device in devices:
            service = device.get_service(Protocol.AirPlay)
            if service is None or not device.identifier:
                continue
            found = {"name": device.name or str(device.address),
                     "address": str(device.address),
                     "identifier": device.identifier}
            advertised = advertised_video_versions(service)
            if advertised is not None:
                found['video_v1'], found['video_v2'] = advertised
            result.append(found)
        return result

    try:
        return {"devices": asyncio.run(scan()), "error": None}
    except Exception as exc:
        return {"devices": [], "error": f"AirPlay discovery failed: {exc}"}


async def _protocol_storage(device, mode):
    """Apply an explicit mode in memory, without changing pyatv's user storage."""
    if mode == 'auto':
        return None
    if mode != '1':
        raise ValueError('Unsupported AirPlay protocol mode')
    from pyatv.settings import AirPlayVersion
    from pyatv.storage.memory_storage import MemoryStorage
    storage = MemoryStorage()
    settings = await storage.get_settings(device)
    settings.protocols.raop.protocol_version = AirPlayVersion.V1
    return storage


class PairingSession:
    """A single AirPlay pairing exchange, owned by the caller's event loop.

    Credentials are returned to the caller only after successful pairing; this
    class never writes configuration or logs them. Always call close(), also on
    cancellation or error.
    """
    def __init__(self, handler):
        self._handler = handler
        self._begun = False
        self._closed = False

    @classmethod
    async def create(cls, device, mode='auto'):
        import pyatv
        from pyatv.const import PairingRequirement, Protocol
        service = device.get_service(Protocol.AirPlay)
        if service is None:
            raise ValueError("Device does not advertise AirPlay")
        if service.pairing not in (PairingRequirement.Optional, PairingRequirement.Mandatory):
            raise ValueError("This device does not support AirPlay pairing")
        storage = await _protocol_storage(device, mode)
        handler = await pyatv.pair(device, Protocol.AirPlay, asyncio.get_running_loop(),
                                   storage=storage)
        return cls(handler)

    async def begin(self):
        if self._closed or self._begun:
            raise RuntimeError("Pairing session is not available")
        await self._handler.begin()
        self._begun = True
        return self._handler.device_provides_pin

    async def finish(self, pin):
        if self._closed or not self._begun:
            raise RuntimeError("Pairing has not started")
        if not isinstance(pin, str) or not pin.isascii() or not pin.isdigit() or not 1 <= len(pin) <= 8:
            raise ValueError("Enter the numeric pairing code")
        self._handler.pin(int(pin))
        await self._handler.finish()
        if not self._handler.has_paired or not self._handler.service.credentials:
            raise RuntimeError("AirPlay pairing did not complete")
        return self._handler.service.credentials

    async def close(self):
        if not self._closed:
            self._closed = True
            await self._handler.close()


class PlaybackSession:
    """Own one pyatv connection and its long-running AirPlay stream.

    All methods must run on the same event loop. A started task means only that
    launch is in progress; it does not prove the TV is displaying video.
    """
    def __init__(self, device, receiver_address=None):
        self._device = device
        self._receiver_address = receiver_address
        self._task = None
        self._closed = False
        self.url = None
        self.phase = 'preparing media'
        self.media_requested = False
        self.metrics = {'receiver': receiver_address, 'timing_received': False}

    @classmethod
    async def connect(cls, device, credentials, mode='auto'):
        import pyatv
        from pyatv.const import Protocol
        if credentials:
            if not device.set_credentials(Protocol.AirPlay, credentials):
                raise ValueError("Device does not advertise AirPlay")
        storage = await _protocol_storage(device, mode)
        connection = await pyatv.connect(device, asyncio.get_running_loop(), storage=storage)
        return cls(connection, str(device.address))

    def start(self, path, position=0):
        if self._closed or self._task is not None:
            raise RuntimeError("AirPlay session is not available")
        if not isinstance(path, str) or not path:
            raise ValueError("A media path is required")
        self._task = asyncio.create_task(self._play(path, position))
        return self._task

    async def _play(self, path, position):
        import os
        import secrets
        from ipaddress import IPv4Address
        from aiohttp import web
        from pyatv.support import net
        if not os.path.isfile(path):
            raise ValueError("Media file is not available")
        route = net.get_local_address_reaching(IPv4Address(self._receiver_address))
        if route is None:
            raise RuntimeError("No local network interface can reach the AirPlay TV")
        address = str(route)
        token = secrets.token_urlsafe(32)
        suffix = os.path.splitext(path)[1].lower()
        if suffix not in ('.mp4', '.m4v', '.mov'):
            suffix = '.mp4'
        app = web.Application()
        async def file_response(request):
            self.media_requested = True
            return web.FileResponse(path, headers={"Cache-Control": "no-store"})
        app.router.add_get('/' + token + suffix, file_response)
        runner = web.AppRunner(app, access_log=None)
        self.phase = 'starting the media server'
        await runner.setup()
        try:
            site = web.TCPSite(runner, address, 0)
            await site.start()
            port = runner.addresses[0][1]
            self.url = f'http://{address}:{port}/{token}{suffix}'
            self.phase = 'sending video to the TV'
            _install_playback_timeout()
            timeout_context = _airplay_playback_timeout.set(True)
            metrics_context = _airplay_playback_metrics.set(self.metrics)
            try:
                await self._device.stream.play_url(self.url, position=position)
            finally:
                _airplay_playback_metrics.reset(metrics_context)
                _airplay_playback_timeout.reset(timeout_context)
        finally:
            await runner.cleanup()

    async def close(self):
        if self._closed:
            return
        self._closed = True
        if self._task is not None:
            if not self._task.done():
                self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
        pending = self._device.close()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


class LoopThread:
    """Run one asyncio loop for APIs that must survive between GUI callbacks."""
    def __init__(self):
        import threading
        self.loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self.loop.run_forever, daemon=True,
                                        name='vizgui-airplay')
        self._thread.start()

    def call(self, coro, timeout=20):
        import concurrent.futures
        future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError('AirPlay request timed out') from None

    def close(self):
        self.loop.call_soon_threadsafe(self.loop.stop)
        self._thread.join(timeout=5)
        if not self._thread.is_alive():
            self.loop.close()


async def find_device(address, identifier, timeout=5):
    """Resolve the selected device again without trusting a stale address alone."""
    import pyatv
    from pyatv.const import Protocol
    matches = await pyatv.scan(asyncio.get_running_loop(), timeout=timeout,
                               hosts=[address], identifier=identifier,
                               protocol=Protocol.AirPlay)
    if not matches:
        raise RuntimeError('AirPlay TV was not found. Check that it is on and on the same network.')
    return matches[0]


def diagnose_receivers(timeout=5):
    """Discover advertised AirPlay capabilities without connecting or pairing.

    Results deliberately exclude addresses, identifiers, credentials and raw
    Zeroconf properties so they can be shared for troubleshooting.
    """
    dependency_problem = dependency_error()
    if dependency_problem:
        return {'devices': [], 'error': dependency_problem}
    try:
        import pyatv
        from pyatv.const import Protocol
        from pyatv.protocols.airplay.utils import (AirPlayFlags, get_protocol_version,
                                                   parse_features)
        from pyatv.settings import AirPlayVersion
    except ImportError:
        return {'devices': [], 'error': 'AirPlay support is not installed.'}

    def safe_text(value):
        return ''.join(c for c in str(value or '') if c.isprintable())[:80]

    async def scan():
        result = []
        devices = await pyatv.scan(asyncio.get_running_loop(), timeout=timeout,
                                   protocol=Protocol.AirPlay)
        for device in devices:
            service = device.get_service(Protocol.AirPlay)
            if service is None:
                continue
            props = service.properties
            advertised = props.get('ft') or props.get('features')
            v1 = v2 = queue = tls_psk = selected = 'unknown'
            if advertised:
                try:
                    flags = parse_features(advertised)
                    v1 = bool(flags & AirPlayFlags.SupportsAirPlayVideoV1)
                    v2 = bool(flags & AirPlayFlags.SupportsAirPlayVideoV2)
                    queue = bool(flags & AirPlayFlags.SupportsAirPlayVideoPlayQueue)
                    tls_psk = bool(flags & AirPlayFlags.SupportsTLS_PSK)
                    selected = get_protocol_version(service, AirPlayVersion.Auto).name
                except (ValueError, TypeError):
                    pass
            result.append({'name': safe_text(device.name), 'model': safe_text(props.get('model')),
                           'video_v1': v1, 'video_v2': v2, 'automatic_mode': selected,
                           'video_queue': queue, 'tls_psk': tls_psk,
                           'pairing': safe_text(service.pairing.name)})
        return result
    try:
        return {'devices': asyncio.run(scan()), 'error': None}
    except Exception as exc:
        return {'devices': [], 'error': f'AirPlay scan failed ({error_details(exc)}).'}


def _diagnose_cli():
    import argparse
    parser = argparse.ArgumentParser(description='Read-only AirPlay capability scan')
    parser.add_argument('--diagnose', action='store_true', required=True,
                        help='show advertised capabilities without connecting or pairing')
    parser.parse_args()
    result = diagnose_receivers()
    if result['error']:
        print(result['error'])
        return 1
    if not result['devices']:
        print('No AirPlay receivers found.')
        return 0
    for device in result['devices']:
        print(f"Name: {device['name']} | Model: {device['model'] or 'unknown'}")
        print(f"  Advertises video: AirPlay 1={device['video_v1']}, AirPlay 2={device['video_v2']}")
        print(f"  Video play queue: {device['video_queue']} | TLS-PSK: {device['tls_psk']}")
        print(f"  Automatic mode: {device['automatic_mode']} | Pairing: {device['pairing']}")
    return 0


if __name__ == '__main__':
    raise SystemExit(_diagnose_cli())
