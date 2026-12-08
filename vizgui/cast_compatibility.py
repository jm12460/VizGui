"""Private, bounded per-file choices and reversible Cast observations."""
import dataclasses
from fractions import Fraction
import hashlib
import json
import os
import tempfile
import time
import uuid

from .paths import CONFIG_DIR

COMPATIBILITY_PATH = os.path.join(CONFIG_DIR, 'cast_compatibility.json')
MAX_ENTRIES = 256
MAX_OBSERVATIONS = 256
MAX_ORIGINAL_ONCE = 256
PREFERENCE_TTL_SECONDS = 90 * 24 * 60 * 60
DEV_CROSS_FILE_ENV = "VIZGUI_DEV_CROSS_FILE_COMPAT"
_KINDS = {"confirmed_playing", "ambiguous", "lower_resolution_fallback_success"}
_AMBIGUOUS_REASONS = {"launch_failed", "confirmation_timeout", "network_unreachable"}
_FALLBACK_EVIDENCE = {"automatic_verified_buffering", "user_requested_retry"}


def cross_file_learning_enabled():
    """Cross-file application is an explicit development-only opt-in."""
    return os.environ.get(DEV_CROSS_FILE_ENV) == "1"


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                    ensure_ascii=True).encode()).hexdigest()


def _is_hash(value):
    return (isinstance(value, str) and len(value) == 64
            and all(c in "0123456789abcdef" for c in value))


def endpoint_key(target):
    """Hash stable Cast UUID, or a lower-confidence address/port fallback."""
    if not isinstance(target, dict) or target.get("type") != "cast":
        return None
    raw_uuid = target.get("uuid")
    try:
        identity = ("cast_uuid", str(uuid.UUID(raw_uuid))) if raw_uuid else None
    except (ValueError, TypeError, AttributeError):
        identity = None
    if identity is None:
        addr = target.get("addr")
        if not isinstance(addr, str) or not addr.strip():
            return None
        identity = ("cast_address", addr.strip().lower(),
                    str(target.get("cast_port") or "8009"))
    return _hash(identity)


def format_key(target, output_profile, delivery, pipeline=None):
    """Hash endpoint + output format + route + source/encoder pipeline context.

    ``output_profile`` may be a dataclass or mapping. No media path, device name,
    address, or credential is stored in the resulting key.
    """
    endpoint = endpoint_key(target)
    if endpoint is None or not isinstance(delivery, str) or not delivery:
        return None
    if dataclasses.is_dataclass(output_profile):
        profile = dataclasses.asdict(output_profile)
    elif isinstance(output_profile, dict):
        profile = output_profile
    else:
        return None
    try:
        payload = {"endpoint": endpoint, "delivery": delivery,
                   "output": profile, "pipeline": pipeline or {}}
        return _hash(payload)
    except (TypeError, ValueError):
        return None


def _as_mapping(value):
    if dataclasses.is_dataclass(value):
        return dataclasses.asdict(value)
    return value if isinstance(value, dict) else {}


def _resolution_class(profile):
    width, height = profile.get("width"), profile.get("height")
    if type(width) is not int or type(height) is not int or width <= 0 or height <= 0:
        return None
    longest = max(width, height)
    if longest >= 7680:
        return "8k+"
    if longest >= 3840:
        return "4k"
    if longest >= 2560:
        return "1440p"
    if longest >= 1920:
        return "1080p"
    if longest >= 1280:
        return "720p"
    return "below-720p"


