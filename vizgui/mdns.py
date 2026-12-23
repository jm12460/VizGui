"""Find Cast devices with mDNS queries that ask for unicast replies.

`go-chromecast ls` listens for multicast replies. Some networks never deliver
those: a VM on a macvtap link, Wi-Fi that filters multicast, a PC with several
adapters where the query leaves by the wrong one. A query with the
unicast-response ("QU") bit set, sent from a temporary port, makes a device
answer straight to that port instead. chromecast.discover() uses this only
when go-chromecast ran fine and found nothing.

Standard library only. Replies come from the network, so the parser treats
them as hostile: every length is checked, compression pointers can't loop, and
packet size and record counts are capped. A bad packet is skipped, never
raised to the caller.
"""
import ipaddress
import select
import socket
import struct
import time

GROUP = ("224.0.0.251", 5353)
SERVICE = "_googlecast._tcp.local"
CAST_PORT = "8009"

TYPE_A, TYPE_PTR, TYPE_TXT, TYPE_SRV = 1, 12, 16, 33
QU = 0x8000                    # question class bit: answer me by unicast

MAX_PACKET = 9000              # an mDNS packet larger than a jumbo frame is junk
MAX_RECORDS = 128
MAX_JUMPS = 16                 # compression pointers followed for one name
MAX_ADDRESSES = 8              # local addresses queried in one scan
ROUNDS = 4                     # a query gets an answer about 3 times in 4
ROUND_GAP = 0.6
WAIT = 2.6                     # whole fallback, so a scan stays quick


class Malformed(ValueError):
    """A reply that isn't a well-formed DNS message."""


# ── building a query ───────────────────────────────────────────────────────

def _encode_name(name):
    out = b""
    for label in name.strip(".").split("."):
        raw = label.encode("ascii")
        if not 0 < len(raw) < 64:
            raise ValueError(f"bad DNS label in {name!r}")
        out += bytes([len(raw)]) + raw
    return out + b"\0"


def build_query(name=SERVICE, qtype=TYPE_PTR, unicast=True, qid=0):
    """One DNS question for ``name``; with ``unicast``, the QU bit is set."""
    header = struct.pack("!HHHHHH", qid, 0, 1, 0, 0, 0)
    return header + _encode_name(name) + struct.pack("!HH", qtype, 1 | (QU if unicast else 0))


# ── parsing a reply ────────────────────────────────────────────────────────

def _read_name(data, offset):
    """(name, offset after the name) for a possibly compressed name."""
    labels, jumps, end, total = [], 0, None, 0
    while True:
        if offset >= len(data):
            raise Malformed("name runs past the packet")
        length = data[offset]
        if length & 0xC0 == 0xC0:                    # compression pointer
            if offset + 1 >= len(data):
                raise Malformed("truncated pointer")
            jumps += 1
            if jumps > MAX_JUMPS:
                raise Malformed("compression pointer loop")
            if end is None:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | data[offset + 1]
            continue
        if length & 0xC0:
            raise Malformed("unknown label type")
        offset += 1
        if length == 0:
            break
        if offset + length > len(data):
            raise Malformed("label runs past the packet")
        total += length + 1
        if total > 255:
            raise Malformed("name too long")
        labels.append(data[offset:offset + length].decode("utf-8", "replace"))
        offset += length
    return ".".join(labels), (end if end is not None else offset)


def _txt(rdata):
    out, i = {}, 0
    while i < len(rdata):
        n = rdata[i]
        item = rdata[i + 1:i + 1 + n]
        if len(item) != n:
            raise Malformed("TXT string runs past its record")
        i += 1 + n
        key, sep, value = item.partition(b"=")
        if sep and key:
            out[key.decode("ascii", "replace").lower()] = value.decode("utf-8", "replace")
    return out


def parse(data):
    """[(name, type, value)] for the answer, authority and additional records
    of one reply. value: PTR -> name, SRV -> (port, target), A -> 'a.b.c.d',
    TXT -> {key: value}; other types are skipped. Raises Malformed."""
    if not isinstance(data, (bytes, bytearray)) or not 12 <= len(data) <= MAX_PACKET:
        raise Malformed("bad packet size")
    _, flags, qd, an, ns, ar = struct.unpack("!HHHHHH", data[:12])
    if not flags & 0x8000:
        raise Malformed("not a response")
    if qd + an + ns + ar > MAX_RECORDS:
        raise Malformed("too many records")
    offset = 12
    for _ in range(qd):
        _, offset = _read_name(data, offset)
        offset += 4
    records = []
    for _ in range(an + ns + ar):
        name, offset = _read_name(data, offset)
        if offset + 10 > len(data):
            raise Malformed("record header runs past the packet")
        rtype, _, _, rdlen = struct.unpack("!HHIH", data[offset:offset + 10])
        offset += 10
        if offset + rdlen > len(data):
            raise Malformed("record data runs past the packet")
        rdata = data[offset:offset + rdlen]
        if rtype == TYPE_PTR:
            records.append((name, rtype, _read_name(data, offset)[0]))
        elif rtype == TYPE_SRV and rdlen >= 7:
            port = struct.unpack("!H", rdata[4:6])[0]
            records.append((name, rtype, (port, _read_name(data, offset + 6)[0])))
        elif rtype == TYPE_A and rdlen == 4:
            records.append((name, rtype, socket.inet_ntoa(rdata)))
        elif rtype == TYPE_TXT:
            records.append((name, rtype, _txt(rdata)))
        offset += rdlen
    return records


