"""SPAKE2 pairing: succeeds only with the same code and the same certificate."""
import os
import stat

import pytest

from vizgui import securelink


def _run(client_code, server_code, client_fp="aa", server_fp="aa", kind="admin"):
    client = securelink.ClientExchange(kind, client_code, client_fp)
    message = client.start()
    reply, expected = securelink.server_reply(kind, server_code, server_fp, message["t"])
    confirm = client.finish(reply)
    return confirm is not None and confirm == expected, message, reply


def test_same_code_and_certificate_pairs():
    ok, message, reply = _run("1234-5678", "12345678")
    assert ok
    # The code never appears in what crosses the network.
    assert "12345678" not in str(message) + str(reply)


def test_wrong_code_fails():
    assert not _run("1234-5679", "1234-5678")[0]


def test_impostor_certificate_fails_even_with_the_right_code():
    """An impostor relaying to the real server sees a different certificate."""
    assert not _run("1234-5678", "1234-5678", client_fp="impostor", server_fp="real")[0]


def test_pin_and_admin_codes_are_not_interchangeable():
    client = securelink.ClientExchange("pin", "123456", "aa")
    reply, _ = securelink.server_reply("admin", "123456", "aa", client.start()["t"])
    assert client.finish(reply) is None


# Smallest value outside the prime-order subgroup.
OUTSIDE = next(n for n in range(3, 100) if pow(n, securelink.Q, securelink.P) != 1)


@pytest.mark.parametrize("bad", [None, "", "zz", "0", "1", format(securelink.P - 1, "x"),
                                 format(securelink.P, "x"), format(OUTSIDE, "x")])
def test_invalid_elements_are_rejected(bad):
    with pytest.raises(ValueError):
        securelink.server_reply("pin", "123456", "aa", bad)
    client = securelink.ClientExchange("pin", "123456", "aa")
    assert client.finish({"s": bad, "confirm": "x"}) is None


def test_certificate_is_created_once_with_a_private_key(tmp_path):
    cert, key = securelink.ensure_certificate(str(tmp_path / "cfg"))
    assert stat.S_IMODE(os.stat(key).st_mode) == 0o600
    before = open(cert).read()
    assert securelink.ensure_certificate(str(tmp_path / "cfg")) == (cert, key)
    assert open(cert).read() == before


def test_pending_exchanges_expire_and_are_single_use():
    now = [0.0]
    pending = securelink.PendingExchanges(clock=lambda: now[0])
    ident = pending.add("pin", "c", "secret")
    assert pending.take(ident) == ("pin", "c", "secret")
    assert pending.take(ident) is None
    ident = pending.add("pin", "c", "secret")
    now[0] = securelink.PendingExchanges.TTL + 1
    assert pending.take(ident) is None


# ── independent security review, 2026-12-11 ────────────────────────────────

def test_codes_ignore_spaces_and_dashes_and_keep_existing_values():
    """Digit codes derive exactly what they always did, so existing
    installations and older desktops keep pairing."""
    old = securelink._expand(b"w|admin|12345678", securelink.ELEMENT_BYTES + 64) % securelink.Q
    for typed in ("1234-5678", "12345678", " 1234 5678 ", "１２３４－５６７８"):
        assert securelink._password_scalar("admin", typed) == old


def test_non_digit_codes_are_not_the_empty_code():
    assert securelink._password_scalar("pin", "secret") != securelink._password_scalar("pin", "x")
    assert not _run("letters", "secret", kind="pin")[0]
    assert _run("secret", "secret", kind="pin")[0]
    for empty in ("", " - ", "\t"):
        with pytest.raises(ValueError):
            securelink.ClientExchange("pin", empty, "aa")


def test_exponents_are_blinded():
    w = securelink._password_scalar("pin", "123456")
    seen = {securelink._blinded(w) for _ in range(8)}
    assert len(seen) == 8 and all(e % securelink.Q == w for e in seen)
    assert pow(securelink.M, securelink._blinded(-w), securelink.P) == pow(
        securelink.M, -w, securelink.P)


@pytest.mark.parametrize("confirm", ["é", "\ud800", None, 7])
def test_any_confirmation_text_is_refused_not_crashed_on(confirm):
    client = securelink.ClientExchange("pin", "123456", "aa")
    reply, _ = securelink.server_reply("pin", "123456", "aa", client.start()["t"])
    assert client.finish({"s": reply["s"], "confirm": confirm}) is None


def test_same_secret():
    assert securelink.same_secret("é", "é") and securelink.same_secret("abc", "abc")
    assert not securelink.same_secret("\ud800", "x") and not securelink.same_secret("a", "b")
