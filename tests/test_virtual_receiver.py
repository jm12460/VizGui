"""Engine scenarios driven by the deterministic virtual receiver."""
import pytest

from vizgui import config, engine, history
from vizgui.playback.media import MediaFormatProfile
from virtual_receiver import VirtualReceiver


class SimulatedClock:
    def __init__(self):
        self.value = 0.0

    def __call__(self):
        return self.value

    def advance_to(self, value):
        self.value = float(value)


@pytest.fixture
def lab(tmp_path, monkeypatch):
    media = tmp_path / "sample-4k.mkv"
    media.write_bytes(b"virtual media")
    profile = MediaFormatProfile(
        video_codec="hevc", video_profile="Main 10", video_level=153,
        width=3840, height=2160, frame_rate="24000/1001",
        pixel_format="yuv420p10le", bit_depth=10, bit_rate=18_000_000,
        color_transfer="smpte2084", color_primaries="bt2020",
        color_space="bt2020nc", container="matroska", audio_codec="eac3",
        audio_profile="E-AC-3", audio_channels=6, audio_layout="5.1",
        audio_stream_count=1, video_stream_count=1)
    monkeypatch.setattr(config, "CFG", {
        "targets": [{"type": "cast", "name": "Virtual TV", "addr": "virtual"}],
        "sources": [{"path": str(tmp_path)}], "auto_next": False,
        "web": {"token": "virtual-test-token"},
    })
    monkeypatch.setattr(config, "HOST", None)
    monkeypatch.setattr(history, "CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(history, "HISTORY_PATH", str(tmp_path / "history.json"))
    monkeypatch.setattr(history, "CURRENT_PATH", str(tmp_path / "current.json"))
    monkeypatch.setattr(engine.cast_compatibility, "COMPATIBILITY_PATH",
                        str(tmp_path / "compatibility.json"))
    monkeypatch.setattr(engine.probe, "probe", lambda _: {"chapters": []})
    monkeypatch.setattr(engine.probe, "probe_with_profile", lambda _: {
        "tracks": {"audio": [], "subs": [], "chapters": []},
        "profile": profile, "elapsed": 0.01})
    clock = SimulatedClock()
    monkeypatch.setattr(engine.time, "monotonic", clock)
    receiver = VirtualReceiver(clock)
    controller = engine.Engine()
    controller.targets = {"cast": receiver, "vlc": receiver}
    controller.active = receiver
    controller.target = "cast"
    controller.target_index = 0
    return controller, receiver, clock, str(media)


def poll_at(controller, receiver, clock, seconds):
    clock.advance_to(seconds)
    controller._poll_done(receiver.status())
    controller.tick()


def test_slow_receiver_setup_then_successful_4k_does_not_retry(lab):
    controller, receiver, clock, media = lab
    receiver.startup_delay = 18
    receiver.buffering_duration = 7.9

    controller.cast(media)
    for timestamp in (18, 20, 22, 24, 25.95):
        poll_at(controller, receiver, clock, timestamp)

    request = controller.web_status()["playback_request"]
    assert request["state"] == "playing"
    assert "compatibility_mode" not in request
    assert [launch["mode"] for launch in receiver.launches] == ["source"]


def test_original_resolution_success_does_not_create_cross_file_preference(lab, tmp_path,
                                                                            monkeypatch):
    controller, receiver, clock, media = lab
    monkeypatch.setenv("VIZGUI_DEV_CROSS_FILE_COMPAT", "1")
    receiver.startup_delay = 1
    receiver.buffering_duration = 1
    controller.cast(media)
    poll_at(controller, receiver, clock, 3)
    request = controller.web_status()["playback_request"]
    assert request["state"] == "playing"
    assert [launch["mode"] for launch in receiver.launches] == ["source"]
    records = engine.cast_compatibility._read_data()
    assert records is not None
    assert not any(item["kind"] == "lower_resolution_fallback_success"
                   for item in records["observations"])


def test_sustained_4k_buffering_retries_then_confirms_1080p(lab):
    controller, receiver, clock, media = lab
    receiver.startup_delay = 10
    receiver.buffering_duration = None
    receiver.retry_startup_delay = 2
    receiver.retry_buffering_duration = 1

    controller.cast(media)
    for timestamp in (10, 13, 16, 18):
        poll_at(controller, receiver, clock, timestamp)

    assert [launch["mode"] for launch in receiver.launches] == ["source", "1080p"]
    assert controller.web_status()["playback_request"]["compatibility_mode"] == "1080p"

    poll_at(controller, receiver, clock, 21)
    request = controller.web_status()["playback_request"]
    assert request["state"] == "playing"
    assert request["compatibility_mode"] == "1080p"


def test_receiver_controls_and_network_outage_are_scriptable(lab):
    controller, receiver, clock, media = lab
    receiver.outages = ((5, 8),)

    controller.cast(media)
    assert controller.web_status()["playback_request"]["state"] == "playing"

    poll_at(controller, receiver, clock, 5)
    assert controller.web_status()["receiver_unreachable"] is True
    poll_at(controller, receiver, clock, 8)
    assert controller.web_status()["receiver_unreachable"] is False

    receiver.pause()
    controller._poll_done(receiver.status())
    assert controller.web_status()["now"]["state"] == "PAUSED"
    receiver.seek_to(90)
    controller._poll_done(receiver.status())
    assert controller.web_status()["now"]["pos"] == 90
    assert ("seek_to", 90) in receiver.operations


def test_dev_learning_shares_only_matching_output_format_across_files(lab, tmp_path, monkeypatch):
    controller, receiver, clock, first = lab
    monkeypatch.setenv("VIZGUI_DEV_CROSS_FILE_COMPAT", "1")
    second = tmp_path / "different-title-same-format.mkv"
    other = tmp_path / "different-codec.mp4"
    second.write_bytes(b"second virtual media")
    other.write_bytes(b"different virtual media")
    from vizgui.playback.media import MediaFormatProfile
    # Fixture profiles are selected by path to model distinct files accurately.
    default_profile = MediaFormatProfile(
        video_codec="hevc", video_profile="Main 10", video_level=153,
        width=3840, height=2160, frame_rate="24000/1001",
        pixel_format="yuv420p10le", bit_depth=10, bit_rate=18_000_000,
        color_transfer="smpte2084", color_primaries="bt2020",
        color_space="bt2020nc", container="matroska", audio_codec="eac3",
        audio_profile="E-AC-3", audio_channels=6, audio_layout="5.1",
        audio_stream_count=1, video_stream_count=1)
    h264 = MediaFormatProfile(video_codec="h264", video_profile="High", width=3840,
                              height=2160, bit_depth=8, frame_rate="24000/1001",
                              container="mp4", audio_codec="aac", audio_channels=2,
                              audio_stream_count=1, video_stream_count=1)
    def fake_probe(path):
        profile = h264 if path == str(other) else default_profile
        return {"tracks": {"audio": [], "subs": [], "chapters": []},
                "profile": profile, "elapsed": 0.01}
    monkeypatch.setattr(engine.probe, "probe_with_profile", fake_probe)
    receiver.startup_delay = 1
    receiver.buffering_duration = None
    receiver.retry_startup_delay = 1
    receiver.retry_buffering_duration = 0

    controller.cast(first)
    for timestamp in (1, 4, 9, 12):
        poll_at(controller, receiver, clock, timestamp)
    poll_at(controller, receiver, clock, 14)
    assert [launch["mode"] for launch in receiver.launches] == ["source", "1080p"]
    assert controller.web_status()["playback_request"]["state"] == "playing"

    controller.cast(str(second))
    assert receiver.launches[-1]["mode"] == "1080p"
    request = controller.web_status()["playback_request"]
    assert request.get("compatibility_learned") is True
    poll_at(controller, receiver, clock, 15)
    reset = controller.reset_cast_compatibility(request["id"])
    assert reset["ok"] is True
    assert receiver.launches[-1]["mode"] == "source"
    assert controller.web_status()["playback_request"].get("compatibility_learned") is not True

    controller.cast(str(other))
    assert receiver.launches[-1]["mode"] == "source"
    assert controller.web_status()["playback_request"].get("compatibility_learned") is not True


def test_virtual_trace_logs_buffering_as_ambiguous_evidence(lab, caplog):
    controller, receiver, clock, media = lab
    receiver.startup_delay = 1
    receiver.buffering_duration = 2
    controller.cast(media)
    with caplog.at_level("INFO", logger="viz-gui"):
        for timestamp in (1, 2, 3):
            poll_at(controller, receiver, clock, timestamp)
    assert "Cast first buffering observed" in caplog.text
    assert "buffering is not evidence of codec incompatibility" in caplog.text
    assert "physical first visible frame is not observable" in caplog.text
