#!/usr/bin/env bash
# Experimental, isolated AirPlay receiver test. Run from the source checkout.
set -eu
cd "$(dirname "$0")"

for tool in python ffmpeg; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        printf 'This test needs %s installed. Please install it and try again.\n' "$tool" >&2
        exit 1
    fi
done

test_dir=$(mktemp -d "${TMPDIR:-/tmp}/vizgui-airplay-test-XXXXXX")
export XDG_CONFIG_HOME="$test_dir/config"
export XDG_CACHE_HOME="$test_dir/cache"
printf '%s\n' 'Preparing an isolated test environment. Installing Python dependencies may take a few minutes.'
python -m venv "$test_dir/venv"
"$test_dir/venv/bin/python" -m pip install '.[airplay]'

printf '\n%s\n' 'VizGui will open with a separate, temporary configuration.' \
    'Choose standalone if prompted. In Setup, choose Playback targets → Add AirPlay and pair the TV.' \
    'When pairing succeeds, close VizGui to continue this test.'
read -r -p 'Press Enter to open VizGui, or Ctrl+C to stop: ' _
"$test_dir/venv/bin/viz-gui"

config_file="$XDG_CONFIG_HOME/vizgui/config.json"
if ! "$test_dir/venv/bin/python" -c 'import sys; from vizgui.airplay_queue_probe import load_test_target; load_test_target(sys.argv[1])' "$config_file" 2>/dev/null; then
    printf '\n%s\n' 'No paired AirPlay target was found in the test configuration. Run the launcher again to retry.' >&2
    exit 1
fi

printf '\n%s\n' 'A 30-second test pattern and tone will be sent to the paired TV.' \
    'Make sure the TV is idle and on the same network as this computer.'
read -r -p 'Press Enter to start the test, or Ctrl+C to stop: ' _
mkdir -p "$test_dir/sample"
ffmpeg -hide_banner -loglevel error -f lavfi -i 'testsrc2=size=640x360:rate=24' \
    -f lavfi -i 'sine=frequency=440:sample_rate=48000' -t 30 \
    -c:v libx264 -preset ultrafast -pix_fmt yuv420p -profile:v baseline \
    -g 72 -sc_threshold 0 -c:a aac -ac 2 -f hls -hls_time 3 -hls_list_size 0 \
    -hls_segment_filename "$test_dir/sample/segment-%03d.ts" "$test_dir/sample/index.m3u8"
"$test_dir/venv/bin/python" -m vizgui.airplay_queue_probe \
    --config "$config_file" --tv-idle --video "$test_dir/sample/index.m3u8" \
    --video-session --hls --hls-master
printf '\n%s\n' 'Please share the test output and whether you saw moving colors and heard a tone.'
