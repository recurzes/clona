import os
from pathlib import Path
from urllib.parse import urlparse

import psycopg
import pytest
from psycopg.rows import dict_row

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

# Must be set before the app is imported. DATABASE_URL is always overridden so
# tests can never touch a real database.
os.environ.setdefault("API_KEY", "test-key")
os.environ["GHL_MODE"] = "mock"  # tests that need live mode patch app.ghl and urlopen
os.environ["DATABASE_URL"] = TEST_DATABASE_URL or "postgresql://unused@localhost/unused"

MIGRATIONS = sorted((Path(__file__).parent.parent / "supabase" / "migrations").glob("*.sql"))


@pytest.fixture(scope="session")
def _schema():
    if not TEST_DATABASE_URL:
        pytest.skip("set TEST_DATABASE_URL to a local Postgres to run DB tests (see Phase B TESTING.md)")
    host = urlparse(TEST_DATABASE_URL).hostname
    if host not in ("localhost", "127.0.0.1"):
        pytest.exit(f"TEST_DATABASE_URL must point at localhost, got {host!r}: the tests wipe the database")
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as conn:
        conn.execute("drop schema public cascade")
        conn.execute("create schema public")
        for migration in MIGRATIONS:
            conn.execute(migration.read_text(encoding="utf-8"))


@pytest.fixture
def db(_schema):
    """Autocommit connection to an empty test database."""
    with psycopg.connect(TEST_DATABASE_URL, autocommit=True, row_factory=dict_row) as conn:
        conn.execute("truncate clients, onboarding_runs, run_steps cascade")
        yield conn


@pytest.fixture
def client(db):
    from fastapi.testclient import TestClient

    from app.main import app

    return TestClient(app, headers={"X-API-Key": os.environ["API_KEY"]})


@pytest.fixture
def new_run(client):
    def make(event_id="evt_test_1"):
        res = client.post("/runs", json={
            "stripe_event_id": event_id,
            "name": "Test Client",
            "email": "test.client@example.com",
            "stripe_customer_id": "cus_test_1",
            "plan": "starter",
        })
        assert res.status_code == 201, res.text
        return res.json()

    return make
