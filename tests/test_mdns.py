"""Unicast-reply Cast discovery (vizgui/mdns.py), the fallback in
chromecast.discover() and adding a TV by address. Fake sockets and made-up
TEST-NET addresses only: nothing here touches a real network or TV."""
import random
import socket
import struct
import types
from unittest import mock

import pytest

from vizgui import chromecast, mdns

SERVICE = mdns.SERVICE


# ── building replies ──────────────────────────────────────────────────────

def name(text):
    return mdns._encode_name(text)


def rr(owner, rtype, rdata, raw_owner=None):
    return (raw_owner or name(owner)) + struct.pack("!HHIH", rtype, 0x8001, 120, len(rdata)) + rdata


def reply(*records, flags=0x8400, questions=b"", qd=0):
    return struct.pack("!HHHHHH", 0, flags, qd, len(records), 0, 0) + questions + b"".join(records)


def txt(**items):
    return b"".join(bytes([len(s)]) + s for s in (f"{k}={v}".encode() for k, v in items.items()))


def cast_reply(instance="Den-TV-abc", host="den-tv.local", ip="192.0.2.21", port=8009,
               fn="Den TV", uuid="abc123", with_srv=True, with_a=True):
    inst = f"{instance}.{SERVICE}"
    records = [rr(SERVICE, mdns.TYPE_PTR, name(inst)),
               rr(inst, mdns.TYPE_TXT, txt(id=uuid, fn=fn, md="Chromecast"))]
    if with_srv:
        records.append(rr(inst, mdns.TYPE_SRV, struct.pack("!HHH", 0, 0, port) + name(host)))
    if with_a:
        records.append(rr(host, mdns.TYPE_A, socket.inet_aton(ip)))
    return reply(*records)


# ── query and parsing ─────────────────────────────────────────────────────

def test_query_asks_for_cast_devices_with_a_unicast_reply():
    q = mdns.build_query()
    assert struct.unpack("!HHHHHH", q[:12]) == (0, 0, 1, 0, 0, 0)
    qname, end = mdns._read_name(q, 12)
    qtype, qclass = struct.unpack("!HH", q[end:end + 4])
    assert (qname, qtype, qclass) == (SERVICE, mdns.TYPE_PTR, 0x8001)
    assert mdns.build_query(unicast=False)[-2:] == b"\x00\x01"


def test_full_reply_gives_name_address_port_and_id():
    devs = mdns.devices(mdns.parse(cast_reply(port=8010)), "192.0.2.99")
    assert devs == [{"name": "Den TV", "addr": "192.0.2.21", "cast_port": "8010", "uuid": "abc123"}]


def test_missing_srv_or_a_falls_back_to_sender_and_port_8009():
    for kw in ({"with_srv": False}, {"with_a": False}):
        (dev,) = mdns.devices(mdns.parse(cast_reply(**kw)), "192.0.2.99")
        assert dev["addr"] == "192.0.2.99"
    (dev,) = mdns.devices(mdns.parse(cast_reply(with_srv=False)), "192.0.2.99")
    assert dev["cast_port"] == "8009"


def test_name_falls_back_to_the_instance_label():
    inst = f"Kitchen-speaker.{SERVICE}"
    data = reply(rr(SERVICE, mdns.TYPE_PTR, name(inst)), rr(inst, mdns.TYPE_TXT, txt(id="k1")))
    assert mdns.devices(mdns.parse(data), "192.0.2.5")[0]["name"] == "Kitchen-speaker"


def test_compressed_names_are_followed():
    # Owner of the TXT record points back at the PTR's target name.
    inst = f"Den.{SERVICE}"
    head = struct.pack("!HHHHHH", 0, 0x8400, 0, 2, 0, 0)
    ptr = rr(SERVICE, mdns.TYPE_PTR, name(inst))
    ptr_target_at = len(head) + len(name(SERVICE)) + 10
    pointer = struct.pack("!H", 0xC000 | ptr_target_at)
    data = head + ptr + rr(None, mdns.TYPE_TXT, txt(fn="Den TV", id="d1"), raw_owner=pointer)
    (dev,) = mdns.devices(mdns.parse(data), "192.0.2.7")
    assert (dev["name"], dev["uuid"]) == ("Den TV", "d1")


