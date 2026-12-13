"""Helpers for the Windows native CI checks (tests/test_windows_native.py,
tests/test_windows_live_smb.py, .github/windows/smb_server.py). Not a test
module: pytest doesn't collect it, and it imports on any OS.

Everything here that talks to Windows runs a fixed PowerShell script from a
temporary .ps1 file. Values go in through a UTF-8 JSON file named by
VIZGUI_PS_PARAMS, never through the command line, and passwords never go in
at all: scripts read them from the files the setup wrote. Results come back
as JSON on stdout.
"""
import glob
import json
import os
import platform
import subprocess
import sys
import tempfile

PRELUDE = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false   # no BOM
$p = $null
if ($env:VIZGUI_PS_PARAMS) {
    $p = Get-Content -Raw -Encoding UTF8 -LiteralPath $env:VIZGUI_PS_PARAMS | ConvertFrom-Json
}
function Read-Secret([string]$path) {
    (Get-Content -Raw -Encoding UTF8 -LiteralPath $path).Trim()
}
function Out-Json($value) {
    ConvertTo-Json -InputObject $value -Depth 6 -Compress
}
"""


def secrets_dir():
    return os.environ.get("VIZGUI_SMB_SECRETS") or os.path.join(
        os.environ.get("RUNNER_TEMP", tempfile.gettempdir()), "vizgui-smb", "secrets")


def secrets():
    """Every generated password (one file each in the secrets folder)."""
    out = []
    for path in sorted(glob.glob(os.path.join(secrets_dir(), "*"))):
        try:
            with open(path, encoding="utf-8") as f:
                value = f.read().strip()
        except OSError:
            continue
        if value:
            out.append(value)
    return out


def scrub(text):
    for value in secrets():
        text = text.replace(value, "***")
    return text


def leaked(text):
    """True if any generated password is in ``text``. A bool, so a failing
    assert shows True, not the password."""
    return any(value in (text or "") for value in secrets())


def windows_version():
    v = sys.getwindowsversion() if sys.platform == "win32" else None
    return f"{platform.release()} build {v.build}" if v else platform.platform()


def observe(check, **facts):
    """Print one observation and append it to $VIZGUI_NATIVE_REPORT, with
    every generated password replaced by ***."""
    line = scrub(json.dumps({"check": check, "os": windows_version(),
                             "arch": platform.machine(), **facts},
                            default=str, ensure_ascii=False))
    print("OBSERVED", line)
    path = os.environ.get("VIZGUI_NATIVE_REPORT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


class PowerShellError(RuntimeError):
    pass


def powershell(script, params=None, timeout=120):
    """Run ``script`` in Windows PowerShell 5.1 and return the JSON it
    prints last (None if it prints nothing). Raises PowerShellError, with
    the error text scrubbed, if it fails."""
    folder = tempfile.mkdtemp(prefix="vizgui-ps-")
    script_path = os.path.join(folder, "run.ps1")
    params_path = os.path.join(folder, "params.json")
    try:
        with open(script_path, "w", encoding="utf-8-sig") as f:
            # A script that ends normally exits 0, whatever the last native
            # command returned; a terminating error still exits 1.
            f.write(PRELUDE + script + "\nexit 0\n")
        with open(params_path, "w", encoding="utf-8") as f:
            json.dump(params or {}, f, ensure_ascii=False)
        # The workflow's steps run in PowerShell 7, whose PSModulePath a
        # Windows PowerShell 5.1 child inherits; 5.1 then tries PowerShell
        # 7's modules and can't load them (seen: ConvertTo-SecureString).
        # Without the variable, 5.1 uses its own default module path.
        env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
        env["VIZGUI_PS_PARAMS"] = params_path
        r = subprocess.run(["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive",
                            "-ExecutionPolicy", "Bypass", "-File", script_path],
                           capture_output=True, timeout=timeout, env=env)
    finally:
        for path in (script_path, params_path):
            try:
                os.remove(path)
            except OSError:
                pass
        try:
            os.rmdir(folder)
        except OSError:
            pass
    out = r.stdout.decode("utf-8-sig", "replace").strip()
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace").strip() or out
        # Keep the message and its "At line" position, not PowerShell's echo
        # of the source line ("+ ..."): it says nothing new, and GitHub's log
        # masker blanks anything that looks like "-Password ...", which reads
        # like a leaked secret.
        err = "\n".join(x for x in err.splitlines() if x.strip() and not x.lstrip().startswith("+"))
        raise PowerShellError(scrub(err)[-1500:])
    last = out.splitlines()[-1] if out else ""
    return json.loads(last) if last else None


# ---- Security log: what the server and the process table actually saw ----

class LogBehind(RuntimeError):
    """The Security log hadn't caught up within the wait."""


