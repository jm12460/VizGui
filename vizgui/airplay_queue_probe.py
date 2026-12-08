"""Opt-in AirPlay queue setup probe, with optional explicit test video.

Run only against an idle TV using an isolated test configuration. Output is
limited to generic stages, error types, and HTTP status codes: never credentials,
media paths, network addresses, PINs, identifiers, or receiver payloads.
"""
import argparse
import asyncio
import ipaddress
import json
import logging
import os
import plistlib
import re
import secrets
import tempfile
import time
import uuid

from .airplay import dependency_error, error_details, find_device

PUBLIC_TEST_VIDEO = 'https://media.w3.org/2010/05/sintel/trailer.mp4'


def load_test_target(path):
    """Read a single paired AirPlay 2 target only from a temporary test config."""
    root = os.path.realpath(tempfile.gettempdir())
    actual = os.path.realpath(path)
    if os.path.commonpath((root, actual)) != root or actual == root:
        raise ValueError('Use the isolated temporary VizGui test configuration')
    with open(actual, 'rb') as file:
        data = file.read(1024 * 1024 + 1)
    if len(data) > 1024 * 1024:
        raise ValueError('Test configuration is too large')
    config = json.loads(data)
    if not isinstance(config, dict) or not isinstance(config.get('targets'), list):
        raise ValueError('Test configuration has no targets')
    matches = [target for target in config['targets'] if isinstance(target, dict)
               and target.get('type') == 'airplay'
               and target.get('airplay_protocol', 'auto') == 'auto'
               and isinstance(target.get('airplay_credentials'), str)
               and bool(target['airplay_credentials'])]
    if len(matches) != 1:
        raise ValueError('Test configuration must contain exactly one paired normal AirPlay target')
    target = matches[0]
    if not isinstance(target.get('identifier'), str) or not target['identifier']:
        raise ValueError('Paired AirPlay target is missing its identifier')
    try:
        address = ipaddress.IPv4Address(target.get('addr', ''))
    except (ValueError, TypeError):
        raise ValueError('Paired AirPlay target has an invalid network address') from None
    if not address.is_private or address.is_loopback or address.is_unspecified:
        raise ValueError('Paired AirPlay target must be on a private network')
    return target


