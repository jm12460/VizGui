#!/bin/sh
# VizGui is the interface: VLC runs with no window controls of its own.
exec /app/bin/vlc.bin --intf dummy "$@"
