# Case study: clona, client onboarding from one Stripe checkout

> **Before publishing:** fill in every `[FILL IN]` and delete this note.

**Demo (under 3 minutes):** [FILL IN: Loom link]
**Code:** this repo (README, architecture diagram, exported n8n workflows with secrets removed)

## The problem

Small GoHighLevel (GHL) agencies onboard every new client by hand. After a client pays, someone creates a GHL sub-account, sets up a ClickUp project, makes a shared Google Drive folder, and sends a welcome email. That's four tools, the same clicks every time, and easy to get wrong when it's rushed: a missed share, a duplicate sub-account, a forgotten email.

**Who has it:** agency owners and their ops person, every time a client signs up.

## What clona does

One paid Stripe checkout becomes a fully set-up client workspace with no manual steps:

1. Stripe checkout completes.
2. A GHL sub-account is created from the agency's snapshot.
3. A ClickUp folder is created from a template.
4. A Google Drive folder is created and shared with the client.
5. A welcome email goes out (the follow-up sequence ships inside the GHL snapshot).
6. The team gets a Slack message: "Client onboarded", with the run ID.

If anything fails, Slack gets an alert with the client, the failed step and a link. Once the cause is fixed, the run resumes where it stopped. A manual rollback undoes everything it created.

## Architecture

```mermaid
flowchart LR
    Stripe -- "checkout.session.completed" --> n8n["n8n<br/>onboard client · error alert · rollback"]
    n8n -- "X-API-Key" --> API["FastAPI<br/>(Dokploy)"]
    API --> GHL["GoHighLevel API"]
    API --> DB[("Supabase Postgres")]
    n8n --> ClickUp
    n8n --> Drive["Google Drive"]
    n8n --> Gmail
    n8n --> Slack
```

**Why split n8n and FastAPI?** n8n is good at wiring SaaS tools together and showing each run step by step. It's weaker at state and at guarantees. So:
- **n8n** runs the flow and talks to Stripe, ClickUp, Drive, Gmail and Slack.
- **FastAPI** owns everything that must be exactly right: GHL calls, run state in Postgres, and rollback. It records each step before and after it runs, so a retry or rollback always knows where things stand.

## Two decisions worth defending

### 1. Idempotency at run level and step level

Stripe retries webhooks, people double-click, and networks drop responses. The rule: **the same Stripe event must never create a second client.**

- **Run level:** each run stores the Stripe event ID, and the database enforces it as unique. A repeated event gets the existing run back, and the flow stops if it already finished. Even two copies arriving at the same instant can't both insert, because the database decides, not the code.
- **Step level:** every step stores the ID of what it created. On a retry, steps that already succeeded are skipped. The GHL step returns the stored sub-account instead of creating another, behind a row lock so two concurrent retries still make one. The Drive folder ID is saved the moment the folder exists, before sharing, so a failed share never leads to a second folder.

Result: resend the same event as often as you like. You get one client, one sub-account, one folder.

### 2. Rollback is manual, on purpose

Automatically deleting a paying client's accounts because of a glitch is worse than a Slack ping. So failures **alert**; a person decides.

When someone does roll back (one curl with a secret token):
- it undoes GHL, ClickUp and Drive, and skips anything that was never created;
- it marks each step `rolled_back`;
- it's safe to run twice: the second run deletes nothing;
- a resent Stripe event after a rollback does **not** silently onboard the client again.

The welcome email can't be unsent, and the rollback message says so.

## Reliability in practice

Tested with a failure drill: each step (GHL, ClickUp, Drive, welcome) was broken on purpose, then:

| Check | Result |
|-------|--------|
| Slack alert with client, failed step, run ID, link | ✅ every step |
| Resume after the fix, nothing duplicated | ✅ every step |
| Same Stripe event again | ✅ stops, no duplicate |
| Rollback undoes everything created | ✅ every step |
| Rollback twice | ✅ no errors, no extra deletes |

GHL retries: 3 tries with growing waits on timeouts, rate limits (`429`) and `503`. A bad request (`422`) is never retried, because retrying can't fix it.

## Result (estimate)

**Hours saved per month = minutes saved per client × clients per month ÷ 60**

| Assumption | Value |
|------------|-------|
| Manual onboarding time per client (GHL + ClickUp + Drive + email) | [FILL IN, e.g. 30 min] |
| clona's remaining manual time per client | ~0 min (reading the Slack message) |
| New clients per month | [FILL IN, e.g. 8] |
| **Estimated hours saved per month** | **[FILL IN, e.g. 30 × 8 ÷ 60 = 4 hours]** |

This is an **estimate**, not a measurement. It leaves out time spent fixing mistakes made by hand (duplicate sub-accounts, missed shares). That time is real, but harder to put a number on.

## What's real and what's simulated

- GHL sub-account creation: [FILL IN: "real API calls" or "mocked in the demo; real calls shown against one existing sub-account"]
- GHL snapshot: [FILL IN: "loaded through the API" or "applied manually after creation"]
- All names and emails in the demo are test data.

## Stack

n8n (self-hosted) · FastAPI (Python 3.13) on Dokploy · Supabase Postgres · Stripe (test mode) · GoHighLevel API · ClickUp API · Google Drive and Gmail · Slack
