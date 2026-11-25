"""POST /runs/{run_id}/rollback (spec 20)."""

import logging
import uuid

import pytest

from app import ghl
from tests.test_ghl import http_error, live  # noqa: F401  (live is a fixture)


def step(run, name):
    return next(s for s in run["steps"] if s["step_name"] == name)


def rollback(client, run_id):
    return client.post(f"/runs/{run_id}/rollback")


@pytest.fixture
def deletes(monkeypatch):
    """Mock-mode delete_location that records the IDs it was asked to delete."""
    calls = []
    monkeypatch.setattr(ghl, "delete_location", lambda location_id, run_id: calls.append(location_id))
    return calls


@pytest.fixture
def full_run(client, new_run):
    """A run with GHL, ClickUp, Drive and welcome all succeeded."""
    run_id = new_run()["id"]
    client.post(f"/runs/{run_id}/steps/create-ghl-account")
    client.patch(f"/runs/{run_id}/steps/create-clickup-project", json={"status": "succeeded", "external_id": "cu_1"})
    client.patch(f"/runs/{run_id}/steps/create-drive-folder", json={"status": "succeeded", "external_id": "drv_1"})
    client.patch(f"/runs/{run_id}/steps/send-welcome-email", json={"status": "succeeded", "external_id": "msg_1"})
    return client.get(f"/runs/{run_id}").json()


def test_deletes_ghl_and_returns_ids_to_undo(client, full_run, deletes):
    res = rollback(client, full_run["id"])
    assert res.status_code == 200
    run = res.json()
    location_id = step(full_run, "create-ghl-account")["external_id"]
    assert deletes == [location_id]
    assert run["status"] == "rolled_back"
    assert step(run, "create-ghl-account")["status"] == "rolled_back"
    assert step(run, "create-ghl-account")["external_id"] == location_id  # kept for the record
    assert run["undone"] == ["create-ghl-account"]
    assert run["to_undo"] == {"create-clickup-project": "cu_1", "create-drive-folder": "drv_1"}
    assert step(run, "send-welcome-email")["status"] == "succeeded"  # an email can't be unsent


def test_second_call_deletes_nothing_and_still_lists_what_n8n_has_not_undone(client, full_run, deletes):
    rollback(client, full_run["id"])
    res = rollback(client, full_run["id"])
    assert res.status_code == 200
    assert len(deletes) == 1
    assert res.json()["undone"] == []
    assert res.json()["to_undo"] == {"create-clickup-project": "cu_1", "create-drive-folder": "drv_1"}


def test_n8n_rolled_back_reports_keep_run_rolled_back_and_drop_from_to_undo(client, full_run, deletes):
    run_id = full_run["id"]
    rollback(client, run_id)
    for name in ("create-clickup-project", "create-drive-folder"):
        run = client.patch(f"/runs/{run_id}/steps/{name}", json={"status": "rolled_back"}).json()
    assert run["status"] == "rolled_back"
    assert rollback(client, run_id).json()["to_undo"] == {"create-clickup-project": None, "create-drive-folder": None}


def test_steps_that_never_completed_are_skipped(client, new_run, deletes):
    run_id = new_run()["id"]  # all steps pending, no external IDs
    run = rollback(client, run_id).json()
    assert deletes == []
    assert run["undone"] == []
    assert run["to_undo"] == {"create-clickup-project": None, "create-drive-folder": None}
    assert run["status"] == "rolled_back"
    assert {s["status"] for s in run["steps"]} == {"pending"}


def test_drive_folder_saved_before_a_failed_share_is_still_undone(client, new_run, deletes):
    run_id = new_run()["id"]
    client.patch(f"/runs/{run_id}/steps/create-drive-folder", json={"status": "running", "external_id": "drv_2"})
    client.patch(f"/runs/{run_id}/steps/create-drive-folder", json={"status": "failed", "error": "share failed"})
    assert rollback(client, run_id).json()["to_undo"]["create-drive-folder"] == "drv_2"


@pytest.mark.parametrize("error, status, code", [
    (http_error(403, body=b'{"message": "scope missing"}'), 422, "ghl_rejected"),
    (http_error(429), 503, "ghl_rate_limited"),
])
def test_ghl_delete_failure_changes_nothing(client, new_run, live, error, status, code):
    run_id = new_run()["id"]
    client.post(f"/runs/{run_id}/steps/create-ghl-account")  # live fixture -> loc_test_1
    live.result = error
    res = rollback(client, run_id)
    assert res.status_code == status
    assert res.json()["code"] == code
    run = client.get(f"/runs/{run_id}").json()
    assert step(run, "create-ghl-account")["status"] == "succeeded"
    assert run["status"] == "running"
    live.result = {"success": True}  # retry once GHL recovers
    assert rollback(client, run_id).json()["undone"] == ["create-ghl-account"]


def test_logs_run_id(client, full_run, deletes, caplog):
    with caplog.at_level(logging.INFO, logger="clona"):
        rollback(client, full_run["id"])
    assert f"run_id={full_run['id']} rollback" in caplog.text


def test_unknown_run_is_404(client):
    res = rollback(client, uuid.uuid4())
    assert res.status_code == 404
    assert res.json()["code"] == "run_not_found"


def test_without_key_is_401(client, new_run):
    assert client.post(f"/runs/{new_run()['id']}/rollback", headers={"X-API-Key": ""}).status_code == 401
