"""Disposable TURN/TLS protocol acceptance, not a production relay client.

Verify REST authentication, permission isolation and expiry against the real
coturn process. Only fixed synthetic lab targets; no packets sent to peers.
"""
import base64
import hashlib
import hmac
import ipaddress
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import struct
import time
import zlib

COOKIE = 0x2112A442
HOST = "relay.example.test"
LISTENER = "127.0.0.1"
RELAY = "10.77.88.2"
PEER = "10.77.88.1"
FORBIDDEN = "10.77.88.3"
ROOT = Path("/tmp/pbx-ci-turn/ca.crt")


def guard():
    if (os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("PBX_DISPOSABLE_BROWSER") != "1"
            or not re.fullmatch(r"pbx-ci-webphone-\d+-\d+", os.environ.get("COMPOSE_PROJECT_NAME", ""))
            or os.environ.get("PBX_TURN_URL") != f"turns:{HOST}:5349?transport=tcp"):
        raise RuntimeError("Refusing non-disposable TURN fixture")
    addresses = {item[4][0] for item in socket.getaddrinfo(HOST, 5349, socket.AF_INET, socket.SOCK_STREAM)}
    assert addresses == {LISTENER}, "Unexpected relay address"


def attr(kind, value):
    return struct.pack("!HH", kind, len(value)) + value + bytes((-len(value)) % 4)


def header(method, size, tx):
    return struct.pack("!HHI12s", method, size, COOKIE, tx)


def request(method, tx, attrs, key=None):
    data = b"".join(attr(*a) for a in attrs)
    if key is not None:
        integrity = hmac.digest(key, header(method, len(data) + 24, tx) + data, "sha1")
        data += attr(0x0008, integrity)
    prefix = header(method, len(data) + 8, tx) + data
    return prefix + attr(0x8028, struct.pack("!I", zlib.crc32(prefix) ^ 0x5354554E))


def exact(sock, size):
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise RuntimeError("TURN closed before response")
        data.extend(chunk)
    return bytes(data)


def transact(sock, method, attrs, key=None):
    tx = secrets.token_bytes(12)
    sock.sendall(request(method, tx, attrs, key))
    head = exact(sock, 20)
    kind, size, cookie, response_tx = struct.unpack("!HHI12s", head)
    assert cookie == COOKIE and response_tx == tx and size <= 4096 and size % 4 == 0
    payload = exact(sock, size)
    values = {}
    offset = 0
    while offset < len(payload):
        assert len(payload) - offset >= 4
        ident, length = struct.unpack_from("!HH", payload, offset)
        start = offset + 4
        assert start + length <= len(payload)
        values[ident] = payload[start:start + length]
        offset = start + (length + 3) // 4 * 4
    assert offset == size
    return kind, values


def error(values):
    raw = values[0x0009]
    return (raw[2] & 7) * 100 + raw[3]


def xor_address(ip, port):
    return struct.pack("!BBHI", 0, 1, port ^ (COOKIE >> 16), int(ipaddress.IPv4Address(ip)) ^ COOKIE)


def connect():
    ctx = ssl.create_default_context(cafile=str(ROOT))
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    with socket.create_connection((LISTENER, 5349), timeout=8) as raw:
        # Duplicate underlying socket, because the temporary context closes raw.
        return ctx.wrap_socket(raw.dup(), server_hostname=HOST)


def allocate(sock, secret, username):
    base = [(0x0019, b"\x11\0\0\0"), (0x000D, struct.pack("!I", 60))]
    kind, challenge = transact(sock, 0x0003, base)
    assert kind == 0x0113 and error(challenge) == 401
    realm, nonce = challenge[0x0014], challenge[0x0015]
    assert realm == HOST.encode() and 0 < len(nonce) < 512
    password = base64.b64encode(hmac.digest(secret, username.encode(), "sha1"))
    key = hashlib.md5(username.encode() + b":" + realm + b":" + password, usedforsecurity=False).digest()
    auth = [(0x0006, username.encode()), (0x0014, realm), (0x0015, nonce)]
    kind, result = transact(sock, 0x0003, base + auth, key)
    return kind, result, auth, key


def main():
    guard()
    secret = Path("/tmp/pbx-ci-turn-secret").read_bytes().strip()
    assert re.fullmatch(rb"[A-Za-z0-9_-]{32,128}", secret)
    with connect() as sock:
        kind, result, auth, key = allocate(sock, secret, f"{int(time.time()) + 300}:pbx-101")
        assert kind == 0x0103, "Valid short-lived TURN REST credential rejected"
        # Decode the returned relay IPv4 and port. Never accept another peer or network.
        family, port, ip = struct.unpack("!xBHI", result[0x0016])
        assert family == 1 and ip ^ COOKIE == int(ipaddress.IPv4Address(RELAY))
        assert 49160 <= port ^ (COOKIE >> 16) <= 49200
        kind, _ = transact(sock, 0x0008, [(0x0012, xor_address(PEER, 10000))] + auth, key)
        assert kind == 0x0108, "Approved PBX peer permission rejected"
        kind, values = transact(sock, 0x0008, [(0x0012, xor_address(FORBIDDEN, 10000))] + auth, key)
        assert kind == 0x0118 and error(values) == 403, "Unauthorized peer permission accepted"
        kind, _ = transact(sock, 0x0004, [(0x000D, bytes(4))] + auth, key)
        assert kind == 0x0104, "TURN allocation release failed"
    with connect() as sock:
        kind, result, _, _ = allocate(sock, secret, f"{int(time.time()) - 300}:pbx-101")
        assert kind == 0x0113 and error(result) in (401, 441), "Expired TURN REST credential accepted"
    print("Verified TLS trust, authenticated TURN allocation, allowed PBX peer, denied synthetic peer, allocation release and expired credential refusal")


if __name__ == "__main__":
    main()
