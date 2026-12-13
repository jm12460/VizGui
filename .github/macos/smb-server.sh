#!/bin/bash
# Disposable SMB server for the macOS native workflow: macOS's own file
# sharing (smbd), on the GitHub-hosted runner itself, with a throwaway
# account. Never run this on a real Mac: it creates a user, turns on file
# sharing, changes its settings and loads a firewall rule.
#
#   smb-server.sh start   firewall rule, account, shares, smbd; then a
#                         mount_smbfs check; then the details for the tests
#   smb-server.sh stop    unmount, unshare, stop smbd, delete the account,
#                         remove the firewall rule
#
# "start" always records one "live: setup" observation: status=ok, or
# status=unavailable with the stage that failed. Unavailable means macOS file
# sharing couldn't be set up on this runner, an environment limitation: the
# workflow then doesn't run VizGui's live tests, and its summary says so. On
# any failure, start cleans up after itself and exits non-zero.
#
# Why macOS file sharing rather than Samba from Homebrew: Homebrew's smbd is
# renamed (samba-dot-org-smbd) because it clashes with Apple's, and another
# project's CI found it gave files the macOS client created mode 000. Apple's
# smbd is what Mac users share from, and needs nothing downloaded.
#
# The account is new for each run with a random password, because file
# sharing logs in with an NT hash, which macOS keeps only for accounts
# allowed SMB logins and only from their next password change (and the
# runner's own password isn't known). The password is masked in the log,
# kept in a file only the runner user can read, and never put in
# $GITHUB_ENV, the observations or the summary. It does appear in the
# command lines of sysadminctl, dscl and mount_smbfs on the runner.
#
# The SMB ports accept connections from this machine only: a pf rule drops
# them on every interface but lo0 (traffic to the runner's own address goes
# over lo0). Guest access isn't set up: how to enable it on macOS 15/26 isn't
# verified.
set -euo pipefail

[[ "${GITHUB_ACTIONS:-}" == "true" && "$(uname)" == "Darwin" && -n "${RUNNER_TEMP:-}" ]] || {
	echo "only for GitHub-hosted macOS runners" >&2; exit 2; }

ACCOUNT=vizsmbci
ROOT=/Users/Shared/vizgui-smb-ci        # file sharing may refuse /var/folders
SHARE=vizgui-media
EXTRA=("VizGui Media CI" "Видео CI")    # a space; non-ASCII letters
MARKER=vizgui-marker.txt
ANCHOR=com.apple/vizgui-ci             # evaluated by macOS's default pf.conf
STATE=$RUNNER_TEMP/vizgui-smb
PASSWORD_FILE=$STATE/password
REPORT=${VIZGUI_NATIVE_REPORT:-/dev/null}

note() {	# note CHECK KEY=VALUE... -> one JSON line in the observations file
	python3 - "$@" >>"$REPORT" <<'PY'
import json, platform, sys
check, *pairs = sys.argv[1:]
print(json.dumps({"check": check, "os": platform.mac_ver()[0], "arch": platform.machine(),
                  **dict(p.split("=", 1) for p in pairs)}))
PY
}

stage() { printf '%s\n' "$1" >"$STATE/stage"; echo "== $1"; }

listening() { nc -z -G 2 127.0.0.1 445 2>/dev/null; }

