"""Remove everything this module created on the Valkey Bundle, and restore the setting it changed.

  uv run python cleanup.py

  FT.DROPINDEX idx:dm:movies, idx:dm:watch      the two indexes
  UNLINK every dm:* key                         SCAN in batches of 1,000
  search.max-nonvector-search-results-fetched   back to its default, 100000 (lesson 4 raises it)
"""

from __future__ import annotations

import asyncio

from common import MOVIES_INDEX, PREFIX, WATCH_INDEX, connect, console, text

FETCH_LIMIT = "search.max-nonvector-search-results-fetched"
FETCH_DEFAULT = "100000"


async def main() -> None:
    client = await connect("dm-cleanup", timeout_ms=120_000)
    existing = {text(name) for name in await client.custom_command(["FT._LIST"])}
    for index in (MOVIES_INDEX, WATCH_INDEX):
        if index in existing:
            await client.custom_command(["FT.DROPINDEX", index])
            console.print(f"dropped {index}")
    deleted, cursor = 0, "0"
    while True:
        cursor, keys = await client.custom_command(["SCAN", cursor, "MATCH", f"{PREFIX}*", "COUNT", "1000"])
        if keys:
            deleted += await client.unlink(list(keys))
        cursor = text(cursor)
        if cursor == "0":
            break
    console.print(f"deleted {deleted:,} {PREFIX}* keys")
    await client.custom_command(["CONFIG", "SET", FETCH_LIMIT, FETCH_DEFAULT])
    console.print(f"restored {FETCH_LIMIT} {FETCH_DEFAULT}")
    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
