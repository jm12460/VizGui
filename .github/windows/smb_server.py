"""Disposable SMB server on a GitHub-hosted Windows runner (experimental).

    python .github/windows/smb_server.py start
    python .github/windows/smb_server.py stop

"start" shares folders from this runner to itself with Windows' own SMB
server, two throwaway local accounts and random per-run passwords. It runs
in stages and records each one; the first failure ends it:

    preflight  - GitHub Actions on Windows, as an administrator; the SMB
                 server (LanmanServer) running and listening on 445
    firewall   - an inbound block rule for SMB (TCP 139/445, UDP 137/138)
                 from every address, with every firewall profile on. Windows
                 Firewall doesn't filter loopback, so the runner still
                 reaches its own shares; nothing else does
    auditing   - Security log: logons (success and failure) and process
                 creation with command lines, so the tests can see what the
                 server saw and what every new process carried
    accounts   - an ASCII account and one with a non-ASCII name, each with
                 a random password (the second starts with '/' and has
                 Cyrillic letters and '*')
    shares     - a share per test folder, each with a marker file: three
                 readable by both accounts, and one by the ASCII account
                 only (so another account's connection can't reach it,
                 which the credential-conflict check needs)
    check      - PowerShell's New-SmbMapping (independent of VizGui) mounts
                 the share on 127.0.0.1 and reads the marker; then the
                 mapping is removed again
    addresses  - which of the runner's own names sign in (127.0.0.1,
                 localhost, its computer name, its IPv4 address, ::1;
                 127.0.0.2 and up don't work with Windows' SMB client), and
                 whether Windows treats two of them as separate servers
                 (New-SmbMapping as one account on the first, as the other
                 on the second: both must hold their own sign-in, no 1219).
                 If not, that's an environment limitation: the live tests
                 don't run
    done       - the details for the tests go to $GITHUB_ENV

The passwords are only ever in files under $RUNNER_TEMP\\vizgui-smb\\secrets
(and masked in the log with ::add-mask::). PowerShell reads them from there;
no command line carries one.

Every stage records what it changed in $RUNNER_TEMP\\vizgui-smb\\state.json,
and "stop" undoes exactly that, each step on its own, so one failure doesn't
stop the rest: connections, server sessions, shares, folders, accounts, the
firewall rule and profiles, audit policy and the registry value. If "start"
fails it runs "stop" itself, records the stage as an environment limitation
and exits non-zero.
"""
import ctypes
import json
import os
import secrets
import socket
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "tests"))
import winsmb_ci as ci  # noqa: E402

STATE_DIR = os.path.join(os.environ.get("RUNNER_TEMP", ""), "vizgui-smb")
STATE = os.path.join(STATE_DIR, "state.json")
SECRETS = os.path.join(STATE_DIR, "secrets")
ROOT = r"C:\vizgui-smb-ci"
USER = "vizsmbci"
USER2 = "vizci-jos\u00e9"                      # vizci-josé: a non-ASCII account name
SHARE = "vizgui-media"
EXTRA = ["VizGui Media CI", "\u0412\u0438\u0434\u0435\u043e CI"]   # space; Cyrillic "Видео CI"
PRIVATE = "vizgui-private"           # readable by USER only (the 1219 check needs it)
MARKER = "vizgui-marker.txt"
ORACLE_HOST = "127.0.0.1"
RULES = ("vizgui-ci-block-smb-tcp", "vizgui-ci-block-smb-udp")
# Audit subcategories by GUID (their names are localized).
AUDIT = {"logon": "{0CCE9215-69AE-11D9-BED3-505054503030}",
         "process_creation": "{0CCE922B-69AE-11D9-BED3-505054503030}"}
CMDLINE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Policies\System\Audit"
CMDLINE_VALUE = "ProcessCreationIncludeCmdLine_Enabled"


class Stage(Exception):
    pass


# ---- state ------------------------------------------------------------------

def load_state():
    try:
        with open(STATE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)


def log(text):
    print(ci.scrub(text), flush=True)


def write_env(**values):
    path = os.environ.get("GITHUB_ENV")
    if not path:
        return
    with open(path, "a", encoding="utf-8") as f:
        for key, value in values.items():
            assert "\n" not in value
            f.write(f"{key}={value}\n")


