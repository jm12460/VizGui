"""The live-transcode ffmpeg command go-chromecast runs (as a plain argument
list, so it works the same on every OS and file names need no quoting). The
video encoder is chosen by the platform layer (hardware if available, else
software libx264)."""
import os
import shlex
import subprocess

from . import platforms
from .paths import log


def encoder_name():
    """Video encoder a live transcode will use, e.g. 'h264_vaapi' or 'cpu' (for
    status/logging). Probed lazily on first use, not at import."""
    hw = platforms.hw_encode_args()
    if not hw:
        return "cpu"
    args = hw[1].split()
    return args[args.index("-c:v") + 1] if "-c:v" in args[:-1] else "hw"


# Text subtitles are burned from this file, in a folder of the TV they're for.
# ffmpeg is started in that folder and given only the bare name, since a full
# path (C:\\…, quotes, colons) would need filter-graph escaping.
_SUB_NAME = "vizsub.ass"

_FIT_1080 = "scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2"
_SDR_TAGS = " -color_primaries bt709 -color_trc bt709 -colorspace bt709"
_FILTERS = None


def _ffmpeg_filters():
    """Names of the filters this ffmpeg build has (cached once it has answered)."""
    global _FILTERS
    if _FILTERS is None:
        try:
            out = subprocess.run([platforms.find_tool("ffmpeg"), "-hide_banner", "-filters"],
                                 capture_output=True, text=True, timeout=10,
                                 **platforms.no_window()).stdout
        except (OSError, subprocess.SubprocessError):
            return frozenset()
        _FILTERS = frozenset(parts[1] for parts in (line.split() for line in out.splitlines())
                             if len(parts) >= 3)
    return _FILTERS


def can_tonemap():
    """True if ffmpeg can convert HDR to SDR (zscale needs ffmpeg built with zimg)."""
    filters = _ffmpeg_filters()
    return "zscale" in filters and "tonemap" in filters


def can_burn_text_subtitles():
    """True if ffmpeg can draw text subtitles (the subtitles filter needs ffmpeg
    built with libass). Image subtitles (PGS/VOBSUB) only need overlay."""
    return "subtitles" in _ffmpeg_filters()


