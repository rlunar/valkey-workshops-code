import os
from uuid import uuid4

from dotenv import load_dotenv
import pytest
from sqlalchemy import text

from core import get_cache_client, get_db_engine


@pytest.fixture
def cache(monkeypatch):
    load_dotenv(os.environ.get("WORKSHOP_ENV_FILE", ".env"))
    if not (os.getenv("VALKEY_PASSWORD") or os.getenv("CACHE_PASSWORD")):
        pytest.skip("Configure an authenticated workshop Valkey instance")
    monkeypatch.setenv("CACHE_KEY_PREFIX", f"baseline:test:{uuid4().hex}:")
    instance = get_cache_client()
    assert instance.client.ping() == b"PONG"
    yield instance
    instance.flush_all()
    instance.close()


FLIGHT_ID = 115


@pytest.fixture
def database():
    """The workshop's PostgreSQL airline database (DB_* settings).

    Tests change flight 115 only; this fixture puts its times back and deletes
    the audit rows the tests wrote, so the shared data stays as provisioned.
    """
    load_dotenv(os.environ.get("WORKSHOP_ENV_FILE", ".env"))
    if not os.getenv("DB_PASSWORD"):
        pytest.skip("Configure the workshop PostgreSQL database (DB_PASSWORD)")
    engine = get_db_engine()
    with engine.connect() as connection:
        original = connection.execute(
            text("SELECT scheduled_departure, scheduled_arrival FROM flights WHERE flight_id = :id"),
            {"id": FLIGHT_ID},
        ).one()
        last_change = connection.execute(
            text("SELECT COALESCE(MAX(change_id), 0) FROM flight_changes")
        ).scalar()
    yield engine
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE flights SET scheduled_departure = :d, scheduled_arrival = :a WHERE flight_id = :id"),
            {"d": original.scheduled_departure, "a": original.scheduled_arrival, "id": FLIGHT_ID},
        )
        connection.execute(
            text("DELETE FROM flight_changes WHERE change_id > :last AND flight_id = :id"),
            {"last": last_change, "id": FLIGHT_ID},
        )
    engine.dispose()
