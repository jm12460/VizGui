"""Startup health checks: given the config, which external tools are needed and
which are missing, and how to fix that here. Pure logic (the tool check and
platform are injectable) so it's testable."""
import sys

from . import platforms, sandbox

GC_FALLBACKS = ["~/.local/bin/go-chromecast"]


def missing(cfg, has_tool=None, vlc_present=None):
    """Return a list of (tool, consequence) for required-but-missing tools, based
    on the configured targets. ``has_tool`` and ``vlc_present`` are injectable for
    testing; VLC gets its own check because it's off-PATH on Windows/macOS."""
    has_tool = has_tool or platforms.has_tool
    vlc_present = vlc_present if vlc_present is not None else platforms.has_vlc
    targets = cfg.get("targets", [])
    needs_cast = any(t.get("type") == "cast" for t in targets)
    needs_vlc = any(t.get("type") == "vlc" for t in targets)
    out = []
    if needs_cast and not has_tool("go-chromecast", GC_FALLBACKS):
        out.append(("go-chromecast", "casting to a TV / Chromecast won't work"))
    if needs_cast and not has_tool("ffmpeg"):
        out.append(("ffmpeg", "transcoding HEVC or remuxing mkv to the TV won't work"))
    if needs_vlc and not vlc_present():
        out.append(("vlc", "the VLC target won't work"))
    return out


GO_CHROMECAST_RELEASES = "https://github.com/vishen/go-chromecast/releases"


def how_to_fix(tool, system=None, flatpak=None):
    """One or two plain sentences: how to get ``tool`` on this system."""
    system = sys.platform if system is None else system
    flatpak = sandbox.in_flatpak() if flatpak is None else flatpak
    if flatpak:
        return ("The VizGui Flatpak normally includes it, so this installation is "
                "incomplete. Update or reinstall the Flatpak.")
    if system.startswith("win"):
        if tool == "vlc":
            return "Install VLC from https://www.videolan.org."
        return "The Windows installer includes it: run the VizGui installer again."
    if system == "darwin":
        if tool == "go-chromecast":
            return f"Download go-chromecast from {GO_CHROMECAST_RELEASES} and put it on your PATH."
        return f"Install it with Homebrew: brew install {'--cask vlc' if tool == 'vlc' else tool}."
    if tool == "go-chromecast":
        return ("Run VizGui's install.sh again (it downloads go-chromecast), or put the "
                f"go-chromecast binary from {GO_CHROMECAST_RELEASES} in ~/.local/bin.")
    if tool == "vlc":
        return ("Install the vlc package with your package manager (on Fedora it comes "
                "from RPM Fusion), or remove VLC from your TVs in Settings (classic window: Setup).")
    return ("Install the ffmpeg package with your package manager (ffmpeg-free on "
            "Fedora).")


def report(missing_tools, system=None, flatpak=None):
    """The full explanation for the missing-tools warning."""
    lines = ["Some tools VizGui needs aren't installed:", ""]
    for tool, why in missing_tools:
        lines.append(f"• {tool}: {why}.")
        lines.append(f"   {how_to_fix(tool, system, flatpak)}")
        lines.append("")
    lines.append("After installing, restart VizGui. Settings → About → Diagnostics → Test "
                 "connection (classic window: Setup → Test connection) checks every TV and folder again.")
    return "\n".join(lines)
