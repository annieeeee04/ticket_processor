# Backend design

Status: draft for review · Branch: `feature/backend` · Budget: **$5–10 a month at most**

## Goal

Move Ticket Radar from fictional in-browser data to a real backend that:

1. Stores tickets, projects, revenue, tables, alerts and the activity log in a database.
2. Learns from past tickets to estimate a new idea's feasibility, effort and revenue range.
3. Drafts tickets for a new idea and generates a clickable pre-implementation preview.
4. Runs the upstream watcher on a schedule and sends real Slack alerts with working buttons.

…while costing about **$1 a month fixed**, plus pay-per-use Claude API calls under a hard monthly cap.

## Principle: nothing runs when nobody is using it

Servers that are always on (ECS, a load balancer, RDS) cost $15–20 a month each before any traffic. Every part below either scales to zero or sits inside a free tier.

## Architecture

```
                         ┌──────────────── CloudFront (existing) ───────────────┐
Browser ────────────────▶│  /            → S3: frontend (existing)               │
                         │  /previews/*  → S3: generated pre-implementation demos │
                         │  /api/*       → API Gateway (HTTP API)                 │
                         └──────────────────────────────┬────────────────────────┘
                                                        ▼
                                         Lambda "api"  (Python 3.12, FastAPI + Mangum)
                                           │        │          │            │
                                           ▼        ▼          ▼            ▼
                                   Neon Postgres   S3:      Claude API    SSM Parameter
                                   (+ pgvector)    models   (drafting,    Store: secrets
                                                   previews  previews)

EventBridge Scheduler (every 15 min) ──▶ Lambda "watcher" ──▶ Postgres (snapshots, alerts)
                                                          └──▶ Slack incoming webhook
Slack button click ──▶ /api/slack/actions ──▶ Lambda "api" (approve / hold)

GitHub Actions (manual or weekly) ──▶ train models ──▶ S3: models/<version>/
```

Serving `/api/*` through the same CloudFront domain means the browser never makes cross-origin calls: no CORS setup, one URL.

## Components and cost

| Part | Choice | Why | Monthly cost at demo traffic |
| --- | --- | --- | --- |
| Frontend | S3 + CloudFront (exists) | Already built | ~$1 |
| API | Lambda + API Gateway HTTP API | Pay per request; free tier covers a demo | $0 |
| Scheduled watcher | EventBridge Scheduler → Lambda | Hourly safety net; changes are scanned when made | $0 |
| Live updates | API Gateway WebSocket | $1 per million messages, $0.25 per million connection-minutes | ~$0 |
| Database | Neon Postgres, free plan | Real Postgres, pgvector, sleeps when idle, no VPC needed | $0 |
| Files | S3 (models, previews) | Same bucket pattern as the frontend | cents |
| Secrets | SSM Parameter Store (standard) | Free; no Secrets Manager fee | $0 |
| Login | Cognito user pool | Free at this size | $0 |
| Slack | Incoming webhook + Slack app for buttons | Free | $0 |
| Model training | GitHub Actions or your laptop | No training servers | $0 |
| LLM | Claude API | Pay per call, hard monthly cap | **the only variable cost** |

**Rejected:** ECS Fargate + ALB (~$35–45 a month, always on); RDS (free for 12 months only, then ~$15); Aurora Serverless v2 (scales to zero, but Lambda would need a VPC, and calling the Claude API from inside a VPC needs a NAT gateway at ~$32 a month); MongoDB (the data is relational, see below); Databricks (a warehouse, far over budget for a demo).

