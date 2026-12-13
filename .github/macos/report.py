"""Write the macOS native workflow's job summary (Markdown on stdout).

    python report.py REPORTS_DIR OBSERVATIONS_FILE

REPORTS_DIR holds the JUnit files the workflow's pytest steps wrote:
native.xml (real macOS frameworks), smb.xml (SMB and platform unit tests),
live.xml (the disposable SMB server) and full.xml (whole suite). Any may be
missing; a missing one is reported as "didn't run".

Failures in the full suite are sorted into two groups by a heuristic (test
file and failure text). It's a reading aid, not a verdict: anything outside
the Linux-assumption group needs a look.

The disposable SMB server's status comes from its "live: setup" and "live:
address" observations, and keeps three outcomes apart: the server couldn't
be set up (an environment limitation, neither a pass nor a VizGui failure),
VizGui's tests ran against it, or VizGui couldn't mount a share that
mount_smbfs could.

Everything written is scrubbed of the server's generated password.
"""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

STEPS = [
    ("native.xml", "Native macOS checks", "Real NetFS/CoreFoundation, the real helper process, "
     "SDK constants. A failure is macOS behaving differently from what VizGui expects."),
    ("smb.xml", "SMB and platform tests", "Pure logic with fakes; OS-independent by design. A "
     "failure here is a macOS difference in Python/filesystem behaviour, or a test assumption."),
    ("live.xml", "Disposable SMB server (experimental)", "Real mounts of a share served by "
     "macOS file sharing on this runner. Experimental: a failure here isn't a confirmed VizGui "
     "defect until reproduced on a real Mac."),
    ("full.xml", "Full test suite (informational)", "Everything, including tests written for Linux."),
]

# Test files whose subject only exists on Linux (installer, systemd service,
# gvfs, Flatpak) and failure text that points at a Linux-only tool or path.
LINUX_FILES = re.compile(r"test_(installer|service|flatpak|mpris|dbus|gvfs)")
LINUX_TEXT = re.compile(
    r"/run/user|gvfs|\bgio\b|systemctl|systemd|XDG_|\.config/|\.cache/|flatpak|apt-get|"
    r"install\.sh|/proc/|mpris|dbus|\bufw\b|xdg-open|notify-send|\bip (-j|route|addr)|"
    r"nmcli|/usr/share|\blinux\b", re.I)


def cases(path):
    """[(file, test name, outcome, message)] from a JUnit file, or None."""
    if not os.path.exists(path):
        return None
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return None
    out = []
    for tc in root.iter("testcase"):
        cls = tc.get("classname", "")
        file = next((p for p in cls.split(".") if p.startswith("test_")), cls or "?")
        outcome, message = "passed", ""
        for tag in ("failure", "error", "skipped"):
            el = tc.find(tag)
            if el is not None:
                outcome = {"failure": "failed", "error": "error", "skipped": "skipped"}[tag]
                message = (el.get("message") or "") + "\n" + (el.text or "")
                break
        out.append((file, tc.get("name", "?"), outcome, message.strip()))
    return out


def first_line(text, limit=160):
    line = next((x.strip() for x in text.splitlines() if x.strip()), "")
    return (line[:limit] + "…") if len(line) > limit else line


def md(text):
    return text.replace("|", "\\|").replace("\n", " ")


def generated_password():
    for path in (os.environ.get("VIZGUI_SMB_PASSWORD_FILE"),
                 os.path.join(os.environ.get("RUNNER_TEMP", ""), "vizgui-smb", "password")):
        if path and os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                return f.read().strip()
    return ""


