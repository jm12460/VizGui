"""AirPlay MKV preparation uses temporary media and no receiver."""
import json
import shutil
import subprocess
from unittest.mock import Mock

import pytest

from vizgui.playback import prepared
from vizgui.playback.airplay_target import AirPlayTarget


def test_h264_mkv_with_ac3_is_prepared_as_h264_aac(tmp_path):
    ffmpeg = shutil.which('ffmpeg')
    ffprobe = shutil.which('ffprobe')
    if not ffmpeg or not ffprobe:
        pytest.skip('FFmpeg and ffprobe are required')
    source = tmp_path / 'episode.mkv'
    result = subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i',
        'color=c=black:s=160x90:r=10', '-f', 'lavfi', '-i',
        'anullsrc=r=48000:cl=stereo', '-t', '1', '-c:v', 'libx264',
        '-c:a', 'ac3', str(source)], capture_output=True, timeout=20)
    if result.returncode:
        pytest.skip('Required FFmpeg test encoders unavailable')
    ready, error = prepared.prepare_airplay(str(source), str(tmp_path / 'cache'))
    assert error is None
    owner, output = ready
    probe = subprocess.run([ffprobe, '-v', 'error', '-show_entries',
        'stream=codec_name,channels', '-of', 'json', output],
        capture_output=True, text=True, check=True, timeout=10)
    assert [(s['codec_name'], s.get('channels')) for s in json.loads(probe.stdout)['streams']] == [
        ('h264', None), ('aac', 2)]
    owner.cleanup()
    assert source.exists()
    assert not __import__('os').path.exists(output)


def test_superseded_mkv_preparation_is_cleaned_without_contacting_tv(monkeypatch):
    owner = Mock()
    monkeypatch.setattr(prepared, 'prepare_airplay', lambda *args: ((owner, '/tmp/fake.mp4'), None))
    checks = iter((True, False))
    target = AirPlayTarget()
    result = target.start_guarded('/media/episode.mkv', [], False, current=lambda: next(checks))
    assert result == {'error': 'Playback request superseded'}
    owner.cleanup.assert_called_once()
    assert target._loop is None


def test_unsupported_mkv_and_oversize_fail_without_creating_media(tmp_path, monkeypatch):
    source = tmp_path / 'episode.mkv'
    source.write_bytes(b'episode')
    monkeypatch.setattr(prepared, 'MAX_SOURCE_BYTES', 1)
    result, error = prepared.prepare_airplay(str(source), str(tmp_path / 'cache'))
    assert result is None and 'too large' in error
    assert not (tmp_path / 'cache').exists()