async def probe_target(target, *, finder=None, session_factory=None, transport_factory=None,
                       video=None, media_factory=None, watch_seconds=40,
                       video_session=False, event_setup=None, tls_psk=False, public_video=False,
                       hls=False, video_intent=False, hls_master=False, track_diagnostics=False,
                       timing_ntp=False, hls_streaming=False, sender_profile=False, hls_cors=False,
                       timing_ptp=False, sender_channel=False):
    """Probe queue setup, optionally submitting one explicitly selected test video."""
    from pyatv.auth.hap_pairing import AuthenticationType, parse_credentials
    from pyatv.const import Protocol
    from pyatv.protocols.airplay.ap2_session import AP2Session
    from pyatv.settings import InfoSettings
    from .playback.airplay_queue import QueueSession, QueueTransport

    finder = finder or find_device
    session_factory = session_factory or AP2Session
    transport_factory = transport_factory or QueueTransport
    stage = 'finding the selected TV'
    session = None
    queue = None
    media = None
    heartbeat = None
    heartbeat_errors = []
    diagnostic_errors = []
    timing_server = None
    result = None

    async def close_connection():
        if session is not None:
            pending = session.stop()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)

    try:
        found = await asyncio.wait_for(finder(target['addr'], target['identifier']), timeout=15)
        service = found.get_service(Protocol.AirPlay)
        if service is None:
            raise ValueError('AirPlay service unavailable')
        credentials = parse_credentials(target['airplay_credentials'])
        if credentials.type != AuthenticationType.HAP:
            raise ValueError('AirPlay 2 pairing is required')
        stage = 'authenticating the selected TV'
        session = session_factory(str(found.address), service.port, credentials, InfoSettings())
        await asyncio.wait_for(session.connect(), timeout=45)
        if timing_ntp:
            stage = 'starting the timing service'
            timing_server = await start_timing_server(str(found.address))
        stage = 'opening the AirPlay event channel'
        if video_session:
            setup = event_setup or setup_video_event_channel
            if timing_server is not None or sender_profile or timing_ptp:
                await asyncio.wait_for(setup(session, str(found.address),
                    timing_port=timing_server.port if timing_server is not None else None,
                    sender_profile=sender_profile, timing_ptp=timing_ptp), timeout=45)
            else:
                await asyncio.wait_for(setup(session, str(found.address)), timeout=45)
        else:
            await asyncio.wait_for(session._setup_event_channel(str(found.address)), timeout=45)
        stage = 'starting the control session'
        await asyncio.wait_for(session.rtsp.record(), timeout=45)
        stage = 'setting up the candidate video control stream'
        transport = transport_factory(session.rtsp, close_connection)
        channel = session._info.device_id if sender_channel else uuid.uuid4()
        queue = QueueSession(transport, uuid.uuid4(), channel, sender_style=sender_channel)
        await asyncio.wait_for(queue.open(), timeout=45)
        separate_channel = getattr(transport, 'dedicated_port', None) is not None
        result = {'ok': True, 'stage': stage, 'separate_channel': separate_channel}
        if video is not None or public_video:
            if separate_channel:
                raise RuntimeError('Separate control channel required')
            if public_video:
                url = PUBLIC_TEST_VIDEO
            else:
                stage = 'starting the test media server'
                if tls_psk:
                    key = derive_candidate_media_key(session.verifier)
                    media = (media_factory or TestMediaServer)(str(found.address), video, tls_key=key)
                elif hls:
                    media = (media_factory or TestMediaServer)(str(found.address), video, hls=True,
                                                               hls_master=hls_master, hls_cors=hls_cors)
                else:
                    media = (media_factory or TestMediaServer)(str(found.address), video)
                url = await media.start()
            stage = 'submitting the test video'
            await asyncio.wait_for(queue.submit(url, tls_enabled=tls_psk,
                                                audio_only=False if video_intent else None,
                                                media_type='streaming' if hls_streaming else None), timeout=45)
            stage = 'requesting test playback'
            await asyncio.wait_for(queue.start_playback(), timeout=45)
            connection_lock = asyncio.Lock()
            heartbeat = asyncio.create_task(send_feedback(session.rtsp, heartbeat_errors, lock=connection_lock))
            async def query_tracks():
                for name, message_id in (('hasEnabledVideo', 31001), ('playbackErrorLog', 31002)):
                    try:
                        async with connection_lock:
                            await asyncio.wait_for(queue.query_property(name, message_id), timeout=10)
                    except Exception as exc:
                        diagnostic_errors.append(error_details(exc))
                        return
            if public_video:
                stage = 'waiting for public video playback'
                await asyncio.sleep(watch_seconds)
                result = {'ok': True, 'stage': stage}
            else:
                stage = 'waiting for a media request'
                try:
                    await asyncio.wait_for(media.requested.wait(), timeout=25)
                except asyncio.TimeoutError:
                    pass
                if media.requested.is_set():
                    await wait_for_playback(session, watch_seconds,
                                            on_playing=query_tracks if track_diagnostics else None)
                result = {'ok': True, 'stage': stage, 'requested': media.requested.is_set()}
    except Exception as exc:
        result = {'ok': False, 'stage': stage, 'error': error_details(exc)}
    finally:
        try:
            if heartbeat is not None:
                heartbeat.cancel()
                await asyncio.gather(heartbeat, return_exceptions=True)
            if queue is not None:
                await asyncio.wait_for(queue.close(), timeout=10)
            else:
                await asyncio.wait_for(close_connection(), timeout=10)
        except Exception as exc:
            result = {'ok': False, 'stage': 'closing the probe connection',
                      'error': error_details(exc)}
        finally:
            try:
                if media is not None:
                    try:
                        await media.close()
                    except Exception as exc:
                        result = {'ok': False, 'stage': 'closing the test media server',
                                  'error': error_details(exc)}
                    if result is not None:
                        result['media_summary'] = media.summary()
                if result is not None and (media is not None or public_video):
                    result['feedback_error'] = heartbeat_errors[0] if heartbeat_errors else None
                    result['events'] = list(getattr(session, '_vizgui_events', []))
                    result['event_timing'] = list(getattr(session, '_vizgui_event_timing', []))
                    if track_diagnostics:
                        result['properties'] = dict(getattr(session, '_vizgui_properties', {}))
                        result['diagnostic_error'] = diagnostic_errors[0] if diagnostic_errors else None
            finally:
                if timing_server is not None:
                    timing_server.close()
                    if result is not None:
                        result['timing_requests'] = timing_server.requests
    return result


async def wait_for_playback(session, watch_seconds, on_playing=None):
    """Keep media available after the receiver reports playing, not just loading."""
    outcome = getattr(session, '_vizgui_playback_outcome', None)
    if outcome is None:
        await asyncio.sleep(watch_seconds)
        return
    try:
        await asyncio.wait_for(outcome.wait(), timeout=45)
    except asyncio.TimeoutError:
        return
    if 'playbackState:playing' in getattr(session, '_vizgui_events', []):
        if on_playing is not None:
            await on_playing()
        await asyncio.sleep(watch_seconds)


async def send_feedback(rtsp, errors, interval=2, lock=None):
    """Keep the experimental session alive until the probe closes it."""
    try:
        while True:
            await asyncio.sleep(interval)
            if lock is None:
                await asyncio.wait_for(rtsp.feedback(), timeout=10)
            else:
                async with lock:
                    await asyncio.wait_for(rtsp.feedback(), timeout=10)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        errors.append(error_details(exc))


