"""install.sh: Fedora failures, go-chromecast downloads, folder checks and
--uninstall (beta readiness P1-11).

Everything runs in a disposable HOME with an allowlisted PATH: package
managers, sudo, curl, systemctl and uname are fakes that log their calls.
"""
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REAL = ("mkdir", "dirname", "cat", "chmod", "install", "rm", "ls", "grep", "cut",
        "mktemp", "sha256sum")
X86_SUM = "b659f114f2a58a1705f057efd0622f034bfc32f1e720b9c75b534ab4b3b9997d"
ARM_SUM = "0ba46ab32847b94a3237a021ef4d00524d2faea8b15033d2ccc4e5116d886ff2"


@pytest.fixture
def box(tmp_path):
    home = tmp_path / "home"
    repo = home / "Projects/vizgui"
    bin_dir = tmp_path / "bin"
    log = tmp_path / "commands.log"
    bin_dir.mkdir()
    (repo / ".git").mkdir(parents=True)
    for icon in ("packaging/vizgui-64.png", "packaging/vizgui-256.png", "vizgui/icon.png"):
        (repo / icon).parent.mkdir(parents=True, exist_ok=True)
        (repo / icon).write_bytes(b"icon")
    for name in REAL:
        (bin_dir / name).symlink_to(shutil.which(name))

    def fake(name, body="exit 0\n"):
        path = bin_dir / name
        path.write_text('#!/bin/sh\nprintf "%s\\n" "' + name + ' $*" >> "$TEST_LOG"\n' + body)
        path.chmod(0o755)

    fake("sudo", 'exec "$@"\n')
    fake("dnf")
    fake("rpm", "exit 1\n")                          # RPM Fusion ffmpeg not installed
    fake("git")
    fake("update-desktop-database")
    fake("systemctl")
    fake("python3")                                  # the final "can it start?" check
    fake("uname", 'echo "${FAKE_ARCH:-x86_64}"\n')
    # curl "downloads" a small file to the path after -o
    fake("curl", 'while [ $# -gt 0 ]; do [ "$1" = -o ] && { printf fake > "$2"; exit 0; }; shift; done\nexit 0\n')
    fake("tar", 'while [ $# -gt 0 ]; do [ "$1" = -C ] && { printf "#!/bin/sh\\n" > "$2/go-chromecast"; exit 0; }; shift; done\n')
    env = {"HOME": str(home), "VIZGUI_DEST": str(repo), "TEST_LOG": str(log),
           "PATH": str(bin_dir), "XDG_CONFIG_HOME": str(home / ".config"),
           "XDG_DATA_HOME": str(home / ".local/share"), "XDG_CACHE_HOME": str(home / ".cache")}

    class Box:
        pass
    b = Box()
    b.home, b.repo, b.bin, b.env, b.fake = home, repo, bin_dir, env, fake

    def run(*args, **extra):
        e = dict(env, **extra)
        r = subprocess.run([shutil.which("bash"), str(ROOT / "install.sh"), *args], env=e,
                           capture_output=True, text=True, timeout=20)
        r.calls = log.read_text().splitlines() if log.exists() else []
        return r
    b.run = run
    return b


def sha_is(box, digest):
    """Make sha256sum report ``digest`` (the real files aren't downloaded)."""
    (box.bin / "sha256sum").unlink()
    box.fake("sha256sum", f'echo "{digest}  $1"\n')


def test_failed_dnf_install_stops_the_installer(box):
    box.fake("dnf", "exit 1\n")
    r = box.run()
    assert r.returncode == 1
    assert "dnf couldn't install VizGui's dependencies" in r.stderr
    assert not any(c.startswith("curl") for c in r.calls), "no download after a failure"
    assert not (box.home / ".local/bin/viz-gui").exists()
    assert "Done!" not in r.stdout


def test_fedora_keeps_rpm_fusion_ffmpeg(box):
    box.fake("rpm", "exit 0\n")                      # ffmpeg (RPM Fusion) is installed
    sha_is(box, X86_SUM)
    r = box.run()
    dnf = next(c for c in r.calls if c.startswith("dnf install"))
    assert "ffmpeg-free" not in dnf and "python3-pyside6" in dnf
    assert r.returncode == 0, r.stderr


def test_fedora_installs_ffmpeg_free_otherwise(box):
    sha_is(box, X86_SUM)
    r = box.run()
    assert "ffmpeg-free" in next(c for c in r.calls if c.startswith("dnf install"))
    assert r.returncode == 0, r.stderr
    assert "Done!" in r.stdout


