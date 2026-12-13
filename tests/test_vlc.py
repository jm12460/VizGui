import os
import types
import urllib.parse
from unittest import mock

import pytest

from vizgui import vlc


def test_uri_roundtrip():
    p = os.path.abspath("/tank/media/TV/Rick & Morty (2013)/ep +1 \u0412\u0438\u0434\u0435\u043e.mkv")
    assert vlc.uri_to_path(vlc.path_to_uri(p)) == p


# Windows forms, checked as pure string work on any OS (the Windows runners
# also run the real thing below). VLC on Windows reports file:///D:/... and,
# for a share, file://server/share/...; before the fix these came back as
# "/D:/..." (or "" for VizGui's own URIs), so VizGui lost track of the file.
@pytest.mark.parametrize("host, path, expected", [
    ("", "/D:/tank/Rick & Morty (2013)/ep +1.mkv", "D:\\tank\\Rick & Morty (2013)\\ep +1.mkv"),
    ("", "/c:/x.mkv", "c:\\x.mkv"),
    ("localhost", "/C:/x.mkv", "C:\\x.mkv"),
    ("nas", "/media/TV/x.mkv", "\\\\nas\\media\\TV\\x.mkv"),
    ("", "/D:/\u0412\u0438\u0434\u0435\u043e/x.mkv", "D:\\\u0412\u0438\u0434\u0435\u043e\\x.mkv"),
])
def test_windows_uri_to_path(host, path, expected):
    assert vlc._windows_uri_to_path(host, path) == expected


@pytest.mark.parametrize("path, uri", [
    ("D:\\tank\\Rick & Morty (2013)\\ep +1.mkv",
     "file:///D:/tank/Rick%20%26%20Morty%20%282013%29/ep%20%2B1.mkv"),
    ("\\\\nas\\media\\x.mkv", "file://nas/media/x.mkv"),
])
def test_windows_path_to_uri_and_back(path, uri):
    assert vlc._windows_path_to_uri(path) == uri
    parsed = urllib.parse.urlparse(uri)
    assert vlc._windows_uri_to_path(parsed.netloc, urllib.parse.unquote(parsed.path)) == path


def test_playlist_path_is_the_file_vizgui_started(tmp_path):
    """VLC's playlist reports the current item as a URI; VizGui must get back
    the same file it started (on this OS, real paths)."""
    media = tmp_path / "Rick & Morty (2013)" / "ep +1.mkv"
    media.parent.mkdir()
    media.write_bytes(b"")
    uri = vlc.path_to_uri(str(media)).replace("&", "&amp;")
    xml = f'<node><leaf id="4" uri="{uri}" current="current" name="ep"/></node>'
    with mock.patch.object(vlc, "_vlc_get", return_value=xml):
        got = vlc.vlc_playlist_path()
    assert os.path.samefile(got, media)


@pytest.mark.skipif(os.name != "nt", reason="Windows file URIs on real Windows")
def test_windows_vlc_style_uri_is_the_real_file(tmp_path):
    media = tmp_path / "Show (2013) & co" / "ep +1.mkv"
    media.parent.mkdir()
    media.write_bytes(b"")
    path = str(media)
    vlc_uri = "file:///" + urllib.parse.quote(path.replace("\\", "/"), safe="/:")
    got = vlc.uri_to_path(vlc_uri)
    assert got == path and os.path.samefile(got, media)
    assert vlc.uri_to_path(vlc.path_to_uri(path)) == path


def test_vlc_status_parse():
    xml = ("<root><time>33</time><length>1900</length><state>playing</state>"
           "<information><category><info name='filename'>Foo Bar.mkv</info>"
           "</category></information></root>")
    with mock.patch.object(vlc, "vlc_req", return_value=xml):
        d = vlc.vlc_status()
    assert d["state"] == "PLAYING"
    assert d["pos"] == 33 and d["dur"] == 1900
    assert d["file"] == "Foo Bar.mkv"


def test_vlc_status_error():
    with mock.patch.object(vlc, "vlc_req", side_effect=OSError("refused")):
        assert "error" in vlc.vlc_status()


def test_mpris_status_parse():
    def fake_pctl(*args, timeout=4):
        r = types.SimpleNamespace(returncode=0, stdout="", stderr="")
        if args[0] == "status":
            r.stdout = "Playing\n"
        elif args[0] == "position":
            r.stdout = "73.5\n"
        elif args[0] == "metadata":
            r.stdout = "1312000000\tEp Title\tfile:///p/ep%20title.mkv\n"
        return r
    with mock.patch.object(vlc, "_pctl", fake_pctl):
        d = vlc.mpris_status()
    assert d["state"] == "PLAYING"
    assert d["pos"] == 73 and d["dur"] == 1312
    assert d["file"] == "Ep Title"
    assert d["path"] == os.path.normpath("/p/ep title.mkv")       # this OS's form


def test_mpris_status_no_player():
    def fake_pctl(*args, timeout=4):
        return types.SimpleNamespace(returncode=1, stdout="", stderr="No players found")
    with mock.patch.object(vlc, "_pctl", fake_pctl):
        assert "error" in vlc.mpris_status()


def test_vlc_any_status_prefers_http():
    with mock.patch.object(vlc, "vlc_status", return_value={"state": "PLAYING"}):
        s = vlc.vlc_any_status()
    assert s["_mode"] == "http"


def test_vlc_any_status_falls_back_to_mpris():
    with mock.patch.object(vlc, "vlc_status", return_value={"error": "x"}), \
         mock.patch.object(vlc, "mpris_status", return_value={"state": "PLAYING"}):
        s = vlc.vlc_any_status()
    assert s["_mode"] == "mpris"


def test_vlc_any_status_skips_mpris_when_unsupported():
    with mock.patch.object(vlc, "vlc_status", return_value={"error": "x"}), \
         mock.patch.object(vlc.platforms, "supports_mpris", return_value=False), \
         mock.patch.object(vlc, "mpris_status") as mp:
        s = vlc.vlc_any_status()
    assert "error" in s
    mp.assert_not_called()


def test_vlc_playlist_path_current_leaf():
    xml = ('<node id="1" name="Playlist">'
           '<leaf id="4" uri="file:///mnt/media/Show/ep1.mkv" name="ep1.mkv"/>'
           '<leaf id="5" uri="file:///mnt/media/Show/ep2%20two.mkv" current="current" name="ep2 two.mkv"/>'
           '</node>')
    with mock.patch.object(vlc, "_vlc_get", return_value=xml):
        assert vlc.vlc_playlist_path() == os.path.normpath("/mnt/media/Show/ep2 two.mkv")


def test_vlc_playlist_path_none_current():
    xml = '<node><leaf id="4" uri="file:///a/b.mkv" name="b.mkv"/></node>'
    with mock.patch.object(vlc, "_vlc_get", return_value=xml):
        assert vlc.vlc_playlist_path() == ""


def test_vlc_playlist_path_fetch_error():
    with mock.patch.object(vlc, "_vlc_get", side_effect=OSError("no vlc")):
        assert vlc.vlc_playlist_path() == ""