def devices(records, sender):
    """Cast devices described by one reply's records, as chromecast.discover()
    reports them: {name, addr, cast_port, uuid}. Without SRV the port is 8009;
    without an A record the address is the reply's sender."""
    key = lambda n: n.lower().rstrip(".")
    suffix = "." + SERVICE.lower()
    instances = [v for n, t, v in records if t == TYPE_PTR and key(n) == SERVICE.lower()]
    instances += [n for n, t, _ in records
                  if t in (TYPE_SRV, TYPE_TXT) and key(n).endswith(suffix)]
    a = {key(n): v for n, t, v in records if t == TYPE_A}
    out, seen = [], set()
    for inst in instances:
        if key(inst) in seen or not key(inst).endswith(suffix):
            continue
        seen.add(key(inst))
        txt = next((v for n, t, v in records if t == TYPE_TXT and key(n) == key(inst)), {})
        srv = next((v for n, t, v in records if t == TYPE_SRV and key(n) == key(inst)), None)
        addr = a.get(key(srv[1])) if srv else None
        port = str(srv[0]) if srv and srv[0] else CAST_PORT
        label = inst[:len(inst) - len(suffix)] if key(inst).endswith(suffix) else inst
        name = (txt.get("fn") or label or addr or sender).strip()[:80]
        out.append({"name": name, "addr": addr or sender, "cast_port": port,
                    "uuid": (txt.get("id") or "").strip()[:64]})
    return out


# ── asking ─────────────────────────────────────────────────────────────────

def _usable(ip):
    try:
        a = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return not (a.is_loopback or a.is_link_local or a.is_multicast or a.is_unspecified)


def local_addresses():
    """This computer's IPv4 addresses to query from: every adapter's (Linux:
    `ip`; Windows and macOS: the host name's addresses), plus the one the
    default route uses. VPN and container interfaces are left out on Linux."""
    from . import net
    found = []
    for name, ip, _ in net._interface_addresses():
        if not name.lower().startswith(net._VIRTUAL_PREFIXES):
            found.append(ip)
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.append(info[4][0])
    except OSError:
        pass
    found.append(net._source_for(GROUP[0]))
    out = []
    for ip in found:
        if ip and _usable(ip) and ip not in out:
            out.append(ip)
    return out[:MAX_ADDRESSES]


def _open(local_ip):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        s.bind((local_ip, 0))                     # temporary port: replies come back here
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local_ip))
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.setblocking(False)
    except OSError:
        s.close()
        raise
    return s


def ask(addresses=None, dest=GROUP, rounds=ROUNDS, gap=ROUND_GAP, wait=WAIT,
        opener=None, clock=time.monotonic, wait_for=select.select):
    """Cast devices that answer a unicast-reply query sent from each local
    address, ``rounds`` times, ``gap`` seconds apart, for at most ``wait``
    seconds in all. Duplicates (same address) are merged. Never raises."""
    socks, opener = [], opener or _open
    for ip in (local_addresses() if addresses is None else addresses):
        try:
            socks.append(opener(ip))
        except OSError:
            continue
    if not socks:
        return []
    query = build_query()
    found, start, sent = {}, clock(), 0
    try:
        while True:
            now = clock()
            if sent < rounds and now >= start + sent * gap:
                for s in socks:
                    try:
                        s.sendto(query, dest)
                    except OSError:
                        pass
                sent += 1
            deadline = start + wait
            if now >= deadline:
                break
            next_send = start + sent * gap if sent < rounds else deadline
            try:
                ready, _, _ = wait_for(socks, [], [], max(0.0, min(next_send, deadline) - now))
            except (OSError, ValueError):
                break
            for s in ready:
                try:
                    data, (sender, _) = s.recvfrom(MAX_PACKET + 1)
                except OSError:
                    continue
                try:
                    for dev in devices(parse(data), sender):
                        found.setdefault(dev["addr"], dev)
                except Malformed:
                    continue
    finally:
        for s in socks:
            s.close()
    return list(found.values())


def ask_host(ip, wait=1.8, **kw):
    """The Cast name and id of the device at ``ip``: the same unicast-reply
    query, sent from the local address that reaches it, keeping only that
    device's answer. (Some TVs ignore a query sent straight to their mDNS
    port, so it goes to the mDNS group like any other.) [] when it doesn't
    answer."""
    if "addresses" not in kw:
        from . import net
        source = net._source_for(ip)
        kw["addresses"] = [source] if source else []
    return [d for d in ask(rounds=3, gap=0.5, wait=wait, **kw) if d["addr"] == ip]