def _frame_rate_class(value):
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        rate = float(Fraction(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    if rate <= 24:
        return "24fps-or-less"
    if rate <= 30:
        return "25-30fps"
    if rate <= 60:
        return "31-60fps"
    return "over-60fps"


def _receiver_profile_class(value):
    profile = _as_mapping(value)
    return {
        "video_codec": profile.get("video_codec"),
        "video_profile": profile.get("video_profile"),
        "video_level": profile.get("video_level"),
        "resolution": _resolution_class(profile),
        "frame_rate": _frame_rate_class(profile.get("frame_rate")),
        "bit_depth": profile.get("bit_depth"),
        "color_transfer": profile.get("color_transfer"),
        "color_primaries": profile.get("color_primaries"),
        "color_space": profile.get("color_space"),
        "container": profile.get("container"),
        "audio_codec": profile.get("audio_codec"),
        "audio_profile": profile.get("audio_profile"),
        "audio_channels": profile.get("audio_channels"),
        "audio_layout": profile.get("audio_layout"),
        "audio_stream_count": profile.get("audio_stream_count"),
    }


def _sender_pipeline_class(value):
    pipeline = _as_mapping(value)
    source = _as_mapping(pipeline.get("source"))
    return {
        "delivery": pipeline.get("delivery"),
        "encoder": pipeline.get("encoder"),
        "tone_mapped": pipeline.get("tone_mapped"),
        "audio_selected": pipeline.get("audio_selected"),
        "subtitle_burned": pipeline.get("subtitle_burned"),
        # These describe sender-side video work. Exact dimensions and aspect
        # ratio are retained in the media probe, while learning uses a workload
        # class so cinema and 16:9 4K sources can share evidence.
        "source_video": {
            "codec": source.get("video_codec"),
            "profile": source.get("video_profile"),
            "level": source.get("video_level"),
            "resolution": _resolution_class(source),
            "frame_rate": _frame_rate_class(source.get("frame_rate")),
            "bit_depth": source.get("bit_depth"),
            "color_transfer": source.get("color_transfer"),
            "color_primaries": source.get("color_primaries"),
            "color_space": source.get("color_space"),
        },
        # Source audio codec and stream count are omitted: the Cast transcode
        # normalizes receiver output to AAC stereo. Channel class still guards
        # against a materially different decode workload.
        "source_audio_channels": (
            "multichannel" if (type(source.get("audio_channels")) is int
                               and source["audio_channels"] > 2)
            else source.get("audio_channels")),
    }


def cross_file_key(target, output_profile, delivery, pipeline=None):
    """Hash a receiver-facing format class with a coarse sender-workload guard.

    Resolution classes intentionally ignore aspect ratio. Detailed source
    audio/container metadata stays out of identity when the route normalizes it;
    encoder, source-video workload, delivery and output audio remain significant.
    """
    endpoint = endpoint_key(target)
    if endpoint is None or not isinstance(delivery, str) or not delivery:
        return None
    try:
        return _hash({"endpoint": endpoint, "delivery": delivery,
                      "output": _receiver_profile_class(output_profile),
                      "sender": _sender_pipeline_class(pipeline)})
    except (TypeError, ValueError):
        return None


def media_key(target, path):
    """Hash a target identity and file fingerprint; never persist paths or addresses."""
    if not isinstance(target, dict) or target.get('type') != 'cast' or not path:
        return None
    raw_uuid = target.get('uuid')
    try:
        identity = ('uuid', str(uuid.UUID(raw_uuid))) if raw_uuid else None
    except (ValueError, TypeError, AttributeError):
        identity = None
    if identity is None:
        addr = target.get('addr')
        if not isinstance(addr, str) or not addr.strip():
            return None
        identity = ('address', addr.strip().lower(), str(target.get('cast_port') or '8009'))
    try:
        info = os.stat(path)
        if not os.path.isfile(path):
            return None
        payload = [identity, os.path.abspath(path), info.st_size, info.st_mtime_ns]
        return hashlib.sha256(json.dumps(payload, ensure_ascii=True).encode()).hexdigest()
    except (OSError, TypeError, ValueError):
        return None


def _read_data():
    try:
        with open(COMPATIBILITY_PATH, encoding='utf-8') as f:
            data = json.load(f)
        if (not isinstance(data, dict) or data.get('version') != 1
                or not isinstance(data.get('entries'), list)):
            return None
        entries = data['entries']
        if not all(_is_hash(e) for e in entries):
            return None
        observations = data.get("observations", [])
        if not isinstance(observations, list):
            return None
        original_once = data.get("original_once", [])
        if (not isinstance(original_once, list)
                or not all(_is_hash(entry) for entry in original_once)):
            return None
        for observation in observations:
            if (not isinstance(observation, dict) or not _is_hash(observation.get("format"))
                    or observation.get("kind") not in _KINDS
                    or type(observation.get("at")) is not int or observation["at"] <= 0):
                return None
            for field in ("file", "alternative"):
                if observation.get(field) is not None and not _is_hash(observation[field]):
                    return None
            if (observation["kind"] == "ambiguous"
                    and observation.get("reason") not in _AMBIGUOUS_REASONS):
                return None
            if (observation["kind"] == "lower_resolution_fallback_success"
                    and (not _is_hash(observation.get("alternative"))
                         or observation.get("evidence") not in _FALLBACK_EVIDENCE)):
                return None
        return {"version": 1, "entries": entries[-MAX_ENTRIES:],
                "observations": observations[-MAX_OBSERVATIONS:],
                "original_once": original_once[-MAX_ORIGINAL_ONCE:]}
    except FileNotFoundError:
        return None if os.path.lexists(COMPATIBILITY_PATH) else {
            "version": 1, "entries": [], "observations": [], "original_once": []}
    except (OSError, ValueError, TypeError):
        return None


def _read():
    """Compatibility reader retained for the original per-file choice API."""
    data = _read_data()
    return data["entries"] if data is not None else None


def _write_data(data):
    temp = None
    try:
        directory = os.path.dirname(COMPATIBILITY_PATH)
        os.makedirs(directory, mode=0o700, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix='.cast-compatibility-', dir=directory)
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump({"version": 1,
                       "entries": data["entries"][-MAX_ENTRIES:],
                       "observations": data["observations"][-MAX_OBSERVATIONS:],
                       "original_once": data["original_once"][-MAX_ORIGINAL_ONCE:]}, f,
                      separators=(",", ":"))
        os.replace(temp, COMPATIBILITY_PATH)
        return True
    except OSError:
        return False
    finally:
        if temp is not None:
            try:
                os.unlink(temp)
            except OSError:
                pass


def remembered(key):
    if not key:
        return False
    entries = _read()
    return entries is not None and key in entries


def remember(key):
    """Record the existing per-target/per-file 1080p choice."""
    if not key:
        return False
    data = _read_data()
    if data is None:
        return False
    data["entries"] = [entry for entry in data["entries"] if entry != key]
    data["entries"].append(key)
    return _write_data(data)


def forget(key):
    """Remove one saved per-file choice; leave other records untouched."""
    if not key:
        return False
    data = _read_data()
    if data is None or key not in data["entries"]:
        return False
    data["entries"] = [entry for entry in data["entries"] if entry != key]
    return _write_data(data)


def prepare_original_retry(key):
    """Clear one file's 1080p choice and force its next cast to try source quality."""
    if not _is_hash(key):
        return False
    data = _read_data()
    if data is None or key not in data["entries"]:
        return False
    data["entries"] = [entry for entry in data["entries"] if entry != key]
    data["original_once"] = [entry for entry in data["original_once"] if entry != key]
    data["original_once"].append(key)
    return _write_data(data)


def consume_original_retry(key):
    """Consume a queued one-time source-quality override for a media item."""
    if not _is_hash(key):
        return False
    data = _read_data()
    if data is None or key not in data["original_once"]:
        return False
    data["original_once"] = [entry for entry in data["original_once"] if entry != key]
    return _write_data(data)


def record_observation(key, kind, *, file_key=None, reason=None,
                       alternative_key=None, evidence=None, now=None):
    """Add one privacy-safe observation; ambiguous outcomes never become preferences."""
    if not _is_hash(key) or kind not in _KINDS:
        return False
    if file_key is not None and not _is_hash(file_key):
        return False
    if alternative_key is not None and not _is_hash(alternative_key):
        return False
    if kind == "ambiguous" and reason not in _AMBIGUOUS_REASONS:
        return False
    if (kind == "lower_resolution_fallback_success"
            and (alternative_key is None or evidence not in _FALLBACK_EVIDENCE
                 or file_key is None)):
        return False
    data = _read_data()
    if data is None:
        return False
    observation = {"format": key, "kind": kind,
                   "at": int(time.time() if now is None else now)}
    if file_key is not None:
        observation["file"] = file_key
    if reason is not None:
        observation["reason"] = reason
    if alternative_key is not None:
        observation["alternative"] = alternative_key
    if evidence is not None:
        observation["evidence"] = evidence
    # Keep only the newest observation for the same file and evidence class.
    dedupe = (key, kind, file_key, evidence)
    data["observations"] = [
        item for item in data["observations"]
        if (item.get("format"), item.get("kind"), item.get("file"),
            item.get("evidence")) != dedupe]
    data["observations"].append(observation)
    return _write_data(data)


def has_cross_file_preference(key, current_file_key=None, *, now=None):
    """Whether a different file has a recent, verified lower-resolution success."""
    return cross_file_preference(key, current_file_key, now=now) is not None


def cross_file_preference(key, current_file_key=None, *, now=None):
    """Return the newest qualifying fallback observation, or None."""
    if not _is_hash(key) or not _is_hash(current_file_key):
        return None
    data = _read_data()
    if data is None:
        return None
    current = int(time.time() if now is None else now)
    matches = [item for item in data["observations"] if
        item.get("format") == key
        and item.get("kind") == "lower_resolution_fallback_success"
        and item.get("alternative")
        and item.get("file") is not None
        and item.get("file") != current_file_key
        and 0 <= current - item.get("at", 0) <= PREFERENCE_TTL_SECONDS
    ]
    return max(matches, key=lambda item: item["at"]) if matches else None


def forget_cross_file_preference(key):
    """Clear learned fallback evidence for one endpoint/output/pipeline signature."""
    if not _is_hash(key):
        return False
    data = _read_data()
    if data is None:
        return False
    kept = [item for item in data["observations"]
            if not (item.get("format") == key
                    and item.get("kind") == "lower_resolution_fallback_success")]
    if len(kept) == len(data["observations"]):
        return False
    data["observations"] = kept
    return _write_data(data)
