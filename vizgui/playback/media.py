"""Media profiles and lightweight helpers for Cast playback."""
import hashlib
import os
import json
import re
import subprocess
from dataclasses import asdict, dataclass, replace

from .. import platforms
from ..paths import CACHE, VIDEO_GLOBS

_EXTS = tuple(g[1:] for g in VIDEO_GLOBS)   # (".mp4", ".mkv", ...)


# Transfer characteristics of HDR video: PQ (HDR10, HDR10+, Dolby Vision 8.1's
# base layer) and HLG. Dolby Vision profile 5 has no HDR10 base and isn't covered.
HDR_TRANSFERS = ("smpte2084", "arib-std-b67")


@dataclass(frozen=True)
class MediaFormatProfile:
    """Known fields for one media format; ``None`` means unknown, not unsupported."""
    video_codec: str | None = None
    video_profile: str | None = None
    video_level: int | None = None
    width: int | None = None
    height: int | None = None
    frame_rate: str | None = None
    pixel_format: str | None = None
    bit_depth: int | None = None
    bit_rate: int | None = None
    color_transfer: str | None = None
    color_primaries: str | None = None
    color_space: str | None = None
    container: str | None = None
    audio_codec: str | None = None
    audio_profile: str | None = None
    audio_channels: int | None = None
    audio_layout: str | None = None
    audio_stream_count: int | None = None
    video_stream_count: int | None = None

    @property
    def size(self):
        return ((self.width, self.height)
                if self.width is not None and self.height is not None else None)

    @property
    def hdr(self):
        return self.color_transfer if self.color_transfer in HDR_TRANSFERS else None


@dataclass(frozen=True)
class PlaybackFormatProfile:
    """Source facts and the planned receiver-facing format for one Cast route.

    ``output`` describes the intended output path, not receiver-confirmed media.
    Fields the current encoder plan cannot guarantee remain unknown.
    """
    source: MediaFormatProfile | None
    output: MediaFormatProfile | None
    delivery: str


def _positive_int(value):
    try:
        number = int(value)
        return number if number > 0 else None
    except (TypeError, ValueError):
        return None


def _bit_depth(stream):
    depth = _positive_int(stream.get("bits_per_raw_sample"))
    if depth:
        return depth
    pixel_format = stream.get("pix_fmt") or ""
    match = re.search(r"p(9|10|12|14|16)(?:le|be)?$", pixel_format)
    if match:
        return int(match.group(1))
    if pixel_format.endswith("p") or pixel_format in ("yuv420p", "yuv422p", "yuv444p"):
        return 8
    return None


def _container_name(value):
    names = [name.strip().lower() for name in (value or "").split(",") if name.strip()]
    for common in ("mp4", "matroska", "webm", "mov", "avi", "mpegts", "ogg", "asf"):
        if common in names:
            return common
    return names[0] if names else None


def _stream_profile(video, audio, container):
    if video is None and audio is None and not container:
        return None
    rate = (video or {}).get("avg_frame_rate") or (video or {}).get("r_frame_rate")
    if rate in ("0/0", "N/A", ""):
        rate = None
    return MediaFormatProfile(
        video_codec=(video or {}).get("codec_name"),
        video_profile=(video or {}).get("profile"),
        video_level=_positive_int((video or {}).get("level")),
        width=_positive_int((video or {}).get("width")),
        height=_positive_int((video or {}).get("height")),
        frame_rate=rate,
        pixel_format=(video or {}).get("pix_fmt"),
        bit_depth=_bit_depth(video) if video else None,
        bit_rate=_positive_int((video or {}).get("bit_rate")),
        color_transfer=(video or {}).get("color_transfer"),
        color_primaries=(video or {}).get("color_primaries"),
        color_space=(video or {}).get("color_space"),
        container=_container_name(container),
        audio_codec=(audio or {}).get("codec_name"),
        audio_profile=(audio or {}).get("profile"),
        audio_channels=_positive_int((audio or {}).get("channels")),
        audio_layout=(audio or {}).get("channel_layout"),
        audio_stream_count=None,
    )