def test_other_services_are_ignored():
    inst = "Printer._ipp._tcp.local"
    data = reply(rr("_ipp._tcp.local", mdns.TYPE_PTR, name(inst)), rr(inst, mdns.TYPE_TXT, txt(fn="P")))
    assert mdns.devices(mdns.parse(data), "192.0.2.8") == []


@pytest.mark.parametrize("data", [
    b"",                                                         # empty
    b"\x00" * 11,                                                # shorter than a header
    reply(flags=0x0000),                                         # a query, not a response
    struct.pack("!HHHHHH", 0, 0x8400, 0, 500, 0, 0),             # too many records
    struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0) + b"\x05ab",   # label runs past the end
    struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0) + b"\xc0\x0c",  # pointer to itself: a loop
    struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0) + b"\xc0",     # truncated pointer
    struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0) + b"\x40abc",  # reserved label type
    reply(rr(SERVICE, mdns.TYPE_TXT, b"\x09short"))[:-2],        # record data cut off
    reply(rr(SERVICE, mdns.TYPE_TXT, b"\x09short")),             # TXT string runs past its record
    b"\x00\x00\x84\x00" + b"\x00" * (mdns.MAX_PACKET),           # oversized
])
def test_malformed_replies_are_refused(data):
    with pytest.raises(mdns.Malformed):
        mdns.parse(data)


def test_long_name_is_refused():
    labels = b"".join(b"\x3f" + b"a" * 63 for _ in range(5)) + b"\x00"
    with pytest.raises(mdns.Malformed):
        mdns.parse(struct.pack("!HHHHHH", 0, 0x8400, 0, 1, 0, 0) + labels)


def test_random_and_mutated_packets_never_crash_or_hang():
    rnd = random.Random(1234)
    good = cast_reply()
    for i in range(3000):
        if i % 2:
            data = bytes(rnd.randrange(256) for _ in range(rnd.randrange(0, 300)))
        else:
            data = bytearray(good)
            for _ in range(rnd.randrange(1, 6)):
                data[rnd.randrange(len(data))] = rnd.randrange(256)
            data = bytes(data)
        try:
            mdns.devices(mdns.parse(data), "192.0.2.1")
        except mdns.Malformed:
            pass


# ── asking, with fake sockets and a fake clock ────────────────────────────

class FakeNet:
    """Sockets that answer the Nth round of queries; a clock the waits move."""

    def __init__(self, answers, fail=()):
        self.answers = answers            # {local ip: [(round, data, sender)]}
        self.fail = set(fail)
        self.now = 0.0
        self.sent = []
        self.closed = 0

    def opener(self, ip):
        if ip in self.fail:
            raise OSError("no such address")
        net = self

        class Sock:
            def __init__(self):
                self.ip, self.inbox, self.rounds = ip, [], 0

            def sendto(self, data, dest):
                net.sent.append((self.ip, dest, data))
                self.rounds += 1
                for rnd, payload, sender in net.answers.get(self.ip, []):
                    if rnd == self.rounds:
                        self.inbox.append((payload, (sender, 5353)))

            def recvfrom(self, n):
                if not self.inbox:
                    raise BlockingIOError
                return self.inbox.pop(0)

            def close(self):
                net.closed += 1
        return Sock()

    def clock(self):
        return self.now

    def wait_for(self, socks, w, x, timeout):
        ready = [s for s in socks if s.inbox]
        if not ready:
            self.now += timeout
        return ready, [], []


