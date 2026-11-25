import logging
from typing import Literal, get_args
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from psycopg import sql
from psycopg.errors import UniqueViolation
from pydantic import BaseModel, Field

from app import ghl
from app.auth import require_api_key
from app.db import connect

log = logging.getLogger("clona")
router = APIRouter(prefix="/runs", dependencies=[Depends(require_api_key)])

# Run order. Must match the step_name check in the migration.
StepName = Literal["create-ghl-account", "create-clickup-project", "create-drive-folder", "send-welcome-email"]
STEP_NAMES = get_args(StepName)
StepStatus = Literal["pending", "running", "succeeded", "failed", "rolled_back", "skipped"]

# clients column that keeps each step's external ID, so rollback knows what to undo.
CLIENT_ID_COLUMN = {
    "create-ghl-account": "ghl_location_id",
    "create-clickup-project": "clickup_project_id",
    "create-drive-folder": "drive_folder_id",
}


class RunCreate(BaseModel):
    stripe_event_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    email: str = Field(min_length=1)
    stripe_customer_id: str | None = None
    plan: str | None = None


class StepUpdate(BaseModel):
    status: StepStatus | None = None
    external_id: str | None = None
    error: str | None = None


def _not_found(run_id: UUID) -> HTTPException:
    return HTTPException(404, detail={"code": "run_not_found", "message": f"No run with id {run_id}"})


def _run_id_for_event(conn, stripe_event_id: str) -> UUID | None:
    row = conn.execute("select id from onboarding_runs where stripe_event_id = %s", (stripe_event_id,)).fetchone()
    return row["id"] if row else None


def fetch_run(conn, run_id: UUID) -> dict | None:
    """Run row plus its client and steps (in run order)."""
    run = conn.execute(
        "select id, client_id, stripe_event_id, status, error, started_at, finished_at"
        " from onboarding_runs where id = %s",
        (run_id,),
    ).fetchone()
    if run is None:
        return None
    run["client"] = conn.execute(
        "select id, name, email, stripe_customer_id, plan, ghl_location_id, clickup_project_id, drive_folder_id, status"
        " from clients where id = %s",
        (run["client_id"],),
    ).fetchone()
    steps = conn.execute(
        "select step_name, status, external_id, attempts, last_error from run_steps where run_id = %s",
        (run_id,),
    ).fetchall()
    run["steps"] = sorted(steps, key=lambda s: STEP_NAMES.index(s["step_name"]))
    return run


def _sync_run_status(conn, run_id: UUID) -> None:
    """Derive the run's status from its steps: any failed -> failed, all done -> succeeded."""
    run = conn.execute("select status from onboarding_runs where id = %s for update", (run_id,)).fetchone()
    if run["status"] == "rolled_back":
        return  # rollback (Phase E) owns the run status once it starts
    steps = conn.execute("select status, last_error from run_steps where run_id = %s", (run_id,)).fetchall()
    statuses = {s["status"] for s in steps}
    failed = [s for s in steps if s["status"] == "failed"]
    error = None
    if failed:
        status, error = "failed", failed[0]["last_error"]
    elif statuses <= {"succeeded", "skipped"}:
        status = "succeeded"
    elif statuses == {"pending"}:
        status = "pending"
    else:
        status = "running"
    conn.execute(
        "update onboarding_runs set status = %s, error = %s,"
        " finished_at = case when %s then coalesce(finished_at, now()) else null end"
        " where id = %s",
        (status, error, status in ("succeeded", "failed"), run_id),
    )


@router.post("", status_code=201)
def create_run(body: RunCreate, response: Response) -> dict:
    """Start a run for a Stripe event. Same event again -> 200 with the existing run."""
    with connect() as conn:
        run_id = _run_id_for_event(conn, body.stripe_event_id)
        created = False
        if run_id is None:
            try:
                with conn.transaction():
                    client_id = conn.execute(
                        "insert into clients (name, email, stripe_customer_id, plan) values (%s, %s, %s, %s) returning id",
                        (body.name, body.email, body.stripe_customer_id, body.plan),
                    ).fetchone()["id"]
                    run_id = conn.execute(
                        "insert into onboarding_runs (client_id, stripe_event_id) values (%s, %s) returning id",
                        (client_id, body.stripe_event_id),
                    ).fetchone()["id"]
                    conn.cursor().executemany(
                        "insert into run_steps (run_id, step_name) values (%s, %s)",
                        [(run_id, name) for name in STEP_NAMES],
                    )
                created = True
            except UniqueViolation:
                # A concurrent call for the same event won the race; return its run.
                run_id = _run_id_for_event(conn, body.stripe_event_id)
        if not created:
            response.status_code = 200
        log.info("run_id=%s stripe_event_id=%s created=%s", run_id, body.stripe_event_id, created)
        return fetch_run(conn, run_id)


def list_runs(conn, limit: int) -> list[dict]:
    """Newest runs first, with their client. Used by GET /runs and the status page."""
    return conn.execute(
        "select r.id, r.status, r.error, r.started_at, r.finished_at, r.stripe_event_id,"
        " c.name as client_name, c.email as client_email"
        " from onboarding_runs r join clients c on c.id = r.client_id"
        " order by r.started_at desc, r.id limit %s",
        (limit,),
    ).fetchall()


@router.get("")
def get_runs(limit: int = Query(50, ge=1, le=200)) -> list[dict]:
    """Recent runs for the status page, newest first."""
    with connect() as conn:
        return list_runs(conn, limit)


@router.get("/{run_id}")
def get_run(run_id: UUID) -> dict:
    """Full state of a run and its steps; n8n reads it before resuming or rolling back."""
    log.info("run_id=%s get", run_id)
    with connect() as conn:
        run = fetch_run(conn, run_id)
    if run is None:
        raise _not_found(run_id)
    return run