def probe_media(path):
    """Read source video/audio/container characteristics with one ffprobe call.

    Returns ``None`` if ffprobe fails or no useful streams are reported. Missing
    fields stay ``None`` so callers cannot confuse an incomplete probe with a
    confirmed unsupported format.
    """
    try:
        result = subprocess.run(
            [platforms.find_tool("ffprobe"), "-v", "error", "-show_entries",
             "format=format_name:stream=codec_type,codec_name,profile,level,width,height,"
             "avg_frame_rate,r_frame_rate,pix_fmt,bits_per_raw_sample,bit_rate,color_transfer,"
             "color_primaries,color_space,channels,channel_layout",
             "-of", "json", path],
            capture_output=True, text=True, timeout=30, check=True, **platforms.no_window())
        return profile_from_data(json.loads(result.stdout))
    except (OSError, ValueError, TypeError, KeyError, IndexError, AttributeError,
            subprocess.SubprocessError):
        return None


def profile_from_data(data):
    """Build the Cast source profile from an existing full ffprobe response."""
    if not isinstance(data, dict):
        return None
    streams = data.get("streams", [])
    if not isinstance(streams, list):
        return None
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    audios = [s for s in streams if s.get("codec_type") == "audio"]
    container = (data.get("format") or {}).get("format_name")
    profile = _stream_profile(video, audios[0] if audios else None, container)
    if profile is not None:
        return replace(profile, audio_stream_count=len(audios),
                       video_stream_count=sum(s.get("codec_type") == "video" for s in streams))
    return None


