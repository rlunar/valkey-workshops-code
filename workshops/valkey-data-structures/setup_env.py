"""Generate local configuration without printing or replacing credentials.

On the workshop instance the bootstrap writes the Valkey password to
~/workshop/.valkey.env and runs Valkey Bundle on 127.0.0.1:16379; the lab uses
that server (the one Valkey Admin's Workshop connection opens). On your own
machine there is no such file, so the lab generates a random password for its
own Compose server on 127.0.0.1:6381.
"""

import os
import secrets
from pathlib import Path

from dotenv import dotenv_values
from rich.console import Console

WORKSHOP_PORT = 16379
COMPOSE_PORT = 6381


def provisioned_password() -> str | None:
    """The workshop instance's Valkey password, if this runs on the instance."""
    explicit = os.environ.get("WORKSHOP_CREDENTIALS_FILE")
    path = Path(explicit).expanduser() if explicit else Path.home() / "workshop" / ".valkey.env"
    if not path.is_file():
        return None
    return dotenv_values(path).get("VALKEY_PASSWORD") or None


def main() -> None:
    selected = os.environ.get("VALKEY_ENV_FILE") or os.environ.get("WORKSHOP_ENV_FILE")
    path = Path(selected).expanduser() if selected else Path(__file__).with_name(".env")
    if path.exists():
        Console().print(f"Using existing configuration: {path.name}")
        return
    password = provisioned_password()
    port = WORKSHOP_PORT if password else COMPOSE_PORT
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "w") as output:
        output.write("COMPOSE_PROJECT_NAME=valkey-data-structures-lab\n")
        output.write("VALKEY_MODE=standalone\nVALKEY_NODES=\n")
        output.write(f"VALKEY_HOST=127.0.0.1\nVALKEY_PORT={port}\n")
        output.write("VALKEY_ADMIN_PORT=8082\nVALKEY_USERNAME=default\n")
        output.write("VALKEY_DATABASE=0\nVALKEY_REQUEST_TIMEOUT_MS=5000\n")
        output.write("VALKEY_CONNECTION_TIMEOUT_MS=3000\n")
        output.write("VALKEY_CLIENT_NAME=valkey-data-structures-workshop\n")
        output.write("VALKEY_TLS=false\nVALKEY_TLS_CA_CERT=\n")
        output.write("VALKEY_TLS_CLIENT_CERT=\nVALKEY_TLS_CLIENT_KEY=\n")
        output.write("VALKEY_KEY_PREFIX=ds\n")
        output.write(f"VALKEY_PASSWORD={password or secrets.token_hex(24)}\n")
    if password:
        Console().print(f"Created {path.name} for the workshop's Valkey Bundle on 127.0.0.1:{port}.")
    else:
        Console().print(f"Created {path.name} with private permissions and a random password.")


if __name__ == "__main__":
    main()
