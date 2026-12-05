"""Minimal DNS client (UDP, A + AAAA) to test whether a resolver blocks a name."""
from __future__ import annotations

import ipaddress
import os
import socket
import struct

NULLS = {"0.0.0.0", "::"}


def _query(name: str, qtype: int, tid: int) -> bytes:
    q = b"".join(bytes([len(p)]) + p.encode("idna") for p in name.rstrip(".").split(".")) + b"\x00"
    return struct.pack(">HHHHHH", tid, 0x0100, 1, 0, 0, 0) + q + struct.pack(">HH", qtype, 1)


def _skip_name(b: bytes, i: int) -> int:
    while True:
        n = b[i]
        if n == 0:
            return i + 1
        if n & 0xC0 == 0xC0:
            return i + 2
        i += 1 + n


def _ask(server: str, name: str, qtype: int, timeout: float) -> tuple[int, list[str]]:
    tid = int.from_bytes(os.urandom(2), "big")
    fam = socket.AF_INET6 if ":" in server else socket.AF_INET
    with socket.socket(fam, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        s.sendto(_query(name, qtype, tid), (server, PORT))
        data, _ = s.recvfrom(4096)
    if len(data) < 12 or struct.unpack(">H", data[:2])[0] != tid:
        raise OSError("bad DNS response")
    rcode = data[3] & 0x0F
    qd, an = struct.unpack(">HH", data[4:8])
    i = 12
    for _ in range(qd):
        i = _skip_name(data, i) + 4
    out = []
    for _ in range(an):
        i = _skip_name(data, i)
        typ, _cls, _ttl, rdl = struct.unpack(">HHIH", data[i:i + 10])
        i += 10
        if typ == 1 and rdl == 4:
            out.append(str(ipaddress.IPv4Address(data[i:i + 4])))
        elif typ == 28 and rdl == 16:
            out.append(str(ipaddress.IPv6Address(data[i:i + 16])))
        i += rdl
    return rcode, out


PORT = 53


def probe(server: str, name: str, timeout: float = 3.0) -> dict:
    """{'status': blocked|nxdomain|answer|empty|error, 'answers': [...], 'rcode': n}"""
    try:
        rc4, a4 = _ask(server, name, 1, timeout)
        rc6, a6 = _ask(server, name, 28, timeout)
    except (OSError, ValueError, IndexError, struct.error, UnicodeError) as e:
        return {"server": server, "status": "error", "error": str(e)[:120], "answers": []}
    ans = a4 + a6
    if ans and all(a in NULLS for a in ans):
        st = "blocked"
    elif ans:
        st = "answer"
    elif rc4 == 3:
        st = "nxdomain"
    else:
        st = "empty"
    return {"server": server, "status": st, "answers": ans, "rcode": rc4}
