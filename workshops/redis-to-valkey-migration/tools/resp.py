"""Minimal RESP2 client for the migration lab, standard library only.

It talks to Redis OSS 7.2 and every Valkey release the same way, which keeps the
generator and verifier independent of any client library's version support.
Connection settings come from the environment set by lab.sh:

    TLS=on|off        verify the server against /certs/ca.crt when on
    LAB_USER          ACL user (default when ACL is off)
    LAB_PASSWORD      password for LAB_USER
"""

from __future__ import annotations

import os
import socket
import ssl

PORT = 6379


class ReplyError(Exception):
    """An error reply (-ERR, -MOVED, ...) from the server."""


def _encode(args) -> bytes:
    out = [b"*%d\r\n" % len(args)]
    for arg in args:
        if isinstance(arg, bytes):
            data = arg
        elif isinstance(arg, str):
            data = arg.encode()
        else:
            data = str(arg).encode()
        out.append(b"$%d\r\n%s\r\n" % (len(data), data))
    return b"".join(out)


class Connection:
    """One authenticated connection to one node."""

    def __init__(self, host: str, port: int = PORT, timeout: float = 60.0):
        self.host, self.port = host, port
        sock = socket.create_connection((host, port), timeout=timeout)
        if os.environ.get("TLS") == "on":
            context = ssl.create_default_context(cafile="/certs/ca.crt")
            sock = context.wrap_socket(sock, server_hostname=host)
        self.sock = sock
        self.file = sock.makefile("rb", buffering=1 << 20)
        password = os.environ.get("LAB_PASSWORD")
        if password:
            self.call("AUTH", os.environ.get("LAB_USER", "default"), password)

    def close(self) -> None:
        try:
            self.file.close()
        finally:
            self.sock.close()

    def _read(self):
        line = self.file.readline()
        if not line:
            raise ConnectionError(f"{self.host}:{self.port} closed the connection")
        kind, rest = line[:1], line[1:-2]
        if kind == b"+":
            return rest
        if kind == b"-":
            return ReplyError(rest.decode(errors="replace"))
        if kind == b":":
            return int(rest)
        if kind == b"$":
            size = int(rest)
            if size < 0:
                return None
            data = self.file.read(size + 2)
            return data[:-2]
        if kind == b"*":
            size = int(rest)
            if size < 0:
                return None
            return [self._read() for _ in range(size)]
        raise ConnectionError(f"unexpected reply type {kind!r}")

    def call(self, *args):
        self.sock.sendall(_encode(args))
        reply = self._read()
        if isinstance(reply, ReplyError):
            raise reply
        return reply

    def pipeline(self, commands):
        """Send many commands in one write; return replies (errors included)."""
        if not commands:
            return []
        self.sock.sendall(b"".join(_encode(c) for c in commands))
        return [self._read() for _ in commands]


# --- Cluster routing -------------------------------------------------------------

def _crc16(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def key_slot(key: bytes | str) -> int:
    if isinstance(key, str):
        key = key.encode()
    start = key.find(b"{")
    if start >= 0:
        end = key.find(b"}", start + 1)
        if end > start + 1:
            key = key[start + 1:end]
    return _crc16(key) % 16384


class Cluster:
    """Slot-aware access to every primary of a cluster."""

    def __init__(self, seed: str):
        seed_conn = Connection(seed)
        self.slots = [None] * 16384
        self.nodes: dict[str, Connection] = {}
        for start, end, primary, *_ in seed_conn.call("CLUSTER", "SLOTS"):
            host = primary[0].decode()
            if host not in self.nodes:
                self.nodes[host] = seed_conn if host == seed else Connection(host)
            for slot in range(start, end + 1):
                self.slots[slot] = host
        if seed not in self.nodes:
            seed_conn.close()

    def node_for(self, key) -> Connection:
        return self.nodes[self.slots[key_slot(key)]]

    def primaries(self) -> list[Connection]:
        return list(self.nodes.values())


def open_topology(entry: str):
    """Return (primaries, router) for the scenario's topology.

    router(key) gives the connection that owns key.
    """
    if os.environ.get("TOPOLOGY") == "cluster":
        cluster = Cluster(entry)
        return cluster.primaries(), cluster.node_for
    conn = Connection(entry)
    return [conn], lambda _key: conn
