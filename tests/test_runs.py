import logging
import uuid

STEPS = ["create-ghl-account", "create-clickup-project", "create-drive-folder", "send-welcome-email"]


# POST /runs (spec 05)

def test_create_run_returns_run_client_and_pending_steps(new_run):
    run = new_run()
    assert run["stripe_event_id"] == "evt_test_1"
    assert run["status"] == "pending"
    assert run["finished_at"] is None
    assert run["client"]["email"] == "test.client@example.com"
    assert run["client"]["stripe_customer_id"] == "cus_test_1"
    assert [s["step_name"] for s in run["steps"]] == STEPS
    assert {s["status"] for s in run["steps"]} == {"pending"}


def test_create_run_logs_run_id(new_run, caplog):
    with caplog.at_level(logging.INFO, logger="clona"):
        run = new_run()
    assert f"run_id={run['id']}" in caplog.text


def test_create_run_missing_fields_is_422(client):
    res = client.post("/runs", json={"stripe_event_id": "evt_test_1"})
    assert res.status_code == 422
    body = res.json()
    assert body["code"] == "validation_error"
    assert "body.name" in body["message"] and "body.email" in body["message"]


def test_create_run_empty_event_id_is_422(client):
    res = client.post("/runs", json={"stripe_event_id": "", "name": "Test Client", "email": "test.client@example.com"})
    assert res.status_code == 422


def test_create_run_without_key_is_401(client):
    res = client.post("/runs", json={}, headers={"X-API-Key": ""})
    assert res.status_code == 401
    assert res.json()["code"] == "invalid_api_key"


# GET /runs/{run_id} (spec 06)

def test_get_run_matches_create(client, new_run):
    run = new_run()
    res = client.get(f"/runs/{run['id']}")
    assert res.status_code == 200
    assert res.json() == run


def test_get_unknown_run_is_404(client):
    res = client.get(f"/runs/{uuid.uuid4()}")
    assert res.status_code == 404
    assert res.json()["code"] == "run_not_found"


def test_get_malformed_run_id_is_422(client):
    assert client.get("/runs/not-a-uuid").status_code == 422


def test_get_run_without_key_is_401(client, new_run):
    run = new_run()
    assert client.get(f"/runs/{run['id']}", headers={"X-API-Key": "wrong"}).status_code == 401


# PATCH /runs/{run_id}/steps/{step_name} (spec 07)

def patch(client, run_id, step, **body):
    return client.patch(f"/runs/{run_id}/steps/{step}", json=body)


def step(run, name):
    return next(s for s in run["steps"] if s["step_name"] == name)


def test_patch_success_stores_external_id_on_step_and_client(client, new_run):
    run = new_run()
    res = patch(client, run["id"], "create-clickup-project", status="succeeded", external_id="cu_test_123")
    assert res.status_code == 200
    run = res.json()
    s = step(run, "create-clickup-project")
    assert (s["status"], s["external_id"], s["attempts"]) == ("succeeded", "cu_test_123", 1)
    assert run["client"]["clickup_project_id"] == "cu_test_123"
    assert run["status"] == "running"


def test_patch_drive_and_ghl_ids_land_on_client(client, new_run):
    run = new_run()
    patch(client, run["id"], "create-ghl-account", status="succeeded", external_id="loc_test_1")
    run = patch(client, run["id"], "create-drive-folder", status="succeeded", external_id="drv_test_1").json()
    assert run["client"]["ghl_location_id"] == "loc_test_1"
    assert run["client"]["drive_folder_id"] == "drv_test_1"


def test_patch_failure_marks_step_and_run_failed(client, new_run):
    run = new_run()
    run = patch(client, run["id"], "create-drive-folder", status="failed", error="Drive quota exceeded").json()
    s = step(run, "create-drive-folder")
    assert (s["status"], s["last_error"], s["attempts"]) == ("failed", "Drive quota exceeded", 1)
    assert run["status"] == "failed"
    assert run["error"] == "Drive quota exceeded"
    assert run["finished_at"] is not None


def test_resume_after_failure_clears_run_error(client, new_run):
    run = new_run()
    patch(client, run["id"], "create-drive-folder", status="failed", error="boom")
    run = patch(client, run["id"], "create-drive-folder", status="succeeded", external_id="drv_test_1").json()
    s = step(run, "create-drive-folder")
    assert s["attempts"] == 2
    assert s["last_error"] == "boom"  # kept as history on the step
    assert (run["status"], run["error"], run["finished_at"]) == ("running", None, None)


def test_all_steps_done_marks_run_succeeded(client, new_run):
    run = new_run()
    patch(client, run["id"], "create-ghl-account", status="skipped")
    for name in STEPS[1:]:
        run = patch(client, run["id"], name, status="succeeded").json()
    assert run["status"] == "succeeded"
    assert run["finished_at"] is not None


def test_running_report_does_not_count_attempt(client, new_run):
    run = new_run()
    run = patch(client, run["id"], "send-welcome-email", status="running").json()
    assert step(run, "send-welcome-email")["attempts"] == 0
    assert run["status"] == "running"


def test_rolled_back_run_status_is_left_alone(client, new_run, db):
    run = new_run()
    db.execute("update onboarding_runs set status = 'rolled_back' where id = %s", (run["id"],))
    run = patch(client, run["id"], "create-drive-folder", status="rolled_back").json()
    assert run["status"] == "rolled_back"


def test_patch_unknown_step_is_422(client, new_run):
    run = new_run()
    assert patch(client, run["id"], "create-slack-channel", status="succeeded").status_code == 422


def test_patch_invalid_status_is_422(client, new_run):
    run = new_run()
    res = patch(client, run["id"], "create-drive-folder", status="done")
    assert res.status_code == 422
    assert res.json()["code"] == "validation_error"


def test_patch_empty_body_is_422(client, new_run):
    run = new_run()
    res = patch(client, run["id"], "create-drive-folder")
    assert res.status_code == 422
    assert res.json()["code"] == "empty_update"


def test_patch_unknown_run_is_404(client):
    res = patch(client, uuid.uuid4(), "create-drive-folder", status="succeeded")
    assert res.status_code == 404
    assert res.json()["code"] == "run_not_found"