@pytest.mark.parametrize("arch,asset,digest", [("x86_64", "Linux_x86_64", X86_SUM),
                                               ("aarch64", "Linux_arm64", ARM_SUM)])
def test_go_chromecast_matches_the_processor_and_is_verified(box, arch, asset, digest):
    sha_is(box, digest)
    r = box.run(FAKE_ARCH=arch)
    assert r.returncode == 0, r.stderr
    url = next(c for c in r.calls if c.startswith("curl"))
    assert f"/v0.3.4/go-chromecast_{asset}.tar.gz" in url
    assert "api.github.com" not in url, "pinned release, no API lookup"
    assert (box.home / ".local/bin/go-chromecast").exists()


def test_go_chromecast_with_a_wrong_checksum_is_refused(box):
    r = box.run()                                    # real sha256sum of "fake"
    assert r.returncode == 1
    assert "didn't match its published checksum" in r.stderr
    assert not (box.home / ".local/bin/go-chromecast").exists()


def test_processor_without_a_build_still_installs_vizgui(box):
    r = box.run(FAKE_ARCH="armv7l")
    assert r.returncode == 0, r.stderr
    assert "no build for this processor (armv7l)" in r.stdout
    assert not any(c.startswith("curl") for c in r.calls)
    assert (box.home / ".local/bin/viz-gui").exists()


def test_existing_non_vizgui_folder_is_refused_before_installing(box):
    shutil.rmtree(box.repo / ".git")
    (box.repo / "notes.txt").write_text("mine")
    r = box.run()
    assert r.returncode == 1
    assert "isn't a VizGui download, so nothing was installed" in r.stderr
    assert not any(c.startswith(("sudo", "dnf", "git")) for c in r.calls)
    assert (box.repo / "notes.txt").read_text() == "mine"


def installed(box, unit_text):
    for f in (".local/bin/viz-gui", ".local/share/applications/vizgui.desktop",
              ".local/share/icons/hicolor/64x64/apps/vizgui.png",
              ".local/share/icons/hicolor/256x256/apps/vizgui.png",
              ".local/share/icons/hicolor/512x512/apps/vizgui.png", ".local/bin/go-chromecast"):
        (box.home / f).parent.mkdir(parents=True, exist_ok=True)
        (box.home / f).write_text("x")
    (box.home / ".local/bin/go-chromecast").chmod(0o755)
    unit = box.home / ".config/systemd/user/vizgui-server.service"
    unit.parent.mkdir(parents=True)
    unit.write_text(unit_text)
    settings = box.home / ".config/vizgui/config.json"
    settings.parent.mkdir(parents=True)
    settings.write_text('{"paired": "phones"}')
    cache = box.home / ".cache/viz-gui/viz-gui.log"
    cache.parent.mkdir(parents=True)
    cache.write_text("log")
    return unit, settings, cache


def test_uninstall_removes_integration_and_keeps_data(box):
    unit, settings, cache = installed(
        box, "# Generated by VizGui — changes here are replaced when VizGui reinstalls it.\n")
    r = box.run("--uninstall")
    assert r.returncode == 0, r.stderr
    for f in (".local/bin/viz-gui", ".local/share/applications/vizgui.desktop",
              ".local/share/icons/hicolor/512x512/apps/vizgui.png"):
        assert not (box.home / f).exists(), f
    assert not unit.exists()
    assert "systemctl --user disable --now vizgui-server.service" in r.calls
    # kept, and the user is told how to remove them
    assert settings.read_text() == '{"paired": "phones"}' and cache.exists()
    assert (box.repo / ".git").exists() and (box.home / ".local/bin/go-chromecast").exists()
    assert f"rm -rf '{box.repo}'" in r.stdout and f"rm -rf '{settings.parent}'" in r.stdout
    assert not any(c.startswith(("sudo", "dnf", "apt", "pacman", "git", "curl")) for c in r.calls)


def test_uninstall_keeps_a_service_file_the_user_wrote(box):
    unit, _, _ = installed(box, "[Service]\nExecStart=/my/own/server\n")
    r = box.run("--uninstall")
    assert r.returncode == 0
    assert unit.exists() and "you wrote it, not VizGui" in r.stdout
    assert "systemctl --user disable --now vizgui-server.service" in r.calls


def test_uninstall_with_nothing_installed_is_harmless(box):
    shutil.rmtree(box.repo)
    r = box.run("--uninstall")
    assert r.returncode == 0, r.stderr
    assert not any(c.startswith("systemctl") for c in r.calls)


def test_unknown_option_shows_usage(box):
    r = box.run("--remove")
    assert r.returncode == 2 and "--uninstall" in r.stderr
