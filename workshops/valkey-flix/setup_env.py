"""Write the app's private .env without printing or replacing credentials.

On the workshop instance the bootstrap writes the Valkey password to
~/workshop/.valkey.env and runs Valkey Bundle on 127.0.0.1:16379, the server the
Core data structures lessons use; the app reads the same keys. On your own
machine there is no such file, so the app generates a random password for its
own Compose server on 127.0.0.1:6382.
"""

import os
import secrets
from pathlib import Path

from dotenv import dotenv_values
from rich.console import Console

WORKSHOP_PORT = 16379
COMPOSE_PORT = 6382


def provisioned_password() -> str | None:
    """The workshop instance's Valkey password, if this runs on the instance."""
    explicit = os.environ.get("WORKSHOP_CREDENTIALS_FILE")
    path = Path(explicit).expanduser() if explicit else Path.home() / "workshop" / ".valkey.env"
    if not path.is_file():
        return None
    return dotenv_values(path).get("VALKEY_PASSWORD") or None


def main() -> None:
    selected = os.environ.get("WORKSHOP_ENV_FILE")
    path = Path(selected).expanduser() if selected else Path(__file__).with_name(".env")
    if path.exists():
        Console().print(f"Using existing configuration: {path.name}")
        return
    password = provisioned_password()
    port = WORKSHOP_PORT if password else COMPOSE_PORT
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as output:
        output.write("COMPOSE_PROJECT_NAME=valkey-flix\n")
        output.write(f"VALKEY_HOST=127.0.0.1\nVALKEY_PORT={port}\nVALKEY_USERNAME=default\n")
        output.write("VALKEY_TLS=false\n")
        output.write("TMDB_DATASET_DIR=~/workshop/datasets/tmdb-movies/build/dataset\n")
        output.write(f"VALKEY_PASSWORD={password or secrets.token_hex(24)}\n")
    where = f"the workshop's Valkey Bundle on 127.0.0.1:{port}" if password else f"a new Compose server on 127.0.0.1:{port}"
    Console().print(f"Created {path.name} (private, mode 0600) for {where}.")


if __name__ == "__main__":
    main()