def event_mark(wait=30):
    """Where a test's window starts in the Security log: the record of a
    marker process started now. Windows writes events late, so taking just
    the newest record lets things done before the test (a PowerShell sign-in,
    the test's own cmdkey) land inside the window, as the fourth run showed;
    waiting for the marker's own event means everything earlier is already
    written. Raises LogBehind if it doesn't arrive within ``wait`` seconds."""
    got = powershell("""
$last = Get-WinEvent -LogName Security -MaxEvents 1 -ErrorAction SilentlyContinue
$from = if ($last) { [long]$last.RecordId } else { 0 }
$tag = 'vizgui-mark-' + [guid]::NewGuid().ToString('N')
Start-Process -FilePath cmd.exe -ArgumentList ('/c rem ' + $tag) -WindowStyle Hidden -Wait
$xp = "*[System[EventID=4688 and EventRecordID>$from]]"
$deadline = (Get-Date).AddSeconds([int]$p.wait)
$mark = $null
while (-not $mark -and (Get-Date) -le $deadline) {
    foreach ($e in @(Get-WinEvent -LogName Security -FilterXPath $xp -ErrorAction SilentlyContinue)) {
        if ($e.ToXml().Contains($tag)) { $mark = [long]$e.RecordId }
    }
    if (-not $mark) { Start-Sleep -Milliseconds 500 }
}
Out-Json $mark
""", {"wait": int(wait)}, timeout=wait + 90)
    if not got:
        raise LogBehind(f"the Security log hadn't caught up after {wait} s")
    return int(got)


def events_since(mark, ids=(4624, 4625, 4688), wait=30):
    """[{id, record, data: {name: value}}] for Security events after ``mark``
    and up to now.

    Windows writes Security events a little after the fact (the third run
    looked before some had arrived). So this first starts a marker process
    (``cmd /c rem <tag>``) and waits until its own creation event (4688)
    is in the log: events are written in order, so everything that happened
    before the marker is then there too. Raises LogBehind if the marker
    hasn't arrived within ``wait`` seconds."""
    got = powershell("""
$tag = 'vizgui-sentinel-' + [guid]::NewGuid().ToString('N')
Start-Process -FilePath cmd.exe -ArgumentList ('/c rem ' + $tag) -WindowStyle Hidden -Wait
$want = @($p.ids | ForEach-Object { [int]$_ }) + 4688 | Select-Object -Unique
$xp = "*[System[(" + (($want | ForEach-Object { "EventID=$_" }) -join ' or ') + `
      ") and EventRecordID>$([long]$p.mark)]]"
$deadline = (Get-Date).AddSeconds([int]$p.wait)
while ($true) {
    $rows = @()
    $sentinel = $null
    foreach ($e in @(Get-WinEvent -LogName Security -FilterXPath $xp -ErrorAction SilentlyContinue)) {
        $x = [xml]$e.ToXml(); $d = @{}
        foreach ($n in $x.Event.EventData.Data) { $d[$n.Name] = [string]$n.'#text' }
        if ($e.Id -eq 4688 -and ([string]$d['CommandLine']).Contains($tag)) { $sentinel = $e.RecordId }
        $rows += [pscustomobject]@{ id = $e.Id; record = $e.RecordId; data = $d }
    }
    if ($sentinel -or (Get-Date) -gt $deadline) { break }
    Start-Sleep -Milliseconds 500
}
$keep = @($rows | Where-Object { $p.ids -contains $_.id -and (-not $sentinel -or $_.record -lt $sentinel) })
Out-Json ([pscustomobject]@{ caught_up = [bool]$sentinel; events = $keep })
""", {"mark": int(mark), "ids": list(ids), "wait": int(wait)}, timeout=wait + 90) or {}
    if not got.get("caught_up"):
        raise LogBehind(f"the Security log hadn't caught up after {wait} s")
    rows = got.get("events") or []
    return rows if isinstance(rows, list) else [rows]


