"""An online shop's traffic against Valkey, to measure before you benchmark.

  uv run python workload.py [--seconds 20] [--clients 20]

Each request is one product page view, as a web server would serve it:

  GET perf:product:<id>                  the page, cached as JSON (cache-aside)
  SET perf:product:<id> <json> EX 300    only on a miss
  HGETALL perf:session:<id>              the shopper's session
  HSET perf:session:<id> last_seen <t>   ... updated on every request
  EXPIRE perf:session:<id> 1800          ... and kept alive 30 minutes
  ZINCRBY perf:top-products 1 <id>       count the view
  ZRANGE perf:top-products 0 9 REV ...   the home page's top 10, every 20th request
  ZRANGE perf:top-products 0 -1 ...      a back-office export of every product, every 5,000th request

Popular products are viewed far more often than the rest (half the views go to 156 of the
10,000), as in a real shop. --clients tasks share one GLIDE client,
which sends their commands over one connection, as an application server would.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import time
from collections import Counter

from glide import ExpirySet, ExpiryType, RangeByIndex
from rich.table import Table

from common import PRODUCTS, SESSIONS, TOP, connect, console, latency_row

CATALOG = 10_000
SHOPPERS = 2_000
PAGE_TTL = 300
SESSION_TTL = 1_800


def product_id(rng: random.Random) -> int:
    """A skewed choice: P(id < x * CATALOG) = x ** (1/6), so half the views go to the 156 lowest ids (0.5 ** 6 = 1.56%)."""
    return int(CATALOG * rng.random() ** 6)


def product_page(pid: int) -> str:
    """The product as the database would return it: about 700 to 900 bytes of JSON."""
    r = random.Random(pid)
    words = [r.choice(["fresh", "organic", "classic", "large", "small", "local", "dark", "roasted", "sweet", "spiced"])
             for _ in range(r.randint(90, 120))]
    return json.dumps({"id": pid, "name": f"Product {pid}", "price": round(r.uniform(1, 200), 2),
                       "stock": r.randint(0, 500), "description": " ".join(words)})


async def request(client, rng: random.Random, n: int, sent: Counter) -> None:
    pid, sid = product_id(rng), rng.randrange(SHOPPERS)
    page = await client.get(f"{PRODUCTS}{pid}")
    sent["GET"] += 1
    if page is None:  # a miss: read the database, then cache the page for 5 minutes
        await client.set(f"{PRODUCTS}{pid}", product_page(pid), expiry=ExpirySet(ExpiryType.SEC, PAGE_TTL))
        sent["SET"] += 1
    session = f"{SESSIONS}{sid}"
    await client.hgetall(session)
    await client.hset(session, {"user": f"shopper-{sid}", "last_seen": str(int(time.time()))})
    await client.expire(session, SESSION_TTL)
    await client.zincrby(TOP, 1, str(pid))
    sent.update(["HGETALL", "HSET", "EXPIRE", "ZINCRBY"])
    if n % 20 == 0:  # the home page
        await client.zrange_withscores(TOP, RangeByIndex(0, 9), reverse=True)
        sent["ZRANGE"] += 1
    if n % 5_000 == 0:  # the back-office export: every member, one big reply
        await client.zrange_withscores(TOP, RangeByIndex(0, -1))
        sent["ZRANGE"] += 1


async def shopper_task(client, seed: int, deadline: float, counter: list[int], sent: Counter, latencies: list[float]) -> None:
    rng = random.Random(seed)
    while time.monotonic() < deadline:
        counter[0] += 1
        start = time.perf_counter()
        await request(client, rng, counter[0], sent)
        latencies.append((time.perf_counter() - start) * 1000)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seconds", type=float, default=20, help="how long to run")
    parser.add_argument("--clients", type=int, default=20, help="concurrent requests (tasks sharing one GLIDE client)")
    args = parser.parse_args()

    client = await connect("perf-workload")
    sent, latencies, counter = Counter(), [], [0]
    deadline = time.monotonic() + args.seconds
    console.print(f"{args.clients} concurrent shoppers for {args.seconds:g} s ...")
    await asyncio.gather(*(shopper_task(client, 18 + i, deadline, counter, sent, latencies) for i in range(args.clients)))
    await client.close()

    total = sum(sent.values())
    table = Table(title=f"{len(latencies):,} requests in {args.seconds:g} s ({len(latencies) / args.seconds:,.0f} requests/s)")
    table.add_column("command")
    table.add_column("sent", justify="right")
    table.add_column("share", justify="right")
    for name, count in sent.most_common():
        table.add_row(name, f"{count:,}", f"{count / total:.1%}")
    console.print(table)
    row = latency_row(latencies)
    console.print("request latency (ms): " + "  ".join(f"{k} {v:.2f}" for k, v in row.items()))


if __name__ == "__main__":
    asyncio.run(main())