def new_password(kind):
    """Random, and meets Windows' default complexity rule (three of: upper,
    lower, digit, symbol) whatever token_urlsafe returns."""
    token = secrets.token_urlsafe(18)
    if kind == "unicode":
        # '/' first (once a switch for `net use`), Cyrillic letters, '*'.
        return "/\u043f\u0430\u0440\u043e\u043b\u044c*" + token + "Aa1"
    return "Vz" + token + "-a1"


def save_secret(name, value):
    os.makedirs(SECRETS, exist_ok=True)
    path = os.path.join(SECRETS, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write(value)
    print(f"::add-mask::{value}", flush=True)
    return path


def run(cmd, timeout=60):
    """Run a fixed command (never with a secret in it)."""
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    return r.returncode, r.stdout.decode("oem" if sys.platform == "win32" else "utf-8", "replace")


# ---- start ------------------------------------------------------------------

def preflight(state):
    if os.environ.get("GITHUB_ACTIONS") != "true" or sys.platform != "win32" \
            or not os.environ.get("RUNNER_TEMP"):
        raise Stage("only runs on a GitHub-hosted Windows runner")
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise Stage("needs an administrator (GitHub's Windows runners are)")
    info = ci.powershell("""
$svc = Get-Service LanmanServer
if ($svc.Status -ne 'Running') { Start-Service LanmanServer; $svc.Refresh() }
$srv = Get-SmbServerConfiguration
$cli = Get-SmbClientConfiguration
$os = Get-CimInstance Win32_OperatingSystem
Out-Json ([pscustomobject]@{
    caption = $os.Caption; build = $os.BuildNumber; server = [string]$svc.Status
    smb2 = $srv.EnableSMB2Protocol; server_signing = $srv.RequireSecuritySignature
    client_signing = $cli.RequireSecuritySignature
    insecure_guest = $cli.EnableInsecureGuestLogons
    lockout = (& net.exe accounts | Select-String -Pattern 'Lockout threshold' | ForEach-Object { ($_ -split ':')[-1].Trim() })
})
""")
    state["preflight"] = info
    if info.get("server") != "Running":
        raise Stage("the SMB server service (LanmanServer) isn't running")
    if not reachable(ORACLE_HOST):
        raise Stage("nothing listens on 127.0.0.1:445")


def reachable(host, port=445, timeout=2.0):
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect((host, port))
        return True
    except OSError:
        return False


def firewall(state):
    before = ci.powershell("""
Out-Json @(Get-NetFirewallProfile | ForEach-Object {
    [pscustomobject]@{ name = $_.Name; enabled = [string]$_.Enabled;
                       inbound = [string]$_.DefaultInboundAction } })
""")
    state["firewall_profiles"] = before
    save_state(state)
    state["firewall_rules"] = list(RULES)
    save_state(state)
    ci.powershell("""
New-NetFirewallRule -Name $p.rules[0] -DisplayName 'VizGui CI: block inbound SMB (TCP)' `
    -Direction Inbound -Action Block -Protocol TCP -LocalPort 139,445 -Profile Any | Out-Null
New-NetFirewallRule -Name $p.rules[1] -DisplayName 'VizGui CI: block inbound SMB (UDP)' `
    -Direction Inbound -Action Block -Protocol UDP -LocalPort 137,138 -Profile Any | Out-Null
foreach ($prof in Get-NetFirewallProfile) {
    if ([string]$prof.Enabled -ne 'True') { Set-NetFirewallProfile -Name $prof.Name -Enabled True }
}
Out-Json $true
""", {"rules": list(RULES)})
    after = ci.powershell("""
$rules = @(Get-NetFirewallRule -Name $p.rules -ErrorAction SilentlyContinue |
           Where-Object { [string]$_.Enabled -eq 'True' -and [string]$_.Action -eq 'Block' })
$off = @(Get-NetFirewallProfile | Where-Object { [string]$_.Enabled -ne 'True' })
Out-Json ([pscustomobject]@{ rules = $rules.Count; profiles_off = $off.Count })
""", {"rules": list(RULES)})
    if after.get("rules") != 2 or after.get("profiles_off") != 0:
        raise Stage(f"the SMB block rule isn't in force ({after})")
    state["firewall"] = "inbound TCP 139/445 and UDP 137/138 blocked; Windows Firewall exempts loopback"


def _audit_setting(guid):
    code, out = run(["auditpol", "/get", f"/subcategory:{guid}", "/r"])
    if code != 0:
        raise Stage("auditpol couldn't read the audit policy")
    rows = [x for x in out.splitlines() if guid.lower() in x.lower()]
    return rows[0].split(",")[4].strip() if rows else ""


def _audit_set(guid, success, failure):
    code, _ = run(["auditpol", "/set", f"/subcategory:{guid}",
                   f"/success:{'enable' if success else 'disable'}",
                   f"/failure:{'enable' if failure else 'disable'}"])
    return code == 0


def auditing(state):
    import winreg
    state["audit"] = {name: _audit_setting(guid) for name, guid in AUDIT.items()}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, CMDLINE_KEY) as k:
            state["cmdline_audit"] = winreg.QueryValueEx(k, CMDLINE_VALUE)[0]
    except OSError:
        state["cmdline_audit"] = None
    save_state(state)
    ok = _audit_set(AUDIT["logon"], True, True) and _audit_set(AUDIT["process_creation"], True, False)
    with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, CMDLINE_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, CMDLINE_VALUE, 0, winreg.REG_DWORD, 1)
    if not ok:
        raise Stage("auditpol couldn't turn on logon and process-creation auditing")


