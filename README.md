# clona

One paid Stripe checkout becomes a fully set-up client workspace with zero manual steps: a GoHighLevel (GHL) sub-account, a ClickUp project, a shared Google Drive folder, and a welcome email.

Built for small GHL agencies that onboard every new client by hand. That usually means clicking through four tools per client.

**Demo:** _Loom link coming soon_ · **Case study:** [docs/case-study.md](docs/case-study.md)

## How it works

1. A client pays through a Stripe checkout (`checkout.session.completed`).
2. n8n registers the run with the API (`POST /runs`). If that Stripe event was already handled, it stops.
3. The API creates the GHL sub-account from a snapshot. n8n retries 3 times with backoff on timeouts, `429` and `503`, and never on `422`.
4. n8n creates the ClickUp folder from a template, then reports its ID back to the API.
5. n8n creates the client's Drive folder, shares it with the client's email, and reports the ID back.
6. n8n sends the welcome email (the follow-up sequence ships inside the GHL snapshot) and reports it.
7. Slack gets "Client onboarded" with the run ID and a link to the n8n execution.

If any step fails, an error workflow marks the step and run `failed` and posts a Slack alert. Fix the cause, resend the Stripe event, and the run resumes from the failed step. Rollback is a separate, manual workflow.

## Architecture

```mermaid
flowchart LR
    Stripe -- "checkout.session.completed" --> n8n["n8n<br/>onboard client · error alert · rollback"]
    n8n -- "X-API-Key" --> API["FastAPI<br/>(Dokploy)"]
    API --> GHL["GoHighLevel API"]
    API --> DB[("Supabase Postgres<br/>clients · onboarding_runs · run_steps")]
    n8n --> ClickUp
    n8n --> Drive["Google Drive"]
    n8n --> Gmail
    n8n --> Slack
    Browser -- "password" --> Status["/status page<br/>(served by FastAPI)"]
```

- **n8n** runs the flow and talks to Stripe, ClickUp, Drive, Gmail and Slack.
- **FastAPI** is the only service that talks to GHL and the database. It records each step before and after it runs, so a retry or rollback always knows where things stand.
- **Supabase** stores one row per client, one per onboarding attempt (run), and one per step in that run.

## Two decisions worth defending

**Idempotency at two levels.** Running the same Stripe event twice never creates a second client.
- *Run level:* `stripe_event_id` is unique in the database. A Stripe retry gets the existing run back, and n8n stops if that run already succeeded or was rolled back.
- *Step level:* every step stores its external ID. A resumed run skips steps that already succeeded. The GHL endpoint returns the stored ID instead of calling GHL again, behind a row lock so two concurrent retries still make one sub-account. The Drive folder ID is saved before sharing, so a failed share never leads to a second folder.

**Manual rollback.** Automatically deleting a client's accounts after a glitch is riskier than a Slack ping. Failures alert; a person decides. Rollback undoes GHL, ClickUp and Drive, skips anything never created, marks each step `rolled_back`, and is safe to run twice. A welcome email can't be unsent, so rollback leaves it alone.

## API

Every route except `/health` needs auth. n8n sends `X-API-Key`; the status page uses a browser password.

| Method | Route | Does |
|--------|-------|------|
| `POST` | `/runs` | Start a run for a Stripe event; returns the existing run if the event was already seen |
| `POST` | `/runs/{run_id}/steps/create-ghl-account` | Create the GHL sub-account; returns the stored ID on repeat |
| `PATCH` | `/runs/{run_id}/steps/{step_name}` | n8n reports a step's result (status, external ID, error) |
| `GET` | `/runs/{run_id}` | Full state of a run and its steps |
| `POST` | `/runs/{run_id}/rollback` | Delete the GHL sub-account; return the ClickUp and Drive IDs n8n must delete |
| `GET` | `/runs?limit=50` | Recent runs, newest first |
| `GET` | `/status` | HTML status page (password: `STATUS_PASSWORD`) |
| `GET` | `/health` | Liveness check, no auth |

Every error is JSON `{"code", "message"}`. GHL rate limits and timeouts return `503` with `Retry-After`; bad requests return `422`. The run status is never set by hand: it's derived from its steps.

## Repo layout

| Path | What's there |
|------|--------------|
| `app/` | FastAPI service: `main.py` (app, error shape), `auth.py`, `db.py`, `runs.py` (routes), `ghl.py` (the only GHL code), `status.py` (status page) |
| `tests/` | pytest suite (GHL is always mocked) |
| `supabase/migrations/` | Database schema |
| `n8n/` | Exported workflows: `onboard-client.json`, `error-alert.json`, `rollback.json` (no secrets, no credentials) |
| `docs/` | Case study |
| `Dockerfile` | Production image (Python 3.13, non-root, health check) |

## Setup

### Prerequisites
- Docker, Python 3.13, Git
- For the full flow: a Supabase project, a Dokploy server (or any Docker host) reachable over HTTPS, self-hosted n8n with a public URL, and Stripe (test mode), ClickUp, Google (Drive + Gmail), Slack, and a GHL agency account. Without GHL, run with `GHL_MODE=mock`.

### 1. Run the API locally (about 5 minutes)

```bash
git clone <this repo> clona && cd clona
cp .env.example .env
```

Edit `.env`:
- `API_KEY`: generate one with `python -c "import secrets; print(secrets.token_urlsafe(32))"`
- `STATUS_PASSWORD`: any password for the status page
- `GHL_MODE=mock` (fake GHL IDs, no GHL account needed)
- `DATABASE_URL=postgresql://postgres:pw@host.docker.internal:54329/postgres` (the local database from the next step)