@router.patch("/{run_id}/steps/{step_name}")
def update_step(run_id: UUID, step_name: StepName, body: StepUpdate) -> dict:
    """n8n reports a step's result. Returns the whole run with its re-derived status."""
    if not body.model_fields_set:
        raise HTTPException(422, detail={"code": "empty_update", "message": "Send at least one of status, external_id, error"})
    log.info("run_id=%s step=%s update=%s", run_id, step_name, body.model_dump(exclude_unset=True))
    with connect() as conn:
        if not _record_step(conn, run_id, step_name, body.status, body.external_id, body.error):
            raise _not_found(run_id)  # every run gets all step rows at creation
        return fetch_run(conn, run_id)


@router.post("/{run_id}/steps/create-ghl-account")
def create_ghl_account(run_id: UUID) -> dict:
    """Create the GHL sub-account once per run. Repeat calls return the stored ID without calling GHL."""
    step_name = "create-ghl-account"
    with connect() as conn:
        step = _lock_ghl_step(conn, run_id)
        if step is None:
            raise _not_found(run_id)
        if step["status"] in ("succeeded", "skipped"):
            log.info("run_id=%s step=%s already done, external_id=%s", run_id, step_name, step["external_id"])
            return fetch_run(conn, run_id)
        # Record the step before calling GHL, so a crash mid-call still shows where things stand.
        _record_step(conn, run_id, step_name, "running")
        conn.commit()

        # Lock again for the call: a concurrent call for this run waits here, then sees "succeeded".
        step = _lock_ghl_step(conn, run_id)
        if step["status"] in ("succeeded", "skipped"):
            return fetch_run(conn, run_id)
        try:
            location_id = ghl.create_location(step["client_name"], run_id)
        except ghl.GhlError as e:
            _record_step(conn, run_id, step_name, "failed", error=f"{e.code}: {e.message}")
            conn.commit()  # keep the failure; raising below would otherwise roll it back
            raise _ghl_http_error(e)
        _record_step(conn, run_id, step_name, "succeeded", external_id=location_id)
        log.info("run_id=%s step=%s created location %s", run_id, step_name, location_id)
        return fetch_run(conn, run_id)


@router.post("/{run_id}/rollback")
def rollback(run_id: UUID) -> dict:
    """Mark the run rolled_back, delete its GHL sub-account, and return the ClickUp/Drive IDs n8n must undo.

    Safe to call twice: steps already rolled_back, or that never got an external ID, are skipped.
    """
    with connect() as conn:
        # Row lock: two rollbacks at once run one after the other, so the second sees rolled_back steps.
        if conn.execute("select id from onboarding_runs where id = %s for update", (run_id,)).fetchone() is None:
            raise _not_found(run_id)
        # Set first, so later step reports (n8n's rolled_back PATCHes) don't re-derive the run status.
        conn.execute("update onboarding_runs set status = 'rolled_back', finished_at = now() where id = %s", (run_id,))
        steps = {
            s["step_name"]: s
            for s in conn.execute("select step_name, status, external_id from run_steps where run_id = %s", (run_id,))
        }
        undone = []
        ghl_step = steps["create-ghl-account"]
        if ghl_step["external_id"] and ghl_step["status"] != "rolled_back":
            try:
                ghl.delete_location(ghl_step["external_id"], run_id)
            except ghl.GhlError as e:
                raise _ghl_http_error(e)  # rolls the transaction back: run and step stay as they were
            _record_step(conn, run_id, "create-ghl-account", "rolled_back")
            undone.append("create-ghl-account")
        # The welcome email can't be unsent, so it isn't listed.
        to_undo = {
            name: steps[name]["external_id"] if steps[name]["status"] != "rolled_back" else None
            for name in ("create-clickup-project", "create-drive-folder")
        }
        log.info("run_id=%s rollback undone=%s to_undo=%s", run_id, undone, to_undo)
        return {**fetch_run(conn, run_id), "undone": undone, "to_undo": to_undo}


def _ghl_http_error(e: ghl.GhlError) -> HTTPException:
    """Retryable GHL failures -> 503 + Retry-After; everything else -> 422 (never retried)."""
    if e.retry_after is not None:
        return HTTPException(503, detail={"code": e.code, "message": e.message}, headers={"Retry-After": str(e.retry_after)})
    return HTTPException(422, detail={"code": e.code, "message": e.message})


def _lock_ghl_step(conn, run_id: UUID) -> dict | None:
    return conn.execute(
        "select s.status, s.external_id, c.name as client_name from run_steps s"
        " join onboarding_runs r on r.id = s.run_id join clients c on c.id = r.client_id"
        " where s.run_id = %s and s.step_name = 'create-ghl-account' for update of s",
        (run_id,),
    ).fetchone()


def _record_step(conn, run_id: UUID, step_name: str, status=None, external_id=None, error=None) -> bool:
    """Update a step, copy its external ID onto the client, re-derive the run status. False if no such step."""
    step = conn.execute(
        "update run_steps set status = coalesce(%s, status), external_id = coalesce(%s, external_id),"
        " last_error = coalesce(%s, last_error), attempts = attempts + %s"
        " where run_id = %s and step_name = %s returning id",
        # attempts counts finished tries (succeeded or failed).
        (status, external_id, error, int(status in ("succeeded", "failed")), run_id, step_name),
    ).fetchone()
    if step is None:
        return False
    if external_id and step_name in CLIENT_ID_COLUMN:
        conn.execute(
            sql.SQL("update clients set {} = %s where id = (select client_id from onboarding_runs where id = %s)").format(
                sql.Identifier(CLIENT_ID_COLUMN[step_name])
            ),
            (external_id, run_id),
        )
    _sync_run_status(conn, run_id)
    return True