def accounts(state):
    state["users"] = []
    for name, kind, key in ((USER, "ascii", "password"), (USER2, "unicode", "password2")):
        path = save_secret(key, new_password(kind))
        state["users"].append(name)
        save_state(state)
        ci.powershell("""
$secure = ConvertTo-SecureString (Read-Secret $p.password_file) -AsPlainText -Force
New-LocalUser -Name $p.name -Password $secure -PasswordNeverExpires -AccountNeverExpires `
    -UserMayNotChangePassword -Description 'VizGui CI (temporary)' | Out-Null
Out-Json $true
""", {"name": name, "password_file": path})
        state.setdefault("password_files", {})[name] = path


def shares(state):
    marker_text = "vizgui-ci-" + secrets.token_hex(6)
    state["marker_text"] = marker_text
    state["root"] = ROOT
    state["shares"] = []
    state["shares_planned"] = [SHARE, PRIVATE, *EXTRA]   # stop removes any it finds
    save_state(state)
    made = ci.powershell("""
$made = @()
$i = 0
foreach ($share in $p.shares) {
    $dir = Join-Path $p.root ('share' + $i); $i++
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    [IO.File]::WriteAllText((Join-Path $dir $p.marker), $p.marker_text)   # UTF-8, no BOM
    $users = @($share.users | ForEach-Object { $env:COMPUTERNAME + '\\' + $_ })
    try {
        New-SmbShare -Name $share.name -Path $dir -ReadAccess $users `
            -FolderEnumerationMode Unrestricted | Out-Null
        $made += $share.name
    } catch {
        if ($share.required) { throw }
    }
}
Out-Json @($made)
""", {"root": ROOT, "marker": MARKER, "marker_text": marker_text, "shares": [
        {"name": SHARE, "users": [USER, USER2], "required": True},
        {"name": PRIVATE, "users": [USER], "required": True},
        *({"name": n, "users": [USER, USER2], "required": False} for n in EXTRA)]})
    state["shares"] = made if isinstance(made, list) else [made]
    if SHARE not in state["shares"] or PRIVATE not in state["shares"]:
        raise Stage("New-SmbShare didn't create the test shares")
    state["extra_refused"] = [s for s in EXTRA if s not in state["shares"]]


def check(state):
    """The server works for an independent client, before VizGui touches it."""
    for user in (USER, USER2):
        for attempt in range(3):
            try:
                text = ci.oracle_connect(ORACLE_HOST, SHARE, user, state["password_files"][user])
                break
            except ci.PowerShellError:
                # Right after the first account's connection is removed,
                # Windows can still briefly refuse a second account on the
                # same server (one sign-in per server).
                if attempt == 2:
                    raise
                time.sleep(5)
        ci.disconnect(ORACLE_HOST, [SHARE])
        if (text or "").strip() != state["marker_text"]:
            raise Stage(f"New-SmbMapping as {user} didn't read the marker")
    state["checked"] = [USER, USER2]


def _candidates():
    """Names and addresses this runner answers to. The first run showed that
    127.0.0.2 and up don't work: port 445 answers, but Windows' SMB client
    won't connect ("network location cannot be reached" / "network path was
    not found"). So: 127.0.0.1, localhost, the computer's name, its own IPv4
    addresses and ::1, each a different server name to Windows."""
    names = [ORACLE_HOST, "localhost"]
    host = os.environ.get("COMPUTERNAME", "")
    if host:
        names.append(host.lower())
        try:
            for info in socket.getaddrinfo(host, 445, socket.AF_INET):
                addr = info[4][0]
                if not addr.startswith(("127.", "169.254.")) and addr not in names:
                    names.append(addr)
        except OSError:
            pass
    names.append("::1")
    return names


