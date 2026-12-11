"""Independent VizGui cryptographic/client-security regression tests.

Copy into VizGui's tests/ directory and run pytest. No sockets, TVs, servers,
credential files, or production configuration are used.

The first three policy tests are expected to FAIL against main at fdea3707:
urllib's default redirect handler forwards custom credential headers to an
untrusted target. The final five checks assert useful existing properties;
they are NOT a formal proof of the PAKE's security.

Tracked in the repository since 2026-12-11; every test passes on main. The
"EXPECTED FAIL" notes describe fdea3707, before the redirect fix.
"""
import urllib.error
import urllib.request

import pytest

from vizgui import securelink


def _redirect_from_vizgui_opener(url, header, value, status=302):
    """Use the actual handler chain constructed by VizGui, no I/O."""
    client = securelink.opener("aa" * 32)
    redirect = next(h for h in client.handlers
                    if isinstance(h, urllib.request.HTTPRedirectHandler))
    original = urllib.request.Request(
        "https://192.0.2.5:8951/api/admin", data=b'{}',
        headers={header: value, "Content-Type": "application/json"},
    )
    return redirect.redirect_request(original, None, status, "Found", {}, url)


@pytest.mark.parametrize("status", [301, 302, 303])
def test_admin_bearer_never_forwarded_on_https_to_http_redirect(status):
    """EXPECTED FAIL: a TLS-pinned request must not leak admin bearer to HTTP."""
    new = _redirect_from_vizgui_opener(
        "http://192.0.2.99/receive", "X-Viz-Admin", "synthetic-admin-secret", status
    )
    assert new is None or "X-viz-admin" not in new.headers, (
        "HTTPS-to-HTTP redirect retained X-Viz-Admin on new HTTP request"
    )


def test_phone_bearer_never_forwarded_to_another_https_origin():
    """EXPECTED FAIL: remote playback token must remain bound to server origin."""
    new = _redirect_from_vizgui_opener(
        "https://192.0.2.99/receive", "X-Viz-Token", "synthetic-playback-secret"
    )
    assert new is None or "X-viz-token" not in new.headers, (
        "Cross-origin redirect retained X-Viz-Token"
    )


def test_http_redirects_never_escape_pinned_https_channel():
    """EXPECTED FAIL: an HTTP downgrade must be rejected rather than followed."""
    # The API need not honor redirects at all; fail closed is simplest.
    new = _redirect_from_vizgui_opener(
        "http://192.0.2.99/receive", "X-Viz-Token", "synthetic-playback-secret"
    )
    assert new is None or new.full_url.startswith("https://"), (
        "Redirect escaped TLS and certificate pinning"
    )


def test_pake_rejects_invalid_group_elements():
    for value in ("0", "1", format(securelink.P - 1, "x"),
                  format(securelink.P, "x"), "this-is-not-hex"):
        with pytest.raises(ValueError):
            securelink.server_reply("pin", "123456", "aa" * 32, value)


def test_pake_rejects_wrong_pin_and_role():
    client = securelink.ClientExchange("pin", "123456", "aa" * 32)
    message = client.start()
    wrong, _ = securelink.server_reply("pin", "654321", "aa" * 32, message["t"])
    assert client.finish(wrong) is None
    wrong_role, _ = securelink.server_reply("admin", "123456", "aa" * 32,
                                            message["t"])
    assert client.finish(wrong_role) is None


def test_pake_binds_peer_certificate_fingerprint():
    client = securelink.ClientExchange("pin", "123456", "aa" * 32)
    response, _ = securelink.server_reply("pin", "123456", "bb" * 32,
                                          client.start()["t"])
    assert client.finish(response) is None


def test_pake_correct_pairing_is_bidirectionally_confirmed():
    client = securelink.ClientExchange("admin", "12345678", "aa" * 32)
    response, expected = securelink.server_reply(
        "admin", "1234-5678", "aa" * 32, client.start()["t"]
    )
    assert client.finish(response) == expected


def test_pake_stale_server_confirmation_fails_on_new_exchange():
    old = securelink.ClientExchange("pin", "123456", "aa" * 32)
    response, _ = securelink.server_reply(
        "pin", "123456", "aa" * 32, old.start()["t"]
    )
    fresh = securelink.ClientExchange("pin", "123456", "aa" * 32)
    assert fresh.finish(response) is None