Start a local Postgres and apply the schema:

```bash
docker run -d --name clona-pg -e POSTGRES_PASSWORD=pw -p 54329:5432 postgres:17
# wait a few seconds for it to start, then:
docker exec -i clona-pg psql -U postgres < supabase/migrations/20261125124903_init.sql
```

Build and run the API:

```bash
docker build -t clona-api .
docker run --rm -p 8000:8000 --env-file .env clona-api
```

On Linux, add `--add-host=host.docker.internal:host-gateway` to `docker run`.

Check it:

```bash
curl http://localhost:8000/health
# {"status":"ok"}
curl -X POST http://localhost:8000/runs -H "X-API-Key: <your API_KEY>" -H "Content-Type: application/json" \
  -d '{"stripe_event_id":"evt_test_1","name":"Test Client","email":"test.client@example.com"}'
# 201 with the run and its 4 pending steps
```

Open <http://localhost:8000/status> and log in with any username and your `STATUS_PASSWORD`.

### 2. Run the tests

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
docker run -d --rm --name clona-pg-test -e POSTGRES_PASSWORD=pw -p 54330:5432 postgres:17
TEST_DATABASE_URL=postgresql://postgres:pw@localhost:54330/postgres python -m pytest -q
docker stop clona-pg-test
```

The tests **wipe** the database in `TEST_DATABASE_URL`, so it must be a throwaway local one; they refuse anything but localhost. Without it, the database tests are skipped. On Windows PowerShell, set it with `$env:TEST_DATABASE_URL = "..."` first.

### 3. Database (Supabase)

1. Create a Supabase project.
2. Supabase → SQL Editor → New query → paste `supabase/migrations/20261125124903_init.sql` → Run.
3. Supabase → Connect → copy the connection string into `DATABASE_URL`. Use the Session pooler string if your server has no IPv6.

Row-level security is on with no policies, so Supabase's public REST API can't read the tables. The API connects as the table owner.

### 4. Deploy the API (Dokploy)

1. Dokploy → new Application from this repo, build type Dockerfile, port `8000`.
2. Environment: set the variables below.
3. Point your HTTPS domain or tunnel at port `8000` and deploy.
4. Check: `curl https://<your-domain>/health` returns `{"status":"ok"}`.

| Variable | Required | What it's for |
|----------|----------|---------------|
| `API_KEY` | Yes (secret) | Key n8n sends in `X-API-Key` |
| `DATABASE_URL` | Yes (secret) | Supabase Postgres connection string |
| `GHL_MODE` | Yes | `mock` (fake IDs) or `live` (real GHL). No default on purpose |
| `GHL_API_TOKEN` | Live only (secret) | GHL agency Private Integration token, scopes `locations.write` and `locations.internal-access-only` (rollback) |
| `GHL_COMPANY_ID` | Live only | Your GHL agency ID |
| `GHL_SNAPSHOT_ID` | No | Snapshot loaded into each new sub-account |
| `STATUS_PASSWORD` | No (secret) | Password for `/status`; blank turns the page off |

`.env.example` has placeholders for all of them. Never commit real values.

### 5. n8n

1. **Credentials** (n8n → Credentials). Secrets live only here:

   | Credential | Used by |
   |------------|---------|
   | Header Auth, name `X-API-Key`, value = `API_KEY` | All three workflows (API calls) |
   | Stripe API (test secret key) | Onboard client (trigger) |
   | ClickUp API (personal token) | Onboard client, rollback |
   | Google Drive OAuth2 | Onboard client, rollback |
   | Gmail OAuth2 | Onboard client |
   | Slack API (bot token, `chat:write`, bot invited to the channel) | All three |
   | Header Auth, name `X-N8N-API-KEY`, value = an n8n API key with `execution:read` | Error alert |
   | Header Auth, name `X-Rollback-Token`, value = a long random string | Rollback (webhook auth) |

2. **Import** `n8n/onboard-client.json`, `n8n/error-alert.json` and `n8n/rollback.json` (Workflows → Import from File). In each workflow, pick the credential on every node that shows a warning.
3. **Config:** each workflow starts with a `Config` node. Fill in the API URL, n8n URL, ClickUp space and folder template IDs, Drive parent folder (`root` = My Drive), and Slack channel ID.
4. **Error workflow:** open the onboard-client workflow → Settings → Error workflow → `clona - error alert`.
5. **Activate** `clona - onboard client` (this registers the Stripe webhook; n8n needs a public `WEBHOOK_URL`) and `clona - rollback`.

### 6. Try it
- **Happy path:** create a Stripe test-mode payment link, pay with card `4242 4242 4242 4242` using a test name and an inbox you own, then watch the n8n execution and `/status`.
- **Duplicate:** Stripe → Developers → Events → the event → Resend. The new execution stops and nothing is duplicated.
- **Failure and resume:** break a step (for example, set `driveParentFolderId` to `not-a-folder`), check out, read the Slack alert, fix it, then resend the event.
- **Rollback:**
  ```bash
  curl -X POST https://<n8n>/webhook/clona-rollback -H "X-Rollback-Token: <token>" \
    -H "Content-Type: application/json" -d '{"run_id":"<run id from Slack or /status>"}'
  ```

Use test names and emails only.

## Known limits (v1)
- If GHL creates a sub-account but its response is lost, a retry creates a second one. The same applies if ClickUp times out after creating a folder.
- Only one agency, with one shared API key. Signed requests would be the next step.
- GHL rollback needs the `locations.internal-access-only` scope. Without it, delete the sub-account by hand and mark the step `rolled_back`.
- The status page lists the last 50 runs. It's the only UI, on purpose.
