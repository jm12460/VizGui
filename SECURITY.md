# Security policy

## Reporting a vulnerability

Please report security problems privately, not in a public issue:
**[Report a vulnerability](https://github.com/jm12460/VizGui/security/advisories/new)**
(GitHub's private reporting; only the maintainer sees it).

Include what you found, how to reproduce it, and the VizGui version (Settings →
About shows it, as does the Diagnostics report). A proof of concept helps but isn't required.

You'll get a reply as soon as possible. Fixes are released first and described
in the [changelog](CHANGELOG.md) and the advisory afterwards; reporters are
credited unless they'd rather not be.

## Supported versions

Security fixes go into the latest release and `main`. Older releases aren't
patched; update to the latest.

## How VizGui is meant to be used

Knowing the design helps tell a bug from intended behaviour:

- VizGui runs on a trusted home network. The phone remote page is plain HTTP
  on the local network. Phones pair with a one-time PIN or QR code, and paired
  phones can only control playback.
- Desktops on other computers use an encrypted, certificate-pinned link, and
  the pairing PIN and admin code never cross the network
  ([how pairing works](docs/PAKE_DECISION.md)).
- Settings, tokens and saved SMB passwords stay on the machine and are never
  sent to any client.
