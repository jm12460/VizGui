from vizgui import health


def _fake_has(present):
    return lambda name, fallbacks=(): name in present


def test_nothing_missing_when_all_present():
    cfg = {"targets": [{"type": "cast"}, {"type": "vlc"}]}
    assert health.missing(cfg, _fake_has({"go-chromecast", "ffmpeg"}),
                          vlc_present=lambda: True) == []


def test_cast_needs_gochromecast_and_ffmpeg():
    cfg = {"targets": [{"type": "cast"}]}
    tools = [t for t, _ in health.missing(cfg, _fake_has(set()))]
    assert "go-chromecast" in tools and "ffmpeg" in tools
    assert "vlc" not in tools


def test_vlc_target_needs_vlc_only():
    cfg = {"targets": [{"type": "vlc"}]}
    assert [t for t, _ in health.missing(cfg, _fake_has(set()),
                                         vlc_present=lambda: False)] == ["vlc"]


def test_empty_targets_needs_nothing():
    assert health.missing({"targets": []}, _fake_has(set())) == []


def test_each_entry_has_a_consequence_string():
    cfg = {"targets": [{"type": "cast"}, {"type": "vlc"}]}
    for tool, why in health.missing(cfg, _fake_has(set()), vlc_present=lambda: False):
        assert isinstance(why, str) and why


def test_how_to_fix_matches_the_install_method():
    linux = health.how_to_fix("go-chromecast", system="linux", flatpak=False)
    assert "install.sh" in linux and health.GO_CHROMECAST_RELEASES in linux
    assert "RPM Fusion" in health.how_to_fix("vlc", system="linux", flatpak=False)
    assert "package manager" in health.how_to_fix("ffmpeg", system="linux", flatpak=False)
    # The Flatpak and the Windows installer bundle the tools: reinstall.
    for tool in ("go-chromecast", "ffmpeg", "vlc"):
        assert "Flatpak" in health.how_to_fix(tool, system="linux", flatpak=True)
    assert "installer again" in health.how_to_fix("ffmpeg", system="win32", flatpak=False)
    # ...except VLC, which Windows users install themselves.
    assert "videolan.org" in health.how_to_fix("vlc", system="win32", flatpak=False)
    assert "brew" in health.how_to_fix("ffmpeg", system="darwin", flatpak=False)


def test_report_lists_each_tool_with_its_consequence_and_fix():
    cfg = {"targets": [{"type": "cast"}, {"type": "vlc"}]}
    miss = health.missing(cfg, _fake_has(set()), vlc_present=lambda: False)
    text = health.report(miss, system="linux", flatpak=False)
    for tool, why in miss:
        assert f"• {tool}: {why}." in text
        assert health.how_to_fix(tool, "linux", False) in text
    assert "restart VizGui" in text and "Test connection" in text