def test_asks_from_every_address_repeats_and_merges_duplicates():
    tv = cast_reply()
    net = FakeNet({"192.0.2.50": [(1, b"junk", "192.0.2.21"), (2, tv, "192.0.2.21")],
                   "198.51.100.50": [(3, tv, "192.0.2.21"),
                                     (1, cast_reply(fn="Bedroom", ip="198.51.100.30", uuid="b"),
                                      "198.51.100.30")]})
    found = mdns.ask(["192.0.2.50", "198.51.100.50"], opener=net.opener, clock=net.clock,
                     wait_for=net.wait_for)
    assert sorted(d["name"] for d in found) == ["Bedroom", "Den TV"]
    # every address asked in every round, the query to the mDNS group with QU set
    assert len(net.sent) == 2 * mdns.ROUNDS
    assert {dest for _, dest, _ in net.sent} == {mdns.GROUP}
    assert all(data == mdns.build_query() for _, _, data in net.sent)
    assert net.closed == 2 and net.now <= mdns.WAIT + 0.01


def test_gives_up_quietly_with_no_answer_or_no_usable_address():
    net = FakeNet({})
    assert mdns.ask(["192.0.2.50"], opener=net.opener, clock=net.clock, wait_for=net.wait_for) == []
    assert net.now == pytest.approx(mdns.WAIT)
    net = FakeNet({}, fail={"192.0.2.50"})
    assert mdns.ask(["192.0.2.50"], opener=net.opener, clock=net.clock, wait_for=net.wait_for) == []
    assert net.sent == []


def test_one_broken_address_doesnt_stop_the_others():
    net = FakeNet({"198.51.100.50": [(1, cast_reply(), "192.0.2.21")]}, fail={"192.0.2.50"})
    found = mdns.ask(["192.0.2.50", "198.51.100.50"], opener=net.opener, clock=net.clock,
                     wait_for=net.wait_for)
    assert [d["name"] for d in found] == ["Den TV"]


def test_local_addresses_skips_loopback_link_local_and_vpn(monkeypatch):
    from vizgui import net
    monkeypatch.setattr(net, "_interface_addresses", lambda: [
        ("lo", "127.0.0.1", 8), ("enp1s0", "192.0.2.50", 24), ("proton0", "10.2.0.2", 32),
        ("eth9", "169.254.3.3", 16)])
    monkeypatch.setattr(mdns.socket, "getaddrinfo",
                        lambda *a: [(None, None, None, None, ("198.51.100.50", 0)),
                                    (None, None, None, None, ("192.0.2.50", 0))])
    monkeypatch.setattr(net, "_source_for", lambda dest: "192.0.2.50")
    assert mdns.local_addresses() == ["192.0.2.50", "198.51.100.50"]


def test_tests_cannot_open_real_mdns_sockets():
    with pytest.raises(OSError):
        mdns._open("192.0.2.50")
    assert mdns.ask(["192.0.2.50"]) == []


# ── the fallback in chromecast.discover() ─────────────────────────────────

def run_ls(stdout="", returncode=0):
    return mock.patch.object(chromecast.subprocess, "run",
                             return_value=types.SimpleNamespace(stdout=stdout, stderr="",
                                                                returncode=returncode))


TV = {"name": "Den TV", "addr": "192.0.2.21", "cast_port": "8009", "uuid": "abc123"}


def test_fallback_runs_only_when_the_scan_finds_nothing():
    calls = []

    def fallback():
        calls.append(1)
        return [TV]
    with run_ls(""):
        scan = chromecast.discover(fallback=fallback)
    assert scan == {"devices": [TV], "error": None, "message": ""} and calls == [1]
    assert chromecast.discovered("192.0.2.21")["name"] == "Den TV"   # the phone may add it
    with run_ls('1) device="Chromecast" device_name="Den TV" address="192.0.2.21:8009" uuid="abc"\n'):
        assert chromecast.discover(fallback=fallback)["devices"][0]["uuid"] == "abc"
    assert calls == [1]


def test_fallback_is_skipped_when_the_scan_itself_fails():
    fallback = mock.Mock(return_value=[TV])
    with run_ls("error: no interfaces", returncode=1):
        assert chromecast.discover(fallback=fallback)["error"] == chromecast.FAILED
    with mock.patch.object(chromecast.subprocess, "run", side_effect=FileNotFoundError):
        assert chromecast.discover(fallback=fallback)["error"] == chromecast.MISSING
    with mock.patch.object(chromecast.subprocess, "run",
                           side_effect=chromecast.subprocess.TimeoutExpired("gc", 8)):
        assert chromecast.discover(fallback=fallback)["error"] == chromecast.TIMEOUT
    fallback.assert_not_called()


