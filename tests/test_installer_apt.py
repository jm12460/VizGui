"""The full installer on Debian/Ubuntu, in a disposable HOME with fake commands.

No real package manager, sudo, network client or service tool can run: apt
answers from a fixed list of package names, and every call is logged.
"""

import os
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]
PYSIDE = ["python3-pyside6.qtcore", "python3-pyside6.qtgui", "python3-pyside6.qtwidgets"]
# What `apt-cache show` finds on Debian 13 / Ubuntu 25.10 (checked in containers).
TRIXIE = PYSIDE + ["python3-qrcode", "python3-cryptography", "ffmpeg", "vlc",
                   "playerctl", "gvfs-backends", "git", "curl", "python3"]
# Debian 12, Ubuntu 22.04 and 24.04: everything except PySide6.
BOOKWORM = [p for p in TRIXIE if p not in PYSIDE]


@pytest.fixture
def apt_system(tmp_path):
    home = tmp_path / "home"
    repo = home / "Projects/vizgui"
    commands = tmp_path / "bin"
    log = tmp_path / "commands.log"
    commands.mkdir()
    (repo / ".git").mkdir(parents=True)
    for icon in ("packaging/vizgui-64.png", "packaging/vizgui-256.png", "vizgui/icon.png"):
        (repo / icon).parent.mkdir(parents=True, exist_ok=True)
        (repo / icon).write_bytes(b"icon")

    for name in ("mkdir", "dirname", "cat", "chmod", "install"):
        (commands / name).symlink_to(shutil.which(name))

    def script(name, body):
        path = commands / name
        path.write_text('#!/bin/sh\nprintf "%s\\n" "' + name + ' $*" >> "$TEST_LOG"\n' + body)
        path.chmod(0o755)

    # sudo runs the (fake) command it is given; nothing here is privileged.
    script("sudo", 'exec "$@"\n')
    script("apt-get", "exit 0\n")
    script("apt-cache", 'case " $APT_AVAILABLE " in *" $2 "*) exit 0;; esac\nexit 100\n')
    script("git", "exit 0\n")
    script("go-chromecast", "exit 0\n")         # already installed: no download
    script("update-desktop-database", "exit 0\n")
    # No pacman or dnf: the script must take the apt branch.
    for name in ("curl", "wget", "systemctl", "python"):
        script(name, "exit 99\n")
    script("python3", "exit 0\n")             # only the final import check runs it

    env = {"HOME": str(home), "VIZGUI_DEST": str(repo), "TEST_LOG": str(log),
           "PATH": str(commands), "XDG_CONFIG_HOME": str(home / ".config"),
           "XDG_DATA_HOME": str(home / ".local/share")}

    def run(available):
        result = subprocess.run(
            [shutil.which("bash"), str(ROOT / "install.sh")],
            env=dict(env, APT_AVAILABLE=" ".join(available)),
            capture_output=True, text=True, timeout=15)
        calls = log.read_text().splitlines() if log.exists() else []
        return result, calls

    return home, run


def _installs(calls):
    return [c for c in calls if c.startswith("apt-get install")]


def test_installs_split_pyside6_packages(apt_system):
    home, run = apt_system
    result, calls = run(TRIXIE)
    assert result.returncode == 0, result.stdout + result.stderr
    (install,) = _installs(calls)
    packages = install.split()[3:]
    assert packages[0] == "python3"
    assert set(PYSIDE + ["python3-qrcode", "python3-cryptography"]) <= set(packages)
    assert "python3-pyside6" not in packages
    assert all(p in TRIXIE for p in packages), packages
    assert (home / ".local/bin/viz-gui").exists()
    assert (home / ".local/share/applications/vizgui.desktop").exists()
    assert [c for c in calls if c.startswith("python3")] == [
        "python3 -c import PySide6.QtWidgets, qrcode, cryptography"]


@pytest.mark.parametrize("available", [
    BOOKWORM,                              # no PySide6 at all
    BOOKWORM + PYSIDE[:2],                 # some modules, but not QtWidgets
], ids=["none", "partial"])
def test_release_without_pyside6_explains_and_changes_nothing(apt_system, available):
    home, run = apt_system
    result, calls = run(available)
    assert result.returncode != 0
    assert "doesn't package PySide6" in result.stderr
    assert "flatpak install --user" in result.stderr
    assert "pipx install git+https://github.com/jm12460/VizGui.git" in result.stderr
    assert "go-chromecast" in result.stderr
    assert _installs(calls) == []          # only the package-list refresh ran
    assert not any(c.startswith("git ") for c in calls)
    assert not (home / ".local").exists()
