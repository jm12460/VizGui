"""Filesystem paths, external tool locations, and logging setup.

OS-specific locations come from the platform layer, so this stays portable.
"""
import logging
import os

from . import platforms

GC = platforms.find_tool("go-chromecast", ["~/.local/bin/go-chromecast"])
VIDEO_GLOBS = ["*.mp4", "*.mkv", "*.m4v", "*.webm", "*.mov", "*.avi", "*.m2ts", "*.ts"]

CONFIG_DIR = platforms.config_dir()
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

CACHE = platforms.cache_dir()          # served media (symlinks / remuxes)
LOG_DIR = platforms.log_dir()
os.makedirs(LOG_DIR, exist_ok=True)
LOG_PATH = os.path.join(LOG_DIR, "viz-gui.log")
CASTER_LOG = os.path.join(LOG_DIR, "caster.log")   # VLC's own output; each TV's
                                                   # go-chromecast has a "caster-….log"

logging.basicConfig(
    filename=LOG_PATH, level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
log = logging.getLogger("viz-gui")
