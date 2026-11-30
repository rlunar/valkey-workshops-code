"""Fill the daily boards of the six days before today, as if the game had run every day, for the seven-day board.

    uv run python seed_history.py

Each day gets the 1,000 bots and the player "you" with seeded, repeatable
populations, and the TTL that day's board would have left.
"""

import asyncio
import random
from datetime import date, timedelta

from glide import Batch
from rich.console import Console

from harvest.board import DAY_TTL, connect, day_board, encode


async def main() -> None:
    client = await connect()
    today, console = date.today(), Console()
    for offset in range(1, 7):
        day = today - timedelta(days=offset)
        rng = random.Random(day.toordinal())  # the same populations every time for the same day
        members = {f"bot:{n:04d}": encode(rng.randint(10, 400), rng.uniform(0, 3600)) for n in range(1, 1001)}
        members["human:you"] = encode(rng.randint(150, 450), rng.uniform(0, 3600))
        batch = Batch(is_atomic=False)
        batch.custom_command(["ZADD", day_board(day), *(p for m, s in members.items() for p in (repr(s), m))])
        batch.custom_command(["EXPIRE", day_board(day), str(DAY_TTL - offset * 86400)])
        await client.exec(batch, raise_on_error=True)
        console.print(f"{day_board(day)}: {len(members):,} players, you {int(members['human:you']):,}")
    await client.close()


if __name__ == "__main__":
    asyncio.run(main())
