"""Play Harvest from the terminal: join as a player and steer to the nearest resource you can see.

    uv run python play_bot.py --name you --seconds 60

It uses the same WebSocket as the browser page, so the server cannot tell the
difference. Use it to fill the board while you read it in Valkey Admin.
"""

import argparse
import asyncio
import json
import math
import os

import websockets
from dotenv import load_dotenv
from rich.console import Console


async def play(url: str, seconds: float) -> dict:
    last: dict = {}
    async with websockets.connect(url) as socket:
        loop = asyncio.get_running_loop()
        end = loop.time() + seconds
        while loop.time() < end:
            state = json.loads(await socket.recv())
            x, y, _, _ = state["me"]
            if state["resources"]:  # the nearest food, wood or stone in view
                _, rx, ry = min(state["resources"], key=lambda r: (r[1] - x) ** 2 + (r[2] - y) ** 2)
                dx, dy = rx - x, ry - y
                length = math.hypot(dx, dy) or 1
                await socket.send(json.dumps({"dx": dx / length, "dy": dy / length}))
            if "board" in state:
                last = state
    return last


def main() -> None:
    load_dotenv(os.environ.get("WORKSHOP_ENV_FILE", ".env"), override=False)
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--name", default="you")
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--port", type=int, default=int(os.environ.get("HARVEST_PORT", "8086")))
    args = parser.parse_args()
    state = asyncio.run(play(f"ws://127.0.0.1:{args.port}/ws?name={args.name}", args.seconds))
    console = Console()
    console.print(f"{args.name}: population {state['me'][3]:,}, rank {state['rank']:,} of {state['board'].get('on_board', 0):,}")
    for rank, member, population in state["around"]:
        console.print(f"  {rank:>5,}  {member:<12} {population:>6,}")


if __name__ == "__main__":
    main()