def _user(row):
    return (row["data"].get("TargetUserName") or "").lower()


def logons(rows, user):
    """(successful network sign-ins, failed sign-ins) for ``user`` among
    ``rows`` (events after a test's start mark). A 4624 counts only if it
    names this account and is a network logon (type 3); on its own it still
    doesn't show *which* connection it was for: tests pair it with
    connected_as() on an address that had no connection before."""
    ok = [r for r in rows if r["id"] == 4624 and _user(r) == user.lower()
          and r["data"].get("LogonType") == "3"]
    bad = [r for r in rows if r["id"] == 4625 and _user(r) == user.lower()]
    return ok, bad


def failure_codes(rows):
    """Status/SubStatus of 4625 events (NTSTATUS, e.g. 0xc000006a: wrong password)."""
    return [f"{r['data'].get('Status')}/{r['data'].get('SubStatus')}" for r in rows]


def processes_started_by(rows, pid):
    out = []
    for r in rows:
        if r["id"] != 4688:
            continue
        try:
            creator = int(r["data"].get("ProcessId") or "0", 16)
        except ValueError:
            continue
        if creator == pid:
            out.append(os.path.basename(r["data"].get("NewProcessName") or "?"))
    return out


def command_lines_with_a_password(rows):
    """How many processes created in ``rows`` had a generated password in
    their command line (only a count ever leaves this function)."""
    return sum(1 for r in rows if r["id"] == 4688 and leaked(r["data"].get("CommandLine")))


def command_lines_recorded(rows):
    """True if 4688 events carry command lines (the audit setting works)."""
    return any(r["id"] == 4688 and (r["data"].get("CommandLine") or "").strip() for r in rows)


# ---- only the hosts a test means to reach ------------------------------------

def guard_hosts(monkeypatch, allowed):
    """Make VizGui's Windows SMB code refuse every host not in ``allowed``
    (names as they appear in the UNC path), both for the "already
    connected?" check and for WNetAddConnection2W. Returns the list of
    refused hosts; the caller asserts it's empty."""
    from vizgui.platforms import windows
    allowed = {h.lower() for h in allowed}
    refused = []

    def host_of(unc):
        return (unc or "").lstrip("\\").split("\\")[0].lower()

    real_once = windows._mount_once

    def mount_once(unc, user, password):
        if host_of(unc) not in allowed:
            refused.append(host_of(unc))
            raise RuntimeError("test guard: host not allowed")
        return real_once(unc, user, password)

    real_wnet = windows._wnet_add_connection

    def wnet():
        fn = real_wnet()

        def guarded(resource_ref, password, user, flags):
            host = host_of(resource_ref._obj.lpRemoteName)
            if host not in allowed:
                refused.append(host)
                raise RuntimeError("test guard: host not allowed")
            return fn(resource_ref, password, user, flags)
        guarded.__wrapped__ = fn          # the real binding, for tests that inspect it
        return guarded

    monkeypatch.setattr(windows, "_mount_once", mount_once)
    monkeypatch.setattr(windows, "_wnet_add_connection", wnet)
    return refused


# ---- SMB state on both ends ------------------------------------------------

