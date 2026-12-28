import os
import subprocess
import tempfile
import types
from unittest import mock

import pytest

from vizgui.platforms import linux, base

# Linux and macOS behaviour that Windows can't express: these tests use '/'
# paths, and gvfs folder names contain ':', which Windows paths can't hold.
# (Found on the Windows runners; the code under test only runs on Linux/macOS.)
posix_paths = pytest.mark.skipif(
    os.name == "nt", reason="Linux/macOS path rules ('/' separators, ':' in gvfs names)")


def test_linux_lan_cidr_reads_real_prefix():
    out = "2: enp8s0    inet 192.168.0.42/23 brd 192.168.1.255 scope global enp8s0\n"
    with mock.patch.object(linux.subprocess, "run",
                           return_value=types.SimpleNamespace(stdout=out, returncode=0)):
        assert linux.lan_cidr("192.168.0.42") == "192.168.0.0/23"


def test_linux_lan_cidr_fallback_to_24():
    with mock.patch.object(linux.subprocess, "run", side_effect=OSError):
        assert linux.lan_cidr("192.168.7.9") == "192.168.7.0/24"


def test_linux_firewall_cmd_ufw():
    with mock.patch.object(linux, "_svc_active", lambda s: s == "ufw"):
        assert linux.firewall_allow_cmd("10.0.0.0/24", 8950) == \
            "sudo ufw allow from 10.0.0.0/24 to any port 8950 proto tcp"
        assert linux.firewall_allow_cmd("10.0.0.0/24", 8950, 8951) == \
            "sudo ufw allow from 10.0.0.0/24 to any port 8950:8951 proto tcp"


def test_linux_firewall_cmd_firewalld():
    with mock.patch.object(linux, "_svc_active", lambda s: s == "firewalld"):
        cmd = linux.firewall_allow_cmd("10.0.0.0/24", 8950)
    assert cmd.startswith("sudo firewall-cmd --permanent --add-rich-rule=")
    assert 'source address="10.0.0.0/24"' in cmd and 'port port="8950"' in cmd
    assert cmd.endswith("&& sudo firewall-cmd --reload")
    with mock.patch.object(linux, "_svc_active", lambda s: s == "firewalld"):
        assert 'port port="8950-8951"' in linux.firewall_allow_cmd("10.0.0.0/24", 8950, 8951)


def test_linux_firewall_cmd_none_when_no_firewall():
    with mock.patch.object(linux, "_svc_active", lambda s: False):
        assert linux.firewall_allow_cmd("10.0.0.0/24", 8950) is None


@posix_paths
def test_linux_config_dir_respects_xdg():
    with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/xdgcfg"}):
        assert linux.config_dir() == "/tmp/xdgcfg/vizgui"


@posix_paths
def test_linux_config_dir_default():
    env = {k: v for k, v in os.environ.items() if k != "XDG_CONFIG_HOME"}
    with mock.patch.dict(os.environ, env, clear=True):
        assert linux.config_dir().endswith("/.config/vizgui")


def test_linux_supports_mpris_true():
    assert linux.supports_mpris() is True


def test_linux_find_mount_none_without_gvfs():
    with mock.patch.object(linux, "_gvfs_dir", return_value="/no/such/gvfs"):
        assert linux.find_mount("srv", "sh") is None


@posix_paths
def test_linux_find_mount_handles_url_encoded_spaces():
    with mock.patch.object(linux, "_gvfs_dir", return_value="/tmp/fakegvfs"), \
         mock.patch.object(linux.os, "listdir", return_value=["smb-share:server=nas,share=all%20videos"]), \
         mock.patch.object(linux.os.path, "isdir", return_value=True):
        assert linux.find_mount("nas", "all Videos") == "/tmp/fakegvfs/smb-share:server=nas,share=all%20videos"


@pytest.fixture
def gvfs(tmp_path):
    """A fake gvfs directory: real subdirectories named as gvfs names them."""
    if os.name == "nt":
        pytest.skip("gvfs folder names contain ':', which Windows paths can't hold")
    def make(*names):
        for n in names:
            (tmp_path / n).mkdir()
        return tmp_path
    with mock.patch.object(linux, "_gvfs_dir", return_value=str(tmp_path)):
        yield make


def found(base, name):
    return os.path.join(str(base), name)


def test_linux_find_mount_does_not_confuse_overlapping_share_names(gvfs):
    d = gvfs("smb-share:server=nas,share=media2")
    assert linux.find_mount("nas", "media") is None
    assert linux.find_mount("nas", "med") is None
    assert linux.find_mount("nas", "media2") == found(d, "smb-share:server=nas,share=media2")
    gvfs("smb-share:server=nas,share=media")
    assert linux.find_mount("nas", "media") == found(d, "smb-share:server=nas,share=media")
    assert linux.find_mount("nas", "media2") == found(d, "smb-share:server=nas,share=media2")


