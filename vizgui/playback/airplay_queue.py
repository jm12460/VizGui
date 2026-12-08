"""Experimental, offline helpers for an AirPlay video play-queue session.

These describe a candidate type-130 control stream observed on other AirPlay
receivers. They are deliberately not wired to playback: the setup and command
exchange, responses, and TLS-PSK key derivation have not been validated on a TV.
Never log the command payload: a media URL can grant access to a local file.
"""
import plistlib
import re
import uuid
from urllib.parse import urlsplit


VIDEO_CLIENT_TYPE = 'A6B27562-B43A-4F2D-B75F-82391E250194'


def _uuid(value):
    try:
        return str(uuid.UUID(str(value))).upper()
    except (ValueError, TypeError, AttributeError) as exc:
        raise ValueError('Invalid AirPlay control stream identifier') from exc


def stream_setup(client_id, channel_id, *, sender_style=False):
    """Build a candidate non-dedicated type-130 video control stream request."""
    if sender_style:
        if not isinstance(channel_id, str) or not re.fullmatch(r'(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}', channel_id):
            raise ValueError('Invalid AirPlay sender identity')
        return {'streams': [{'type': 130, 'clientTypeUUID': VIDEO_CLIENT_TYPE,
                             'clientUUID': _uuid(client_id), 'channelID': channel_id + '-RCS-1',
                             'controlType': 1}]}
    return {'streams': [{'type': 130, 'clientTypeUUID': VIDEO_CLIENT_TYPE,
                         'clientUUID': _uuid(client_id), 'channelID': _uuid(channel_id),
                         'sessionType': 1, 'controlType': 1,
                         'wantsDedicatedSocket': False}]}


def stream_id(response):
    """Read a single returned control stream ID; reject ambiguous responses."""
    if not isinstance(response, dict) or not isinstance(response.get('streams'), list):
        raise ValueError('AirPlay did not return a video control stream')
    matches = [stream for stream in response['streams']
               if isinstance(stream, dict) and stream.get('type') == 130]
    if len(matches) != 1:
        raise ValueError('AirPlay returned an ambiguous video control stream')
    value = matches[0].get('streamID')
    if type(value) is not int or not 0 < value < 2**64:
        raise ValueError('AirPlay returned an invalid video control stream ID')
    return value


def queue_insert(url, *, tls_enabled, item_id=None, audio_only=None, media_type=None):
    """Encode a candidate URL queue command in its nested binary plist format.

    ``tls_enabled`` selects the candidate AirPlay TLS-PSK flag, not whether a
    public HTTPS URL uses ordinary certificate-based TLS. This function only
    serializes; it does not establish or validate either transport.
    """
    if (not isinstance(url, str) or not isinstance(tls_enabled, bool)
            or (audio_only is not None and type(audio_only) is not bool)
            or media_type not in (None, 'file', 'streaming')):
        raise ValueError('Invalid AirPlay media URL')
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise ValueError('Invalid AirPlay media URL') from exc
    if (parts.scheme not in ('http', 'https') or not parts.hostname
            or parts.username is not None or parts.password is not None or parts.fragment
            or (tls_enabled and parts.scheme != 'https')
            or (port is not None and not 1 <= port <= 65535)):
        raise ValueError('Invalid AirPlay media URL')
    item_id = _uuid(uuid.uuid4() if item_id is None else item_id)
    message = {'type': 'insertPlayQueueItem', 'item': {'uuid': item_id, 'Content-Location': url,
               'Start-Position-Seconds': 0.0, 'IsTLSEnabled': tls_enabled}}
    if audio_only is not None:
        message['item']['audioOnly'] = audio_only
    if media_type is not None:
        message['item']['mediaType'] = media_type
    inner = plistlib.dumps(message, fmt=plistlib.FMT_BINARY)
    return plistlib.dumps({'params': {'data': inner}}, fmt=plistlib.FMT_BINARY)


def play_command():
    """Encode the candidate command to start the queued item at normal speed."""
    inner = plistlib.dumps({'type': 'setRate', 'rate': 1.0}, fmt=plistlib.FMT_BINARY)
    return plistlib.dumps({'params': {'data': inner}}, fmt=plistlib.FMT_BINARY)


def property_command(name, message_id):
    """Encode a bounded, read-only receiver property query."""
    if name not in ('playbackErrorLog', 'hasEnabledVideo') or type(message_id) is not int:
        raise ValueError('Unsupported AirPlay diagnostic property')
    inner = plistlib.dumps({'type': 'property', 'kind': 'request', 'property': name,
                            'messageID': message_id}, fmt=plistlib.FMT_BINARY)
    return plistlib.dumps({'params': {'data': inner}}, fmt=plistlib.FMT_BINARY)


