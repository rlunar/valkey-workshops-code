"""Start the game server: uv run python -m harvest [--bots N] [--port P]."""

import argparse
import logging
import os

import uvicorn
from dotenv import load_dotenv
from rich.console import Console
from rich.logging import RichHandler

from .server import create_app


def main() -> None:
    load_dotenv(os.environ.get("WORKSHOP_ENV_FILE", ".env"), override=False)
    parser = argparse.ArgumentParser(description="Harvest game server")
    parser.add_argument("--bots", type=int, default=int(os.environ.get("HARVEST_BOTS", "1000")))
    parser.add_argument("--host", default=os.environ.get("HARVEST_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("HARVEST_PORT", "8086")))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(message)s", handlers=[RichHandler(show_path=False)])
    Console().print(f"[bold]Harvest[/bold] · {args.bots:,} bots · http://{args.host}:{args.port}")
    uvicorn.run(create_app(args.bots), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
