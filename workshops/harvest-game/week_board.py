"""Build the board of the last seven days from the daily boards, and print its top 5 and your best day.

    uv run python week_board.py [--name you]
"""

import argparse
import asyncio
from datetime import date

from rich.console import Console

from harvest.board import Board, connect, decode


async def main(name: str) -> None:
    board, today, console = Board(await connect()), date.today(), Console()
    key = await board.week(today)  # ZUNIONSTORE … AGGREGATE MAX, then EXPIRE 60
    ttl = await board.client.custom_command(["TTL", key])
    console.print(f"{key}: {await board.client.custom_command(['ZCARD', key]):,} players, TTL {ttl} s")
    for rank, (member, population) in enumerate(await board.top(5, key=key), 1):
        console.print(f"  {rank}. {member:<10} {population:>5,}")
    score = await board.client.custom_command(["ZSCORE", key, f"human:{name}"])
    console.print(f"your best day of the seven: {decode(float(score)):,}" if score else "you have not played in these seven days")
    await board.client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", default="you")
    asyncio.run(main(parser.parse_args().name))
