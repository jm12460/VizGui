"""Write the Windows native workflow's job summary (Markdown).

    python report.py REPORTS_DIR OBSERVATIONS_FILE [SUMMARY_FILE]

REPORTS_DIR holds the JUnit files the workflow's pytest steps wrote:
native.xml (real Windows APIs, no server), smb.xml (SMB and platform unit
tests), live.xml (the disposable SMB server) and full.xml (whole suite).
Any may be missing; a missing one is reported as "didn't run". The
summary goes to stdout and, if given, is appended to SUMMARY_FILE (UTF-8,
so it doesn't depend on the console's code page).

Full-suite failures are sorted by a heuristic (test file and failure text).
It's a reading aid, not a verdict: anything outside the Linux/POSIX group
needs a look.

The disposable server's status comes from its "live: setup" observation and
keeps three outcomes apart: it couldn't be set up (an environment
limitation, neither a pass nor a VizGui failure), VizGui's tests ran
against it, or it was set up but the tests didn't run.

Everything written is scrubbed of the generated passwords.
"""
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tests"))
from winsmb_ci import scrub  # noqa: E402

STEPS = [
    ("native.xml", "Native Windows checks", "Real mpr.dll, SDK headers, real calls that fail, "
     "VizGui's timeout and attempt limits against calls Windows can't cancel. A failure is "
     "Windows behaving differently from what VizGui expects."),
    ("smb.xml", "SMB and platform tests", "Pure logic with fakes; OS-independent by design. A "
     "failure is a Windows difference in Python/filesystem behaviour, or a test assumption."),
    ("live.xml", "Disposable SMB server (experimental)", "Real connections to shares served by "
     "this runner's own SMB server, judged by its Security log. Experimental: a failure isn't a "
     "confirmed VizGui defect until reproduced on a real Windows 11 PC and NAS."),
    ("full.xml", "Full test suite (informational)", "Everything, including tests written for Linux."),
]

POSIX_FILES = re.compile(r"test_(installer|service|flatpak|mpris|dbus|gvfs|systemd|pty|posix)")
POSIX_TEXT = re.compile(
    r"/run/user|gvfs|\bgio\b|systemctl|systemd|XDG_|\.config/|\.cache/|flatpak|apt-get|"
    r"install\.sh|/proc/|mpris|dbus|\bufw\b|xdg-open|notify-send|\bip (-j|route|addr)|"
    r"nmcli|/usr/share|\blinux\b|\bpty\b|killpg|fcntl|termios|AF_UNIX|getuid|getpwnam|"
    r"\bposix\b|/tmp/|/bin/(ba)?sh|os\.fork|SIGKILL|SIGHUP|No module named '(pwd|grp|fcntl|"
    r"termios|pty)'|chmod|st_mode|0o[0-7]{3}", re.I)

STILL_NEEDS_A_PC = [
    "Windows 11 (24H2 or later) as the client, rather than Windows Server; its guest and "
    "signing defaults differ (W5).",
    "A real NAS (Synology, Samba) and its own logs, rather than Windows' SMB server serving "
    "itself over loopback.",
    "File Explorer connected to the share (W2, W3 with Explorer rather than PowerShell).",
    "A domain account (W4) and the saved-login mode with Credential Manager (W9, W9a, W10).",
    "A server that answers just after VizGui's timeout over a real network, and one that "
    "hangs after connecting (W11a over a network, W11c).",
    "Signing out and back in (W15), the phone remote's address on a real LAN (W16), and the "
    "desktop app itself staying responsive.",
]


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


def first_line(text, limit=180):
    line = next((x.strip() for x in text.splitlines() if x.strip()), "")
    return (line[:limit] + "…") if len(line) > limit else line