def test_linux_find_mount_does_not_confuse_overlapping_server_names(gvfs):
    d = gvfs("smb-share:server=nas2,share=media", "smb-share:server=mynas,share=media")
    assert linux.find_mount("nas", "media") is None
    assert linux.find_mount("nas2", "media") == found(d, "smb-share:server=nas2,share=media")
    assert linux.find_mount("mynas", "media") == found(d, "smb-share:server=mynas,share=media")


def test_linux_find_mount_ignores_user_and_domain_fields_and_case(gvfs):
    name = "smb-share:domain=WG,server=nas,share=media,user=bob"
    d = gvfs(name)
    assert linux.find_mount("NAS", "Media") == found(d, name)


@pytest.mark.parametrize("share, encoded", [
    ("a,b=c", "a%2Cb%3Dc"),                 # ',' and '=' inside a value
    ("50% off", "50%25%20off"),
    ("films#1", "films%231"),
    ("Ünï Vidéos", "Ünï%20Vidéos"),         # gvfs leaves UTF-8 unescaped
    ("Ünï Vidéos", "%C3%9Cn%C3%AF%20Vid%C3%A9os"),
    ("media$", "media$"),
])
def test_linux_find_mount_decodes_each_field(gvfs, share, encoded):
    name = f"smb-share:server=nas,share={encoded}"
    d = gvfs(name)
    assert linux.find_mount("nas", share) == found(d, name)


def test_linux_find_mount_comma_in_share_is_not_a_field_separator(gvfs):
    """Share "media,user=x" (encoded) must not be read as share "media"."""
    gvfs("smb-share:server=nas,share=media%2Cuser%3Dx")
    assert linux.find_mount("nas", "media") is None
    assert linux.find_mount("nas", "media,user=x") is not None


def test_linux_find_mount_ignores_other_mount_kinds_and_malformed_names(gvfs):
    gvfs("sftp:host=nas,share=media", "smb-server:server=nas", "smb-share:garbage",
         "smb-share:server=nas,,share=media", "smb-share-x:server=nas,share=media")
    assert linux.find_mount("nas", "media") is None


def test_linux_find_mount_ipv6_bracketed_or_bare(gvfs):
    d = gvfs("smb-share:server=%5Bfd00%3A%3A1%5D,share=media")
    assert linux.find_mount("fd00::1", "media") == found(
        d, "smb-share:server=%5Bfd00%3A%3A1%5D,share=media")
    assert linux.find_mount("fd00::2", "media") is None


def test_linux_find_mount_needs_a_directory(gvfs, tmp_path):
    (tmp_path / "smb-share:server=nas,share=media").write_text("")
    assert linux.find_mount("nas", "media") is None


def test_base_find_tool_prefers_path():
    with mock.patch.object(base.shutil, "which", return_value="/usr/bin/ffmpeg"):
        assert base.find_tool("ffmpeg") == "/usr/bin/ffmpeg"


def test_base_find_tool_uses_fallback():
    with tempfile.TemporaryDirectory() as d:
        tool = os.path.join(d, "mytool")
        open(tool, "w").close()
        with mock.patch.object(base.shutil, "which", return_value=None):
            assert base.find_tool("mytool", [tool]) == tool


def test_base_find_tool_bare_name_when_missing():
    with mock.patch.object(base.shutil, "which", return_value=None):
        assert base.find_tool("definitely-not-a-tool", []) == "definitely-not-a-tool"


def test_base_defaults():
    assert base.supports_mpris() is False
    assert base.find_mount("a", "b") is None
    assert base.firewall_allow_cmd("10.0.0.0/24", 80) is None
    assert base.lan_cidr("172.16.5.9") == "172.16.5.0/24"


@pytest.fixture
def fresh_linux_hw(monkeypatch):
    """Reset the per-process encoder cache and any developer override."""
    monkeypatch.delenv("VIZGUI_HW_ENCODER", raising=False)
    monkeypatch.setattr(linux, "_HW_CACHE", linux._HW_UNSET)
    monkeypatch.setattr(linux, "_render_nodes", lambda: [])
    return monkeypatch


def _probe_result(working):
    """Fake subprocess.run: a probe succeeds only if its encoder is in `working`."""
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        enc = cmd[cmd.index("-c:v") + 1]
        node = cmd[cmd.index("-vaapi_device") + 1] if "-vaapi_device" in cmd else ""
        ok = enc in working or f"{enc}@{node}" in working
        return types.SimpleNamespace(returncode=0 if ok else 1, stdout="",
                                     stderr="" if ok else "Cannot load libcuda.so.1\n")
    return run, calls


