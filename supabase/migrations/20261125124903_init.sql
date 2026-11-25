-- clona: the three tables from notes/clona.md -> Data model.

create table clients (
  id                 uuid primary key default gen_random_uuid(),
  name               text not null,
  email              text not null,
  stripe_customer_id text,
  plan               text,
  ghl_location_id    text,
  clickup_project_id text,
  drive_folder_id    text,
  -- Allowed client statuses are not in the spec yet, so no check constraint.
  status             text not null default 'pending'
);

create table onboarding_runs (
  id              uuid primary key default gen_random_uuid(),
  client_id       uuid not null references clients (id),
  -- Unique: a Stripe retry of the same event returns the existing run.
  stripe_event_id text not null unique,
  status          text not null default 'pending'
                  check (status in ('pending', 'running', 'succeeded', 'failed', 'rolled_back')),
  error           text,
  started_at      timestamptz not null default now(),
  finished_at     timestamptz
);

create table run_steps (
  id          uuid primary key default gen_random_uuid(),
  run_id      uuid not null references onboarding_runs (id),
  -- Step names match the route style (POST /runs/{run_id}/steps/create-ghl-account).
  step_name   text not null
              check (step_name in ('create-ghl-account', 'create-clickup-project', 'create-drive-folder', 'send-welcome-email')),
  status      text not null default 'pending'
              check (status in ('pending', 'running', 'succeeded', 'failed', 'rolled_back', 'skipped')),
  external_id text,
  attempts    integer not null default 0,
  last_error  text,
  -- One row per step per run, so a retry updates the row instead of adding one.
  unique (run_id, step_name)
);

-- Supabase exposes the public schema over its REST API with the public anon key.
-- RLS with no policies blocks that; FastAPI connects as postgres, which bypasses RLS.
alter table clients enable row level security;
alter table onboarding_runs enable row level security;
alter table run_steps enable row level security;
