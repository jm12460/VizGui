"""Playback target contracts and built-in adapter types."""
from .base import PlaybackTarget, TargetCapabilities, UnavailableTarget
from .targets import CastTarget, VlcTarget
from .airplay_target import AirPlayTarget
from .pc_target import PcTarget

TARGET_FACTORIES = {"cast": CastTarget, "vlc": VlcTarget, "airplay": AirPlayTarget,
                    "pc": PcTarget}

__all__ = ["PlaybackTarget", "TargetCapabilities", "UnavailableTarget",
           "CastTarget", "VlcTarget", "TARGET_FACTORIES"]
