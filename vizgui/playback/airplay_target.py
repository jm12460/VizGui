"""Experimental AirPlay video target using pyatv's asynchronous sender."""
import asyncio
import importlib.util
import os
import threading

from ..airplay import (LoopThread, PlaybackSession, find_device, dependency_error,
                       error_details, advertised_video_queue)
from ..paths import CACHE
from . import prepared
from .base import PlaybackTarget, TargetCapabilities


class AirPlayTarget(PlaybackTarget):
    name = 'AirPlay'
    capabilities = TargetCapabilities(pause=False, seek=False, stop=True,
                                      server_owned_session=True)

    def __init__(self):
        self._target = None
        self._loop = None
        self._session = None
        self._task = None
        self._lock = threading.RLock()
        self._error = None
        self._confirmed = False
        self._prepared = None
        self._queue_advertised = None

    def configure(self, target):
        self._target = dict(target)

    def available(self):
        if importlib.util.find_spec('pyatv') is None:
            return False, 'AirPlay needs pyatv installed in the Python environment running VizGui.'
        error = dependency_error()
        if error:
            return False, error
        if not self._target or not self._target.get('identifier') or not self._target.get('addr'):
            return False, 'Select an AirPlay TV in Setup.'
        return True, ''

    def refuses(self, path, resume=0, audio=None, sub=None):
        """Why this can't be sent by AirPlay, or ""."""
        if os.path.splitext(path)[1].lower() not in ('.mp4', '.m4v', '.mov', '.mkv'):
            return 'AirPlay supports MP4, M4V, MOV and H.264 MKV files.'
        if audio is not None or sub is not None or resume:
            return 'AirPlay track selection, subtitles and resume are not yet supported.'
        return ''

    def start_guarded(self, path, items, auto_next, resume=0, audio=None, sub=None, *, current):
        extension = os.path.splitext(path)[1].lower()
        refused = self.refuses(path, resume, audio, sub)
        if refused:
            return refused
        ready = None
        if not current():
            return {'error': 'Playback request superseded'}
        if extension == '.mkv':
            ready, error = prepared.prepare_airplay(path, CACHE)
            if ready is None:
                return error
        if not current():
            if ready is not None:
                ready[0].cleanup()
            return {'error': 'Playback request superseded'}
        with self._lock:
            self._close_locked()
            if not current():
                if ready is not None:
                    ready[0].cleanup()
                return {'error': 'Playback request superseded'}
            self._prepared = ready[0] if ready is not None else None
            playback_path = ready[1] if ready is not None else path
            runner = LoopThread()
            self._loop = runner
            target = dict(self._target)
            phase = ['finding the TV']
            async def launch():
                device = await find_device(target['addr'], target['identifier'])
                from pyatv.const import Protocol
                self._queue_advertised = advertised_video_queue(device.get_service(Protocol.AirPlay))
                if not current():
                    raise RuntimeError('Playback request superseded')
                phase[0] = 'connecting to the TV'
                session = await PlaybackSession.connect(
                    device, target.get('airplay_credentials'), target.get('airplay_protocol', 'auto'))
                if not current():
                    await session.close()
                    raise RuntimeError('Playback request superseded')
                self._session = session
                phase[0] = 'starting video'
                self._task = session.start(playback_path)
                # Yield once to surface immediate connection or argument errors.
                await asyncio.sleep(0.2)
                if self._task.done():
                    await self._task
                    raise RuntimeError('AirPlay ended before playback was confirmed')
            try:
                runner.call(launch())
            except Exception as exc:
                failure_phase = self._session.phase if self._session else phase[0]
                message = self._playback_failure(exc, failure_phase)
                self._close_locked()
                return message
            self._error = None
            self._confirmed = False
            return 'playing'

    async def _read_status(self):
        from pyatv.const import DeviceState
        if not self._task:
            return {'idle': True, 'busy': False}
        if self._task.done():
            try:
                self._task.result()
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                return {'idle': True, 'busy': False,
                        'error': self._playback_failure(exc, self._session.phase)}
            if not self._confirmed:
                return {'idle': True, 'busy': False,
                        'error': 'AirPlay ended before playback was confirmed.'}
            return {'idle': True, 'busy': False}
        try:
            playing = await self._session._device.metadata.playing()
            state = {DeviceState.Playing: 'PLAYING', DeviceState.Paused: 'PAUSED',
                     DeviceState.Loading: 'BUFFERING'}.get(playing.device_state)
            if state and playing.content_identifier == self._session.url and self._session.url:
                if state == 'PLAYING':
                    self._confirmed = True
                return {'idle': False, 'busy': False, 'state': state,
                        'pos': int(playing.position or 0), 'dur': int(playing.total_time or 0)}
        except Exception:
            pass
        # Most third-party AirPlay TVs lack metadata. Do not invent PLAYING.
        return {'idle': True, 'busy': True}

    def _playback_failure(self, exc, phase):
        if (self._queue_advertised is True and getattr(exc, 'status_code', None) == 404
                and getattr(exc, '_vizgui_airplay_request', None) == 'HTTP POST /play'):
            return ('The TV rejected this AirPlay playback method. It advertises a video queue '
                    'that this experimental build does not support yet.')
        return f'AirPlay failed while {phase} ({error_details(exc)}). {self._media_request_status()}'

    def _media_request_status(self):
        if not self._session or not self._session.url:
            return 'Media server was not ready.'
        timing = ('Timing packets received.' if self._session.metrics['timing_received']
                  else 'No timing packets observed.')
        code = self._session.metrics.get('play_response')
        play_status = f'/play: HTTP {code}. ' if type(code) is int and 100 <= code <= 599 else ''
        if self._session.media_requested:
            return f'{play_status}A media request was received. {timing}'
        return f'{play_status}No media request was received. {timing}'

    def status(self):
        with self._lock:
            if not self._loop:
                return {'idle': True, 'busy': False}
            try:
                return self._loop.call(self._read_status(), timeout=5)
            except Exception:
                return {'idle': True, 'busy': True, 'error': 'AirPlay status unavailable'}

    def _close_locked(self):
        runner, session = self._loop, self._session
        prepared_owner = self._prepared
        self._prepared = None
        self._loop = self._session = self._task = None
        try:
            if runner:
                try:
                    if session:
                        runner.call(session.close(), timeout=5)
                finally:
                    runner.close()
        finally:
            if prepared_owner:
                prepared_owner.cleanup()

    def stop(self):
        with self._lock:
            self._close_locked()
        return True, ''

    def shutdown(self):
        self.stop()
