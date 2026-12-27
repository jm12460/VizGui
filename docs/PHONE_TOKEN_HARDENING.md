# Phone remote: token and pairing hardening proposal

Status: **design only, not implemented** (revision 2, 2026-12-12: automatic
PIN rotation withdrawn, legacy-token restriction deferred until its migration
is designed). These changes apply to the current plain-HTTP remote and to any
future HTTPS remote; browser-trusted HTTPS (plan §5, option A) stays the next
transport to build. Each section separates what the code does today (checked
against `main` at `b015fd2`) from what is proposed.

## 1. What a phone token can do today (confirmed in code)

| Capability | Endpoint | Notes |
|---|---|---|
| Read status, now playing, history, server identity | `GET /api/status`, `/api/history`, `/api/server`, `/api/sessions` | Server name, id and instance id |
| Browse and search every source | `GET /api/browse`, `/api/search`, `/api/library`, `/api/library/show`, `/api/art` | Every folder and file name in every source; can trigger an SMB mount |
| Scan the LAN for Cast devices | `GET /api/scan` | A side effect on a GET |
| Start, stop and seek playback; pick audio and subtitles | `POST /api/cmd` (`cast`, `transport`, `jump`, `audio`, `sub`, `autonext`) | Casting is limited to video files inside configured sources |
| TV remote keys, including power | `POST /api/cmd` `key` | |
| Switch target; add a Cast target | `POST /api/cmd` `target`, `addcast` | Only a device found by the server's own recent scan |
| Clear or forget watch history | `POST /api/cmd` `clear`, `forget` | |
| Download media | `POST /api/media` → `/media/<ticket>` | MP4, M4V and MOV inside sources. The ticket is valid 6 h and works **without** the token |

A phone token **cannot**:

- reach `/api/admin` or `/api/secure/pair` (both refused on the plain port);
- use `source_*` commands (refused);
- read or change configuration, SMB credentials, targets beyond the above,
  pairing or the admin code.

Recommendation: **no role system now.** Two capabilities stand out, media
download and TV power. Splitting them would need UI, migration and per-device
state for a risk that HTTPS (once available) mostly addresses. Revisit if
users ask for a "view-only" or "guest" phone. Two cheap improvements are
proposed in §6: media tickets, and moving `/api/scan` off GET.

## 2. Token lifetime (A5)

**Today:**

- Per-device tokens (since v0.6.0) never expire.
- `last_seen` is kept in memory only.
- Removal (Setup → Phone → paired devices) takes effect immediately.

**Proposal:**

- **Inactivity expiry: 180 days** since the token was last used
  successfully (provisional policy). It is long enough that nobody who uses
  the remote weekly ever notices, and it bounds the life of tokens on lost
  or replaced phones.
- **Absolute lifetime:** recommend **none for now**, with the option kept.
  Under plaintext HTTP, a stolen token is replayable from day one, so an
  absolute limit of a year adds little. Once HTTPS exists, revisit: one year,
  with silent re-pairing impossible in a browser, means one re-pair a year
  per phone, a real usability cost. *Decision for you.*
- **What counts as use:** only a request whose token is accepted. Failed
  authentication, unauthenticated paths (`/`, `/media/<ticket>`) and requests
  refused by Host or Origin checks never update it.
- **Storing last-used without excessive writes:**
  - Keep `last_used` in memory on every accepted request, as `_last_seen`
    does now.
  - Persist it in the device record at most **once per device per 24 h**,
    and at clean shutdown, through the existing `devices.locked()` +
    `save_config` path.
  - With 50 devices at most, that's ≤ 50 small writes a day.
  - The daily granularity means expiry may be up to a day late, which is
    acceptable.
- **Clock handling:**
  - Wall-clock time (`time.time()`) is stored, because monotonic clocks reset
    at boot.
  - `last_used` never moves backwards: a clock set back doesn't extend a
    token, and a jump forward can expire tokens early, which fails closed.
  - A record with missing, non-numeric or future (more than 1 day ahead)
    timestamps counts as expired on upgraded configs, with the migration
    exception below.
  - A restart never revives an expired token: expiry is checked in
    `devices.authorized()`, and expired records are removed on the next save.
