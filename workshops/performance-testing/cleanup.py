"""Remove everything this module created on the Valkey Bundle, and restore the settings it changed.

  uv run python cleanup.py

  FT.DROPINDEX idx:perf:movies             the search index (lesson 5)
  UNLINK every perf:* key                  SCAN in batches of 1,000
  CONFIG SET io-threads 1                  lesson 3 raises it
  CONFIG SET commandlog-... defaults       lesson 1 lowers the thresholds
"""

from __future__ import annotations

import asyncio

from common import MOVIES_INDEX, PREFIX, connect, console, text

DEFAULTS = {
    "io-threads": "1",
    "commandlog-execution-slower-than": "10000",
    "commandlog-reply-larger-than": "1048576",
}


async def main() -> None:
    client = await connect("perf-cleanup", timeout_ms=30_000)
    if MOVIES_INDEX in {text(name) for name in await client.custom_command(["FT._LIST"])}:
        await client.custom_command(["FT.DROPINDEX", MOVIES_INDEX])
        console.print(f"dropped {MOVIES_INDEX}")
    deleted, cursor = 0, "0"
    while True:
        cursor, keys = await client.custom_command(["SCAN", cursor, "MATCH", f"{PREFIX}*", "COUNT", "1000"])
        if keys:
            deleted += await client.unlink(list(keys))
        cursor = text(cursor)
        if cursor == "0":
            break
    console.print(f"deleted {deleted:,} {PREFIX}* keys")
    for name, value in DEFAULTS.items():
        await client.custom_command(["CONFIG", "SET", name, value])
    console.print("restored " + ", ".join(f"{k} {v}" for k, v in DEFAULTS.items()))
    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