def test_linux_hw_encode_uses_nvenc_when_test_encode_works(fresh_linux_hw):
    run, calls = _probe_result({"h264_nvenc"})
    fresh_linux_hw.setattr(linux.subprocess, "run", run)
    a = linux.hw_encode_args()
    assert a[0] == "" and "h264_nvenc" in a[1] and "-pix_fmt yuv420p" in a[1]
    assert a[2] == ""                          # no upload filter for NVENC
    assert calls[0][-3:] == ["-f", "null", "-"]  # a real encode, not -encoders


def test_linux_listed_but_unusable_nvenc_falls_to_vaapi(fresh_linux_hw):
    # Distro ffmpeg builds list h264_nvenc everywhere; on AMD the probe fails.
    run, calls = _probe_result({"h264_vaapi"})
    fresh_linux_hw.setattr(linux.subprocess, "run", run)
    fresh_linux_hw.setattr(linux, "_render_nodes", lambda: ["/dev/dri/renderD128"])
    a = linux.hw_encode_args()
    assert a == ("-vaapi_device /dev/dri/renderD128", linux._VAAPI_CODEC,
                 "format=nv12,hwupload")
    assert [c[c.index("-c:v") + 1] for c in calls] == ["h264_nvenc", "h264_vaapi"]
    assert "format=nv12,hwupload" in calls[1]   # probe uses the real filter chain


def test_linux_vaapi_tries_each_render_node(fresh_linux_hw):
    run, calls = _probe_result({"h264_vaapi@/dev/dri/renderD129"})
    fresh_linux_hw.setattr(linux.subprocess, "run", run)
    fresh_linux_hw.setattr(linux, "_render_nodes",
                           lambda: ["/dev/dri/renderD128", "/dev/dri/renderD129"])
    assert linux.hw_encode_args()[0] == "-vaapi_device /dev/dri/renderD129"
    assert len(calls) == 3


def test_linux_no_working_hw_encoder_is_none_and_cached(fresh_linux_hw):
    run, calls = _probe_result(set())
    fresh_linux_hw.setattr(linux.subprocess, "run", run)
    fresh_linux_hw.setattr(linux, "_render_nodes", lambda: ["/dev/dri/renderD128"])
    assert linux.hw_encode_args() is None
    assert linux.hw_encode_args() is None
    assert len(calls) == 2                      # probed once per process


def test_concurrent_callers_wait_for_same_hardware_probe(fresh_linux_hw):
    import threading
    from concurrent.futures import ThreadPoolExecutor, TimeoutError

    started = threading.Event()
    release = threading.Event()
    second_started = threading.Event()
    run, calls = _probe_result({"h264_nvenc"})

    def slow_probe(cmd, **kwargs):
        started.set()
        assert release.wait(5)
        return run(cmd, **kwargs)

    def second_call():
        second_started.set()
        return linux.hw_encode_args()

    fresh_linux_hw.setattr(linux.subprocess, "run", slow_probe)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(linux.hw_encode_args)
        assert started.wait(5)
        second = pool.submit(second_call)
        assert second_started.wait(5)
        try:
            # The probe must remain the sole source of either result.
            with pytest.raises(TimeoutError):
                second.result(timeout=0.2)
        finally:
            release.set()
        assert first.result(timeout=5) == second.result(timeout=5) == linux._NVENC + ("",)
    assert len(calls) == 1


def test_linux_probe_timeout_or_missing_ffmpeg_is_a_failure(fresh_linux_hw):
    for err in (linux.subprocess.TimeoutExpired("ffmpeg", 10), FileNotFoundError("ffmpeg")):
        fresh_linux_hw.setattr(linux, "_HW_CACHE", linux._HW_UNSET)
        fresh_linux_hw.setattr(linux.subprocess, "run", mock.Mock(side_effect=err))
        assert linux.hw_encode_args() is None


def test_linux_hw_encoder_env_none_skips_probing(fresh_linux_hw):
    fresh_linux_hw.setenv("VIZGUI_HW_ENCODER", "none")
    run = mock.Mock()
    fresh_linux_hw.setattr(linux.subprocess, "run", run)
    assert linux.hw_encode_args() is None
    run.assert_not_called()


def test_linux_hw_encoder_env_vaapi_skips_nvenc(fresh_linux_hw):
    fresh_linux_hw.setenv("VIZGUI_HW_ENCODER", "VAAPI")
    run, calls = _probe_result({"h264_nvenc", "h264_vaapi"})
    fresh_linux_hw.setattr(linux.subprocess, "run", run)
    fresh_linux_hw.setattr(linux, "_render_nodes", lambda: ["/dev/dri/renderD128"])
    assert "h264_vaapi" in linux.hw_encode_args()[1]
    assert len(calls) == 1