async def start_timing_server(receiver):
    """Start a temporary pyatv timing responder restricted to the selected TV."""
    from pyatv.protocols.raop.protocols import TimingServer
    from pyatv.support import net
    address = net.get_local_address_reaching(ipaddress.IPv4Address(receiver))
    if address is None:
        raise RuntimeError('No route to TV')
    class RestrictedTimingServer(TimingServer):
        def __init__(self):
            super().__init__()
            self.requests = 0
        def datagram_received(self, data, addr):
            if not addr or addr[0] != receiver or len(data) != 32:
                return
            try:
                super().datagram_received(data, addr)
            except (ValueError, TypeError, IndexError):
                return
            self.requests += 1
    _, protocol = await asyncio.get_running_loop().create_datagram_endpoint(
        RestrictedTimingServer, local_addr=(str(address), 0))
    return protocol


def derive_candidate_media_key(verifier):
    """Derive a candidate local-media PSK from this session's pair verification.

    The pyatv HKDF output is 32 bytes; its first 16 bytes equal a 16-byte HKDF
    expansion. This construction is experimental and unverified on the TV.
    """
    output, _ = verifier.encryption_keys('Pair-TLS-PSK', '', '')
    if not isinstance(output, bytes) or len(output) != 32:
        raise ValueError('Unable to derive test media key')
    return output[:16]


async def setup_video_event_channel(session, address, *, timing_port=None, sender_profile=False,
                                    timing_ptp=False):
    """Use pyatv's event setup with the remote-control-only flag disabled.

    This experiment is tied to pyatv 0.18's private AP2Session interface.
    The receiver may require additional video-session fields or timing setup.
    """
    from pyatv.auth.hap_channel import setup_channel
    from pyatv.protocols.airplay.channels import EventChannel
    from pyatv.protocols.airplay.ap2_session import EVENTS_SALT, EVENTS_READ_INFO, EVENTS_WRITE_INFO
    events = []
    timing = []
    outcome = asyncio.Event()
    properties = {}
    started = time.monotonic()
    session._vizgui_events = events
    session._vizgui_event_timing = timing
    session._vizgui_playback_outcome = outcome
    session._vizgui_properties = properties
    class ProbeEventChannel(EventChannel):
        def parse_request(self, data):
            request, raw, rest = super().parse_request(data)
            if request is not None:
                label = record_event(events, request.body)
                record_property(properties, request.body)
                if label is not None:
                    timing.append((label, round(time.monotonic() - started, 1)))
                    if label == 'playbackState:playing' or label.startswith('error'):
                        outcome.set()
            return request, raw, rest
    info = session._info
    body = {
        'isRemoteControlOnly': False,
        'osName': info.os_name, 'sourceVersion': '550.10', 'timingProtocol': 'None',
        'model': info.model, 'deviceID': info.device_id, 'osVersion': info.os_version,
        'osBuildVersion': info.os_build, 'macAddress': info.mac,
        'sessionUUID': str(uuid.uuid4()).upper(), 'name': info.name,
    }
    if sender_profile:
        body.pop('isRemoteControlOnly')
        body.update({'sourceVersion': '690.7.1', 'isMultiSelectAirPlay': True,
                     'groupContainsGroupLeader': False, 'senderSupportsRelay': False,
                     'statsCollectionEnabled': False})
    if timing_port is not None:
        if type(timing_port) is not int or not 0 < timing_port < 65536:
            raise ValueError('Invalid timing port')
        body['timingProtocol'] = 'NTP'
        body['timingPort'] = timing_port
    if timing_ptp:
        if timing_port is not None:
            raise ValueError('Choose one timing protocol')
        from pyatv.support import net
        local = net.get_local_address_reaching(ipaddress.IPv4Address(address))
        if local is None:
            raise RuntimeError('No route to TV')
        correlation = str(uuid.uuid4()).upper()
        peer = {'ID': correlation, 'Addresses': [str(local)], 'DeviceType': 0,
                'SupportsClockPortMatchingOverride': True}
        body.pop('isRemoteControlOnly', None)
        body.update({'timingProtocol': 'PTP', 'timingPeerInfo': peer,
                     'timingPeerList': [peer], 'sessionCorrelationUUID': correlation,
                     'updateSessionRequest': False, 'statsCollectionEnabled': False,
                     'isMultiSelectAirPlay': False, 'sourceVersion': '690.7.1'})
    response = await session._setup(body)
    transport, _ = await setup_channel(ProbeEventChannel, session.verifier, address,
        response['eventPort'], EVENTS_SALT, EVENTS_READ_INFO, EVENTS_WRITE_INFO)
    session._channels.append(transport)