- **Migration:**
  - On first start after the upgrade, every existing device without
    `last_used` gets `last_used = now` (one save).
  - Nobody is logged out by the upgrade itself. Tokens expire 180 days after
    their last use from then on.
  - The paired-devices list shows "last used" (persisted) instead of "this
    run only".

## 3. The shared legacy token (A6)

**Origin (from git history):**

- Before v0.6.0, every phone received the one shared `web.token`, delivered
  in the QR as `#t=…`.
- v0.6.0 (`9716837`) introduced per-device tokens. The shared token kept
  working for compatibility.

**Current dependants (confirmed in code):**

1. **The desktop app on the server machine.** `ServerClient()` defaults to
   `web.token` from the shared config. It talks to `127.0.0.1`.
2. **A desktop managing the server from another computer, after it presses
   New PIN & QR.** `New PIN & QR` removes every device, including that
   desktop's own per-device token, and the desktop switches to the new shared
   token (`ui/dialogs.py: self.server.client.token = result["token"]`).
   `pairing_get`/`pairing_new` return the shared token to admin clients for
   this reason. This traffic uses the pinned TLS port from a LAN address.
3. **Phones paired before v0.6.0.** They still hold the shared token in
   `localStorage`, and `remote.html` still accepts `#t=` in the URL.

So **"restrict it to loopback" would break dependant 2.** The restriction
must come with a fix for that path, and **nothing restricts the shared token
until that migration is designed, approved and shipped.** Until then remote
admin desktops keep working exactly as today.

**Proposal (Steps 2–3 wait for Step 1):**

