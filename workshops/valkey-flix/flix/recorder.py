"""Send commands to Valkey and remember each one with its latency.

Every panel of the app shows the commands it sent, exactly as you would type
them in valkey-cli or Valkey Admin, and how long the reply took. Grouping uses
`with valkey.section("Trending")`.
"""

from __future__ import annotations

import time
from collections.abc import Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

from glide_sync import Batch


@dataclass
class Call:
    section: str
    command: str
    ms: float
    error: str | None = None


def decode(value):
    """Bytes to str all the way down; GLIDE returns bytes for every string."""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, list):
        return [decode(v) for v in value]
    if isinstance(value, (set, frozenset)):  # SMEMBERS and friends; sorted so pages are stable
        return sorted(decode(v) for v in value)
    if isinstance(value, dict):
        return {decode(k): decode(v) for k, v in value.items()}
    return value


def shown(args: Sequence) -> str:
    """One command as valkey-cli would take it: quote arguments with spaces or quotes."""
    out = []
    for a in args:
        # Bytes outside UTF-8 (such as \xff, the end of a BYLEX range) print escaped.
        s = a.decode("utf-8", "backslashreplace") if isinstance(a, bytes) else str(a)
        if not s or any(c in s for c in ' "\'\\'):
            s = '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'
        out.append(s)
    return " ".join(out)


def as_map(reply) -> dict:
    """HGETALL and friends: RESP3 gives a dict, RESP2 a flat [field, value, ...] list."""
    if isinstance(reply, dict):
        return reply
    if not reply:
        return {}
    return dict(zip(reply[0::2], reply[1::2]))


def entries(reply) -> list[tuple[str, dict]]:
    """XRANGE / XREVRANGE: GLIDE gives {id: [[field, value], ...]}; raw RESP gives [[id, [f, v, ...]], ...]."""
    if isinstance(reply, dict):
        items = reply.items()
    else:
        items = [(e[0], e[1]) for e in reply or []]
    out = []
    for entry_id, fields in items:
        if fields and isinstance(fields[0], list):
            out.append((entry_id, {f: val for f, val in fields}))
        else:
            out.append((entry_id, as_map(fields)))
    return out


def with_scores(reply) -> list[tuple[str, float]]:
    """ZRANGE ... WITHSCORES: RESP2 flat list, RESP3 list of pairs or a dict."""
    if isinstance(reply, dict):
        return [(k, float(v)) for k, v in reply.items()]
    if reply and isinstance(reply[0], list):
        return [(m, float(s)) for m, s in reply]
    return [(m, float(s)) for m, s in zip(reply[0::2], reply[1::2])]


@dataclass
class Valkey:
    client: object
    calls: list[Call] = field(default_factory=list)
    current: str = "App"

    @contextmanager
    def section(self, name: str):
        previous, self.current = self.current, name
        try:
            yield
        finally:
            self.current = previous

    def run(self, *args):
        started = time.perf_counter()
        try:
            reply = self.client.custom_command([a if isinstance(a, bytes) else str(a) for a in args])
        except Exception as error:  # shown in the panel, then re-raised
            self.calls.append(Call(self.current, shown(args), (time.perf_counter() - started) * 1000, str(error)))
            raise
        self.calls.append(Call(self.current, shown(args), (time.perf_counter() - started) * 1000))
        return decode(reply)

    def pipeline(self, commands: Iterable[Sequence], *, atomic: bool = False) -> list:
        """Several commands in one round trip (a pipeline), or as MULTI/EXEC when atomic."""
        commands = [[a if isinstance(a, bytes) else str(a) for a in c] for c in commands]
        if not commands:
            return []
        batch = Batch(is_atomic=atomic)
        for c in commands:
            batch.custom_command(c)
        started = time.perf_counter()
        replies = self.client.exec(batch, raise_on_error=False)
        ms = (time.perf_counter() - started) * 1000
        label = "MULTI … EXEC" if atomic else "pipeline"
        body = "\n".join(shown(c) for c in commands)
        self.calls.append(Call(self.current, f"# {label}, {len(commands)} commands, one round trip\n{body}", ms))
        return [None if isinstance(r, Exception) else decode(r) for r in (replies or [None] * len(commands))]

    def in_section(self, name: str) -> list[Call]:
        return [c for c in self.calls if c.section == name]