def record_event(events, body):
    """Collect only allowlisted event labels; never retain receiver payloads."""
    if not isinstance(body, bytes) or not body.startswith(b'bplist00') or len(body) > 65536:
        return
    try:
        message = plistlib.loads(body)
        if not isinstance(message, dict):
            return
        params = message.get('params')
        if isinstance(params, dict) and isinstance(params.get('data'), bytes):
            inner = params['data']
            if len(inner) > 65536:
                return
            message = plistlib.loads(inner)
        if not isinstance(message, dict):
            return
        kind = message.get('type')
        if kind not in ('playbackState', 'error', 'playbackInfo'):
            return
        label = kind
        if kind == 'playbackState' and message.get('name') in ('playing', 'loading', 'paused', 'stopped'):
            label += ':' + message['name']
        if kind == 'error':
            detail = message.get('error')
            if isinstance(detail, dict):
                domain = detail.get('domain')
                known_domains = ('NSURLErrorDomain', 'AVFoundationErrorDomain',
                                 'NSOSStatusErrorDomain', 'CoreMediaErrorDomain',
                                 'NSCocoaErrorDomain', 'NSPOSIXErrorDomain')
                if domain in known_domains:
                    label += ':' + domain
                elif isinstance(domain, str):
                    label += ':other-domain'
                code = detail.get('code')
                if type(code) is int and -(2**31) <= code < 2**31:
                    label += ':' + str(code)
        if label not in events and len(events) < 10:
            events.append(label)
            return label
    except (ValueError, TypeError, OverflowError):
        return


def record_property(properties, body):
    """Capture only safe summaries of replies to this probe's read-only queries."""
    if not isinstance(body, bytes) or len(body) > 65536 or not body.startswith(b'bplist00'):
        return
    try:
        outer = plistlib.loads(body)
        params = outer.get('params') if isinstance(outer, dict) else None
        inner = params.get('data') if isinstance(params, dict) else None
        if not isinstance(inner, bytes) or len(inner) > 65536:
            return
        message = plistlib.loads(inner)
        if not isinstance(message, dict) or message.get('type') != 'property' or message.get('kind') != 'response':
            return
        message_id = message.get('messageID')
        if type(message_id) is not int:
            return
        if message_id == 31001:
            value = message.get('value')
            properties['video_enabled'] = str(value).lower() if type(value) is bool else 'unavailable'
        elif message_id == 31002:
            value = message.get('value')
            if isinstance(value, list):
                properties['error_log'] = 'empty' if not value else 'contains entries'
            elif isinstance(value, dict):
                entries = value.get('events')
                properties['error_log'] = ('empty' if not entries else 'contains entries') if isinstance(entries, list) else 'available'
            else:
                properties['error_log'] = 'unavailable'
            codes = set()
            def collect_codes(node, depth=0):
                if depth > 4 or len(codes) >= 8:
                    return
                if isinstance(node, dict):
                    for key, item in list(node.items())[:32]:
                        if key in ('errorStatusCode', 'statusCode', 'errorCode', 'code') and type(item) is int and -(2**31) <= item < 2**31:
                            codes.add(item)
                        elif isinstance(item, (dict, list)):
                            collect_codes(item, depth + 1)
                elif isinstance(node, list):
                    for item in node[:32]:
                        collect_codes(item, depth + 1)
            collect_codes(value)
            if codes:
                properties['error_codes'] = sorted(codes)
    except (ValueError, TypeError, OverflowError):
        return