def live_status(rows, live_cases):
    """One line on what happened with the disposable SMB server."""
    setup = [r for r in rows if r.get("check") == "live: setup" and "status" in r]
    address = [r for r in rows if r.get("check") == "live: address"]
    if not setup:
        if os.environ.get("SMB_SERVER_REQUESTED") == "true":
            return ("⚠️ **Environment limitation:** the server's setup step didn't report a "
                    "result (see the job log). VizGui's live tests didn't run.")
        return "Not requested (the workflow's disposable_smb_server input was off)."
    if setup[-1]["status"] != "ok":
        return ("⚠️ **Environment limitation:** macOS file sharing couldn't be set up on this "
                f"runner (failed at: {setup[-1].get('stage', '?')}). VizGui's live tests didn't "
                "run. This is neither a pass nor a VizGui failure.")
    if live_cases is None:
        return "The server was set up, but the live tests didn't run (see the job log)."
    if address and address[-1].get("host") is None:
        return ("❓ **Needs a look (experimental):** mount_smbfs could use the share but VizGui's "
                "helper couldn't, even with the test-only AllowLoopback option. Not a confirmed "
                "defect until reproduced on a real Mac against a NAS.")
    note = ""
    if address and address[-1].get("allow_loopback"):
        note = (" VizGui's own helper couldn't mount a share served by this same Mac; the "
                "checks ran with the test-only AllowLoopback open option. That's a limitation "
                "of serving the share from the runner, not evidence about mounting a NAS.")
    failed = sum(c[2] in ("failed", "error") for c in live_cases)
    verdict = ("All live checks passed." if not failed else
               f"{failed} live check(s) failed (experimental; see below).")
    return f"Ran against macOS file sharing on this runner. {verdict}{note}"


def linux_assumption(file, message):
    return bool(LINUX_FILES.search(file) or LINUX_TEXT.search(message))


def main(reports, observations):
    password = generated_password()

    def w(text):
        sys.stdout.write(text.replace(password, "***") if password else text)

    rows = []
    if observations and os.path.exists(observations):
        with open(observations, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    w(f"## macOS native checks: {os.environ.get('RUNNER_LABEL', '')}\n\n")
    w("| Step | Passed | Failed | Skipped |\n|---|---|---|---|\n")
    results = {}
    for name, title, _ in STEPS:
        got = cases(os.path.join(reports, name))
        results[name] = got
        if got is None:
            w(f"| {title} | didn't run | | |\n")
            continue
        count = lambda *o: sum(c[2] in o for c in got)          # noqa: E731
        w(f"| {title} | {count('passed')} | {count('failed', 'error')} | {count('skipped')} |\n")
    w("\n")
    w(f"**Disposable SMB server:** {live_status(rows, results['live.xml'])}\n\n")

    covered = set()
    for name, title, meaning in STEPS[:3]:
        got = results[name] or []
        covered |= {(c[0], c[1]) for c in got}
        bad = [c for c in got if c[2] in ("failed", "error")]
        skipped = [c for c in got if c[2] == "skipped"]
        if not bad and not skipped:
            continue
        w(f"### {title}\n\n{meaning}\n\n")
        for c in bad:
            w(f"- ❌ `{c[0]}::{c[1]}`: {md(first_line(c[3]))}\n")
        for c in skipped:
            w(f"- ⏭️ `{c[0]}::{c[1]}`: {md(first_line(c[3]))}\n")
        w("\n")

    full = [c for c in (results["full.xml"] or [])
            if c[2] in ("failed", "error") and (c[0], c[1]) not in covered]
    if full:
        linux = [c for c in full if linux_assumption(c[0], c[3])]
        other = [c for c in full if c not in linux]
        w("### Full suite failures\n\n")
        w(f"**Needs a look ({len(other)})**: could be macOS behaviour or a test assumption.\n\n")
        for c in other:
            w(f"- `{c[0]}::{c[1]}`: {md(first_line(c[3]))}\n")
        w(f"\n**Probably a Linux-only test assumption ({len(linux)})**: test file or failure "
          "text names a Linux-only tool or path.\n\n")
        for c in linux:
            w(f"- `{c[0]}::{c[1]}`: {md(first_line(c[3]))}\n")
        w("\n")

    if rows:
        w("### What macOS did (observations)\n\n| Check | macOS | Details |\n|---|---|---|\n")
        for r in (dict(r) for r in rows):
            check, osv = r.pop("check", "?"), r.pop("os", "")
            arch = r.pop("arch", "")
            w(f"| {md(check)} | {osv} {arch} | {md(json.dumps(r, ensure_ascii=False))} |\n")
        w("\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
