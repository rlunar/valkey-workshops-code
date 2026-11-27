"""setup_env.py targets the workshop's Valkey Bundle on the instance and the Compose server elsewhere."""

import os
from pathlib import Path
import stat
import sys

from dotenv import dotenv_values
import pytest

LAB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(LAB))
import setup_env  # noqa: E402


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    for name in ("VALKEY_ENV_FILE", "WORKSHOP_ENV_FILE", "WORKSHOP_CREDENTIALS_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    env_file = tmp_path / ".env"
    monkeypatch.setenv("VALKEY_ENV_FILE", str(env_file))
    return tmp_path, env_file


def test_on_the_instance_it_uses_valkey_bundle_and_the_provisioned_password(isolated):
    tmp_path, env_file = isolated
    workshop = tmp_path / "home" / "workshop"
    workshop.mkdir(parents=True)
    (workshop / ".valkey.env").write_text("VALKEY_PASSWORD=provisioned-secret\nVALKEYCLI_AUTH=provisioned-secret\n")
    setup_env.main()
    values = dotenv_values(env_file)
    assert values["VALKEY_PORT"] == "16379"
    assert values["VALKEY_PASSWORD"] == "provisioned-secret"
    assert stat.S_IMODE(os.stat(env_file).st_mode) == 0o600


def test_elsewhere_it_generates_a_password_for_the_compose_server(isolated):
    _, env_file = isolated
    setup_env.main()
    values = dotenv_values(env_file)
    assert values["VALKEY_PORT"] == "6381"
    assert len(values["VALKEY_PASSWORD"]) == 48


def test_an_existing_file_is_kept(isolated):
    _, env_file = isolated
    env_file.write_text("VALKEY_PASSWORD=mine\n")
    setup_env.main()
    assert env_file.read_text() == "VALKEY_PASSWORD=mine\n"