def _tonemap_filter(transfer):
    """HDR (PQ or HLG, BT.2020) -> 8-bit SDR BT.709 via linear light. Without this,
    HDR re-encoded to H.264 keeps PQ/HLG values and looks washed out on the TV."""
    return (f"zscale=tin={transfer}:pin=bt2020:min=bt2020nc:t=linear:npl=100,"
            "format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


def prepare_subtitle(media_path, sub, folder):
    """Make a subtitle ready to burn. Image subs (PGS/VOBSUB) are composited by
    stream index and need no prep. Text subs are extracted (embedded) or converted
    (external) to a safe-named .ass in ``folder``, so the burn filter never has to
    escape a path.
    -> descriptor for ffmpeg_command ({kind:'image',si} / {kind:'text',file}), or None."""
    if not sub:
        return None
    if sub.get("kind") == "image" and sub.get("si") is not None:
        return {"kind": "image", "si": int(sub["si"])}
    out = os.path.join(folder, _SUB_NAME)
    try:
        os.makedirs(folder, exist_ok=True)
        if os.path.exists(out):
            os.remove(out)                # never reuse a stale sub if this fails
    except OSError:
        pass
    try:
        ff = platforms.find_tool("ffmpeg")
        if sub.get("external"):
            cmd = [ff, "-y", "-i", sub["external"], out]
        elif sub.get("si") is not None:
            cmd = [ff, "-y", "-i", media_path, "-map", f"0:s:{int(sub['si'])}", out]
        else:
            return None
        r = subprocess.run(cmd, capture_output=True, timeout=120, **platforms.no_window())
        if r.returncode == 0 and os.path.isfile(out) and os.path.getsize(out) > 0:
            return {"kind": "text", "file": out}
        log.warning("subtitle prep failed (rc=%s): %s", r.returncode,
                    r.stderr.decode("utf-8", "replace")[-200:] if r.stderr else "")
    except Exception as e:
        log.warning("subtitle prep failed: %s", e)
    return None


def _mid_args(audio, sub, upload="", max_height=None, tonemap=None, start=0):
    """ffmpeg maps + video filters (a list) for a chosen audio track and/or
    subtitle. ``upload`` (e.g. VAAPI's format=nv12,hwupload) must run last,
    after any burn-in, so it ends whichever filter chain is used.

    SDR: burn-in, then the 1080p scale. HDR (``tonemap`` = PQ/HLG transfer): scale
    first, then tone-map, then burn in, so the costly linear-light conversion
    works on a quarter of the pixels and subtitles are drawn on SDR frames.

    ``start``: where the input was sought to. Its frames count from 0 again,
    but a subtitle file has the film's own times, so the filter that draws it
    is given those."""
    fit = _FIT_1080 if max_height == 1080 else ""
    if tonemap:
        pre = [f for f in (fit, _tonemap_filter(tonemap)) if f]
        post = [upload] if upload else []
    else:
        pre = []
        post = [f for f in (fit, upload) if f]
    tail = "," + ",".join(post) if post else ""
    if sub and sub.get("kind") == "image":
        si = int(sub["si"])
        a = int(audio) if audio is not None else 0
        if pre:
            graph = f"[0:v:0]{','.join(pre)}[base];"
            if fit:   # scale the subtitle canvas with the video so positions line up
                graph += f"[0:s:{si}]{fit}[subs];[base][subs]"
            else:
                graph += f"[base][0:s:{si}]"
            graph += f"overlay{tail}[vo]"
        else:
            graph = f"[0:v:0][0:s:{si}]overlay{tail}[vo]"
        return ["-filter_complex", graph, "-map", "[vo]", "-map", f"0:a:{a}"]
    maps = ["-map", "0:v:0", "-map", f"0:a:{int(audio)}"] if audio is not None else []
    if sub:                                   # text subtitle burned via -vf
        burn = ["subtitles=" + os.path.basename(sub["file"])]
        if start:
            burn = [f"setpts=PTS+{int(start)}/TB", *burn, f"setpts=PTS-{int(start)}/TB"]
        chain = pre + burn + post
        return maps + ["-vf", ",".join(chain)]
    chain = pre + post
    return maps + (["-vf", ",".join(chain)] if chain else [])


def ffmpeg_command(path, copy_video=False, start=0, audio=None, sub=None, max_height=None,
                   hdr=None):
    """The ffmpeg argument list go-chromecast runs for live streaming: the
    video + stereo AAC as fragmented mp4 on stdout. Run it in
    the subtitle's folder when a text subtitle is burned in.

    copy_video=True: the video is already H.264, so just repackage it (``-c:v copy``)
    - a near-free live REMUX (no re-encode) for H.264 in a container go-chromecast
    can't serve directly (e.g. mkv). Otherwise re-encode to H.264 using the
    platform's hardware encoder, or software libx264 as a fallback.

    hdr: the source's PQ/HLG transfer (see media.video_info); a re-encode then
    tone-maps to SDR BT.709 when ffmpeg can, since Cast H.264 is SDR."""
    if sub:
        copy_video = False          # burning a subtitle requires re-encoding the video
    seek = ["-ss", str(int(start))] if start else []   # input seek, for resume
    src = ["-i", os.path.abspath(path)]
    upload = ""
    if copy_video:
        # Copied video can only begin at one of its keyframes, up to several
        # seconds before `start` (see stream_began). The sound begins there too,
        # instead of those seconds being silent.
        vin, venc = (["-noaccurate_seek"] if seek else []) + seek + src, ["-c:v", "copy"]
    else:
        hw = platforms.hw_encode_args()
        if hw:
            vin = shlex.split(hw[0]) + seek + src
            venc = shlex.split(hw[1])
            upload = hw[2] if len(hw) > 2 else ""
        else:
            # -pix_fmt yuv420p: libx264 otherwise keeps a 10-bit source's depth
            # and emits High 10 H.264, which Cast receivers can't decode.
            vin = seek + src
            venc = ("-c:v libx264 -pix_fmt yuv420p -preset veryfast -tune zerolatency "
                    "-crf 23 -maxrate 10M -bufsize 20M -g 48 -bf 0").split()
    tonemap = None
    if hdr and not copy_video:
        if can_tonemap():
            tonemap = hdr
            venc += _SDR_TAGS.split()
            log.info("tone-mapping %s HDR to SDR BT.709", hdr)
        else:
            log.warning("HDR (%s) source, but this ffmpeg lacks the zscale filter; "
                        "colors will look washed out", hdr)
    mid = _mid_args(audio, sub, upload, max_height, tonemap, start)
    return ([platforms.find_tool("ffmpeg") or "ffmpeg"] + vin + mid + venc +
            ["-c:a", "aac", "-ac", "2", "-b:a", "192k",
             "-movflags", "frag_keyframe+empty_moov+default_base_moof",
             "-f", "mp4", "-loglevel", "error", "pipe:1"])


def stream_began(path, start, audio=None):
    """Where in the file a copy_video stream asked to begin at ``start`` really
    begins, in seconds: ffmpeg opens it the same way and gives its first packet.
    ``start`` when that can't be found out."""
    start = int(start or 0)
    if start <= 0:
        return 0
    try:
        out = subprocess.run(
            [platforms.find_tool("ffmpeg") or "ffmpeg", "-nostdin", "-loglevel", "error",
             "-copyts", "-start_at_zero", "-noaccurate_seek", "-ss", str(start),
             "-i", os.path.abspath(path), "-map", "0:v:0", "-map", f"0:a:{int(audio or 0)}?",
             "-c", "copy", "-copypriorss", "1", "-frames:v", "1", "-frames:a", "1",
             "-f", "framecrc", "-"],
            capture_output=True, text=True, timeout=BEGAN_TIMEOUT_S, **platforms.no_window()).stdout
        return min([start, *_packet_times(out)])
    except (OSError, ValueError, ZeroDivisionError, subprocess.SubprocessError) as exc:
        log.warning("couldn't find where %s begins from %ss: %s", os.path.basename(path), start,
                    type(exc).__name__)
        return start


BEGAN_TIMEOUT_S = 5


def _packet_times(framecrc):
    """The packets' times in seconds, from ffmpeg's framecrc output:
    "#tb 0: 1/1000", then "stream, dts, pts, duration, size, checksum"."""
    base, times = {}, []
    for line in framecrc.splitlines():
        if line.startswith("#tb"):
            stream, _, unit = line[3:].partition(":")
            num, _, den = unit.partition("/")
            base[int(stream)] = int(num) / int(den)
        elif line and not line.startswith("#"):
            stream, dts, pts = (int(v) for v in line.split(",")[:3])
            if pts == _NO_TIME:              # (AVI has only the other)
                pts = dts
            if pts != _NO_TIME and stream in base:
                times.append(max(0.0, pts * base[stream]))
    return times


_NO_TIME = -(1 << 63)