**Trade-offs we accept:** the first request after an idle period takes 1–3 seconds while Lambda and Neon wake up. Neon is outside AWS, which is fine for fictional data; real company data would move to a company-approved database. Free tiers have limits (check Neon's current plan page); thousands of tickets with embeddings fit easily.

## Why Postgres, not MongoDB

Almost every question this app asks is a join: tickets → their dependencies → the columns they read → the tables that changed → the alerts raised; projects → their tickets → their revenue. Postgres does joins and constraints natively; MongoDB would push them into application code. Jira's flexible custom fields fit in a `jsonb` column, and similarity search fits in the `pgvector` extension, so one database covers everything.

## Data model

Every table has `id`, `created_at`. Arrows are foreign keys.

| Table | Key columns | Notes |
| --- | --- | --- |
| `projects` | name, status, idea_id → ideas, shipped_at, cancelled_at | One per idea that went ahead |
| `project_revenue` | project_id → projects, period, amount_usd | Revenue attributed by finance, per quarter |
| `tickets` | project_id, external_key (Jira key), area, title, priority, status, story_points, estimate_days, actual_days, assignee_team, fields jsonb | `area` ∈ Idea, Frontend, Backend, Database, Data platform, Data pipeline, STG, QA, Prod |
| `ticket_dependencies` | ticket_id → tickets, depends_on_id → tickets | “After” edges; unique pair |
| `sources` | name, system, owner_team, migrating_to | Tables and services other teams own |
| `source_columns` | source_id → sources, name, data_type, position | Current schema |
| `ticket_reads` | ticket_id → tickets, source_id → sources, column_name | Column-level reads the watcher traces |
| `source_snapshots` | source_id, taken_at, schema jsonb, last_updated_at | What the watcher compares against |
| `changes` | source_id, kind, column, new_column, summary, detected_at | Output of the snapshot diff |
| `alerts` | change_id → changes, level, status, direct jsonb, downstream jsonb, fix, resolved_by, resolved_via | open / held / approved / logged |
| `ideas` | title, pitch, tags text[], embedding vector(384), submitted_by | |
| `assumptions` | idea_id, text, owner_role, confirmed_by, confirmed_at | |
| `evaluations` | idea_id, model_version, revenue_low, revenue_high, effort_weeks_p50, effort_weeks_p90, feasibility, recommendation, similar jsonb | One row per run, so estimates are reproducible |
| `decisions` | idea_id, decision, recommendation, decided_by, note | |
| `previews` | idea_id, status, s3_prefix, url, model, tokens_in, tokens_out, cost_usd | Generated pre-implementation demos |
| `model_versions` | name, version, s3_key, trained_at, metrics jsonb | Simple model registry |
| `events` | at, actor, via, kind, subject_type, subject_id, payload jsonb | **Append-only** activity log; the app role has INSERT and SELECT only |

Schema changes are versioned with Alembic migrations, run by the deploy workflow.

## API

All under `/api`. Reads are public in the demo; writes need a Cognito login.

| Method | Path | Does |
| --- | --- | --- |
| GET | `/health` | Version, commit, database reachable |
| GET | `/radar` | Everything the radar draws: tickets, dependencies, reads, sources, open alerts |
| GET | `/tickets`, `/tickets/{id}` | Ticket table and details |
| POST | `/ideas` | Submit an idea (title, pitch) |
| POST | `/ideas/{id}/evaluate` | Run the estimate; returns the decision card data |
| POST | `/ideas/{id}/draft-tickets` | Claude drafts the Idea → … → Prod tickets |
| POST | `/ideas/{id}/decision` | Go / Validate first / Pass |
| PATCH | `/assumptions/{id}` | Confirm or reopen |
| POST | `/ideas/{id}/previews` | Start a pre-implementation preview (async; returns a preview id) |
| GET | `/previews/{id}` | Status and URL |
| GET | `/alerts` · POST `/alerts/{id}/approve` · `/alerts/{id}/hold` | Alert actions from the radar |
| POST | `/slack/actions` | Slack button clicks; verifies Slack's request signature |
| POST | `/sim/upstream/{action}` | Demo only: make one team's change (the Simulate tab). The path keeps its original name |
| GET | `/events` | Activity log, newest first, 50 at a time. Filters: `q` (every word must appear in the text or kind), `since` / `until` (ISO times), `actor`. Paging: `before=<id>` for older entries, `after=<id>` for only what is new. `limit` up to 200 |

## Learning from tickets

Built in stages. Each stage is useful on its own and is checked against held-out past projects before it replaces the previous one.

| Stage | What it learns | Method | Runs where |
| --- | --- | --- | --- |
| 1. Similar projects | Which past projects a new idea resembles | Text embeddings (fastembed `bge-small`, 384 dims, ONNX, no GPU) stored in pgvector; nearest neighbours | Embeddings computed in Lambda; search in Postgres |
| 2. Effort | How long tickets take | Gradient-boosted quantile regression (scikit-learn) on area, priority, columns and tables read, migrating reads, dependency count, title length → P50 and P90 days | Trained in GitHub Actions; trees stored as JSON in `model_versions`; predicted in pure Python in Lambda |
| 3. Revenue range | What similar projects earned | Similarity-weighted range from the neighbours, widened when neighbours disagree or are few | Same code in the API and the browser |
| 4. Feasibility | How risky the plan is | Rules first (missing columns, migrations, cancelled look-alikes, as today), then a classifier once enough outcomes exist | Lambda |

### Measuring accuracy

`app/train.py` trains on older projects and tests on the newest 20% (a time-based split: trained in the past, used afterwards, like production). Three candidates are compared every time: the **per-area typical time** (no learning), a **linear model on log days** and **gradient-boosted trees**.

| Metric | Level | Why |
| --- | --- | --- |
| Pinball (quantile) loss, P50 and P90, vs the per-area baseline | ticket | **Decides promotion.** The proper score for quantile estimates; a model must beat the baseline on both |
| MAE (days / weeks) | ticket, project | "Off by how much on average", in units a PM uses |
| PRED(25) | ticket, project | Share of P50 estimates within ±25% of the actual; a classic software-estimation metric |
| P90 coverage | ticket, project | Share that finished within P90: about 90% is calibrated, near 100% means too cautious |
| R² | ticket | Stored for reference only: it compares with guessing the overall mean, and mixing areas inflates it |

Project level is the critical path through each held-out project's tickets, estimated vs actual: that is what a PM decides on. When two learned models are within 2%, the simpler one is kept. The console shows all of this under **How accurate is the effort estimate?**

On the demo data the linear model on log days and the trees tie (the fictional durations are built by multiplying factors, exactly what the log-linear model assumes), so the linear one is used: projects off by 1.28 weeks on average versus 1.71 for the baseline, 88% within ±25%. Project-level P90 coverage is 100% for every model: adding up each ticket's P90 along the critical path is too cautious, and is the next thing to improve (for example by simulating the path from the ticket distributions).

**Honest limits.** Effort can be learned well: there are thousands of tickets. Revenue cannot be learned with much confidence: there are usually only dozens to hundreds of projects with revenue attached. So revenue stays a range with the projects it came from, never a single number. Every evaluation stores its `model_version` so an estimate can be explained later.

## Claude: drafting tickets and previews

| Task | How | Notes |
| --- | --- | --- |
| Draft tickets from an idea | One Messages API call with structured outputs (`output_config.format`) returning the ticket list as JSON: area, title, reads, after, acceptance | Validated against the current `sources` before saving, so it can't invent tables or columns |
| Pre-implementation preview | Streamed call that writes a single self-contained HTML page for the idea, using the drafted tickets as the spec | Saved to S3 under `/previews/<id>/`; served through CloudFront |

- **Model:** `claude-opus-5-5` (the current default) with adaptive thinking; effort set per task (`low` for drafting, `high` for previews). Server-side refusal fallbacks (`fallbacks: "default"`) on by default.
- **Rough cost at Opus 5.5 rates ($4 / $20 per million tokens in/out):** a ticket draft is about $0.07, a preview page about $0.30. **$5 a month buys roughly 12 previews and 15 drafts.**
- **Cheaper option, your call:** Claude Haiku 5.5 (`claude-haiku-5-5`, $0.10 / $0.50) is about 40× cheaper and likely enough for drafting tickets. Not switched by default; see Open decisions.
- **Anthropic doesn't provide an embeddings model**, which is why stage 1 uses the free local fastembed model.
- **Hard cap:** set a monthly spend limit in the Claude Console. The API also stops calling Claude once the month's spend in `llm_usage` reaches `CLAUDE_MONTHLY_BUDGET_USD`, so a bug can't run up a bill.

## The watcher, for real

Built in milestone 2 (`backend/app/watcher.py`, `alerting.py`, `jobs.py`, `slack.py`):

- **How it finds changes:** each scan compares the live catalog with the newest row in `catalog_snapshots`. Nothing tells it what changed. A change becomes a row in `alerts` with its level, the tickets that read the changed table or column (`direct`) and the tickets after them (`downstream`).
- **Same logic in two places:** `backend/app/watcher.py` is a port of `src/watcher.ts` (which still runs in the browser in offline mode). Both test suites run the expected results in `seed/watcher-cases.json`, so they can't drift apart.
- **When it runs (push, not poll):** a change made through the API (the simulated team changes) is scanned for in the same request, so its alert exists before the response returns. A real catalog would announce its own changes the same way (e.g. EventBridge rules on DDL events calling the `{"task": "scan"}` Lambda task). EventBridge Scheduler also runs `scheduled_scan` **hourly** (`WatcherRate`) as a safety net. Open pages don't poll: after any change the API pushes `{"type": "changed", "what": [...]}` to every open page over an API Gateway WebSocket (`/live`, `app/live.py`, connections in `live_connections`), and the page fetches only what changed. Without `/live` (locally, or `EnableLive` off) a page checks once a minute while visible. Before this, every open page called `POST /api/watcher/scan` every 3 seconds (about 29,000 Lambda calls a day per tab, and Neon never slept); the old 15-minute schedule alone kept Neon awake about a third of the day. A scan holds a Postgres advisory lock, so two scans can't record the same change twice.
- **Agent change runs** (`app/runs.py`, `seed/platforms.json`): the affected team asks the agent to apply an alert's fix. The agent plans steps from the playbook for that change kind (no model call, no tokens), stores them in `change_runs`, and does nothing until approved: all remaining steps, or one at a time (or skip / stop). Steps change the radar's own records (a ticket's reads, suggestion, acceptance), file a request on an internal platform (fictional: recorded with an id and the filled form, shown as the step's evidence), or notify the owner in Slack. Each step runs in a savepoint, so a failed step leaves nothing half-done and stops the run. A finished run resolves the alert. A new platform is a JSON entry (URL, how to reach the form, its components); Claude would only be needed for a change no playbook covers, and then with the playbooks as a cached prompt.
- **Demo upstream team:** `POST /api/sim/upstream/{id}` applies a change from `seed/upstream.json` to the catalog tables (the same data the browser uses). It tells the watcher nothing. Because the fictional tables have no real jobs writing to them, the demo keeps their update time fresh before each scan, except for tables the simulated team deliberately stopped.
- **Slack:** with `SLACK_WEBHOOK_URL` set, level 3 alerts post with **Approve** / **Hold** buttons and level 2 posts a heads-up (one message per alert; a daily digest can come later). Button clicks arrive at `POST /api/slack/actions`, are checked against Slack's request signature (`SLACK_SIGNING_SECRET`, requests older than 5 minutes rejected), then update the alert and replace the Slack message with the outcome.
- **Writes are off by default:** the demo's write endpoints (upstream changes, scan now, approve/hold from the radar, reset) work only with `DEMO_WRITES=true`, which `scripts/dev.py` sets locally. Reads stay public. Slack clicks don't depend on it: Slack's signature authenticates them.
- **Accounts** (`app/accounts.py`, `app/passwords.py`): every fictional employee and an admin have a username and password. Passwords are scrypt hashes (standard library, ~50 ms a check); `seed/accounts.json` holds the starting hashes and a database loads each account once, so changed passwords survive releases and demo resets. Wrong passwords answer the same way whether the username exists; five in a row lock the account for 15 minutes (counted in the `accounts` row, no extra service). `POST /api/session` sets an HMAC-signed, HttpOnly, SameSite=Lax cookie holding the account, whether it is the admin, who the admin acts as, when it was issued and when it was last active. It ends after `SESSION_IDLE_MINUTES` (30) without activity and `SESSION_HOURS` (12) after signing in; while someone uses the page it calls `POST /api/session/keepalive` at most every 5 minutes (background refreshes don't count as activity). Every read endpoint needs a session (401 otherwise), so the site opens on the sign-in page; only `/api/health`, `/api/people` and sign-in stay open, and the `/live` WebSocket accepts only signed-in pages; `SESSION_SECRET`, or a key derived from the database URL. The admin finds people with `GET /api/admin/people` (search and team filter, paged on the server) and acts as one with `POST /api/admin/act-as`; that switch is logged and the person's actions are labelled "· by admin".
- **Teams and permissions** (`app/access.py`, mirrored in `src/access.ts`): who a request acts as comes from the cookie above. Every write needs someone signed in (401) and the right team (403 with who may): Product decides ideas, confirms assumptions and drafts; the owning team changes its table and answers requests; teams whose tickets are affected (by ticket key) approve, hold and propose fixes; anyone off the owning team may ask. Requests live in `alerts.requests`; an approved proposal becomes the alert's fix and the affected tickets' suggestion. `events.person` names who did it. Cognito later replaces only `current_person`.
- **Later, real catalogs:** read `information_schema.columns` (Postgres, Redshift `svv_columns`) or Databricks Unity Catalog's `information_schema`, plus each table's last-modified time, in place of the `sources` tables.

### Connecting Slack (optional, about 10 minutes)

1. At api.slack.com/apps, **Create New App → From scratch**, in a workspace you own (a free test workspace is fine).
2. **Incoming Webhooks** → on → **Add New Webhook to Workspace**, pick a channel. Copy the URL into `SLACK_WEBHOOK_URL`.
3. **Basic Information → Signing Secret**: copy into `SLACK_SIGNING_SECRET`.
4. **Interactivity & Shortcuts** → on → Request URL `https://<your site>/api/slack/actions`. Slack must reach it over the internet, so buttons work once the backend is deployed; locally, messages still post but clicks can't arrive.
5. Set `SITE_URL` so the "Open radar" button links to your site.

Locally, put these in `backend/.env` (ignored by git). Never commit them.

## Security

- Secrets (Neon connection string, Claude API key, Slack signing secret and webhook) live in SSM Parameter Store as SecureString and are read once per Lambda cold start. None are in GitHub.
- GitHub deploys with the existing OIDC role, extended to update the two Lambdas, never with stored AWS keys.
- Writes need a signed-in person on the right team (demo sign-in now, Cognito later); Slack requests are verified by signature; `/sim/*` is disabled outside the demo.
- The database role the app uses cannot UPDATE or DELETE `events`, so the activity log stays append-only.
- **The log never loads whole.** The API returns a page (50) at a time, filtered on the server (keyword, time range, actor; `events.at` is indexed, migration 0007), with keyset paging on `id`, which stays fast however long the log gets. The page asks only for what is newer after each action, and holds at most 500 entries; past that it asks you to narrow the search. When the log grows into millions of rows, a `pg_trgm` index makes the keyword search fast too, and old months can move to S3 without breaking the append-only rule.

## Guardrails against surprise bills

1. **AWS Budgets:** alert at $5, again at $10.
2. **Lambda reserved concurrency:** 5 for `api`, 1 for `watcher`, so a traffic flood can't scale cost.
3. **API Gateway throttling:** 10 requests per second, burst 20.
4. **Claude spend limit** in the Console, plus the per-month preview cap above.
5. **Neon free plan** only: no card on file means no overage.

## CI/CD changes

Builds on the pipeline in `feature/ci-cd` (`docs/DEPLOYMENT.md`).

- **CI:** add a Python job: `ruff` (lint), `pytest` (watcher, impact, estimate, API with a test database), Alembic migration check against a throwaway Postgres service container.
- **Deploy (release branches only):** after the frontend upload, package the Lambdas, run Alembic migrations against Neon, update both Lambda functions, then smoke-check `/api/health` reports the new version and a reachable database. Rollback redeploys the previous version's package.
- **Infra:** a second CloudFormation stack (`ticket-radar-api`) for the Lambdas, HTTP API, scheduler, Cognito and the CloudFront `/api/*` route; the deploy role gets `lambda:UpdateFunctionCode` on those two functions only.
- **As built (`feature/backend-deploy`):** simpler than planned. **One** Lambda (`backend/index.py`) serves the API, takes the watcher's schedule (`{"task": "scan"}`) and runs migrations (`{"task": "migrate"}`, called by the deploy, so the database URL never reaches GitHub). The resources live in the existing stack behind `EnableApi` (CloudFront's `/api/*` route has to be on the existing distribution anyway). `scripts/build_lambda.py` packages the runtime dependencies as Linux wheels (16 MB zipped; no scikit-learn, the model is stored trees); CI starts that package in AWS's Lambda image and calls it before any release. Secrets load from SSM at cold start. Reserved concurrency is left out: new AWS accounts often can't reserve any; API Gateway throttling (10/s, burst 20) does that job. Cognito is still to come; until then `DemoWrites` decides whether visitors can change the demo.
- **Training:** a `train.yml` workflow (manual, or weekly) that trains stages 2–4, records metrics, and uploads to `models/<version>/` only if they beat the current model on held-out projects.

## Repository layout

```
backend/
  app/            FastAPI app: routes, db, estimate, watcher, claude, slack
  migrations/     Alembic
  training/       stage 2–4 training scripts
  tests/
  pyproject.toml
src/              frontend (unchanged location)
infra/            cloudformation.yml (hosting) + api.yml (backend)
```

## Milestones

Each is its own `feature/*` branch and PR; releases ship when a milestone is done.

1. **Data in Postgres.** Schema, migrations, seed with today's fictional data, `/radar` and `/tickets`; the frontend reads from the API instead of `data.ts`. *(Built on `feature/backend-db`: 7 tables in `backend/app/tables.py` — sources, source_columns, projects, tickets, ticket_dependencies, ticket_reads, past_projects. Past projects keep revenue as one annual figure for now; the per-quarter `project_revenue` table arrives with real revenue data. Ideas and upstream changes stay in the browser until milestones 2–3. The frontend falls back to `seed/demo.json` when the API is unreachable.)*
2. **Watcher on a schedule.** `watcher` Lambda, alerts in the database, Slack webhook, then Slack buttons. *(Built on `feature/watcher`: migration 0002 adds `catalog_snapshots`, `alerts`, `sim_actions` and `sources.changed_at`; one `alerts` table holds each change and its handling, in place of separate `changes` and `alerts`. See “The watcher, for real” above. The EventBridge schedule and Lambda infra come with the backend deploy.)*
3. **Ideas end to end.** Submit, evaluate (stage 1 + today's rules), decide, all stored, with the activity log in `events`. *(Built on `feature/ideas-backend`: migration 0003 adds `ideas` (with their drafted tickets), `assumptions`, `evaluations` (each with its `model_version`, `rules-v1`), `decisions` (with what was recommended at the time) and `events`, which a trigger keeps append-only. `backend/app/evaluate.py` ports `src/evaluate.ts`; both are tested against `seed/evaluate-cases.json`. Go publishes the drafted tickets into `tickets`, so the watcher covers them. New ideas can be submitted from the console; their build tickets are drafted in milestone 4. Evaluation still uses tag overlap: the text-embedding similarity of stage 1 is its own step, since it needs a model download and pgvector in CI.)*
4. **Claude drafting.** Draft tickets with structured outputs, validated against `sources`. *(Built on `feature/claude-drafting`, `backend/app/drafting.py`: `POST /api/ideas/{id}/draft` asks Claude for the **build tickets only** (Frontend, Backend, Database, Data platform, Data pipeline); code adds the fixed frame around them, the Idea ticket before and STG → QA → Prod after, so the team workflow can't be skipped. The response schema limits `reads.source` to the catalog's ids; `validate()` then checks columns, areas, priorities, `after` links and cycles. A plan with problems is sent back once with the list of problems; a second failure saves nothing (422, `draft.rejected` in the log). Migration 0004 adds `llm_usage` (one row per call, tokens and cost, committed even when the draft is rejected and never cleared by Reset) and `ideas.drafted_model` / `drafted_at`. Calls stop once the month's spend reaches `CLAUDE_MONTHLY_BUDGET_USD` (429); `GET /api/claude/budget` shows it. Without `ANTHROPIC_API_KEY` the feature is off (503) and the console button says so. Tests use a fake Claude, so CI never makes a billed call. Measured prompt: about 1.5k tokens in; a draft costs roughly $0.05 on Opus 5.5 and a fraction of a cent on Haiku 5.5.)*
5. **Learning.** Effort model (stage 2) and the training workflow; revenue range from neighbours (stage 3). *(Built on `feature/learning`. **History:** `backend/app/ticket_history.py` generates about 1,800 fictional finished tickets from 200 past projects (deterministic, seeded into `past_tickets`); their duration depends on area, priority, columns and tables read, migrating sources, waits and title length, with right-skewed noise the model must see through. **Training** (`app/train.py`, `uv run python -m app.train`, weekly in `.github/workflows/train.yml` once `DATABASE_URL` is a repository secret) fits P50 and P90 quantile models, holds out every 5th project, and registers the result in `model_versions`. A model is **promoted only if it beats the per-area baseline** on both quantiles; on the demo data its P50 error is 23% lower and 88% of held-out tickets finish within P90. **Prediction** needs no ML library: the trees are stored as JSON (about 130 kB) and walked in `app/effort.py`. An idea's effort is the critical path through its tickets' "after" links, P50 and (cautiously) P90, in half weeks; the card shows each ticket's predicted days. **Revenue** is now a similarity-weighted mean ± the weighted spread plus a margin that shrinks as more projects count, in both `evaluate.py` and `evaluate.ts` (`rules-v2`, golden cases regenerated). Evaluations store `rules-v2 + <model version>`, `weeks_p90` and the per-ticket estimate. LightGBM was the plan, but its macOS wheel needs Homebrew's libomp; scikit-learn's gradient boosting does the same job with no system install. Migration 0005; `GET /api/models` lists trained models and their held-out results.)*
6. **Previews.** Generated pre-implementation pages under `/previews/`.

## Open decisions

| Decision | Options | Recommendation |
| --- | --- | --- |
| Claude model for drafting | `claude-opus-5-5` (default) · `claude-haiku-5-5` (~40× cheaper) | Yours to choose; Haiku stretches the budget furthest |
| Database host | Neon free · Supabase free (pauses after a week idle) | Neon: wakes on demand instead of needing a manual restore |
| Login | Cognito · a single shared demo passcode | Cognito: free and real, but more setup; passcode is fine for milestone 1 |
| Real catalog source | Postgres/Redshift `information_schema` · Databricks Unity Catalog | Decide when connecting real data |