def smb_state(server):
    """What Windows holds for ``server`` right now: the client's connections
    (with the account each signed in as) and mappings, and the server side's
    sessions for the CI accounts."""
    state = powershell("""
$conn = @(Get-SmbConnection -ServerName $p.server -ErrorAction SilentlyContinue |
          ForEach-Object { [pscustomobject]@{ share = $_.ShareName; credential = $_.Credential;
                                              dialect = $_.Dialect } })
$maps = @(Get-SmbMapping -ErrorAction SilentlyContinue |
          Where-Object { $_.RemotePath -like ('\\\\' + $p.server + '\\*') } |
          ForEach-Object { [pscustomobject]@{ remote = $_.RemotePath; local = $_.LocalPath;
                                              status = [string]$_.Status } })
$sess = @(Get-SmbSession -ErrorAction SilentlyContinue |
          Where-Object { $p.users -contains ($_.ClientUserName -split '\\\\')[-1] } |
          ForEach-Object { [pscustomobject]@{ user = $_.ClientUserName; client = $_.ClientComputerName;
                                              opens = $_.NumOpens } })
Out-Json ([pscustomobject]@{ connections = $conn; mappings = $maps; sessions = $sess })
""", {"server": server, "users": ci_users()})
    return state


def connected_as(server, user):
    """True if Windows now holds a connection to ``server`` (this exact name
    or address) signed in as ``user``."""
    return any((c.get("credential") or "").lower().split("\\")[-1] == user.lower()
               for c in smb_state(server).get("connections") or [])


def ci_users():
    return [u for u in (os.environ.get("VIZGUI_SMB_USER"), os.environ.get("VIZGUI_SMB_USER2")) if u]


def oracle_connect(server, share, user, password_file):
    """Connect with PowerShell's New-SmbMapping (no drive letter), which
    doesn't go through VizGui. The password is read from its file inside
    PowerShell. Returns the marker file's text, or raises."""
    return powershell("""
$path = '\\\\' + $p.server + '\\' + $p.share
New-SmbMapping -RemotePath $path -UserName $p.user -Password (Read-Secret $p.password_file) |
    Out-Null
Out-Json ([string](Get-Content -Raw -Encoding UTF8 -LiteralPath (Join-Path $path $p.marker)))
""", {"server": server, "share": share, "user": user, "password_file": password_file,
      "marker": os.environ.get("VIZGUI_SMB_MARKER", "vizgui-marker.txt")})


def disconnect(server, shares):
    """Remove this machine's connections to ``server`` (mappings and
    deviceless connections). Only ever called for the disposable server's
    own addresses."""
    powershell("""
# net.exe complains on stderr about connections that aren't there; with
# 'Stop', Windows PowerShell 5.1 would turn that into a terminating error.
$ErrorActionPreference = 'Continue'
foreach ($share in $p.shares) {
    $path = '\\\\' + $p.server + '\\' + $share
    Remove-SmbMapping -RemotePath $path -Force -UpdateProfile -ErrorAction SilentlyContinue
    & net.exe use $path /delete /y *> $null
}
& net.exe use ('\\\\' + $p.server + '\\IPC$') /delete /y *> $null
Out-Json $true
""", {"server": server, "shares": list(shares)})


def net_use_lines(server):
    """``net use`` lines naming ``server`` (no secrets: net use never shows them)."""
    r = subprocess.run(["net", "use"], capture_output=True, timeout=30)
    text = r.stdout.decode("oem" if sys.platform == "win32" else "utf-8", "replace")
    return [" ".join(x.split()) for x in text.splitlines() if server.lower() in x.lower()]


def saved_credentials(server):
    """Credential Manager entries naming ``server`` (cmdkey lists targets,
    never passwords)."""
    r = subprocess.run(["cmdkey", "/list"], capture_output=True, timeout=30)
    text = r.stdout.decode("oem" if sys.platform == "win32" else "utf-8", "replace")
    return [x.strip() for x in text.splitlines() if server.lower() in x.lower()]


def format_message(code):
    """Windows' own text for a Win32 error code ('' if it has none)."""
    import ctypes
    buf = ctypes.create_unicode_buffer(512)
    n = ctypes.windll.kernel32.FormatMessageW(0x1000 | 0x200, None, code, 0, buf, 512, None)
    return buf.value[:n].strip() if n else ""
