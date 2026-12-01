"""GET /runs and the /status page (spec 23)."""

import pytest

from app import auth


@pytest.fixture
def password(monkeypatch):
    monkeypatch.setattr(auth, "STATUS_PASSWORD", "status-test-pw")
    return "status-test-pw"


def page(client, pw):
    return client.get("/status", auth=("anyone", pw), headers={"X-API-Key": ""})


# GET /runs

def test_list_runs_newest_first_with_client(client, new_run):
    first, second = new_run("evt_a"), new_run("evt_b")
    runs = client.get("/runs").json()
    assert [r["id"] for r in runs] == [second["id"], first["id"]]
    assert runs[0] == {
        "id": second["id"],
        "status": "pending",
        "error": None,
        "started_at": second["started_at"],
        "finished_at": None,
        "stripe_event_id": "evt_b",
        "client_name": "Test Client",
        "client_email": "test.client@example.com",
    }


def test_list_runs_shows_failed_status_and_error(client, new_run):
    run_id = new_run()["id"]
    client.patch(f"/runs/{run_id}/steps/create-clickup-project", json={"status": "failed", "error": "boom"})
    (run,) = client.get("/runs").json()
    assert (run["status"], run["error"]) == ("failed", "boom")


def test_list_runs_limit(client, new_run):
    for i in range(3):
        new_run(f"evt_{i}")
    assert len(client.get("/runs?limit=2").json()) == 2


@pytest.mark.parametrize("limit", [0, 201, "x"])
def test_list_runs_bad_limit_is_422(client, limit):
    assert client.get(f"/runs?limit={limit}").status_code == 422


def test_list_runs_empty(client):
    assert client.get("/runs").json() == []


def test_list_runs_without_key_is_401(client):
    assert client.get("/runs", headers={"X-API-Key": ""}).status_code == 401


# /status page

def test_page_lists_runs_and_highlights_failed(client, new_run, password):
    ok, bad = new_run("evt_ok"), new_run("evt_bad")
    client.patch(f"/runs/{bad['id']}/steps/create-drive-folder", json={"status": "failed", "error": "share failed"})
    res = page(client, password)
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert res.headers["cache-control"] == "no-store"
    html = res.text
    assert ok["id"] in html and bad["id"] in html
    assert '<tr class="failed">' in html and "share failed" in html
    assert "2 runs, 1 failed" in html


def test_page_escapes_client_data(client, password):
    client.post("/runs", json={"stripe_event_id": "evt_xss", "name": "<script>alert(1)</script>", "email": "x@example.com"})
    html = page(client, password).text
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_page_never_contains_the_api_key(client, new_run, password):
    new_run()
    assert auth.API_KEY not in page(client, password).text


def test_page_empty(client, password):
    assert "No runs yet" in page(client, password).text


@pytest.mark.parametrize("pw", ["wrong", ""])
def test_page_wrong_password_prompts_login(client, password, pw):
    res = page(client, pw)
    assert res.status_code == 401
    assert res.json()["code"] == "invalid_password"
    assert res.headers["www-authenticate"] == 'Basic realm="clona status"'


def test_page_without_credentials_prompts_login(client, password):
    res = client.get("/status", headers={"X-API-Key": ""})
    assert res.status_code == 401
    assert "www-authenticate" in res.headers


def test_api_key_does_not_open_the_page(client, password):
    assert client.get("/status").status_code == 401  # client fixture sends X-API-Key


def test_page_disabled_without_status_password(client, monkeypatch):
    monkeypatch.setattr(auth, "STATUS_PASSWORD", "")
    res = page(client, "")
    assert res.status_code == 503
    assert res.json()["code"] == "status_page_disabled"