def test_linux_probe_command_is_valid_for_real_ffmpeg():
    """The probe must not reject every encoder because of a malformed command."""
    import shutil
    import subprocess
    if shutil.which("ffmpeg") is None:
        pytest.skip("ffmpeg is not installed")
    encoders = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                              capture_output=True, text=True).stdout
    if "libx264" not in encoders:
        pytest.skip("ffmpeg lacks libx264")
    assert linux._encoder_works("", "-c:v libx264 -preset ultrafast", "format=nv12")
    assert not linux._encoder_works("", "-c:v vizgui_no_such_encoder")


def test_base_hw_encode_args_default_none():
    assert base.hw_encode_args() is None


def test_linux_verifies_listening_socket_ownership(tmp_path):
    proc = tmp_path / 'proc'
    fd = proc / '123' / 'fd'
    fd.mkdir(parents=True)
    net = proc / 'net'
    net.mkdir()
    (fd / '7').symlink_to('socket:[98765]')
    table = net / 'tcp6'
    table.write_text('header\n 0: 00000000000000000000000000000000:3039 '
                     '00000000000000000000000000000000:0000 0A '
                     '00000000:00000000 00:00000000 00000000 1000 0 98765\n')
    assert linux.process_listens_on_port(123, 12345, proc_root=str(proc))
    assert not linux.process_listens_on_port(123, 12346, proc_root=str(proc))
    assert not linux.process_listens_on_port(999, 12345, proc_root=str(proc))
    table.write_text(table.read_text().replace(' 0A ', ' 01 '))
    assert not linux.process_listens_on_port(123, 12345, proc_root=str(proc))


@pytest.mark.skipif(os.name == "nt", reason="needs os.getuid")
def test_linux_port_belongs_to_this_account(tmp_path):
    table, me = tmp_path / "tcp", os.getuid()

    def says(*rows):
        table.write_text("header\n" + "".join(
            f" 0: {local} 00000000:0000 {state} 00000000:00000000 00:00000000 00000000 {uid} 0 1\n"
            for local, state, uid in rows))
        return linux.still_listening(1, 9099, table=str(table))
    assert says(("0100007F:238B", "0A", me)) is True
    assert says(("0100007F:238B", "0A", me + 1)) is False             # someone else's program
    assert says(("0100007F:238B", "0A", me), ("00000000:238B", "0A", me + 1)) is False
    assert says(("0100007F:238B", "01", me)) is False                 # a connection
    assert says(("0100007F:238C", "0A", me)) is False                 # another port
    assert says(("0200007F:238B", "0A", me + 1), ("0100007F:238B", "0A", me)) is True
    assert linux.still_listening(1, 9099, table=str(tmp_path / "missing")) is None


@pytest.mark.skipif(os.name == "nt", reason="POSIX signals")
def test_base_program_still_runs():
    ended = subprocess.Popen(["true"])
    ended.wait()
    assert base.still_listening(os.getpid(), 9099) is True
    assert base.still_listening(ended.pid, 9099) is False


@pytest.mark.skipif(os.name == "nt", reason="the caster runs on a PTY (Linux/macOS only)")
def test_linux_launch_caster_runs_and_terminates():
    import time
    h = linux.launch_caster(["cat"])   # reads pty stdin, stays alive
    try:
        time.sleep(0.3)
        assert h.poll() is None and h.pid > 0
    finally:
        h.terminate()
    time.sleep(0.2)
    assert h.poll() is not None


def test_linux_launch_detached_runs_and_terminates():
    p = linux.launch_detached(["sleep", "5"])
    try:
        assert p.poll() is None
    finally:
        p.terminate()
        p.wait(timeout=3)
    assert p.poll() is not None


def test_base_has_tool_on_path():
    with mock.patch.object(base.shutil, "which", return_value="/usr/bin/x"):
        assert base.has_tool("x") is True


def test_base_has_tool_via_fallback():
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "t")
        open(f, "w").close()
        with mock.patch.object(base.shutil, "which", return_value=None):
            assert base.has_tool("t", [f]) is True


def test_base_has_tool_missing():
    with mock.patch.object(base.shutil, "which", return_value=None):
        assert base.has_tool("definitely-not-a-tool", []) is False


def test_base_default_media_dirs_only_existing():
    with mock.patch.object(base.os.path, "isdir", lambda p: p.endswith("Videos")):
        assert [n for n, _ in base.default_media_dirs()] == ["Videos"]


def test_linux_xdg_user_dir_parses_file():
    with tempfile.TemporaryDirectory() as d:
        with open(os.path.join(d, "user-dirs.dirs"), "w") as f:
            f.write('XDG_MUSIC_DIR="$HOME/stuff"\nXDG_VIDEOS_DIR="$HOME/Media/Vids"\n')
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}):
            p = linux._xdg_user_dir("VIDEOS", "Videos")
    assert p.endswith("/Media/Vids") and "$HOME" not in p


