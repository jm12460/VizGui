"""Small pure helpers: time formatting, status parsing, cast planning."""
import os
import re

# Containers a Cast receiver plays directly (no repackaging) when the video is H.264.
DIRECT_CONTAINERS = ("mp4", "m4v", "mov")


def cast_plan(vcodec, ext):
    """How to send a file to a Cast device, given its video codec and extension:
      'direct'    -> serve the file as-is (H.264 in an mp4-family container)
      'remux'     -> container copy only, no re-encode (H.264 in e.g. mkv)
      'transcode' -> re-encode the video to H.264 (HEVC and everything else)
    This keeps go-chromecast off its own slow CPU transcode path."""
    ext = (ext or "").lower().lstrip(".")
    if vcodec == "h264" and ext in DIRECT_CONTAINERS:
        return "direct"
    if vcodec == "h264":
        return "remux"
    return "transcode"


def fmt_time(s):
    s = int(s)
    h, m, sec = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def same_file(a, b):
    """Two paths to the same file, however a player writes them (VLC may
    differ from the path VizGui gave it in separators or, on Windows, case)."""
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def shared(holder, name):
    """An attribute that's really ``self.<holder>.<name>``, which several
    objects have in common."""
    return property(lambda self: getattr(getattr(self, holder), name),
                    lambda self, value: setattr(getattr(self, holder), name, value))


def display(file_name):
    if not file_name:
        return ""
    from .qmlbridge.names import display_name
    return display_name(file_name)["line"] or file_name


def discovery_plan(scan, targets, button="Scan for Cast devices", add_hint=""):
    """Decide what a Cast scan should do, given its results and the current targets.
    Pure (no UI): returns (to_add, status_message). ``button`` is the scan
    button's name in the window showing the message; ``add_hint`` says where
    to add a TV by its address when the scan finds nothing.

    ``scan`` is chromecast.discover()'s result, a plain device list, or the
    {"error": text} run_async reports when the scan itself raised. A scan
    that couldn't run says why; it is never reported as "no TVs found".

    Only the unambiguous case auto-adds — a fresh setup where exactly one device
    is on the network. With several devices we never presume; we list them and
    let the user pick (via Scan), so nobody with many TVs gets them all dumped in.
    Adding a target only lists it as a possible destination; it never connects to
    or commands the device.
    """
    if isinstance(scan, dict):
        if scan.get("error"):
            return [], scan.get("message") or (
                f"The search for Cast devices failed ({scan['error']}). Scan again.")
        devs = scan.get("devices") or []
    else:
        devs = scan if isinstance(scan, list) else []
    cast_addrs = {t.get("addr") for t in targets if t.get("type") == "cast"}
    new = [d for d in devs if d.get("addr") not in cast_addrs]
    if not new:
        if devs:
            return [], ""   # everything found is already a target
        return [], ("No Cast devices found. Make sure the TV or Chromecast is on and on "
                    "the same network as this computer (not a guest network), then click "
                    f"“{button}”." + (f" {add_hint}" if add_hint else ""))
    if cast_addrs:
        names = ", ".join(f"{d['name']} ({d['addr']})" for d in new)
        return [], f"Also on your network: {names} — use “{button}” to add."
    if len(new) == 1:
        d = new[0]
        return [d], (f"✓ Found your TV: {d['name']}. Click Save to keep it. To use the "
                     "remote's power, input and menu keys too, select it and click "
                     "“Pair TV remote…”.")
    names = ", ".join(d["name"] for d in new)
    return [], (f"Found {len(new)} Cast devices ({names}). Click “{button}” "
                "to add the one you want.")


def screen_id(status, index):
    """What a server knows the screen at ``index`` of its status by, besides
    that number (places.screen_key), or ""."""
    targets = (status or {}).get("targets") or []
    target = targets[index] if type(index) is int and 0 <= index < len(targets) else None
    if not isinstance(target, dict) or target.get("type") in (None, "", "local_vlc"):
        return ""
    return f"{target['type']} {target.get('addr') or ''}"


def parse_status(line):
    """Parse a go-chromecast status line into {state, pos, dur, file}.
    Example: 'Default Media Receiver (PAUSED), [http://...media_file=/p/x.mp4&...],
              time remaining=31s/1298s, volume=0.23, muted=false'
    The first time value is the current position, the second the duration."""
    d = {}
    m = re.search(r"\((PLAYING|PAUSED|BUFFERING|LOADING|IDLE)\)", line)
    d["state"] = m.group(1) if m else ("IDLE" if ("Idle" in line or "Backdrop" in line) else "")
    m = re.search(r"=(\d+)s/(\d+)s", line)
    if m:
        d["pos"], d["dur"] = int(m.group(1)), int(m.group(2))
    m = re.search(r"media_file=([^&\]]+)", line)
    if m:
        d["file"] = os.path.basename(m.group(1))
    # Keep the receiver's content identifier internal: it lets the owner
    # distinguish a reconnect to the same stream from a different Cast session.
    m = re.search(r"\[(https?://[^\]]+)\]", line)
    if m:
        d["content_id"] = m.group(1)
    return d