- **Step 1, prerequisite, to be designed:** `pairing_new` issues the calling
  admin desktop a fresh per-device desktop token in the same save, instead
  of handing it the shared token. The desktop then never needs the shared
  token remotely. Open questions for the design:
  - how the admin request identifies its desktop's device record over the
    pinned link (the record New PIN & QR is about to remove);
  - what other admin desktops see after New PIN & QR (today they lose their
    per-device tokens too);
  - how a desktop running an older VizGui behaves against a server that no
    longer returns the shared token (it must get a clear "update this
    desktop" error, not a silent failure).
- **Step 2:** accept the shared token **only on connections accepted by the
  plain listener whose peer address is loopback** (`127.0.0.1` or `::1`), as
  determined by the socket, never by headers. Requests that arrive through a
  reverse proxy on the same host are not loopback for this purpose: proxy
  support (see the plan, §5) uses a separate listener on which the shared
  token is never accepted.
- **Step 3:**
  - Stop accepting `#t=` in `remote.html`.
  - Show a one-time notice in Setup → Phone: "Phones paired before v0.6.0
    must pair again".
  - List "legacy shared-token phone seen" as a pseudo-device while any
    request still uses it from the LAN (counted in memory), so users can tell
    whether anything depends on it before they upgrade.
- **Local privilege escalation check:**
  - The loopback restriction narrows where the token works; it grants
    nothing new.
  - Another local user on the server machine could reach `127.0.0.1`, but
    still needs the token, which lives in the 0600 config.
  - A Flatpak or containerised server has its own loopback, which is still
    the same host. Document it.
- **What users do:**
  - Re-pair pre-0.6.0 phones once (scan the QR).
  - Nothing for desktops after Step 1.
- **Tests:**
  - The shared token from a non-loopback peer gets 401.
  - From loopback it gets 200.
  - On the TLS port from a LAN peer it gets 401 after Step 1.
  - An `X-Forwarded-For: 127.0.0.1` header from a LAN peer gets 401.
  - The `#t=` fragment is ignored.

## 4. Pairing attempt limiting (A7)

**Today:**

- One global `AttemptLimiter` covers phone PINs (and one for the admin code).
  It allows 5 free failures, then waits 1 min, doubling up to 1 h.
- One LAN host can therefore keep legitimate pairing waiting for up to an
  hour at a time.
- PINs are 6 digits, single-use, and rotated after each successful pairing.

**Proposal (layered; revised):**

1. **Per-client limiter**, keyed by the socket peer address: IPv4 /32, IPv6
   /64, the prefix a single host or SLAAC privacy addressing controls. Same
   curve as today, capped at 15 min. Proxy headers are never used (see §5).
2. **No automatic PIN rotation on failures** (withdrawn from revision 1).
   Rotating after N failures server-wide lets anyone on the LAN invalidate,
   at will, the PIN and QR the user is about to type or scan, over and over:
   a pairing denial of service that costs the attacker nothing. The PIN
   still rotates after each successful pairing and on New PIN & QR, both of
   which the user controls.
3. **Pairing window.** PIN attempts are accepted only while pairing is open:
   - for 10 minutes after the user opens Setup → Phone Remote or the QR on
     the desktop, extended while that dialog stays open;
   - on a headless server, for 10 minutes after start when it prints the
     PIN, and whenever an admin desktop opens the server's pairing dialog.
   Outside the window a PIN attempt gets "Pairing isn't open on the
   computer" and is **not** counted, so there's nothing to exhaust and
   nothing to guess most of the time.
4. **Server-wide budget per window**, instead of a global lockout: at most
   50 failed PINs per window across all clients. Beyond that, typed-PIN
   pairing closes for the rest of the window, and the desktop dialog says
   "Many wrong PINs from N addresses. Pairing is paused." with **Open again
   (new PIN)**. The rotation happens only when the user asks for it. An
   attacker's chance per window is at most 50 in 10⁶.
5. **Later, optional: a QR secret separate from the PIN.** The QR carries a
   high-entropy pairing secret (`#k=`, 128 bits) besides the PIN. It can't be
   guessed, so it isn't subject to the budget, and a guessing flood can't
   block QR pairing. Typed PINs and old `#p=` links keep working.
   `remote.html` is served by the server, so no phone-side update is needed.
6. Keep existing protections: single-use PINs, generation counters that
   cancel in-flight pairings, and constant-time comparison.

What this changes:

| Attacker | Effect |
|---|---|
| One address, any time | Delays only itself (per-client limiter) |
| Many addresses, outside a pairing window | Nothing to attack; attempts are refused without counting |
| Many addresses, during a window | Can pause typed-PIN pairing for that window. The pause is visible on the desktop, the user reopens with a new PIN, and QR pairing (with 5) is unaffected. Today the same attacker can block pairing for up to an hour at a time |

**IP limiting is not identity:** NAT and shared Wi-Fi put several honest
phones behind one address. The per-client cap is mild for that reason.

**Compatibility:** the pairing window changes behaviour for anyone who pairs
from a phone without opening the desktop dialog (for example, a PIN noted
down earlier, or a headless server long after start). That is a decision for
you (§8). A config switch `web.pairing_window: false` could keep today's
always-open behaviour.

The admin code (8 digits, never sent over the network; SPAKE2) keeps its
own limiter, with the same per-client and global structure.

## 5. HTTP / HTTPS credential separation (for a future HTTPS remote)

- Each device record gets `transport: "http" | "https"`, set at issue time
  from **the listener that accepted the pairing connection**, never from a
  header. Existing records count as `"http"`.
- The plain listener accepts only `"http"` tokens. The HTTPS listener accepts
  only `"https"` tokens: a token that ever crossed plaintext never gains
  HTTPS trust.
- Moving to HTTPS is a fresh pairing on the HTTPS origin. An "HTTP-paired
  phones" group with "Remove all" lets the user finish the migration.
  `localStorage` is per origin, so nothing carries over automatically.
- **Behind a reverse proxy:**
  - VizGui opens a separate listener bound to loopback (or a configured
    address) for the proxy, and treats it as HTTPS-terminated **only because
    the user configured that listener**, not because of
    `X-Forwarded-Proto`.
  - The public LAN plain listener can then be disabled so the proxy can't be
    bypassed.
  - `X-Forwarded-For` is read only on the proxy listener, taking the
    right-most address the proxy appended, and only for rate limiting and
    display, never for authorization.
  - Host and Origin checks use the configured public hostname.
- Server-side authorization and revocation stay as they are: device removal,
  New PIN & QR, and generation counters.

## 6. Browser credential storage

**Today:** the bearer token sits in `localStorage` and travels in the
`X-Viz-Token` header. Any script running on the origin can read it.

**Cookies for HTTPS sessions**, evaluated:

| Concern | Assessment |
|---|---|
| Script access | `HttpOnly` cookie: no script can read it. This is the main gain, if an XSS ever lands in `remote.html` |
| Attributes | `__Host-viz` with `Secure; HttpOnly; Path=/; SameSite=Strict`. `__Host-` forbids `Domain`, pinning it to the exact host |
| **Port sharing** | Cookies are not isolated by port. Another HTTPS service on the same host (e.g. a NAS UI at `https://<ip>:443`) receives the cookie. `SameSite` doesn't help: same host means same site. This is the biggest caveat for VizGui's usual IP-address deployment |
| CSRF | Cookies are ambient, so every state-changing request must keep today's defences: JSON `Content-Type` and an exact `Origin` match. **GET endpoints with side effects** (`/api/scan`, `/api/library?refresh=1`) must also check `Sec-Fetch-Site: same-origin` or move to POST |
| Session fixation | A new cookie is issued at pairing, and the old value is never accepted for a new device |
| Logout and revocation | "Forget this phone" in the page clears the cookie server-side (`Max-Age=0`) and removes the device. Removal in Setup works as it does now |
| Media | `<video src>` sends the cookie, so media tickets in URLs can go. That removes the 6-hour unauthenticated capability |
| Storage limits | Safari ITP caps *script-set* cookies and storage, not server-set `HttpOnly` cookies from first-party responses. Verify on iOS that the cookie survives 7+ days without a visit |
| Reverse proxy | The proxy must pass `Set-Cookie` and `Cookie` unchanged. `__Host-` requires the browser-facing scheme to be HTTPS, which holds behind a TLS proxy |

**Recommendation:** use cookies for the HTTPS remote, and keep the header
token for the plain-HTTP remote, where `Secure` cookies can't exist. Because
of the port-sharing caveat, also keep an exact Origin check on every
cookie-authenticated request.

**Independent of transport, cheap:**

- Shorten media tickets from 6 h to the length of the playback request plus
  a margin. (Revoking them when the device is removed: done 2026-12-27.)
- Move `/api/scan` to POST.
- Add a strict CSP to `remote.html`. Its inline script needs a hash or a move
  to a static file.

## 7. Suggested order

1. **Stage T1, no user-visible change:**
   - persist `last_used` with daily writes;
   - add the per-client pairing limiter;
   - tie media tickets to device removal;
   - move `/api/scan` to POST.
2. **Stage T2:** inactivity expiry (180 days), with the upgrade grace
   described above.
3. **Stage T2b (user-visible):** the pairing window and the per-window
   budget; later the separate QR secret.
4. **Stage T3, design first:** write up the legacy-token migration (§3
   Step 1 and its open questions) for approval. Only after it ships: the
   shared token on loopback only, then remove `#t=`. Remote admin desktops
   keep the shared token until then.
5. **Stage T4** (with HTTPS, option A): transport-tagged tokens, cookie sessions on
   HTTPS, and the proxy listener.

## 8. Decisions for you

1. An absolute token lifetime: none now (recommended), or 1 year.
2. Retiring the shared token: approve designing Step 1 first; Steps 2–3
   follow only once it ships. Note they un-pair pre-v0.6.0 phones.
3. Pairing limits: the per-client limiter, the pairing window (on by default,
   or behind `web.pairing_window`), and the per-window budget of 50. No
   automatic rotation.
4. Cookies for the HTTPS remote despite the port-sharing caveat. The
   alternative is header tokens everywhere.
5. Leave capability splitting (download and power) out for now.