def test_linux_xdg_user_dir_fallback_when_absent():
    with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/no/such/dir"}):
        assert linux._xdg_user_dir("VIDEOS", "Videos").endswith("/Videos")


def test_linux_default_media_dirs_only_existing():
    with mock.patch.object(linux, "_xdg_user_dir", lambda key, fb: f"/x/{fb}"), \
         mock.patch.object(linux.os.path, "isdir", lambda p: p == "/x/Videos"):
        assert linux.default_media_dirs() == [("Videos", "/x/Videos")]


def test_base_default_media_dirs_contract_default():
    # the contract default returns a list (whatever exists on the box)
    assert isinstance(base.default_media_dirs(), list)


# ================= Windows backend (pure logic; runs anywhere via mocks) =======
from vizgui.platforms import windows, macos  # noqa: E402


def test_windows_config_dir_uses_appdata():
    with mock.patch.dict(windows.os.environ, {"APPDATA": r"C:\Users\x\AppData\Roaming"}):
        assert windows.config_dir().endswith("vizgui") and "Roaming" in windows.config_dir()


def test_windows_lan_cidr_via_powershell():
    rows = ('[{"IPAddress":"10.0.0.2","PrefixLength":8},'
            '{"IPAddress":"192.168.1.50","PrefixLength":23}]')
    with mock.patch.object(windows.subprocess, "run",
                           return_value=types.SimpleNamespace(stdout=rows, returncode=0)) as run:
        assert windows.lan_cidr("192.168.1.50") == "192.168.0.0/23"
    command = run.call_args.args[0][-1]
    assert "192.168" not in command            # fixed PowerShell text; nothing interpolated
    single = '{"IPAddress":"192.168.1.50","PrefixLength":24}'
    with mock.patch.object(windows.subprocess, "run",
                           return_value=types.SimpleNamespace(stdout=single, returncode=0)):
        assert windows.lan_cidr("192.168.1.50") == "192.168.1.0/24"


def test_windows_lan_cidr_never_runs_powershell_for_a_non_address():
    with mock.patch.object(windows.subprocess, "run") as run:
        assert windows.lan_cidr("1.2.3.4'; Remove-Item x; '") .endswith("/24")
    run.assert_not_called()


def test_windows_lan_cidr_fallback():
    with mock.patch.object(windows.subprocess, "run", side_effect=OSError):
        assert windows.lan_cidr("10.1.2.3") == "10.1.2.0/24"


# Windows mounting (WNetAddConnection2W, no net use): tests/test_smb_windows.py


def test_windows_firewall_cmd_is_netsh():
    cmd = windows.firewall_allow_cmd("10.0.0.0/24", 8950)
    assert cmd.startswith("netsh advfirewall firewall add rule")
    assert "localport=8950" in cmd and "remoteip=10.0.0.0/24" in cmd
    assert "localport=8950-8951" in windows.firewall_allow_cmd("10.0.0.0/24", 8950, 8951)


@pytest.fixture
def fresh_windows_hw(monkeypatch):
    """Reset the per-process encoder cache and any override; ffmpeg is the
    bundled one."""
    monkeypatch.delenv("VIZGUI_HW_ENCODER", raising=False)
    monkeypatch.setattr(windows, "_HW_CACHE", windows._HW_UNSET)
    monkeypatch.setattr(windows, "find_tool", lambda name, *a: rf"C:\VizGui\tools\{name}.exe")
    return monkeypatch


def _windows_probe(working):
    """Fake subprocess.run: a test encode succeeds only for encoders in
    ``working`` (as on a PC whose ffmpeg lists all three but has one GPU)."""
    calls = []

    def run(cmd, **kw):
        calls.append((cmd, kw))
        enc = cmd[cmd.index("-c:v") + 1]
        ok = enc in working
        return types.SimpleNamespace(returncode=0 if ok else 1, stdout="",
                                     stderr="" if ok else "Cannot load nvcuda.dll\n")
    return run, calls


def _encoders(calls):
    return [c[c.index("-c:v") + 1] for c, _ in calls]