def _unc_host(name):
    return name.replace(":", "-") + ".ipv6-literal.net" if ":" in name else name


def _wait_disconnected(name, limit=30):
    end = time.time() + limit
    while time.time() < end:
        if not (ci.smb_state(_unc_host(name)).get("connections") or []):
            return True
        time.sleep(2)
    return False


def addresses(state):
    """Which of this runner's names sign in (checked with New-SmbMapping,
    not VizGui), and whether Windows treats two of them as separate servers
    (one account signed in on the first, the other on the second, at the
    same time: each must keep its own sign-in, no 1219). The live tests rely
    on that; if it fails, that's an environment limitation."""
    tried, usable = {}, []
    for name in _candidates():
        if not reachable(name):
            tried[name] = "port 445 not reachable"
            continue
        try:
            text = ci.oracle_connect(_unc_host(name), SHARE, USER, state["password_files"][USER])
            tried[name] = "ok" if (text or "").strip() == state["marker_text"] else "wrong marker"
        except ci.PowerShellError as e:
            tried[name] = str(e).splitlines()[0][:160]
        finally:
            ci.disconnect(_unc_host(name), [SHARE])
        if tried[name] == "ok" and _wait_disconnected(name):
            usable.append(name)
    state["names_tried"] = tried
    state["names"] = usable
    save_state(state)
    if len(usable) < 2:
        raise Stage(f"fewer than two of the runner's own names sign in: {tried}")
    a, b = usable[0], usable[1]
    try:
        ci.oracle_connect(_unc_host(a), SHARE, USER2, state["password_files"][USER2])
        ci.oracle_connect(_unc_host(b), SHARE, USER, state["password_files"][USER])
        seen = {h: [c.get("credential") for c in
                    ci.smb_state(_unc_host(h)).get("connections") or []] for h in (a, b)}
    except ci.PowerShellError as e:
        raise Stage(f"Windows doesn't treat {a} and {b} as separate servers (checked with "
                    f"New-SmbMapping, not VizGui): {str(e).splitlines()[0]}") from None
    finally:
        for h in (a, b):
            ci.disconnect(_unc_host(h), [SHARE])
    as_user = lambda creds, user: any((c or "").lower().split("\\")[-1] == user.lower()  # noqa: E731
                                      for c in creds)
    if not (as_user(seen[a], USER2) and as_user(seen[b], USER)):
        raise Stage(f"the two names didn't keep separate sign-ins: {seen}")
    state["independence"] = seen
    for h in (a, b):
        _wait_disconnected(h)


STAGES = [("preflight", preflight), ("firewall", firewall), ("auditing", auditing),
          ("accounts", accounts), ("shares", shares), ("check", check),
          ("addresses", addresses)]


def start():
    os.makedirs(STATE_DIR, exist_ok=True)
    state = {"started": time.time()}
    save_state(state)
    stage = "?"
    try:
        for stage, step in STAGES:
            state["stage"] = stage
            save_state(state)
            log(f"== {stage}")
            step(state)
            save_state(state)
    except Exception as e:                           # noqa: BLE001 - recorded, then cleaned up
        reason = ci.scrub(f"{type(e).__name__}: {e}")[:400]
        print(f"::warning::Environment limitation: the disposable SMB server couldn't be set up "
              f"(stage: {stage}): {reason}", flush=True)
        ci.observe("live: setup", status="unavailable", stage=stage, reason=reason)
        stop()
        return 1
    write_env(
        VIZGUI_SMB_NAMES=",".join(state["names"]),
        VIZGUI_SMB_ORACLE_HOST=ORACLE_HOST,
        VIZGUI_SMB_USER=USER, VIZGUI_SMB_USER2=USER2,
        VIZGUI_SMB_PASSWORD_FILE=state["password_files"][USER],
        VIZGUI_SMB_PASSWORD2_FILE=state["password_files"][USER2],
        VIZGUI_SMB_SECRETS=SECRETS,
        VIZGUI_SMB_SHARE=SHARE,
        VIZGUI_SMB_PRIVATE_SHARE=PRIVATE,
        VIZGUI_SMB_EXTRA_SHARES="|".join(s for s in state["shares"] if s not in (SHARE, PRIVATE)),
        VIZGUI_SMB_MARKER=MARKER, VIZGUI_SMB_MARKER_TEXT=state["marker_text"])
    ci.observe("live: setup", status="ok", windows=state["preflight"],
               firewall=state["firewall"], names=state["names_tried"],
               independence=state["independence"],
               shares=state["shares"], extra_refused=state["extra_refused"],
               audit_before=state["audit"])
    return 0