class TestMediaServer:
    """Serve only the chosen test file to the selected TV during the probe."""
    def __init__(self, receiver, path, *, tls_key=None, hls=False, hls_master=False, hls_cors=False):
        self.receiver = receiver
        self.path = path
        self.requested = asyncio.Event()
        self.runner = None
        self.requests = {'GET': 0, 'HEAD': 0}
        self.statuses = set()
        self.transfers_completed = 0
        self.tls_key = tls_key
        self.hls = hls
        self.hls_master = hls_master
        self.hls_cors = hls_cors
        self.origin_requests = 0
        self.preflight_requests = 0
        self.hls_files = validate_hls_sample(path) if hls else None
        self.playlist_requests = 0
        self.segment_requests = 0
        self.tls_empty_identity = 0
        self.tls_other_identity = 0
        self.tls_connections = 0
        self.tls_psk_cipher_offered = 0
        self.tls_hello_unrecognized = 0
        self.tls_cipher_names = set()
        self._proxy = None
        self._proxy_tasks = set()

    def record_tls_identity(self, empty):
        if empty:
            self.tls_empty_identity += 1
        else:
            self.tls_other_identity += 1

    def summary(self):
        return {'get': self.requests['GET'], 'head': self.requests['HEAD'],
                'statuses': sorted(self.statuses), 'transfers_completed': self.transfers_completed,
                'tls': self.tls_key is not None, 'tls_empty_identity': self.tls_empty_identity,
                'tls_other_identity': self.tls_other_identity,
                'tls_connections': self.tls_connections,
                'tls_psk_cipher_offered': self.tls_psk_cipher_offered,
                'tls_hello_unrecognized': self.tls_hello_unrecognized,
                'tls_cipher_names': sorted(self.tls_cipher_names), 'hls': self.hls,
                'playlist_requests': self.playlist_requests, 'segment_requests': self.segment_requests,
                'cors': self.hls_cors, 'origin_requests': self.origin_requests,
                'preflight_requests': self.preflight_requests}

    async def _relay_tls(self, client_reader, client_writer, backend_port):
        """Forward a bounded ClientHello to the local TLS server without logging it."""
        task = asyncio.current_task()
        self._proxy_tasks.add(task)
        backend_writer = None
        try:
            peer = client_writer.get_extra_info('peername')
            if not peer or peer[0] != self.receiver:
                return
            self.tls_connections += 1
            header = await asyncio.wait_for(client_reader.readexactly(5), timeout=10)
            length = int.from_bytes(header[3:5], 'big')
            if header[0] != 22 or not 0 < length <= 18432:
                self.tls_hello_unrecognized += 1
                return
            hello = await asyncio.wait_for(client_reader.readexactly(length), timeout=10)
            cipher_ids = clienthello_cipher_ids(hello)
            if cipher_ids is not None:
                self.tls_cipher_names.update(name for code, name in TLS_CIPHER_NAMES.items()
                                             if code in cipher_ids)
            if cipher_ids is not None and 0x00ae in cipher_ids:
                self.tls_psk_cipher_offered += 1
            elif cipher_ids is None:
                self.tls_hello_unrecognized += 1
            backend_reader, backend_writer = await asyncio.open_connection('127.0.0.1', backend_port)
            backend_writer.write(header + hello)
            await backend_writer.drain()
            async def copy(reader, writer):
                while data := await reader.read(65536):
                    writer.write(data)
                    await writer.drain()
            incoming = asyncio.create_task(copy(client_reader, backend_writer))
            outgoing = asyncio.create_task(copy(backend_reader, client_writer))
            try:
                await asyncio.wait((incoming, outgoing), return_when=asyncio.FIRST_COMPLETED)
            finally:
                for pending in (incoming, outgoing):
                    pending.cancel()
                await asyncio.gather(incoming, outgoing, return_exceptions=True)
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError):
            pass
        finally:
            if backend_writer:
                backend_writer.close()
            client_writer.close()
            self._proxy_tasks.discard(task)

    async def start(self):
        from aiohttp import web
        from pyatv.support import net
        address = net.get_local_address_reaching(ipaddress.IPv4Address(self.receiver))
        if address is None:
            raise RuntimeError('No route to TV')
        app = web.Application()
        owner = self
        class TrackedFileResponse(web.FileResponse):
            async def _sendfile(self, request, fobj, offset, count):
                writer = await super()._sendfile(request, fobj, offset, count)
                owner.transfers_completed += 1
                return writer
        async def respond(request):
            allowed_peer = '127.0.0.1' if self.tls_key is not None else self.receiver
            if request.remote != allowed_peer:
                raise web.HTTPForbidden()
            if request.headers.get('Origin'):
                self.origin_requests += 1
            if request.method == 'OPTIONS':
                self.preflight_requests += 1
                return web.Response(status=204, headers=cors_headers())
            if request.method in self.requests:
                self.requests[request.method] += 1
            self.requested.set()
            path = self.path
            headers = {'Cache-Control': 'no-store'}
            headers.update(cors_headers())
            if self.hls:
                filename = request.match_info['filename']
                if filename == 'master.m3u8' and self.hls_master:
                    self.playlist_requests += 1
                    return web.Response(text='#EXTM3U\n#EXT-X-VERSION:3\n'
                        '#EXT-X-STREAM-INF:BANDWIDTH=3000000,RESOLUTION=640x360,'
                        'CODECS="avc1.42c01e,mp4a.40.2"\nindex.m3u8\n',
                        content_type='application/vnd.apple.mpegurl', headers=headers)
                path = self.hls_files.get(filename)
                if path is None:
                    raise web.HTTPNotFound()
                if filename == 'index.m3u8':
                    self.playlist_requests += 1
                    headers['Content-Type'] = 'application/vnd.apple.mpegurl'
                else:
                    self.segment_requests += 1
                    headers['Content-Type'] = ('video/mp2t' if filename.endswith('.ts')
                                               else 'video/mp4' if filename.endswith('.mp4')
                                               else 'video/iso.segment')
            return TrackedFileResponse(path, headers=headers)
        async def record_response(request, response):
            allowed_peer = '127.0.0.1' if self.tls_key is not None else self.receiver
            if request.remote == allowed_peer and request.method in self.requests:
                self.statuses.add(response.status)
        app.on_response_prepare.append(record_response)
        token = secrets.token_urlsafe(32)
        def cors_headers():
            if not self.hls_cors:
                return {}
            return {'Access-Control-Allow-Origin': '*',
                    'Access-Control-Allow-Methods': 'GET, HEAD, OPTIONS',
                    'Access-Control-Allow-Headers': 'Range',
                    'Access-Control-Expose-Headers': 'Content-Length, Content-Range, Accept-Ranges'}
        route = '/' + token + '/{filename}' if self.hls else '/' + token + '.mp4'
        app.router.add_get(route, respond)
        if self.hls_cors:
            app.router.add_route('OPTIONS', route, respond)
        self.runner = web.AppRunner(app, access_log=None)
        await self.runner.setup()
        ssl_context = None
        if self.tls_key is not None:
            from .playback.airplay_psk import server_context
            ssl_context = server_context(None, self.tls_key, on_identity=self.record_tls_identity)
        bind_address = '127.0.0.1' if ssl_context else str(address)
        site = web.TCPSite(self.runner, bind_address, 0, ssl_context=ssl_context)
        await site.start()
        port = self.runner.addresses[0][1]
        if ssl_context:
            self._proxy = await asyncio.start_server(
                lambda reader, writer, backend_port=port: self._relay_tls(reader, writer, backend_port),
                str(address), 0)
            port = self._proxy.sockets[0].getsockname()[1]
        scheme = 'https' if ssl_context else 'http'
        suffix = ('/master.m3u8' if self.hls_master else '/index.m3u8') if self.hls else '.mp4'
        return f'{scheme}://{address}:{port}/{token}{suffix}'

    async def close(self):
        if self._proxy is not None:
            self._proxy.close()
            await self._proxy.wait_closed()
            self._proxy = None
        for task in list(self._proxy_tasks):
            task.cancel()
        if self._proxy_tasks:
            await asyncio.gather(*self._proxy_tasks, return_exceptions=True)
        if self.runner is not None:
            await self.runner.cleanup()