@pytest.mark.parametrize("working, chosen, probed", [
    ({"h264_nvenc", "h264_qsv", "h264_amf"}, "h264_nvenc", ["h264_nvenc"]),
    ({"h264_qsv"}, "h264_qsv", ["h264_nvenc", "h264_qsv"]),           # Intel
    ({"h264_amf"}, "h264_amf", ["h264_nvenc", "h264_qsv", "h264_amf"]),  # AMD
])
def test_windows_hw_encoder_is_the_first_that_really_encodes(fresh_windows_hw, working,
                                                             chosen, probed):
    """The bundled ffmpeg lists all three encoders on every PC; only a test
    encode tells which GPU is there (AMD and Intel PCs used to get NVENC)."""
    run, calls = _windows_probe(working)
    fresh_windows_hw.setattr(windows.subprocess, "run", run)
    a = windows.hw_encode_args()
    assert chosen in a[1] and _encoders(calls) == probed
    assert a[0] == "" and a[2] == ""                 # CPU decode, no -hwaccel
    assert "-pix_fmt" in a[1]                        # 8-bit 4:2:0 for H.264
    for cmd, kw in calls:
        assert cmd[0] == r"C:\VizGui\tools\ffmpeg.exe"
        assert cmd[-3:] == ["-f", "null", "-"] and "-encoders" not in cmd   # a real encode
        assert "-hwaccel" not in cmd
        assert kw["creationflags"] == windows._CREATE_NO_WINDOW            # no console window


def test_windows_nvenc_and_amf_convert_to_yuv420p(fresh_windows_hw):
    """10-bit HEVC must become 8-bit 4:2:0 before H.264 NVENC/AMF (the
    reason given in linux.py); QSV takes NV12, also 8-bit 4:2:0."""
    assert "-pix_fmt yuv420p" in windows._NVENC[1]
    assert "-pix_fmt yuv420p" in windows._AMF[1]
    assert "-pix_fmt nv12" in windows._QSV[1]
    for args in (windows._NVENC, windows._QSV, windows._AMF):
        assert "hwaccel" not in args[0]


def test_windows_no_working_encoder_falls_back_to_libx264_once(fresh_windows_hw):
    run, calls = _windows_probe(set())
    fresh_windows_hw.setattr(windows.subprocess, "run", run)
    assert windows.hw_encode_args() is None
    assert windows.hw_encode_args() is None
    assert len(calls) == 3                           # probed once per process


def test_windows_probe_failure_to_run_is_not_a_working_encoder(fresh_windows_hw):
    for err in (windows.subprocess.TimeoutExpired("ffmpeg", 10), FileNotFoundError("ffmpeg")):
        fresh_windows_hw.setattr(windows, "_HW_CACHE", windows._HW_UNSET)
        fresh_windows_hw.setattr(windows.subprocess, "run", mock.Mock(side_effect=err))
        assert windows.hw_encode_args() is None


@pytest.mark.parametrize("env, working, expected, probed", [
    ("none", {"h264_nvenc"}, None, []),
    ("amf", {"h264_nvenc", "h264_amf"}, "h264_amf", ["h264_amf"]),
    ("qsv", {"h264_nvenc"}, None, ["h264_qsv"]),     # forced and not working: libx264
    ("vaapi", {"h264_qsv"}, "h264_qsv", ["h264_nvenc", "h264_qsv"]),   # unknown: auto
])
def test_windows_hw_encoder_env_override(fresh_windows_hw, env, working, expected, probed):
    fresh_windows_hw.setenv("VIZGUI_HW_ENCODER", env)
    run, calls = _windows_probe(working)
    fresh_windows_hw.setattr(windows.subprocess, "run", run)
    a = windows.hw_encode_args()
    assert (a and a[1].split()[1]) == expected or (a is None and expected is None)
    assert _encoders(calls) == probed


def test_windows_concurrent_callers_share_one_probe(fresh_windows_hw):
    import threading
    release = threading.Event()
    run, calls = _windows_probe({"h264_nvenc"})

    def slow(cmd, **kw):
        assert release.wait(5)
        return run(cmd, **kw)

    fresh_windows_hw.setattr(windows.subprocess, "run", slow)
    results = []
    threads = [threading.Thread(target=lambda: results.append(windows.hw_encode_args()))
               for _ in range(3)]
    for t in threads:
        t.start()
    release.set()
    for t in threads:
        t.join(5)
    assert results == [windows._NVENC] * 3 and len(calls) == 1


def test_windows_transcode_uses_the_chosen_encoder_with_cpu_decoding(fresh_windows_hw):
    """What the transcoder receives: no -hwaccel input prefix, the encoder's
    own arguments."""
    from vizgui import transcode
    run, _ = _windows_probe({"h264_amf"})
    fresh_windows_hw.setattr(windows.subprocess, "run", run)
    hw = windows.hw_encode_args()
    with mock.patch.object(transcode.platforms, "hw_encode_args", return_value=hw):
        assert transcode.encoder_name() == "h264_amf"


def test_windows_vlc_exe_from_fallback():
    with mock.patch.object(windows, "find_tool",
                           return_value=r"C:\Program Files\VideoLAN\VLC\vlc.exe"):
        assert windows.vlc_exe().endswith("vlc.exe")


def test_windows_find_mount_unc():
    with mock.patch.object(windows.os.path, "isdir", lambda p: p == r"\\nas\media"):
        assert windows.find_mount("nas", "media") == r"\\nas\media"
        assert windows.find_mount("nas", "other") is None