def cast_format_profile(source, delivery, *, max_height=None, tone_mapped=False,
                        prepared=False):
    """Describe source and planned Cast output separately; never claim test results.

    Direct/remux routes preserve source codecs. The VizGui live-transcode wrapper
    emits H.264/AAC in MP4; encoder-specific profile and pixel details stay unknown.
    """
    if source is None:
        return PlaybackFormatProfile(None, None, delivery)
    route = "prepared" if prepared else delivery
    if delivery != "transcode":
        if prepared:
            output = replace(source, container="mp4")
        elif delivery == "remux":
            output_audio_count = (None if source.audio_stream_count is None else
                                  1 if source.audio_stream_count else 0)
            has_audio = output_audio_count == 1
            output = replace(
                source, container="mp4",
                audio_codec="aac" if has_audio else None,
                audio_profile="LC" if has_audio else None,
                audio_channels=2 if has_audio else None,
                audio_layout="stereo" if has_audio else None,
                audio_stream_count=output_audio_count)
        else:
            output = source
    else:
        width, height = source.width, source.height
        if max_height == 1080 and width and height:
            scale = min(1.0, 1920 / width, 1080 / height)
            width = max(2, int(width * scale) // 2 * 2)
            height = max(2, int(height * scale) // 2 * 2)
        transfer = "bt709" if tone_mapped else source.color_transfer
        primaries = "bt709" if tone_mapped else source.color_primaries
        color_space = "bt709" if tone_mapped else source.color_space
        output_audio_count = (None if source.audio_stream_count is None else
                              1 if source.audio_stream_count else 0)
        has_audio = output_audio_count == 1
        output = MediaFormatProfile(
            video_codec="h264", width=width, height=height,
            frame_rate=source.frame_rate,
            color_transfer=transfer, color_primaries=primaries,
            color_space=color_space, container="mp4",
            audio_codec=("aac" if has_audio else None),
            audio_profile=("LC" if has_audio else None),
            audio_channels=(2 if has_audio else None),
            audio_layout=("stereo" if has_audio else None),
            audio_stream_count=output_audio_count)
    return PlaybackFormatProfile(source, output, route)


def cast_pipeline_context(source, delivery, encoder, *, tone_mapped=False,
                          audio_selected=False, subtitle_burned=False):
    """Inputs that can change sender-side load for the same receiver output.

    Omit container and measured bitrate from cross-file identity: they vary
    between otherwise equivalent films and do not describe decode complexity as
    reliably as codec/profile, dimensions, frame rate, and bit depth do.
    """
    processing_source = None
    if source is not None:
        source_fields = asdict(source)
        source_fields.pop("bit_rate", None)
        source_fields.pop("container", None)
        source_fields.pop("video_stream_count", None)
        processing_source = source_fields
    return {
        "source": processing_source,
        "delivery": delivery,
        "encoder": encoder,
        "tone_mapped": bool(tone_mapped),
        "audio_selected": bool(audio_selected),
        "subtitle_burned": bool(subtitle_burned),
    }


def video_info(path):
    """Compatibility view of the first video stream's size and HDR transfer."""
    profile = probe_media(path)
    if profile is None or profile.video_stream_count == 0:
        return None
    return {"size": profile.size, "hdr": profile.hdr}


def video_size(path):
    """Return first-video dimensions, or None when probing is inconclusive."""
    info = video_info(path)
    return info["size"] if info else None


def vcodec(path):
    """Video codec of the first video stream (e.g. 'h264', 'hevc'), or ''."""
    profile = probe_media(path)
    return profile.video_codec if profile and profile.video_codec else ""


def safe_name(path):
    """The sanitized basename go-chromecast serves and reports for a file (so the
    receiver's media filename can be matched back to its source)."""
    return re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(path)) or "video"


def device_tag(device):
    """A name for a Cast device's own files."""
    where = f"{device.get('addr')}:{device.get('cast_port') or ''}"
    return "tv-" + hashlib.sha256(where.encode()).hexdigest()[:10]


def symlink_serve(path, folder=None):
    """Serve a file via a safe-named symlink in ``folder``, which is one TV's:
    two shows can both have an S01E01.mkv. go-chromecast embeds the path in its
    URL query where '+' etc. misbehave, so the served name must be sanitized; a
    symlink avoids copying."""
    folder = folder or CACHE
    os.makedirs(folder, exist_ok=True)
    safe = safe_name(path)
    link = os.path.join(folder, safe)
    try:
        if os.path.lexists(link):
            os.remove(link)
        os.symlink(os.path.abspath(path), link)
        return link
    except OSError:
        return path


def _sorted_videos(folder):
    try:
        return sorted((os.path.join(folder, f) for f in os.listdir(folder)
                       if f.lower().endswith(_EXTS) and os.path.isfile(os.path.join(folder, f))),
                      key=str.lower)
    except OSError:
        return []


QUEUE_LIMIT = 50   # VLC is sent a queue one item at a time; Next doesn't need it


def _library_order(path):
    """The library's episode order for the show ``path`` belongs to, or None."""
    from ..library import LIBRARY       # late: the library imports a lot
    return LIBRARY.episode_order(path)


def _sequence(path):
    """(files in play order, index of ``path`` in them). A library episode
    follows its show's order, whichever folders the episodes are in (one
    folder per episode is common); anything else follows its folder."""
    want = os.path.normpath(path)
    for files in (_library_order(path), _sorted_videos(os.path.dirname(path))):
        for i, f in enumerate(files or ()):
            if os.path.normpath(f) == want:
                return files, i
    return [path], 0


def folder_queue(path):
    """What to play from ``path`` on: the rest of its show (library order) or
    of its folder, at most QUEUE_LIMIT items."""
    files, i = _sequence(path)
    return files[i:i + QUEUE_LIMIT]


def upcoming(path, count):
    """The next ``count`` files, as Next would step through them."""
    files, i = _sequence(path)
    return files[i + 1:i + 1 + count]


def next_file(path):
    files, i = _sequence(path)
    return files[i + 1] if i + 1 < len(files) else None


def prev_file(path):
    files, i = _sequence(path)
    return files[i - 1] if i > 0 else None