TLS_CIPHER_NAMES = {
    0x00ae: 'PSK-AES128-CBC-SHA256', 0x00af: 'PSK-AES256-CBC-SHA384',
    0x00a8: 'PSK-AES128-GCM-SHA256', 0x00a9: 'PSK-AES256-GCM-SHA384',
    0xccab: 'PSK-CHACHA20-POLY1305', 0x008c: 'PSK-AES128-CBC-SHA',
    0x008d: 'PSK-AES256-CBC-SHA', 0xc037: 'ECDHE-PSK-AES128-CBC-SHA256',
    0xccac: 'ECDHE-PSK-CHACHA20-POLY1305', 0x1301: 'TLS13-AES128-GCM',
    0x1302: 'TLS13-AES256-GCM', 0x1303: 'TLS13-CHACHA20',
    0xc02f: 'ECDHE-RSA-AES128-GCM', 0xc02b: 'ECDHE-ECDSA-AES128-GCM',
    0xc030: 'ECDHE-RSA-AES256-GCM', 0xc02c: 'ECDHE-ECDSA-AES256-GCM',
    0x009c: 'RSA-AES128-GCM', 0x009d: 'RSA-AES256-GCM',
    0xc013: 'ECDHE-RSA-AES128-CBC', 0xc014: 'ECDHE-RSA-AES256-CBC',
    0x002f: 'RSA-AES128-CBC', 0x0035: 'RSA-AES256-CBC',
}


def validate_hls_sample(path):
    """Confine a simple generated HLS sample to files within a temporary directory."""
    root = os.path.realpath(tempfile.gettempdir())
    playlist = os.path.realpath(path)
    folder = os.path.dirname(playlist)
    if os.path.commonpath((root, playlist)) != root or os.path.basename(playlist) != 'index.m3u8':
        raise ValueError('HLS test must use a temporary sample')
    with open(playlist, 'rb') as file:
        contents = file.read(16385)
    if len(contents) > 16384:
        raise ValueError('HLS sample playlist is too large')
    lines = contents.decode('ascii').splitlines()
    if not lines or lines[0] != '#EXTM3U':
        raise ValueError('Invalid HLS sample')
    files = {'index.m3u8': playlist}
    segment_count = 0
    allowed = ('#EXTM3U', '#EXT-X-VERSION:', '#EXT-X-TARGETDURATION:',
               '#EXT-X-MEDIA-SEQUENCE:', '#EXTINF:', '#EXT-X-ENDLIST')
    for line in lines[1:]:
        if not line:
            continue
        if line.startswith('#'):
            if line == '#EXT-X-MAP:URI="init.mp4"':
                init = os.path.realpath(os.path.join(folder, 'init.mp4'))
                if os.path.dirname(init) != folder or not os.path.isfile(init):
                    raise ValueError('HLS sample initialization unavailable')
                files['init.mp4'] = init
                continue
            if not any(line.startswith(prefix) for prefix in allowed):
                raise ValueError('Unsupported HLS sample directive')
            continue
        if not re.fullmatch(r'segment-[0-9]{3}\.(?:ts|m4s)', line) or segment_count >= 16:
            raise ValueError('Invalid HLS sample segment')
        segment = os.path.realpath(os.path.join(folder, line))
        if os.path.dirname(segment) != folder or not os.path.isfile(segment):
            raise ValueError('HLS sample segment unavailable')
        files[line] = segment
        segment_count += 1
    if segment_count == 0:
        raise ValueError('HLS sample has no segments')
    return files