def md(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def server_status(rows, live):
    setup = [r for r in rows if r.get("check") == "live: setup" and "status" in r]
    if not setup:
        if os.environ.get("SMB_SERVER_REQUESTED") == "true":
            return ("⚠️ **Environment limitation:** the server's setup step didn't report a "
                    "result (see the job log). VizGui's live tests didn't run.")
        return "Not requested (the workflow's disposable_smb_server input was off)."
    last = setup[-1]
    if last["status"] != "ok":
        return ("⚠️ **Environment limitation:** the disposable SMB server couldn't be set up on "
                f"this runner (failed at: {last.get('stage', '?')}: {last.get('reason', '')}). "
                "VizGui's live tests didn't run. This is neither a pass nor a VizGui failure.")
    if live is None:
        return "The server was set up and checked, but the live tests didn't run (see the log)."
    failed = sum(c[2] in ("failed", "error") for c in live)
    pre = [c for c in live if "precondition" in c[3]]
    verdict = ("All live checks passed." if not failed else
               f"{failed} live check(s) failed (experimental; see below).")
    if pre:
        verdict += (f" {len(pre)} failed a precondition (a connection or session was still "
                    "held), so they say nothing about VizGui.")
    return ("Ran against this runner's own SMB server (checked first with PowerShell's "
            "New-SmbMapping), with no connection or session held before each sign-in. "
            f"{verdict}")


def code_rows(rows):
    """(check, code(s), what VizGui said, Windows' text) for observations with codes."""
    out = []
    for r in rows:
        for key in ("code", "codes", "windows_code", "windows_direct_code", "vizgui_codes"):
            if key in r and r[key] not in (None, [], ""):
                out.append((r.get("check", "?"), f"{key}={r[key]}",
                            r.get("message") or r.get("vizgui") or "",
                            r.get("windows_text") or ""))
    return out


def main(reports, observations, summary=None):
    chunks = []

    def w(text):
        chunks.append(scrub(text))

    rows = []
    if observations and os.path.exists(observations):
        with open(observations, encoding="utf-8") as f:
            for line in f:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    w(f"## Windows native checks: {os.environ.get('RUNNER_LABEL', '')}\n\n")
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
    w(f"\n**Disposable SMB server:** {server_status(rows, results['live.xml'])}\n\n")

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
        posix = [c for c in full if POSIX_FILES.search(c[0]) or POSIX_TEXT.search(c[3])]
        other = [c for c in full if c not in posix]
        w("### Full suite failures\n\n")
        w(f"**Needs a look ({len(other)})**: could be Windows behaviour or a test assumption.\n\n")
        for c in other:
            w(f"- `{c[0]}::{c[1]}`: {md(first_line(c[3]))}\n")
        w(f"\n**Probably a Linux/POSIX-only test assumption ({len(posix)})**: test file or "
          "failure text names a Linux or POSIX-only tool, path or module.\n\n")
        for c in posix:
            w(f"- `{c[0]}::{c[1]}`: {md(first_line(c[3]))}\n")
        w("\n")

    codes = code_rows(rows)
    if codes:
        w("### Windows error codes and connection behaviour observed\n\n"
          "| Check | Code | What VizGui said | Windows' own text |\n|---|---|---|---|\n")
        for check, code, said, text in codes:
            w(f"| {md(check)} | {md(code)} | {md(said)} | {md(text)} |\n")
        w("\n")
    if rows:
        w("### All observations\n\n| Check | Windows | Details |\n|---|---|---|\n")
        for r in (dict(r) for r in rows):
            check, osv = r.pop("check", "?"), r.pop("os", "")
            arch = r.pop("arch", "")
            w(f"| {md(check)} | {md(osv)} {md(arch)} | "
              f"{md(json.dumps(r, ensure_ascii=False))} |\n")
        w("\n")
    w("### Still needs a physical Windows 11 PC\n\n")
    for item in STILL_NEEDS_A_PC:
        w(f"- {item}\n")
    w("\nSee docs/WINDOWS_CI.md and docs/SMB_NATIVE_VALIDATION.md.\n")

    text = "".join(chunks)
    sys.stdout.buffer.write(text.encode("utf-8"))
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None,
         sys.argv[3] if len(sys.argv) > 3 else None)
