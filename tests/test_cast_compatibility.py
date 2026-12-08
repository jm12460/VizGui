"""Per-target compatibility records use temporary files and fake devices."""
import json
import os
import time

from vizgui import cast_compatibility as compat
from vizgui.playback import media


def test_memory_is_scoped_to_device_and_file_and_contains_no_private_names(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    one = tmp_path / 'Private Movie.mkv'
    two = tmp_path / 'Other Movie.mkv'
    one.write_bytes(b'one')
    two.write_bytes(b'two')
    a = {'type': 'cast', 'addr': '192.0.2.10', 'cast_port': '8009'}
    b = {'type': 'cast', 'addr': '192.0.2.11', 'cast_port': '8009'}
    key = compat.media_key(a, str(one))
    assert compat.remember(key)
    assert compat.remembered(key)
    assert not compat.remembered(compat.media_key(b, str(one)))
    assert not compat.remembered(compat.media_key(a, str(two)))
    data = db.read_text()
    assert 'Private Movie' not in data and '192.0.2.10' not in data
    assert os.stat(db).st_mode & 0o777 == 0o600
    one.write_bytes(b'changed content')
    assert not compat.remembered(compat.media_key(a, str(one)))


def test_uuid_is_stable_across_address_changes(tmp_path):
    media = tmp_path / 'video.mkv'
    media.write_bytes(b'test')
    target = {'type': 'cast', 'addr': '192.0.2.10',
              'uuid': '12345678-1234-5678-1234-567812345678'}
    key = compat.media_key(target, str(media))
    assert compat.media_key({**target, 'addr': '192.0.2.11'}, str(media)) == key
    assert compat.media_key({**target, 'uuid': '87654321-1234-5678-1234-567812345678'}, str(media)) != key


def test_corrupt_memory_is_never_overwritten(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    db.write_text('not valid JSON')
    assert not compat.remember('a' * 64)
    assert db.read_text() == 'not valid JSON'


def test_memory_is_bounded(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    monkeypatch.setattr(compat, 'MAX_ENTRIES', 2)
    for key in ('a' * 64, 'b' * 64, 'c' * 64):
        assert compat.remember(key)
    assert json.loads(db.read_text())['entries'] == ['b' * 64, 'c' * 64]


def test_forget_removes_only_the_selected_record(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    first, second = 'a' * 64, 'b' * 64
    assert compat.remember(first)
    assert compat.remember(second)

    assert compat.forget(first)
    assert not compat.remembered(first)
    assert compat.remembered(second)
    assert json.loads(db.read_text())['entries'] == [second]


def test_forget_leaves_corrupt_memory_untouched(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    db.write_text('not valid JSON')
    assert not compat.forget('a' * 64)
    assert db.read_text() == 'not valid JSON'


def test_original_retry_clears_file_choice_and_is_consumed_once(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    key = 'a' * 64
    assert compat.remember(key)

    assert compat.prepare_original_retry(key)
    assert not compat.remembered(key)
    assert compat.consume_original_retry(key)
    assert not compat.consume_original_retry(key)
    assert json.loads(db.read_text())['original_once'] == []


def test_original_retry_preserves_corrupt_memory(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    db.write_text('not valid JSON')
    assert not compat.prepare_original_retry('a' * 64)
    assert db.read_text() == 'not valid JSON'


def test_output_signature_is_endpoint_delivery_and_pipeline_scoped():
    target = {'type': 'cast', 'uuid': '12345678-1234-5678-1234-567812345678'}
    profile = {"video_codec": "h264", "width": 1920, "height": 1080,
               "color_transfer": "bt709"}
    first = compat.format_key(target, profile, "transcode", {"encoder": "libx264"})
    assert first == compat.format_key(target, dict(profile), "transcode", {"encoder": "libx264"})
    assert first != compat.format_key(target, profile, "direct", {"encoder": "libx264"})
    assert first != compat.format_key(target, profile, "transcode", {"encoder": "vaapi"})
    assert first != compat.format_key({**target, "uuid": "87654321-1234-5678-1234-567812345678"},
                                      profile, "transcode", {"encoder": "libx264"})


def test_output_signature_distinguishes_receiver_facing_format_details():
    target = {'type': 'cast', 'uuid': '12345678-1234-5678-1234-567812345678'}
    base = {"video_codec": "h264", "video_profile": "High", "width": 1920,
            "height": 1080, "bit_depth": 8, "color_transfer": "bt709",
            "audio_codec": "aac"}
    key = compat.format_key(target, base, "transcode", {"encoder": "libx264"})
    for change in ({"video_codec": "hevc"}, {"video_profile": "Main 10"},
                   {"width": 3840, "height": 2160}, {"bit_depth": 10},
                   {"color_transfer": "smpte2084"}, {"audio_codec": "eac3"}):
        assert key != compat.format_key(target, {**base, **change}, "transcode",
                                        {"encoder": "libx264"})


def test_cross_file_key_shares_4k_aspect_ratios_with_same_receiver_output_class():
    target = {'type': 'cast', 'uuid': '12345678-1234-5678-1234-567812345678'}
    common = dict(video_codec="hevc", video_profile="Main 10", video_level=150,
                  width=3840, frame_rate="24000/1001", pixel_format="yuv420p10le",
                  bit_depth=10, color_transfer="smpte2084", color_primaries="bt2020",
                  color_space="bt2020nc")
    fellowship = media.MediaFormatProfile(
        **common, height=2160, audio_codec="truehd", audio_profile="Dolby Atmos",
        audio_channels=8, audio_layout="7.1", audio_stream_count=2)
    vendetta = media.MediaFormatProfile(
        **common, height=1608, audio_codec="aac", audio_profile="LC",
        audio_channels=8, audio_layout="7.1", audio_stream_count=1)

    keys = []
    for source in (fellowship, vendetta):
        candidate = media.cast_format_profile(source, "transcode", tone_mapped=True)
        pipeline = media.cast_pipeline_context(
            source, "transcode", "h264_nvenc", tone_mapped=True)
        keys.append(compat.cross_file_key(
            target, candidate.output, candidate.delivery, pipeline))

    assert keys[0] == keys[1]


def test_cross_file_key_separates_receiver_or_sender_compatibility_changes():
    target = {'type': 'cast', 'uuid': '12345678-1234-5678-1234-567812345678'}
    source = media.MediaFormatProfile(
        video_codec="hevc", video_profile="Main 10", video_level=150,
        width=3840, height=2160, frame_rate="24000/1001",
        pixel_format="yuv420p10le", bit_depth=10,
        color_transfer="smpte2084", color_primaries="bt2020",
        color_space="bt2020nc", audio_codec="truehd", audio_channels=8,
        audio_layout="7.1", audio_stream_count=2)
    candidate = media.cast_format_profile(source, "transcode", tone_mapped=True)
    pipeline = media.cast_pipeline_context(
        source, "transcode", "h264_nvenc", tone_mapped=True)
    key = compat.cross_file_key(target, candidate.output, candidate.delivery, pipeline)

    changed_profiles = [
        media.MediaFormatProfile(**{**candidate.output.__dict__, "video_codec": "hevc"}),
        media.MediaFormatProfile(**{**candidate.output.__dict__, "color_transfer": "smpte2084"}),
        media.MediaFormatProfile(**{**candidate.output.__dict__, "audio_codec": "eac3"}),
        media.MediaFormatProfile(**{**candidate.output.__dict__, "width": 1920,
                                    "height": 1080}),
    ]
    assert all(compat.cross_file_key(target, profile, "transcode", pipeline) != key
               for profile in changed_profiles)
    assert compat.cross_file_key(target, candidate.output, "remux", pipeline) != key
    other_pipeline = {**pipeline, "encoder": "libx264"}
    assert compat.cross_file_key(target, candidate.output, "transcode", other_pipeline) != key
    other_pipeline = {**pipeline, "source": {**pipeline["source"], "video_codec": "h264"}}
    assert compat.cross_file_key(target, candidate.output, "transcode", other_pipeline) != key
    other_target = {**target, "uuid": "87654321-1234-5678-1234-567812345678"}
    assert compat.cross_file_key(other_target, candidate.output, "transcode", pipeline) != key


def test_cross_file_learning_is_disabled_without_exact_dev_opt_in(monkeypatch):
    monkeypatch.delenv(compat.DEV_CROSS_FILE_ENV, raising=False)
    assert not compat.cross_file_learning_enabled()
    monkeypatch.setenv(compat.DEV_CROSS_FILE_ENV, "true")
    assert not compat.cross_file_learning_enabled()
    monkeypatch.setenv(compat.DEV_CROSS_FILE_ENV, "1")
    assert compat.cross_file_learning_enabled()


def test_only_verified_fallback_success_applies_cross_file_with_ttl(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    fmt = "a" * 64
    file_a, file_b = "b" * 64, "c" * 64
    alternative = "d" * 64
    now = int(time.time())

    assert compat.record_observation(fmt, "ambiguous", file_key=file_a,
                                     reason="confirmation_timeout", now=now)
    assert compat.cross_file_preference(fmt, file_b, now=now) is None
    assert not compat.record_observation(fmt, "lower_resolution_fallback_success",
                                         file_key=file_a, evidence="automatic_verified_buffering",
                                         now=now)
    assert compat.record_observation(fmt, "lower_resolution_fallback_success",
                                     file_key=file_a, alternative_key=alternative,
                                     evidence="automatic_verified_buffering", now=now)
    assert compat.cross_file_preference(fmt, file_a, now=now) is None
    assert compat.cross_file_preference(fmt, file_b, now=now)["alternative"] == alternative
    assert compat.cross_file_preference(fmt, None, now=now) is None
    assert compat.cross_file_preference(fmt, file_b,
                                        now=now + compat.PREFERENCE_TTL_SECONDS + 1) is None
    assert compat.forget_cross_file_preference(fmt)
    assert compat.cross_file_preference(fmt, file_b, now=now) is None


def test_observations_are_bounded_atomic_and_private(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    monkeypatch.setattr(compat, 'MAX_OBSERVATIONS', 2)
    for n in range(3):
        assert compat.record_observation(str(n) * 64, "confirmed_playing",
                                         file_key="f" * 64, now=100 + n)
    saved = json.loads(db.read_text())
    assert [o["format"] for o in saved["observations"]] == ["1" * 64, "2" * 64]
    assert os.stat(db).st_mode & 0o777 == 0o600
    assert not list(tmp_path.glob('.cast-compatibility-*'))
    assert "192.0.2." not in db.read_text() and "Private" not in db.read_text()


def test_observation_corruption_is_never_overwritten(tmp_path, monkeypatch):
    db = tmp_path / 'compatibility.json'
    monkeypatch.setattr(compat, 'COMPATIBILITY_PATH', str(db))
    db.write_text('{"version":1,"entries":[],"observations":[{"format":"bad"}]}')
    assert not compat.record_observation("a" * 64, "confirmed_playing")
    assert db.read_text().endswith('{"format":"bad"}]}')