def clienthello_cipher_ids(data):
    """Read cipher suite numbers from a bounded TLS ClientHello record."""
    try:
        if len(data) < 39 or data[0] != 1 or int.from_bytes(data[1:4], 'big') + 4 > len(data):
            return None
        pos = 38
        session_len = data[pos]
        pos += 1 + session_len
        size = int.from_bytes(data[pos:pos + 2], 'big')
        pos += 2
        if size < 2 or size % 2 or pos + size > len(data):
            return None
        return {int.from_bytes(data[i:i + 2], 'big') for i in range(pos, pos + size, 2)}
    except IndexError:
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description='AirPlay video control setup probe')
    parser.add_argument('--config', required=True, help='path to the isolated test config')
    parser.add_argument('--tv-idle', action='store_true',
                        help='confirm the TV is idle and not carrying a server-owned session')
    video_source = parser.add_mutually_exclusive_group()
    video_source.add_argument('--video', help='explicit MP4 test file to send to the idle TV')
    video_source.add_argument('--public-video', action='store_true',
                              help='test a fixed public video directly from W3C over HTTPS')
    parser.add_argument('--video-session', action='store_true',
                        help='experiment with disabling remote-control-only session mode')
    parser.add_argument('--tls-psk', action='store_true',
                        help='experiment with session-derived TLS-PSK for the test file')
    parser.add_argument('--hls', action='store_true', help='serve a temporary generated HLS test sample')
    parser.add_argument('--hls-master', action='store_true',
                        help='advertise the prepared sample video and audio in an HLS master playlist')
    parser.add_argument('--hls-streaming', action='store_true',
                        help='identify the queued HLS test as streaming media')
    parser.add_argument('--hls-cors', action='store_true',
                        help='permit cross-origin access to the isolated HLS sample')
    parser.add_argument('--video-intent', action='store_true',
                        help='explicitly mark the test item as not audio-only')
    parser.add_argument('--track-diagnostics', action='store_true',
                        help='query the receiver for video-track and playback-error information')
    parser.add_argument('--timing-ntp', action='store_true',
                        help='provide an experimental AirPlay NTP timing service')
    parser.add_argument('--timing-ptp', action='store_true',
                        help='use an experimental PTP video-session setup')
    parser.add_argument('--sender-profile', action='store_true',
                        help='use the experimental AirPlay video sender setup fields')
    parser.add_argument('--sender-channel', action='store_true',
                        help='use sender-ID-based video control channel registration')
    args = parser.parse_args(argv)
    if not args.tv_idle:
        print('Do not run the probe while the TV is in use; confirm an idle TV with --tv-idle.')
        return 2
    if args.video_session and not (args.video or args.public_video):
        print('The video-session experiment requires --video or --public-video.')
        return 2
    if args.tls_psk and (not args.video or not args.video_session):
        print('The TLS-PSK experiment requires --video and --video-session.')
        return 2
    if args.public_video and not args.video_session:
        print('The public-video experiment requires --video-session.')
        return 2
    if args.hls and (not args.video or not args.video_session or args.tls_psk):
        print('The HLS experiment requires --video and --video-session without --tls-psk.')
        return 2
    if args.hls_master and not args.hls:
        print('The HLS master experiment requires --hls.')
        return 2
    if args.hls_streaming and not args.hls:
        print('The HLS streaming experiment requires --hls.')
        return 2
    if args.hls_cors and not args.hls:
        print('The HLS CORS experiment requires --hls.')
        return 2
    if args.video_intent and not (args.video or args.public_video):
        print('The video-intent experiment requires a test video.')
        return 2
    if args.track_diagnostics and (not args.video or not args.video_session):
        print('Track diagnostics require a local test video and --video-session.')
        return 2
    if args.timing_ntp and (not args.video or not args.video_session):
        print('NTP timing requires a local test video and --video-session.')
        return 2
    if args.sender_profile and (not args.video or not args.video_session):
        print('The sender-profile experiment requires a local test video and --video-session.')
        return 2
    if args.sender_channel and (not args.video or not args.video_session):
        print('The sender-channel experiment requires a local test video and --video-session.')
        return 2
    if args.timing_ptp and (not args.video or not args.video_session or args.timing_ntp):
        print('PTP timing requires a local video and --video-session without --timing-ntp.')
        return 2
    cache = os.path.realpath(os.environ.get('XDG_CACHE_HOME', ''))
    temp = os.path.realpath(tempfile.gettempdir())
    if not os.environ.get('XDG_CACHE_HOME') or os.path.commonpath((temp, cache)) != temp:
        print('Set XDG_CACHE_HOME to the isolated temporary test cache.')
        return 2
    problem = dependency_error()
    if problem:
        print(problem)
        return 2
    try:
        target = load_test_target(args.config)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        print('Could not read one paired normal AirPlay target from the temporary test config.')
        return 2
    if args.video and (not os.path.isfile(args.video) or
                       not args.video.lower().endswith('.m3u8' if args.hls else '.mp4')):
        print('Select an existing MP4 test file.')
        return 2
    logging.disable(logging.CRITICAL)
    if args.video or args.public_video:
        print('Testing one video on the idle TV; this may take a few minutes.', flush=True)
        result = asyncio.run(probe_target(target, video=args.video, video_session=args.video_session,
                                          tls_psk=args.tls_psk, public_video=args.public_video,
                                          hls=args.hls, video_intent=args.video_intent,
                                          track_diagnostics=args.track_diagnostics,
                                          hls_master=args.hls_master, timing_ntp=args.timing_ntp,
                                          hls_streaming=args.hls_streaming, sender_profile=args.sender_profile,
                                          hls_cors=args.hls_cors, timing_ptp=args.timing_ptp,
                                          sender_channel=args.sender_channel))
    else:
        result = asyncio.run(probe_target(target))
    if result['ok']:
        if args.video or args.public_video:
            print('The TV returned success for the queue and start requests.')
            if args.video:
                print('A media request was received.' if result['requested']
                      else 'No media request was received within 25 seconds.')
                print_media_summary(result['media_summary'])
            else:
                print('The public video is fetched directly by the TV; this probe cannot count requests.')
            if result['feedback_error']:
                print(f"Session keep-alive failed ({result['feedback_error']}).")
            print('Playback events: ' + (', '.join(result['events']) or 'none observed') + '.')
            if result['event_timing']:
                print('Event timing since channel setup: ' + ', '.join(
                    f'{label}={seconds}s' for label, seconds in result['event_timing']) + '.')
            if args.track_diagnostics:
                props = result['properties']
                print(f"Receiver video-enabled property: {props.get('video_enabled', 'no response')}.")
                print(f"Receiver playback error log: {props.get('error_log', 'no response')}.")
                if props.get('error_codes'):
                    print('Receiver error codes: ' + ', '.join(str(code) for code in props['error_codes']) + '.')
                if result['diagnostic_error']:
                    print(f"Diagnostic query failed ({result['diagnostic_error']}).")
            if args.timing_ntp:
                print(f"Timing requests received from the TV: {result.get('timing_requests', 0)}.")
            print('Check the TV to see whether the test video played.')
            return 0
        print('Candidate video control setup accepted. No media or playback command was sent.')
        print('Separate control channel: ' + ('yes' if result['separate_channel'] else 'no'))
        return 0
    print(f"Probe failed while {result['stage']} ({result['error']}).")
    if 'media_summary' in result:
        print_media_summary(result['media_summary'])
        if result['feedback_error']:
            print(f"Session keep-alive failed ({result['feedback_error']}).")
    if args.timing_ntp and 'timing_requests' in result:
        print(f"Timing requests received from the TV: {result['timing_requests']}.")
    if not args.video and not args.public_video:
        print('No media or playback command was sent.')
    return 1


def print_media_summary(summary):
    statuses = ', '.join(str(code) for code in summary['statuses']) or 'none'
    print(f"Media requests: GET={summary['get']}, HEAD={summary['head']}; response status: {statuses}.")
    print(f"File transfers completed by the server: {summary['transfers_completed']}.")
    if summary['hls']:
        print(f"HLS requests: playlist={summary['playlist_requests']}, segments={summary['segment_requests']}.")
        if summary['cors']:
            print(f"Requests carrying an Origin header: {summary['origin_requests']}; "
                  f"CORS preflight requests: {summary['preflight_requests']}.")
    if summary['tls']:
        print(f"TLS connections from the TV: {summary['tls_connections']}; "
              f"documented PSK cipher offered: {summary['tls_psk_cipher_offered']}; "
              f"unrecognized hello: {summary['tls_hello_unrecognized']}.")
        print('Recognized TLS cipher suites: ' + (', '.join(summary['tls_cipher_names']) or 'none') + '.')
        print(f"TLS-PSK identity callbacks: empty={summary['tls_empty_identity']}, "
              f"other={summary['tls_other_identity']}.")


if __name__ == '__main__':
    raise SystemExit(main())
