# Desktop pairing PAKE: replace, retain, or escalate?

Date: 2026-12-11 · Scope: `vizgui/securelink.py` at main `3a4dd20` ·
Prototypes and measurements were kept outside the repository.

## Decision

**Retain the current implementation, with the limitations below documented.**
No maintained Python PAKE library we found improves on it. The only
meaningful upgrade is an RFC 9382 edwards25519 suite built on libsodium
(PyNaCl). It is prototyped and passes
every property test, but it is still custom protocol code. Ship it only if a
trigger listed under "Revisit when" occurs, and get a specialist
cryptographic review first.

**What this review is not.** "No vulnerability found" means none was found
by this review and the earlier independent reviews: tests against the known
attack classes listed here, and reading the code against RFC 9382. It is
not a proof that the protocol is secure. The construction has had no formal
analysis and no review by a specialist cryptographer. The published SPAKE2
proofs (Abdalla–Pointcheval 2005, cited by RFC 9382) analyse the core
exchange; neither they nor this review establish the security of VizGui's
transcript, key schedule and certificate binding as a whole (§2).

| Classification | Finding |
|---|---|
| Vulnerability, VizGui | None found (which is not a proof of security; see above). |
| Risk (not demonstrated) | Big-integer timing: mitigated by blinding and attempt limits. Global lockout can be held by an attacker. Restart resets the attempt counter. |
| Deviation / design preference | MODP-2048 group (not a registered suite); HMAC instead of HKDF for confirmation keys; no memory-hard hash; server confirms first. |

## 1. Architecture and threat model

- **Phones:** pair over plain HTTP with the 6-digit PIN. Each gets its own
  token (stored hashed). The PIN rotates on every successful pairing, saved
  atomically with the new device.
- **Desktops:** pair over the TLS port (web port + 1) with the phone PIN
  (playback token) or the 8-digit admin code (admin token). The admin code
  is shown only on the server machine.
  - SPAKE2 proves both sides know the code *and* see the same certificate.
  - The client then pins that certificate's SHA-256 fingerprint.
- **After pairing:** every request is a bearer token over pinned TLS. It
  never follows a redirect (fixed in `3a4dd20`). The PAKE is not involved
  after pairing.
- **Revocation:**
  - Forget one device: removes its hashed token.
  - New PIN & QR: revokes all devices.
  - New admin code: revokes the admin token.
  - A per-kind generation counter makes in-flight exchanges fail once a
    code changes.
- **Attackers considered:**
  - LAN attackers, passive or active.
  - An impostor answering at the server's address.
  - Hostile web pages (host and content-type checks).
  - Online guessers.
- **Out of scope:**
  - A compromised server or client machine. The server stores the codes in
    its config, and SPAKE2 is not augmented.

Known limitation outside the PAKE: a phone sends its PIN in clear text. An
active LAN attacker present during a phone pairing can race it. Browsers
can't pin a self-signed certificate, so this is a deliberate trade-off.

## 2. Current implementation against RFC 9382

| RFC 9382 | VizGui v1 | Implication |
|---|---|---|
| Registered suites are elliptic-curve only; generic prime-order groups are allowed (§3.2) | RFC 3526 MODP-2048, quadratic-residue subgroup of prime order q | Sound (GDH assumed hard). Slower: about 147 ms per exchange. |
| M, N fixed, with unknown discrete log | SHA-512 expansion of a protocol-labelled seed, squared into the subgroup; verified distinct, ≠1, in subgroup | Matches the intent. |
| w = MHF(pw) mod p, "SHOULD be an MHF" | SHA-512 expansion, 64 extra bits, mod q; no MHF | Deviation. Only online guessing is possible, and the server stores the code, so an MHF would add nothing here. |
| Peer elements MUST be checked for group membership | Range 1 < v < p−1 and v^q = 1, on both sides | Compliant. No cofactor step is needed because of the subgroup check. |
| TT = A, B, pA, pB, K, w with 8-byte LE lengths | Protocol label, kind, server fingerprint, T, S, K, w, same framing | Equivalent: the identity slots hold suite+kind and the certificate fingerprint. The client is anonymous by design. |
| Ke‖Ka = H(TT); KcA‖KcB = **HKDF**(Ka, nil, "ConfirmationKeys"‖AAD) | KcA‖KcB = **HMAC**(Ka, "ConfirmationKeys") | Deviation. Equivalent strength (Ka is already uniform), but not interoperable. The prototype test shows the mismatch with the RFC vector. |
| cA = MAC(KcA, TT), cB = MAC(KcB, TT) | Same, HMAC-SHA256 | Compliant; role-separated keys stop reflection. |
| Fresh uniform x, y, never reused | `secrets.randbelow(q-1)+1` per exchange | Compliant. |
| Constant-time arithmetic (§7) | CPython `pow`; code-dependent exponents blinded with a random multiple of q | Deviation, mitigated. The measured gap was within noise (§5). |
| A MUST verify cB before completing | Server sends cB with pB; client checks it before sending cA | Compliant. Safe because each start already counts as a try. |
| Online guessing: not covered by the RFC | 5 free tries, then 1 min doubling to 1 h, per code kind; exchanges single-use, 60 s TTL | One guess per exchange. A 6-digit PIN would take decades. |

