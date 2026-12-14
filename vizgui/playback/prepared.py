"""Prepare bounded, private seekable copies for compatible Cast media."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile

from .. import platforms
from . import media

# Avoid unexpectedly copying large films or filling a user's cache partition.
MAX_SOURCE_BYTES = 1024 * 1024 * 1024
MAX_CACHE_BYTES = 2 * MAX_SOURCE_BYTES
MIN_FREE_BYTES = 256 * 1024 * 1024
PREPARE_TIMEOUT = 45


def _cache_used(cache_dir):
    """Count only our private prepared-file directories, without following links."""
    total = 0
    with os.scandir(cache_dir) as entries:
        for entry in entries:
            if not entry.name.startswith("vizgui-seekable-") or not entry.is_dir(follow_symlinks=False):
                continue
            with os.scandir(entry.path) as children:
                for child in children:
                    if child.is_file(follow_symlinks=False):
                        total += child.stat(follow_symlinks=False).st_size
    return total


def prepared_name(path):
    digest = hashlib.sha256(os.fsencode(os.path.abspath(path))).hexdigest()[:24]
    return f"vizgui-prepared-{digest}.mp4"


def prepare(path, cache_dir, profile=None):
    """Return (temporary-directory owner, MP4 path), or None for streaming fallback.

    Only H.264 with one AAC audio track is copied; track selection and subtitle
    handling remain on the existing streaming path. Nothing is written to the
    source directory and each output belongs to one playback session.
    """
    directory = None
    try:
        before = os.stat(path)
        if not os.path.isfile(path) or before.st_size <= 0 or before.st_size > MAX_SOURCE_BYTES:
            return None
        if profile is None:
            probe = subprocess.run(
                [platforms.find_tool("ffprobe"), "-v", "error", "-show_entries",
                 "stream=codec_type,codec_name,profile,channels,bits_per_raw_sample",
                 "-of", "json", path],
                capture_output=True, text=True, timeout=10, check=True, **platforms.no_window())
            streams = json.loads(probe.stdout).get("streams", [])
            video = [s for s in streams if s.get("codec_type") == "video"]
            audio = [s for s in streams if s.get("codec_type") == "audio"]
            eligible = (len(video) == 1 and video[0].get("codec_name") == "h264"
                        and len(audio) == 1 and audio[0].get("codec_name") == "aac"
                        and audio[0].get("profile") == "LC"
                        and audio[0].get("channels") in (1, 2))
        else:
            eligible = (profile.video_codec == "h264" and profile.video_stream_count == 1
                        and profile.audio_stream_count == 1
                        and profile.audio_codec == "aac" and profile.audio_profile == "LC"
                        and profile.audio_channels in (1, 2))
        if not eligible:
            return None
        os.makedirs(cache_dir, mode=0o700, exist_ok=True)
        if (_cache_used(cache_dir) + before.st_size + MIN_FREE_BYTES > MAX_CACHE_BYTES
                or shutil.disk_usage(cache_dir).free < before.st_size * 2 + MIN_FREE_BYTES):
            return None
        directory = tempfile.TemporaryDirectory(prefix="vizgui-seekable-", dir=cache_dir)
        output = os.path.join(directory.name, prepared_name(path))
        subprocess.run(
            [platforms.find_tool("ffmpeg"), "-nostdin", "-v", "error", "-i", path,
             "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-movflags", "+faststart",
             "-fs", str(MAX_SOURCE_BYTES + MIN_FREE_BYTES), output],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=PREPARE_TIMEOUT, check=True, **platforms.no_window())
        after = os.stat(path)
        if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                or not 0 < os.path.getsize(output) < MAX_SOURCE_BYTES + MIN_FREE_BYTES):
            directory.cleanup()
            return None
        return directory, output
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        if directory is not None:
            directory.cleanup()
        return None


def prepare_airplay(path, cache_dir):
    """Prepare a bounded H.264 MKV as seekable MP4 for one AirPlay session.

    Preserve video, use the first audio stream, and encode that audio to stereo
    AAC when needed. The returned temporary directory belongs to the caller.
    """
    directory = None
    try:
        before = os.stat(path)
        if not os.path.isfile(path) or before.st_size <= 0:
            return None, "The media file is not available."
        if before.st_size > MAX_SOURCE_BYTES:
            return None, "This MKV is too large for AirPlay's temporary preparation (1 GiB limit)."
        profile = media.probe_media(path)
        if not profile or profile.video_codec != 'h264':
            return None, "AirPlay MKV preparation currently requires H.264 video."
        os.makedirs(cache_dir, mode=0o700, exist_ok=True)
        if (_cache_used(cache_dir) + before.st_size + MIN_FREE_BYTES > MAX_CACHE_BYTES
                or shutil.disk_usage(cache_dir).free < before.st_size * 2 + MIN_FREE_BYTES):
            return None, "Not enough free cache space to prepare this video."
        directory = tempfile.TemporaryDirectory(prefix='vizgui-seekable-', dir=cache_dir)
        output = os.path.join(directory.name, prepared_name(path))
        copy_audio = (profile.audio_codec == 'aac' and profile.audio_profile == 'LC'
                      and profile.audio_channels in (1, 2))
        audio_args = (['-c:a', 'copy'] if copy_audio else
                      ['-c:a', 'aac', '-ac', '2', '-b:a', '192k'])
        subprocess.run(
            [platforms.find_tool('ffmpeg'), '-nostdin', '-v', 'error', '-i', path,
             '-map', '0:v:0', '-map', '0:a:0?', '-c:v', 'copy', *audio_args,
             '-movflags', '+faststart', '-fs', str(MAX_SOURCE_BYTES + MIN_FREE_BYTES), output],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=120, check=True, **platforms.no_window())
        after = os.stat(path)
        if ((before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns)
                != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)
                or not 0 < os.path.getsize(output) < MAX_SOURCE_BYTES + MIN_FREE_BYTES):
            directory.cleanup()
            return None, "The source changed or the prepared video exceeded its size limit."
        return (directory, output), None
    except (OSError, subprocess.SubprocessError, ValueError, TypeError, AttributeError):
        if directory is not None:
            directory.cleanup()
        return None, "Could not prepare this MKV for AirPlay. Check FFmpeg and the source file."
