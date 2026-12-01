"""POST /runs/{run_id}/steps/create-ghl-account (specs 11 and 12)."""

import uuid

import pytest

from app import ghl
from tests.test_ghl import http_error, live  # noqa: F401  (live is a fixture)


def ghl_step(run):
    return next(s for s in run["steps"] if s["step_name"] == "create-ghl-account")


def create(client, run_id):
    return client.post(f"/runs/{run_id}/steps/create-ghl-account")


@pytest.fixture
def counted(monkeypatch):
    """Mock-mode create_location that counts calls."""
    calls = []
    real = ghl.create_location

    def wrapper(name, run_id):
        calls.append(name)
        return real(name, run_id)

    monkeypatch.setattr(ghl, "create_location", wrapper)
    return calls


# Spec 11: create once, return the stored ID on repeat

def test_creates_sub_account_and_stores_id(client, new_run, counted):
    run = create(client, new_run()["id"]).json()
    step = ghl_step(run)
    assert step["status"] == "succeeded"
    assert step["external_id"].startswith("mock_")
    assert step["attempts"] == 1
    assert run["client"]["ghl_location_id"] == step["external_id"]
    assert run["status"] == "running"
    assert counted == ["Test Client"]  # sub-account named after the client


def test_repeat_call_returns_stored_id_without_calling_ghl(client, new_run, counted):
    run_id = new_run()["id"]
    first = create(client, run_id).json()
    second = create(client, run_id)
    assert second.status_code == 200
    assert ghl_step(second.json())["external_id"] == ghl_step(first)["external_id"]
    assert ghl_step(second.json())["attempts"] == 1
    assert len(counted) == 1


def test_skipped_step_is_not_created(client, new_run, counted):
    run_id = new_run()["id"]
    client.patch(f"/runs/{run_id}/steps/create-ghl-account", json={"status": "skipped"})
    assert create(client, run_id).status_code == 200
    assert counted == []


def test_step_is_recorded_running_before_the_ghl_call(client, new_run, db, monkeypatch):
    run_id = new_run()["id"]
    seen = {}

    def peek(name, rid):
        seen["status"] = db.execute(
            "select status from run_steps where run_id = %s and step_name = 'create-ghl-account'", (run_id,)
        ).fetchone()["status"]
        return "loc_test_1"

    monkeypatch.setattr(ghl, "create_location", peek)
    create(client, run_id)
    assert seen["status"] == "running"  # visible from another connection, so it was committed


def test_unknown_run_is_404(client):
    res = create(client, uuid.uuid4())
    assert res.status_code == 404
    assert res.json()["code"] == "run_not_found"


def test_without_key_is_401(client, new_run):
    run_id = new_run()["id"]
    assert client.post(f"/runs/{run_id}/steps/create-ghl-account", headers={"X-API-Key": ""}).status_code == 401


def test_live_success_stores_real_location_id(client, new_run, live):
    run = create(client, new_run()["id"]).json()
    assert ghl_step(run)["external_id"] == "loc_test_1"
    assert run["client"]["ghl_location_id"] == "loc_test_1"


# Spec 12: rate limits and timeouts -> 503 with a retry hint; bad requests -> 422

@pytest.mark.parametrize("error, code", [
    (http_error(429), "ghl_rate_limited"),
    (TimeoutError("read timed out"), "ghl_timeout"),
    (http_error(503), "ghl_unavailable"),
])
def test_retryable_ghl_failure_is_503_with_retry_after(client, new_run, live, error, code):
    live.result = error
    res = create(client, new_run()["id"])
    assert res.status_code == 503
    assert res.json()["code"] == code
    assert int(res.headers["Retry-After"]) > 0


def test_bad_request_is_422_without_retry_hint(client, new_run, live):
    live.result = http_error(400, body=b'{"message": "companyId is required"}')
    res = create(client, new_run()["id"])
    assert res.status_code == 422
    assert res.json()["code"] == "ghl_rejected"
    assert "Retry-After" not in res.headers


def test_failure_is_saved_on_step_and_run(client, new_run, live):
    run_id = new_run()["id"]
    live.result = http_error(429)
    create(client, run_id)
    run = client.get(f"/runs/{run_id}").json()
    step = ghl_step(run)
    assert (step["status"], step["attempts"]) == ("failed", 1)
    assert step["last_error"] == "ghl_rate_limited: GHL rate limit hit"
    assert (run["status"], run["error"]) == ("failed", step["last_error"])


def test_retry_after_failure_succeeds(client, new_run, live):
    run_id = new_run()["id"]
    live.result = TimeoutError("read timed out")
    assert create(client, run_id).status_code == 503
    live.result = {"id": "loc_test_2"}
    run = create(client, run_id).json()
    step = ghl_step(run)
    assert (step["status"], step["external_id"], step["attempts"]) == ("succeeded", "loc_test_2", 2)
    assert (run["status"], run["error"]) == ("running", None)