start() {
	stage "preflight"
	if listening; then echo "something already listens on 445" >&2; return 1; fi

	stage "firewall (pf rule limiting SMB to this machine)"
	local token
	token=$(sudo pfctl -E 2>&1 | awk '/^Token/ {print $3}')
	[[ -n "$token" ]]
	printf '%s\n' "$token" >"$STATE/pf-token"
	# Rules in com.apple/* only apply if the main ruleset has macOS's
	# anchor line; load the stock /etc/pf.conf if it isn't loaded.
	# (Output captured first: grep -q exiting early under pipefail could
	# fail the pipeline.)
	local rules
	rules=$(sudo pfctl -sr 2>/dev/null || true)
	if ! grep -qF 'anchor "com.apple/*"' <<<"$rules"; then
		sudo pfctl -q -f /etc/pf.conf
		rules=$(sudo pfctl -sr 2>/dev/null)
		grep -qF 'anchor "com.apple/*"' <<<"$rules"
	fi
	printf '%s\n' 'block drop in quick on ! lo0 proto { tcp udp } from any to any port { 137 138 139 445 }' |
		sudo pfctl -q -a "$ANCHOR" -f -
	rules=$(sudo pfctl -a "$ANCHOR" -sr 2>/dev/null)
	grep -q 'port' <<<"$rules"

	stage "account (sysadminctl, pwpolicy SMB-NT, dscl)"
	local password
	password="Vz$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
	echo "::add-mask::$password"
	( umask 077; printf '%s\n' "$password" >"$PASSWORD_FILE" )
	sudo sysadminctl -addUser "$ACCOUNT" -fullName "VizGui CI SMB test" -password "$password" \
		>/dev/null 2>&1
	id "$ACCOUNT" >/dev/null
	sudo pwpolicy -u "$ACCOUNT" -sethashtypes SMB-NT on >/dev/null 2>&1
	sudo dscl . -passwd "/Users/$ACCOUNT" "$password" >/dev/null   # now with the NT hash

	stage "share folders"
	mkdir -p "$ROOT"
	local marker_text="vizgui-ci-$(date +%s)" name
	for name in "$SHARE" "${EXTRA[@]}"; do
		mkdir -p "$ROOT/$name"
		printf '%s\n' "$marker_text" >"$ROOT/$name/$MARKER"
		chmod 755 "$ROOT/$name"; chmod 644 "$ROOT/$name/$MARKER"
	done

	stage "file sharing (com.apple.smbd)"
	sudo defaults write /Library/Preferences/SystemConfiguration/com.apple.smb.server \
		EnabledServices -array disk
	sudo launchctl enable system/com.apple.smbd
	sudo launchctl bootstrap system /System/Library/LaunchDaemons/com.apple.smbd.plist \
		2>/dev/null || sudo launchctl kickstart -k system/com.apple.smbd

	stage "sharing -a"
	sudo sharing -a "$ROOT/$SHARE" -S "$SHARE" -n "$SHARE"
	local extras=""
	for name in "${EXTRA[@]}"; do
		if sudo sharing -a "$ROOT/$name" -S "$name" -n "$name"; then
			extras+="${extras:+|}$name"
		else
			note "live: setup" "share_refused=$name"
		fi
	done
	sharing -l || true

	stage "smbd listening on 445"
	local i
	for i in $(seq 60); do listening && break; sleep 1; done
	listening

	# Is the server itself usable? mount_smbfs, independent of VizGui and
	# NetFS, so a failure here is the setup's, not VizGui's.
	stage "mount_smbfs check (independent of VizGui)"
	local probe ok=no
	probe=$(mktemp -d "$STATE/probe.XXXX")
	if mount_smbfs -N "//$ACCOUNT:$password@127.0.0.1/$SHARE" "$probe" 2>/dev/null; then
		[[ -f "$probe/$MARKER" ]] && ok=yes
		umount "$probe" || diskutil unmount force "$probe" >/dev/null || true
	fi
	rmdir "$probe" 2>/dev/null || true
	[[ $ok == yes ]]

	stage "done"
	local ip hosts
	ip=$(ipconfig getifaddr en0 2>/dev/null || true)
	hosts="${ip:+$ip,}127.0.0.1"
	{
		echo "VIZGUI_SMB_HOSTS=$hosts"
		echo "VIZGUI_SMB_USER=$ACCOUNT"
		echo "VIZGUI_SMB_PASSWORD_FILE=$PASSWORD_FILE"
		echo "VIZGUI_SMB_SHARE=$SHARE"
		echo "VIZGUI_SMB_EXTRA_SHARES=$extras"
		echo "VIZGUI_SMB_MARKER=$MARKER"
		echo "VIZGUI_SMB_MARKER_TEXT=$marker_text"
	} >>"$GITHUB_ENV"
	note "live: setup" status=ok "hosts=$hosts" "extra_shares=${extras:-none}" \
		firewall="pf anchor $ANCHOR: SMB ports dropped except on lo0"
}

stop() {
	set +e
	mount | awk -v a="$ACCOUNT@" 'index($1, a) { sub(/ \(.*/, ""); sub(/^[^ ]+ on /, ""); print }' |
		while IFS= read -r path; do umount "$path" || diskutil unmount force "$path"; done
	local name
	for name in "$SHARE" "${EXTRA[@]}"; do sudo sharing -r "$name" >/dev/null 2>&1; done
	sudo launchctl bootout system/com.apple.smbd >/dev/null 2>&1
	sudo launchctl disable system/com.apple.smbd >/dev/null 2>&1
	id "$ACCOUNT" >/dev/null 2>&1 && sudo sysadminctl -deleteUser "$ACCOUNT" >/dev/null 2>&1
	sudo rm -rf "$ROOT"
	sudo pfctl -q -a "$ANCHOR" -F all 2>/dev/null
	[[ -f "$STATE/pf-token" ]] && sudo pfctl -q -X "$(cat "$STATE/pf-token")" 2>/dev/null
	rm -f "$STATE/pf-token"
	# The password file stays: the summary step scrubs the password from what
	# it writes. The account is gone, and the runner is deleted after the job.
	return 0
}

case "${1:-}" in
	start)
		mkdir -p "$STATE"
		set +e
		( set -e; start )
		rc=$?
		set -e
		if (( rc != 0 )); then
			failed=$(cat "$STATE/stage" 2>/dev/null || echo unknown)
			echo "::warning::Disposable SMB server unavailable on this runner (stage: $failed). Environment limitation, not a VizGui result."
			note "live: setup" status=unavailable "stage=$failed" "exit=$rc"
			stop
			exit "$rc"
		fi ;;
	stop) stop ;;
	*) echo "usage: $0 start|stop" >&2; exit 2 ;;
esac
