"""Fixtures for the backend tests. They need the dev Postgres and Redis from docker-compose.yml.

Redis database 15 is used and wiped before each test, so the tests never touch dev data in database 0.
"""

import uuid

import pytest
import redis

TEST_REDIS = "redis://127.0.0.1:6379/15"


def _redis_up() -> bool:
    try:
        return redis.Redis.from_url(TEST_REDIS, socket_connect_timeout=0.5).ping()
    except redis.exceptions.ConnectionError:
        return False


if not _redis_up():
    pytest.skip("backend tests need Redis and Postgres: run `docker compose up -d`", allow_module_level=True)


class Clock:
    """A clock the tests move by hand. Starts at a fixed time so deadlines are easy to read."""

    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> float:
        self.t += seconds
        return self.t


@pytest.fixture
def clock(monkeypatch):
    from ads import store

    c = Clock()
    monkeypatch.setattr(store, "now", c)
    return c


@pytest.fixture
def r(settings):
    from ads import store

    settings.REDIS_URL = TEST_REDIS
    client = store.client()
    client.flushdb()
    yield client
    client.flushdb()


@pytest.fixture
def catalog(db):
    from ads.catalog import load_catalog

    load_catalog()


@pytest.fixture
def exp(r, catalog):
    """An active experiment at the prior."""
    from ads import experiments

    return experiments.create("test", "bots")


@pytest.fixture
def worker():
    from ads.worker import Worker

    return Worker()


@pytest.fixture
def user():
    return str(uuid.uuid4())


@pytest.fixture
def admin(settings):
    settings.ADMIN_KEY = "test-admin-key"
    return {"HTTP_X_ADMIN_KEY": "test-admin-key"}