## 3. Alternatives evaluated

| | python-spake2 0.9 | spake2-cffi 1.0.1 | PyNaCl 1.6.2 (primitives) |
|---|---|---|---|
| Algorithm | SPAKE2 over Ed25519, pure Python. M/N from HKDF(b"M"/b"N") with try-and-increment; key = SHA-256(H(pw)‖H(idA)‖H(idB)‖X‖Y‖K) | BoringSSL-derived SPAKE2 over Ed25519; key = SHA-512 of a length-prefixed transcript | libsodium edwards25519 group operations; the PAKE is our code |
| RFC 9382 | No claim found; different M/N and key derivation | README cites draft-26; BoringSSL's pre-RFC construction | Prototype follows the edwards25519 suite (M/N from §6) |
| Key confirmation | None (left to the application) | None | Prototype implements RFC §4 |
| Point validation | Rejects zero and non-subgroup points | On-curve only; cofactor cleared by an 8× scalar | `is_valid_point`: canonical, main subgroup, not small order |
| Constant time | No: README says "very much _not_ constant-time"; scalar mult branches on bits (measured +2.5% gap) | C arithmetic from BoringSSL | Yes (libsodium) |
| Audit evidence | None found | None found | libsodium is widely deployed. I found no audit evidence for this prototype. |
| License | MIT | LGPL-2.1 wrapper, LGPL-3.0 C core | Apache-2.0 (libsodium ISC) |
| Maintenance | Releases 2018, then 2024-09-25; last commit 2024-09 | Wrapper 2026-05-04; C core last commit 2022-01-24 | PyCA; release 2026-01-01 |
| Platforms | Pure Python everywhere; Arch `extra` | No Windows wheels (Linux/macOS only) | abi3 wheels for Linux x86_64/aarch64, Windows x64/arm64, macOS; Arch `extra` |
| Other | Still needs our confirmation and binding layer, so no less custom code | Same import name as python-spake2 (`spake2`), so they can't be installed together | Adds one dependency |
| Verdict | No security gain; still needs our own confirmation layer; measurable timing gap | Not suitable: no Windows build, LGPL, unmaintained core, import-name clash | Only real upgrade path |

Also considered:
- **cpace 0.1.0:** single maintainer, first release 2026-07, not
  constant-time per its own docs.
- **SRP packages (`srp`, `srp6`):** augmented, which buys nothing when
  the server must show the code anyway; not evaluated further.
- **OPAQUE:** no maintained Python package found.

## 4. Other pairing approaches

- **High-entropy code instead of a PAKE.** The server shows a QR code or
  string with its fingerprint plus a one-time 128-bit secret.
  - Removes the PAKE entirely, and security is at least as good.
  - But a desktop user has to type about 26 characters or scan with a
    camera. That's a real UX regression for desktop-to-desktop pairing, and
    the admin code would get long. Worth offering as an *additional* path
    later, not as a replacement.
- **Compare a short string on both screens** (Bluetooth-style).
  - Needs a commitment protocol, which is new custom crypto plus a user
    step that's easy to skip.
  - Not simpler.
- **TLS with a pre-shared key or PAKE.** Not available in Python's `ssl`.

The current design (low-entropy code + PAKE + certificate pinning) is the
simplest one that keeps short codes without an offline-guessing weakness.

## 5. Prototype results

All work was isolated (scratch venvs, synthetic codes and fingerprints, no
sockets).

**Property tests:** 48 passed: 15 per implementation plus 3 RFC checks. The same tests ran
against current `securelink`, the PyNaCl prototype and the python-spake2
adapter:
- right code and certificate pair
- wrong code fails
- an impostor certificate fails even with the right code
- PIN and admin kinds are separate
- a stale server confirmation fails
- a reflected message is refused
- messages are fresh and never contain the code
- odd or non-ASCII confirmations are refused, not crashed on
- an empty code is refused
- invalid, small-order and non-subgroup elements are refused in both
  directions

