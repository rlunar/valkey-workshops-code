"""The Harvest game server: an authoritative tick ten times a second, bots, WebSockets, and the board in Valkey."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import time
from datetime import date
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from .board import Board, connect, encode
from .world import World

LOGGER = logging.getLogger("harvest")
STATIC = Path(__file__).resolve().parent.parent / "static"
TICK = 0.1  # seconds
NAME = re.compile(r"^[A-Za-z0-9_-]{1,16}$")


class Game:
    """The world, its Valkey board, and the WebSocket clients watching it."""

    def __init__(self, bots: int) -> None:
        self.world = World()
        self.world.add_bots(bots)
        self.board: Board | None = None
        self.subscriber = None
        self.latest_event: dict = {}
        self.tick_ms = 0.0
        self.push_ms = 0.0

    async def start(self) -> None:
        self.board = Board(await connect())
        self.subscriber = await connect(subscribe=True)
        await self.board.new_game()
        bots = [(s.id, s.name, s.strategy) for s in self.world.settlements.values()]
        await self.board.register(bots, date.today())
        await self.board.push({s.id: encode(s.population, s.reached_at) for s in self.world.settlements.values()}, date.today())

    async def run(self) -> None:
        """The tick: move everyone, push the scores that changed, and publish the top 10 once a second."""
        next_tick, ticks = time.monotonic(), 0
        while True:
            started = time.perf_counter()
            changed = self.world.tick(TICK)
            self.tick_ms = (time.perf_counter() - started) * 1000
            started = time.perf_counter()
            try:
                await self.board.push({s.id: encode(s.population, s.reached_at) for s in changed}, date.today())
                ticks += 1
                if ticks % 10 == 0:
                    await self.board.publish({"top": await self.board.top(10), **await self.board.stats(date.today()),
                                              "tick_ms": round(self.tick_ms, 1), "push_ms": round(self.push_ms, 1)})
            except Exception as error:  # Valkey unreachable: the game goes on, the board catches up later
                LOGGER.warning("board update failed: %s", type(error).__name__)
            self.push_ms = (time.perf_counter() - started) * 1000
            next_tick += TICK
            await asyncio.sleep(max(0.0, next_tick - time.monotonic()))

    async def listen(self) -> None:
        """Every game server subscribes to the events channel; the latest message is what clients see."""
        while True:
            message = await self.subscriber.get_pubsub_message()
            self.latest_event = json.loads(message.message)


def create_app(bots: int | None = None) -> FastAPI:
    game = Game(bots if bots is not None else int(os.environ.get("HARVEST_BOTS", "1000")))

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        await game.start()
        tasks = [asyncio.create_task(game.run()), asyncio.create_task(game.listen())]
        yield
        for task in tasks:
            task.cancel()
        await game.board.client.close()
        await game.subscriber.close()

    app = FastAPI(lifespan=lifespan)
    app.state.game = game
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/api/board")
    async def board() -> JSONResponse:
        """The latest event the server received on the events channel: top 10 and counters."""
        return JSONResponse(game.latest_event)

    @app.websocket("/ws")
    async def play(websocket: WebSocket, name: str = "you") -> None:
        if not NAME.match(name):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        me = game.world.add_human(name)
        await game.board.register([(me.id, me.name, "human")], date.today())

        async def receive() -> None:
            while True:
                data = json.loads(await websocket.receive_text())
                dx, dy = float(data.get("dx", 0)), float(data.get("dy", 0))
                length = (dx * dx + dy * dy) ** 0.5
                me.steer = (dx / length, dy / length) if length > 0.05 else (0.0, 0.0)

        receiver = asyncio.create_task(receive())
        try:
            ticks = 0
            while not receiver.done():
                view = game.world.view(me.x, me.y)
                message = {"t": "view", "me": [round(me.x), round(me.y), round(me.radius, 1), me.population], **view}
                if ticks % 10 == 0:  # once a second: the board as Valkey has it
                    rank, around = await game.board.around(me.id)
                    message.update(t="view+board", board=game.latest_event, rank=rank, around=around)
                await websocket.send_text(json.dumps(message, separators=(",", ":")))
                ticks += 1
                await asyncio.sleep(TICK)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            receiver.cancel()
            me.steer = (0.0, 0.0)  # the settlement stays on the map and on the board

    return app
