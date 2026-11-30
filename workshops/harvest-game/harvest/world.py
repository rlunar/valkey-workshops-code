"""The Harvest world: settlements gather food, wood and stone on an open map. No combat.

The simulation is plain Python and knows nothing about Valkey or the network:
server.py runs world.tick() ten times a second and writes the scores to Valkey.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field

WIDTH = HEIGHT = 4000
CELL = 200  # spatial grid cell, in world units
RESOURCE_VALUE = {"food": 1, "wood": 2, "stone": 3}
STRATEGIES = ("greedy", "wanderer", "farmer")


@dataclass
class Resource:
    id: int
    kind: str
    x: float
    y: float


@dataclass
class Settlement:
    id: str  # "bot:0001", or "human:<name>"
    name: str
    strategy: str  # greedy, wanderer, farmer, or human
    x: float
    y: float
    population: int = 10
    reached_at: float = 0.0  # world time when the population last grew, for tie-breaks
    heading: float = 0.0
    home: tuple[float, float] = (0.0, 0.0)
    steer: tuple[float, float] = (0.0, 0.0)  # a human's input, a unit vector or zero
    target: int | None = None

    radius: float = 0.0
    speed: float = 0.0  # world units per tick

    def __post_init__(self) -> None:
        self.grow(0)

    def grow(self, amount: int) -> None:
        """Bigger settlements cover more ground and move slower."""
        self.population += amount
        root = math.sqrt(self.population)
        self.radius = 6 + 1.3 * root
        self.speed = max(6.0, 22.0 - 0.9 * root)


@dataclass
class World:
    seed: int = 7
    resources_count: int = 1500
    rng: random.Random = field(init=False)
    time: float = 0.0  # seconds since the world started
    ticks: int = 0
    resources: dict[int, Resource] = field(default_factory=dict)
    settlements: dict[str, Settlement] = field(default_factory=dict)
    _grid: dict[tuple[int, int], set[int]] = field(default_factory=dict)
    _next_resource: int = 0

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        for _ in range(self.resources_count):
            self._spawn_resource()

    # ------------------------------------------------------------ setup
    def add_bots(self, count: int) -> None:
        for number in range(1, count + 1):
            strategy = STRATEGIES[number % len(STRATEGIES)]
            x, y = self.rng.uniform(0, WIDTH), self.rng.uniform(0, HEIGHT)
            bot = Settlement(f"bot:{number:04d}", f"Bot {number:04d}", strategy, x, y,
                             heading=self.rng.uniform(0, math.tau), home=(x, y))
            self.settlements[bot.id] = bot

    def add_human(self, name: str) -> Settlement:
        player_id = f"human:{name}"
        if player_id not in self.settlements:
            x, y = self.rng.uniform(WIDTH * 0.3, WIDTH * 0.7), self.rng.uniform(HEIGHT * 0.3, HEIGHT * 0.7)
            self.settlements[player_id] = Settlement(player_id, name, "human", x, y, reached_at=self.time, home=(x, y))
        return self.settlements[player_id]

    # ------------------------------------------------------------ resources and the grid
    @staticmethod
    def _cell(x: float, y: float) -> tuple[int, int]:
        return int(x // CELL), int(y // CELL)

    def _spawn_resource(self) -> None:
        kind = self.rng.choices(("food", "wood", "stone"), weights=(6, 3, 1))[0]
        resource = Resource(self._next_resource, kind, self.rng.uniform(0, WIDTH), self.rng.uniform(0, HEIGHT))
        self._next_resource += 1
        self.resources[resource.id] = resource
        self._grid.setdefault(self._cell(resource.x, resource.y), set()).add(resource.id)

    def _take(self, resource: Resource) -> None:
        del self.resources[resource.id]
        self._grid[self._cell(resource.x, resource.y)].discard(resource.id)
        self._spawn_resource()  # resources respawn elsewhere, so the map never runs out

    def resources_near(self, x: float, y: float, reach: float) -> list[Resource]:
        cx, cy = self._cell(x, y)
        span = int(reach // CELL) + 1
        found = []
        for gx in range(cx - span, cx + span + 1):
            for gy in range(cy - span, cy + span + 1):
                for rid in self._grid.get((gx, gy), ()):
                    resource = self.resources[rid]
                    if abs(resource.x - x) <= reach and abs(resource.y - y) <= reach:
                        found.append(resource)
        return found

    # ------------------------------------------------------------ the tick
    def tick(self, dt: float = 0.1) -> list[Settlement]:
        """Advance the world; return the settlements whose population changed."""
        self.time += dt
        self.ticks += 1
        changed: dict[str, Settlement] = {}
        for settlement in self.settlements.values():
            dx, dy = self._steer(settlement)
            settlement.x = min(WIDTH, max(0.0, settlement.x + dx * settlement.speed))
            settlement.y = min(HEIGHT, max(0.0, settlement.y + dy * settlement.speed))
            for resource in self.resources_near(settlement.x, settlement.y, settlement.radius):
                if math.hypot(resource.x - settlement.x, resource.y - settlement.y) <= settlement.radius:
                    settlement.grow(RESOURCE_VALUE[resource.kind])
                    settlement.reached_at = self.time
                    if settlement.target == resource.id:
                        settlement.target = None
                    self._take(resource)
                    changed[settlement.id] = settlement
        self._separate()
        return list(changed.values())

    def _steer(self, s: Settlement) -> tuple[float, float]:
        if s.strategy == "human":
            return s.steer
        if s.strategy == "wanderer" or (s.strategy == "farmer" and self.rng.random() < 0.02):
            s.heading += self.rng.uniform(-0.35, 0.35)
            if s.strategy == "farmer":  # farmers drift back towards home
                s.heading = math.atan2(s.home[1] - s.y, s.home[0] - s.x) + self.rng.uniform(-1.2, 1.2)
            if s.x <= 0 or s.x >= WIDTH or s.y <= 0 or s.y >= HEIGHT:
                s.heading = math.atan2(HEIGHT / 2 - s.y, WIDTH / 2 - s.x)
            # A wanderer looks around every fifth tick only; that keeps 1,000 bots cheap.
            looks = s.strategy == "wanderer" and (self.ticks + s.population) % 5 == 0
            near = self.resources_near(s.x, s.y, 120) if looks else None
            if near:
                return self._towards(s, min(near, key=lambda r: (r.x - s.x) ** 2 + (r.y - s.y) ** 2))
            return math.cos(s.heading), math.sin(s.heading)
        # greedy, and farmers most of the time: the nearest resource within reach (farmers: near home)
        if s.target not in self.resources:
            cx, cy = (s.x, s.y) if s.strategy == "greedy" else s.home
            near = self.resources_near(cx, cy, 300)
            s.target = min(near, key=lambda r: (r.x - s.x) ** 2 + (r.y - s.y) ** 2).id if near else None
        if s.target is None:
            return math.cos(s.heading), math.sin(s.heading)
        return self._towards(s, self.resources[s.target])

    @staticmethod
    def _towards(s: Settlement, r: Resource) -> tuple[float, float]:
        dx, dy = r.x - s.x, r.y - s.y
        distance = math.hypot(dx, dy) or 1.0
        step = min(1.0, distance / s.speed)  # do not overshoot
        return dx / distance * step, dy / distance * step

    def _separate(self) -> None:
        """Settlements that touch push each other apart; nobody is harmed."""
        grid: dict[tuple[int, int], list[Settlement]] = {}
        for s in self.settlements.values():
            grid.setdefault(self._cell(s.x, s.y), []).append(s)
        for (cx, cy), members in grid.items():
            for i, a in enumerate(members):
                # Each pair once: the rest of this cell, and the four cells ahead of it.
                others = members[i + 1:] + [o for key in ((cx + 1, cy - 1), (cx + 1, cy), (cx + 1, cy + 1), (cx, cy + 1))
                                            for o in grid.get(key, ())]
                for b in others:
                    dx, dy = b.x - a.x, b.y - a.y
                    distance = math.hypot(dx, dy) or 0.01
                    overlap = a.radius + b.radius - distance
                    if overlap > 0:
                        push = overlap / 2 / distance
                        a.x, a.y = a.x - dx * push, a.y - dy * push
                        b.x, b.y = b.x + dx * push, b.y + dy * push

    # ------------------------------------------------------------ what a player sees
    def view(self, x: float, y: float, half_width: float = 700, half_height: float = 450) -> dict:
        reach = max(half_width, half_height)
        resources = [(r.kind[0], round(r.x), round(r.y)) for r in self.resources_near(x, y, reach)
                     if abs(r.x - x) <= half_width and abs(r.y - y) <= half_height]
        settlements = [(s.id, s.name, s.strategy, round(s.x), round(s.y), round(s.radius, 1), s.population)
                       for s in self.settlements.values()
                       if abs(s.x - x) <= half_width + 60 and abs(s.y - y) <= half_height + 60]
        return {"resources": resources, "settlements": settlements}