# ================= macOS backend ===============================================
@posix_paths
def test_macos_config_dir_in_library():
    assert macos.config_dir().endswith("Library/Application Support/vizgui")


def test_macos_default_media_dirs_uses_movies():
    with mock.patch.object(macos.os.path, "isdir", lambda p: True):
        assert [n for n, _ in macos.default_media_dirs()] == ["Movies", "Music", "Downloads"]


def test_macos_lan_cidr_parses_ifconfig_hexmask():
    out = "en0: flags=8863\n\tinet 10.0.0.5 netmask 0xffffff00 broadcast 10.0.0.255\n"
    with mock.patch.object(macos.subprocess, "run",
                           return_value=types.SimpleNamespace(stdout=out, returncode=0)):
        assert macos.lan_cidr("10.0.0.5") == "10.0.0.0/24"


def test_macos_lan_cidr_fallback():
    with mock.patch.object(macos.subprocess, "run", side_effect=OSError):
        assert macos.lan_cidr("172.16.3.4") == "172.16.3.0/24"


def test_macos_hw_encode_videotoolbox():
    macos._HW_CACHE = macos._HW_UNSET
    with mock.patch.object(macos.subprocess, "run",
                           return_value=types.SimpleNamespace(stdout="V... h264_videotoolbox VideoToolbox", returncode=0)):
        a = macos.hw_encode_args()
    macos._HW_CACHE = macos._HW_UNSET
    assert a and "h264_videotoolbox" in a[1]


# macOS mounting (NetFS helper, no osascript): tests/test_smb_macos.py


def test_macos_find_mount_matches_server_and_share():
    out = ("/dev/disk1 on / (apfs, local)\n"
           "//guest@nas/media on /Volumes/media (smbfs, nodev, nosuid)\n")
    with mock.patch.object(macos.subprocess, "run",
                           return_value=types.SimpleNamespace(stdout=out, returncode=0)), \
         mock.patch.object(macos.os.path, "isdir", lambda p: p == "/Volumes/media"):
        assert macos.find_mount("nas", "media") == "/Volumes/media"
        # same share name on a different server must NOT match
        assert macos.find_mount("otherbox", "media") is None


def test_packaged_app_finds_its_bundled_tools_first(tmp_path, monkeypatch):
    # The Windows installer puts ffmpeg/go-chromecast in "tools" beside VizGui.exe.
    from vizgui.platforms import base
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "go-chromecast.exe").write_bytes(b"")
    (tools / "ffmpeg").write_bytes(b"")
    monkeypatch.setattr(base.sys, "frozen", True, raising=False)
    monkeypatch.setattr(base.sys, "executable", str(tmp_path / "VizGui.exe"))
    assert base.find_tool("go-chromecast") == str(tools / "go-chromecast.exe")
    assert base.find_tool("ffmpeg") == str(tools / "ffmpeg")
    assert base.has_tool("go-chromecast") and not base.bundled_tool("vlc")
    monkeypatch.setattr(base.sys, "frozen", False)
    assert base.bundled_tool("ffmpeg") is None        # source installs never look there


def test_every_platform_module_imports_without_posix_only_modules():
    """linux.py and macos.py promise to import on any OS, so their logic can be
    tested anywhere. On Windows, Python has no termios (needed by pty), fcntl,
    pwd, grp or resource: a top-level import of any of them broke the SMB and
    platform tests on the Windows runners. A fresh interpreter with those
    modules blocked must still import all three."""
    import subprocess
    import sys
    script = ("import sys\n"
              "for m in ('termios', 'tty', 'pty', 'fcntl', 'pwd', 'grp', 'resource'):\n"
              "    sys.modules[m] = None\n"
              "from vizgui.platforms import linux, macos, windows\n")
    r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True,
                       timeout=60)
    assert r.returncode == 0, r.stderr[-800:]


# --- desktop_env: VLC from a server that started before the desktop login ---

def _manager(stdout="", returncode=0, exc=None):
    calls = []

    def run(argv, **kw):
        calls.append(argv)
        if exc:
            raise exc
        return types.SimpleNamespace(returncode=returncode, stdout=stdout, stderr="")
    run.calls = calls
    return run


def test_desktop_env_keeps_a_process_that_already_has_a_display():
    run = _manager(exc=AssertionError("must not ask systemd"))
    assert linux.desktop_env(environ={"WAYLAND_DISPLAY": "wayland-1"}, run=run) == (None, True)
    assert linux.desktop_env(environ={"DISPLAY": ":0"}, run=run) == (None, True)


