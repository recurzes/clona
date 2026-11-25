"""Spec 08: the same Stripe event sent twice returns the same run and never a second client."""

import app.runs

BODY = {"stripe_event_id": "evt_test_dup", "name": "Test Client", "email": "test.client@example.com"}


def counts(db):
    return {t: db.execute(f"select count(*) as n from {t}").fetchone()["n"] for t in ("clients", "onboarding_runs", "run_steps")}


def test_same_event_twice_returns_same_run(client, db):
    first = client.post("/runs", json=BODY)
    second = client.post("/runs", json=BODY)
    assert (first.status_code, second.status_code) == (201, 200)
    assert second.json()["id"] == first.json()["id"]
    assert counts(db) == {"clients": 1, "onboarding_runs": 1, "run_steps": 4}


def test_race_on_same_event_returns_same_run(client, db, monkeypatch):
    # Simulate a concurrent call: the lookup misses once, so the insert hits the unique constraint.
    first = client.post("/runs", json=BODY).json()
    real_lookup = app.runs._run_id_for_event
    calls = []

    def lookup_that_misses_once(conn, event_id):
        calls.append(event_id)
        return None if len(calls) == 1 else real_lookup(conn, event_id)

    monkeypatch.setattr(app.runs, "_run_id_for_event", lookup_that_misses_once)

    res = client.post("/runs", json=BODY)
    assert len(calls) == 2  # missed, hit the constraint, looked up again
    assert res.status_code == 200
    assert res.json()["id"] == first["id"]
    assert counts(db) == {"clients": 1, "onboarding_runs": 1, "run_steps": 4}