def test_a_broken_fallback_still_reports_nothing_found():
    def broken():
        raise RuntimeError("boom")
    with run_ls(""):
        assert chromecast.discover(fallback=broken) == {"devices": [], "error": None, "message": ""}


# ── adding a TV by address ────────────────────────────────────────────────

@pytest.mark.parametrize("text,expected", [
    ("192.0.2.21", ("192.0.2.21", "8009")),
    ("  192.0.2.21  ", ("192.0.2.21", "8009")),
    ("192.0.2.21:8010", ("192.0.2.21", "8010")),
])
def test_tv_address_accepted(text, expected):
    assert chromecast.parse_tv_address(text) == expected


@pytest.mark.parametrize("text", [
    "", "tv.local", "192.0.2", "192.0.2.300", "http://192.0.2.21", "127.0.0.1", "0.0.0.0",
    "224.0.0.251", "240.0.0.1", "192.0.2.21:0", "192.0.2.21:70000", "192.0.2.21:port", "::1",
])
def test_tv_address_refused(text):
    with pytest.raises(ValueError):
        chromecast.parse_tv_address(text)


def test_probe_checks_the_tv_answers_and_asks_its_name():
    connected = []

    class Conn:
        def close(self):
            pass

    def connect(addr, timeout):
        connected.append(addr)
        return Conn()
    result = chromecast.probe_tv("192.0.2.21", connect=connect, ask_host=lambda ip: [TV])
    assert result == {"ok": True, "device": TV} and connected == [("192.0.2.21", 8009)]
    result = chromecast.probe_tv("192.0.2.22:8010", connect=connect, ask_host=lambda ip: [])
    assert result["device"] == {"name": "TV at 192.0.2.22", "addr": "192.0.2.22",
                                "cast_port": "8010", "uuid": ""}
    assert chromecast.discovered("192.0.2.22") is not None


def test_probe_reports_bad_or_unreachable_addresses():
    def refused(addr, timeout):
        raise ConnectionRefusedError
    asked = mock.Mock()
    result = chromecast.probe_tv("192.0.2.23", connect=refused, ask_host=asked)
    assert not result["ok"] and "Nothing answered at 192.0.2.23:8009" in result["error"]
    assert not chromecast.probe_tv("not an address", connect=refused, ask_host=asked)["ok"]
    asked.assert_not_called()


def test_probe_survives_a_failing_name_query():
    class Conn:
        def close(self):
            pass

    def broken(ip):
        raise OSError("no route")
    result = chromecast.probe_tv("192.0.2.24", connect=lambda a, timeout: Conn(), ask_host=broken)
    assert result["ok"] and result["device"]["name"] == "TV at 192.0.2.24"


# ── the scan's messages name each window's own button ─────────────────────

def test_empty_scan_names_the_right_button_and_the_address_option():
    from vizgui.helpers import discovery_plan
    empty = {"devices": [], "error": None, "message": ""}
    classic = discovery_plan(empty, [], add_hint="Or add it by address.")[1]
    assert "“Scan for Cast devices”" in classic and classic.endswith("Or add it by address.")
    new = discovery_plan(empty, [], button="Find TVs")[1]
    assert "“Find TVs”" in new and "Scan for Cast devices" not in new
    many = discovery_plan({"devices": [TV, dict(TV, addr="192.0.2.25")]}, [], button="Find TVs")[1]
    assert "“Find TVs”" in many


def test_ask_host_keeps_only_that_tvs_answer():
    net = FakeNet({"192.0.2.50": [(1, cast_reply(), "192.0.2.21"),
                                  (1, cast_reply(fn="Other", ip="192.0.2.22", uuid="o"), "192.0.2.22")]})
    found = mdns.ask_host("192.0.2.21", addresses=["192.0.2.50"], opener=net.opener,
                          clock=net.clock, wait_for=net.wait_for)
    assert [d["name"] for d in found] == ["Den TV"]
    assert {dest for _, dest, _ in net.sent} == {mdns.GROUP}
