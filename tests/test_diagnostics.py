import getpass
import os
import socket

from vizgui import diagnostics, paths


CFG = {
    "web": {"token": "tok-abcdef123", "pin": "482913", "admin_code": "1234-5678",
            "admin_token": "adm-zyxwv987", "port": 8950,
            "devices": [{"id": "ab12", "name": "iPhone", "hash": "f" * 64}]},
    "targets": [{"type": "cast", "name": "Den TV", "addr": "10.0.0.5",
                 "auth_token": "Zx81_secret"}],
    "sources": [{"kind": "smb", "name": "NAS",
                 "smb": {"server": "nas", "share": "tv", "user": "alice-login",
                         "domain": "HOMEDOM", "password": "hunter2!"}}],
    "library": {"tmdb_key": "tmdbkey123456"},
}


def test_redact_removes_secrets_and_identity():
    home = os.path.expanduser("~")
    text = (f"token tok-abcdef123 pin 482913 code 1234-5678 admin adm-zyxwv987 "
            f"auth Zx81_secret user alice-login dom HOMEDOM pw hunter2! tmdb tmdbkey123456 "
            f"file {home}/Videos/a.mkv by {getpass.getuser()} on {socket.gethostname()} "
            f"mail someone@example.com lan 10.0.0.5 wan 8.8.8.8")
    out = diagnostics.redact(text, CFG)
    for secret in ("tok-abcdef123", "482913", "1234-5678", "adm-zyxwv987", "Zx81_secret",
                   "alice-login", "HOMEDOM", "hunter2!", "tmdbkey123456",
                   "someone@example.com", "8.8.8.8", home):
        assert secret not in out, secret
    assert "~/Videos/a.mkv" in out and "10.0.0.5" in out


def test_report_summarizes_without_names_or_paths(tmp_path, monkeypatch):
    log = tmp_path / "viz.log"
    log.write_text("12:00 INFO paired with pin 482913\n" + "x" * 1000 + "\n")
    monkeypatch.setattr(diagnostics, "LOG_PATH", str(log))
    monkeypatch.setattr(diagnostics, "CASTER_LOG", str(tmp_path / "missing.log"))
    report = diagnostics.collect("standalone", cfg=CFG)
    assert "## Tools" in report and "cast ×1" in report and "smb share" in report
    assert "1 paired device(s)" in report and "TMDB key set" in report
    assert "482913" not in report and "Den TV" not in report and "NAS" not in report
    assert "(no log)" in report and max(len(l) for l in report.splitlines()) < 320


def test_unreachable_folder_does_not_hang(monkeypatch):
    import time
    monkeypatch.setattr(diagnostics.os.path, "isdir", lambda p: time.sleep(5))
    started = time.monotonic()
    assert diagnostics._source_reachable({"path": "/dead/mount"}) == "folder, not responding"
    assert time.monotonic() - started < 4


def test_tests_never_use_the_real_log():
    assert not paths.LOG_PATH.startswith(os.path.expanduser("~/.cache/"))


def test_report_names_install_kind_logs_and_ffmpeg_abilities(tmp_path, monkeypatch):
    from vizgui import platforms, transcode
    monkeypatch.setattr(diagnostics, "LOG_PATH", str(tmp_path / "none.log"))
    monkeypatch.setattr(diagnostics, "CASTER_LOG", str(tmp_path / "none2.log"))
    monkeypatch.setattr(platforms, "has_tool", lambda name, fallbacks=(): name == "ffmpeg")
    monkeypatch.setattr(platforms, "find_tool", lambda name, fallbacks=(): "/bundle/ffmpeg")
    ran = []
    monkeypatch.setattr(diagnostics, "_run", lambda cmd, timeout=3: ran.append(cmd) or "ffmpeg version 8.1")
    monkeypatch.setattr(transcode, "can_burn_text_subtitles", lambda: False)
    monkeypatch.setattr(transcode, "can_tonemap", lambda: True)
    report = diagnostics.collect("standalone", cfg=CFG)
    assert ["/bundle/ffmpeg", "-hide_banner", "-version"] in ran
    assert "text subtitles: NO (no libass), HDR tone mapping: yes" in report
    assert "- installed as: " in report and "- logs: " in report


def test_saved_report_ends_with_a_newline(tmp_path):
    path = diagnostics.save_report("line", str(tmp_path / "r.txt"))
    assert open(path, encoding="utf-8").read() == "line\n"
    assert diagnostics.default_report_name().startswith("vizgui-diagnostics-")