# ---- stop -------------------------------------------------------------------

def stop():
    """Undo what state.json says start did. Each step runs on its own."""
    state = load_state()
    if not state:
        log("nothing to stop")
        return 0
    problems = []

    def step(name, fn):
        try:
            fn()
        except Exception as e:                       # noqa: BLE001 - keep cleaning up
            problems.append(name)
            log(f"cleanup: {name} failed: {type(e).__name__}: {e}")

    all_shares = list(dict.fromkeys((state.get("shares") or []) + (state.get("shares_planned") or [])))
    hosts = [_unc_host(n) for n in dict.fromkeys(
        [ORACLE_HOST, *(state.get("names_tried") or {}), *(state.get("names") or [])])]
    if all_shares:
        for host in hosts:
            step(f"disconnect {host}", lambda h=host: ci.disconnect(h, all_shares))
    users = list(state.get("users") or [])
    if users:
        step("server sessions", lambda: ci.powershell("""
Get-SmbSession -ErrorAction SilentlyContinue |
    Where-Object { $p.users -contains ($_.ClientUserName -split '\\\\')[-1] } |
    ForEach-Object { Close-SmbSession -SessionId $_.SessionId -Force -ErrorAction SilentlyContinue }
Out-Json $true
""", {"users": users}))
    if all_shares:
        step("shares", lambda: ci.powershell("""
foreach ($name in $p.shares) { Remove-SmbShare -Name $name -Force -ErrorAction SilentlyContinue }
Out-Json $true
""", {"shares": all_shares}))
    if state.get("root"):
        step("folders", lambda: ci.powershell("""
if (Test-Path -LiteralPath $p.root) { Remove-Item -LiteralPath $p.root -Recurse -Force }
Out-Json $true
""", {"root": state["root"]}))
    if users:
        step("accounts", lambda: ci.powershell("""
foreach ($name in $p.users) { Remove-LocalUser -Name $name -ErrorAction SilentlyContinue }
Out-Json $true
""", {"users": users}))
    if state.get("firewall_rules"):
        step("firewall rule", lambda: ci.powershell("""
Remove-NetFirewallRule -Name $p.rules -ErrorAction SilentlyContinue
Out-Json $true
""", {"rules": state["firewall_rules"]}))
    for prof in state.get("firewall_profiles") or []:
        if prof.get("enabled") != "True":
            step(f"firewall profile {prof.get('name')}", lambda n=prof.get("name"): ci.powershell("""
Set-NetFirewallProfile -Name $p.name -Enabled $p.enabled
Out-Json $true
""", {"name": n, "enabled": "False"}))
    for name, before in (state.get("audit") or {}).items():
        def restore_audit(guid=AUDIT[name], before=(before or "").lower()):
            if not _audit_set(guid, "success" in before, "failure" in before):
                raise RuntimeError("auditpol refused")
        step(f"audit {name}", restore_audit)
    if "cmdline_audit" in state:
        def restore_cmdline():
            import winreg
            with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, CMDLINE_KEY, 0,
                                    winreg.KEY_SET_VALUE) as k:
                if state["cmdline_audit"] is None:
                    try:
                        winreg.DeleteValue(k, CMDLINE_VALUE)
                    except FileNotFoundError:
                        pass
                else:
                    winreg.SetValueEx(k, CMDLINE_VALUE, 0, winreg.REG_DWORD,
                                      int(state["cmdline_audit"]))
        step("command-line auditing", restore_cmdline)
    # The secrets folder stays until the runner is discarded: the summary
    # step uses it to scrub the passwords from everything it prints.
    log("cleanup: done" + (f" with problems: {', '.join(problems)}" if problems else ""))
    return 1 if problems else 0


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in ("start", "stop"):
        sys.exit(__doc__)
    sys.exit(start() if sys.argv[1] == "start" else stop())
