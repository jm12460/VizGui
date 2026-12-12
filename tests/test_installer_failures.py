"""install.sh never reports success when a step failed.

Each case breaks one step (package manager, download, checksum, unpack,
clone, copying files) in the disposable HOME of test_installer_robustness
and checks the installer exits nonzero without saying "Done!".
"""
import pytest

from test_installer_robustness import box, sha_is, X86_SUM  # noqa: F401  (fixture)


def _arch(box, fail=False):
    (box.bin / "dnf").unlink()
    box.fake("pacman", "exit 1\n" if fail else "exit 0\n")


def _apt(box, fail_update=False, fail_install=False):
    (box.bin / "dnf").unlink()
    box.fake("apt-cache")
    box.fake("apt-get", 'case "$1" in update) exit %d;; install) exit %d;; esac\n'
             % (100 if fail_update else 0, 100 if fail_install else 0))


def _no_checkout(box):
    import shutil
    shutil.rmtree(box.repo)
    box.fake("git", "exit 128\n")                      # clone fails


def _clone_without_files(box):
    import shutil
    shutil.rmtree(box.repo)
    box.fake("git", 'mkdir -p "$VIZGUI_DEST/.git"\n')  # "clones" an empty tree


CASES = {   # case: (break it, the command that must have been the last one run)
    "pacman fails": (lambda b: _arch(b, fail=True), "pacman -S"),
    "apt-get update fails": (lambda b: _apt(b, fail_update=True), "apt-get update"),
    "apt-get install fails": (lambda b: _apt(b, fail_install=True), "apt-get install"),
    "dnf fails": (lambda b: b.fake("dnf", "exit 1\n"), "dnf install"),
    "no package manager": (lambda b: (b.bin / "dnf").unlink(), None),
    "go-chromecast download fails": (lambda b: b.fake("curl", "exit 22\n"), "curl "),
    "go-chromecast checksum mismatch": (lambda b: sha_is(b, "0" * 64), "sha256sum "),
    "go-chromecast unpack fails": (lambda b: (sha_is(b, X86_SUM), b.fake("tar", "exit 2\n")),
                                   "tar "),
    "git clone fails": (lambda b: (sha_is(b, X86_SUM), _no_checkout(b)), "git clone"),
    "the launcher's python3 can't load PySide6": (
        lambda b: (sha_is(b, X86_SUM), b.fake("python3", "exit 1\n")), "python3 -c"),
    "clone is missing files": (lambda b: (sha_is(b, X86_SUM), _clone_without_files(b)),
                               "git clone"),
}


@pytest.mark.parametrize("case", CASES)
def test_a_failed_step_never_reports_success(box, case):
    breaks, last = CASES[case]
    breaks(box)
    r = box.run()
    assert r.returncode != 0, f"{case}: exit 0\n{r.stdout}\n{r.stderr}"
    assert "Done!" not in r.stdout, case
    # it stopped at the broken step, not somewhere earlier
    assert (r.calls[-1].startswith(last) if last else r.calls == []), r.calls[-3:]


def test_the_happy_path_still_reports_success(box):
    sha_is(box, X86_SUM)
    r = box.run()
    assert r.returncode == 0, r.stderr
    assert "Done!" in r.stdout