class QueueSession:
    """Manage one candidate control stream over an injected authenticated transport.

    The transport must implement async setup(body), command(stream_id, payload),
    and close(). It must raise on transport or protocol errors. Closing it must
    release only its own resources and must not send a receiver-wide Stop.

    This is not a playback adapter. A submitted command is not confirmation
    that a receiver accepted media or started playing it.
    """
    def __init__(self, transport, client_id, channel_id, *, sender_style=False):
        import asyncio
        self._transport = transport
        self._setup = stream_setup(client_id, channel_id, sender_style=sender_style)
        self._lock = asyncio.Lock()
        self._id = None
        self.state = 'new'

    async def open(self):
        async with self._lock:
            if self.state != 'new':
                raise RuntimeError('AirPlay queue session cannot be opened again')
            self.state = 'opening'
            try:
                self._id = stream_id(await self._transport.setup(self._setup))
            except BaseException:
                # An interrupted request may have created a receiver-side
                # session even when no response was received. Do not retry.
                self.state = 'uncertain'
                raise
            self.state = 'ready'

    async def submit(self, url, *, tls_enabled, audio_only=None, media_type=None):
        payload = queue_insert(url, tls_enabled=tls_enabled, audio_only=audio_only, media_type=media_type)
        async with self._lock:
            if self.state != 'ready':
                raise RuntimeError('AirPlay queue session is not ready')
            self.state = 'submitting'
            try:
                await self._transport.command(self._id, payload)
            except BaseException:
                # Never retry a request whose effect on the receiver is unknown.
                self.state = 'uncertain'
                raise
            self.state = 'submitted'

    async def start_playback(self):
        """Request playback once; an acknowledgement does not confirm playback."""
        async with self._lock:
            if self.state != 'submitted':
                raise RuntimeError('AirPlay queue has no submitted item')
            self.state = 'starting'
            try:
                await self._transport.command(self._id, play_command())
            except BaseException:
                self.state = 'uncertain'
                raise
            self.state = 'start_requested'

    async def query_property(self, name, message_id):
        async with self._lock:
            if self.state != 'start_requested':
                raise RuntimeError('AirPlay playback has not been requested')
            await self._transport.command(self._id, property_command(name, message_id))

    async def close(self):
        async with self._lock:
            if self.state == 'closed':
                return
            self.state = 'closing'
            self._id = None
            try:
                await self._transport.close()
            except BaseException:
                self.state = 'close_failed'
                raise
            self.state = 'closed'


class QueueTransport:
    """Candidate queue transport over an already-authenticated pyatv RTSP session.

    Not connected to VizGui playback. The caller owns authentication, event
    channels, receiver verification, and the connection's close callback. This
    only implements the candidate request framing; TV compatibility is unproven.
    """
    MAX_SETUP_RESPONSE = 1024 * 1024

    def __init__(self, rtsp, close_connection):
        self._rtsp = rtsp
        self._close_connection = close_connection
        self._closed = False
        self._close_complete = False
        self.dedicated_port = None

    async def setup(self, body):
        if self._closed:
            raise RuntimeError('AirPlay queue transport is closed')
        response = await self._rtsp.setup(body=body)
        if not 200 <= response.code < 300:
            raise RuntimeError('AirPlay video control setup was rejected')
        data = response.body
        if (not isinstance(data, bytes) or not data.startswith(b'bplist00')
                or len(data) > self.MAX_SETUP_RESPONSE):
            raise ValueError('AirPlay video control setup response is invalid')
        try:
            decoded = plistlib.loads(data)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError('AirPlay video control setup response is invalid') from exc
        if not isinstance(decoded, dict):
            raise ValueError('AirPlay video control setup response is invalid')
        streams = decoded.get('streams', [])
        for stream in streams if isinstance(streams, list) else []:
            if isinstance(stream, dict) and stream.get('type') == 130 and 'dataPort' in stream:
                port = stream['dataPort']
                if type(port) is not int or not 0 < port < 65536:
                    raise ValueError('AirPlay returned an invalid control channel port')
                self.dedicated_port = port
        return decoded

    async def command(self, control_id, payload):
        if self._closed:
            raise RuntimeError('AirPlay queue transport is closed')
        if self.dedicated_port is not None:
            raise RuntimeError('AirPlay requires a separate control channel')
        if type(control_id) is not int or not 0 < control_id < 2**64:
            raise ValueError('Invalid AirPlay video control stream ID')
        if (not isinstance(payload, bytes) or not payload.startswith(b'bplist00')
                or len(payload) > self.MAX_SETUP_RESPONSE):
            raise ValueError('Invalid AirPlay video command')
        headers = {'X-Apple-StreamID': str(control_id),
                   'Content-Type': 'application/x-apple-binary-plist'}
        # The queue rides the authenticated RTSP session. exchange() supplies
        # the session's sequence number, unlike a plain HTTP POST.
        response = await self._rtsp.exchange('POST', uri='/command', headers=headers, body=payload)
        if not 200 <= response.code < 300:
            raise RuntimeError('AirPlay video command was rejected')
        # Do not infer a playback state from HTTP acknowledgement alone.

    async def close(self):
        if self._close_complete:
            return
        self._closed = True
        await self._close_connection()
        self._close_complete = True