def test_desktop_env_borrows_the_logged_in_wayland_display(tmp_path):
    (tmp_path / "wayland-1").touch()
    run = _manager("HOME=/home/u\nDISPLAY=:1\nWAYLAND_DISPLAY=wayland-1\n"
                   "XAUTHORITY=/run/user/1000/xauth\nPATH=/manager/path\n")
    environ = {"XDG_RUNTIME_DIR": str(tmp_path), "PATH": "/service/path"}
    env, found = linux.desktop_env(environ=environ, run=run, x11_dir=str(tmp_path / "none"))
    assert found
    assert run.calls == [["systemctl", "--user", "show-environment"]]
    assert env["WAYLAND_DISPLAY"] == "wayland-1" and env["DISPLAY"] == ":1"
    assert env["XAUTHORITY"] == "/run/user/1000/xauth"
    assert env["PATH"] == "/service/path"         # only the display variables are borrowed
    assert environ == {"XDG_RUNTIME_DIR": str(tmp_path), "PATH": "/service/path"}


def test_desktop_env_borrows_a_live_x11_display(tmp_path):
    (tmp_path / "X1").touch()
    run = _manager("DISPLAY=:1.0\n")
    env, found = linux.desktop_env(environ={}, run=run, x11_dir=str(tmp_path))
    assert found and env["DISPLAY"] == ":1.0"


@pytest.mark.parametrize("stdout", [
    "",                                            # nobody has logged in
    "DISPLAY=:1\nWAYLAND_DISPLAY=wayland-1\n",     # logged out: sockets gone
    "WAYLAND_DISPLAY=$'wayland\\n1'\n",           # escaped value: not ours
])
def test_desktop_env_reports_no_desktop(tmp_path, stdout):
    environ = {"XDG_RUNTIME_DIR": str(tmp_path)}
    assert linux.desktop_env(environ=environ, run=_manager(stdout),
                             x11_dir=str(tmp_path)) == (None, False)


@pytest.mark.parametrize("run", [
    _manager(returncode=1),
    _manager(exc=FileNotFoundError("systemctl")),
    _manager(exc=__import__("subprocess").TimeoutExpired("systemctl", 5)),
])
def test_desktop_env_without_a_usable_systemd_reports_no_desktop(tmp_path, run):
    assert linux.desktop_env(environ={}, run=run, x11_dir=str(tmp_path)) == (None, False)


def test_desktop_env_default_assumes_windows_can_open():
    assert base.desktop_env() == (None, True)



def test_contain_children_is_a_no_op_off_windows():
    from vizgui.platforms import base
    assert base.contain_children() is False


def test_windows_launch_detached_leaves_the_job_only_when_it_may():
    from vizgui.platforms import windows
    calls = []

    def popen(args, **kw):
        calls.append(kw["creationflags"])
        if kw["creationflags"] & windows._CREATE_BREAKAWAY_FROM_JOB:
            raise PermissionError("job forbids breakaway")
        return "proc"
    old = windows._JOB
    try:
        windows._JOB = None                                # no job of ours: never asks
        assert windows.launch_detached(["vlc"], popen=popen) == "proc"
        assert not calls[-1] & windows._CREATE_BREAKAWAY_FROM_JOB
        windows._JOB = object()                            # ours: asks, falls back if refused
        assert windows.launch_detached(["vlc"], popen=popen) == "proc"
        assert calls[-2] & windows._CREATE_BREAKAWAY_FROM_JOB
        assert not calls[-1] & windows._CREATE_BREAKAWAY_FROM_JOB
    finally:
        windows._JOB = old


def test_windows_contain_children_reports_failure_without_raising():
    from vizgui.platforms import windows

    class K32:
        class CreateJobObjectW:
            restype = None

            def __new__(cls, *a):
                return 0                                   # creation fails
    old = windows._JOB
    try:
        windows._JOB = None
        assert windows.contain_children(kernel32=K32) is False and windows._JOB is None
    finally:
        windows._JOB = old


def test_windows_contain_children_survives_any_ctypes_error():
    """A ctypes ArgumentError (e.g. a 64-bit handle without argtypes) once
    crashed the packaged app at startup; nothing from here may escape."""
    import ctypes
    from vizgui.platforms import windows

    class Fn:
        argtypes = restype = None

        def __init__(self, result=1, error=None):
            self.result, self.error = result, error

        def __call__(self, *a):
            if self.error:
                raise self.error
            return self.result

    class K32:
        CreateJobObjectW = Fn(result=1234)
        SetInformationJobObject = Fn()
        GetCurrentProcess = Fn(result=2 ** 64 - 1)
        AssignProcessToJobObject = Fn(error=ctypes.ArgumentError("int too long to convert"))
    old = windows._JOB
    try:
        windows._JOB = None
        assert windows.contain_children(kernel32=K32) is False and windows._JOB is None
        # argtypes are declared before any call
        assert K32.AssignProcessToJobObject.argtypes is not None
        assert K32.GetCurrentProcess.restype is not None
    finally:
        windows._JOB = old