RFC checks:
- **PyNaCl prototype:** reproduces RFC 9382 Appendix B (TT → Ke, cA, cB)
  byte for byte, and RFC §6 M and N are valid prime-order points.
- **Current code:** confirmed to diverge at KcA/KcB.

**Speed** (full exchange, both sides, this PC):

| Implementation | ms per exchange |
|---|---|
| current | 147 |
| python-spake2 | 9.9 |
| PyNaCl | 0.54 |

**Timing versus code.** The server reply was timed for the lowest- and
highest-weight secret of 2,000 codes:

| Implementation | Gap | Verdict |
|---|---|---|
| current, blinded | +0.17% | within noise |
| current, blinding removed | +0.46% | within noise at n=60 |
| PyNaCl | −0.05% | within noise |
| python-spake2 | +2.5% | above noise: measurable on this PC |

Over a LAN, with about 5 tries per lockout window, none of these is a
practical attack.

## 6. Security properties

| Property | Current | PyNaCl prototype |
|---|---|---|
| Transcript binding | Complete, length-prefixed, ordered | RFC TT; AAD carries the suite and version |
| Server identity | Certificate fingerprint in TT; pinned after pairing | Same (identity B) |
| Certificate pinning | Pinned opener, no redirects, no plain HTTP | Unchanged (outside the PAKE) |
| Offline guessing | Needs CDH; traffic also inside TLS | Same |
| Active attacks | One guess per exchange, counted at start; lockout | Same server logic |
| Role separation | KcA ≠ KcB; reflection refused | Same, plus an explicit pA = pB check |
| Key confirmation | Both directions, server first | Same |
| Revocation | Tokens and generations; not tied to the PAKE | Unchanged |

## 7. Migration, if ever triggered

- **Saved credentials are unaffected.** Paired clients store
  {host, port, token, cert, admin_token} and never re-run the PAKE, so
  swapping it can't lock anyone out. Only *new* pairings change.
- **Version field.** Add `"v": 2` to the start step.
  - Servers accept v1 and v2.
  - A v1 server answers a v2 start with 400, or (about half the time) a
    MODP reply that won't parse. So clients must pick the version from
    `/api/server` (server version) *before* starting, never by
    retry-on-failure.
- **No silent downgrade.**
  - Clients use v1 only with servers that report no v2 support.
  - A v2 failure is never retried as v1.
  - Once a client has seen v2 on a server (saved), it refuses v1 there.
  - v1 itself stays secure, so the only thing a forced downgrade loses is
    constant-time arithmetic.
- **Retire v1** one release after every supported install ships v2.
- **Packaging:** PyNaCl in `pyproject`, the Flatpak `python-deps.yml`
  wheels, the AUR depends list, and the Windows build.

## 8. Limitations to document now

- No memory-hard hash. A stolen server config reveals the codes directly
  (non-augmented SPAKE2).
- Big-integer timing isn't constant. Blinding plus attempt limits make it
  impractical, but it isn't eliminated.
- The attempt limiter is global per code kind:
  - An attacker can hold pairing locked (about 1 try per hour). The owner
    can clear it on the server machine.
  - A restart resets the counter, so 5 free tries per restart.
- The suite is VizGui-specific (MODP-2048, HMAC confirmation keys) and not
  interoperable with other RFC 9382 implementations.
- The phone path sends the PIN in clear text by design (§1).

## Revisit when

- A specialist review flags timing, or VizGui moves to a threat model where
  local timing measurement matters.
- Pairing must interoperate with another RFC 9382 implementation.
- Server CPU per pairing becomes a problem (147 ms vs 0.5 ms).
- A maintained, audited Python PAKE library appears.

## Sources

- RFC 9382: <https://www.rfc-editor.org/rfc/rfc9382>. Requirements quoted
  in §2 and the test vector are from the RFC text.
- python-spake2 0.9 source (PyPI sdist) and
  <https://github.com/warner/python-spake2>.
- spake2-cffi 1.0.1 source (PyPI sdist),
  <https://github.com/TheZ3ro/spake2-cffi> and
  <https://github.com/MuntashirAkon/spake2-c> (last commit 2022-01-24).
- PyNaCl 1.6.2 (PyPI metadata and wheels); cpace 0.1.0
  (<https://pypi.org/project/cpace/>).
