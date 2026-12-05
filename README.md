# Ticket Radar

A demo for B2B product teams: decide earlier whether an idea is worth building, and see every
change another team makes to a table or service your tickets depend on.

**Live:** https://dsocqrc2o7o91.cloudfront.net (version 0.8.0, frontend and backend).
**All data is fictional.** The demo proves the workflow, not the accuracy of the estimates.

## What it shows

1. **Idea → decision card.** Pick an idea in the Console tab. It is compared with past projects and
   the card shows, at the top and highlighted, the **predicted annual revenue** (green when it clears
   the $50k/year bar, red when not), then how long it would take, the technical risk, the
   recommendation with its reason, and the assumptions that still need an owner. Every number has an
   ⓘ that explains it in plain words. You decide: Go, Validate first, or Pass. The card sits in the
   side panel; ⤢ opens it in a larger window.
2. **Concrete tickets.** Every project follows the same frame: an **Idea** ticket, the build work
   (**DB**, **Data platform**, **Data pipeline**, **BE**, **FE**), then **STG → QA → Prod**. Each ticket
   says exactly what to build, which table columns it reads and which tickets must finish first.
   Every ticket has a key with its team's letters and a five-digit number: **PM** product, **DB**,
   **DPLAT**, **DATA**, **BE**, **FE**, **OPS** (staging and release) and **QA**, e.g. `BE-10003`. The
   server hands out the numbers, one sequence per team, never reused. The Tickets tab lists them, searchable and filterable by priority, type and status. With the
   backend and a Claude key, **Claude drafts the build tickets** for a new idea; every draft is checked
   against the table catalog before it is saved.
3. **Dependency radar.** An Obsidian-style map of the tickets and the tables they read. Each team has
   its own slice, in the order work flows; each project is a ring, so its tickets go round from team to
   team and the arrows stay connected across the boundaries. Tables and services sit on the outer ring.
   It shows open work by default, at most the newest 150 tickets; **search** a key or words, switch to
   all tickets, or pick one team to find the rest. Clicking a ticket, on the map or in the Tickets tab,
   shows its **whole chain**: every ticket before and after it, even ones the filter hides. The
   Details panel then lists the project's whole workflow in work order, the chain in bold, each ticket
   one click away. Picking an idea focuses its tickets. **How to read this map** (it opens on the
   first visit) explains the rest.
4. **Alerts when another team changes something you read.** “Upstream” isn't a role: whoever owns a
   table or service is upstream of every ticket that reads it, and any team can be either. In a real
   company teams change what they own as part of normal work and the watcher notices on its own.
   The **Simulate** tab (last, marked demo) lets you play one team at a time (Data Platform, Accounts,
   Billing, Backend, DevOps) and make a change without telling anyone: move a table, rename or drop a
   column or endpoint, add a column, or let a table go stale. The watcher compares every table with
   its last snapshot, finds the change, traces which tickets read that exact column and which come
   after them, and raises an alert:
   - Level 1: logged only (nothing reads it)
   - Level 2: heads-up (stale data)
   - Level 3: approval request, on the radar and in Slack (a read table, column or endpoint moved,
     renamed or dropped)

   A Level 1 change still shows on the map, as a grey dashed ring on the table. Each alert has
   **Show on map** (singles out the table and the tickets it touches) and ⤢ (a larger window).
   Nothing is approved by default. The DevOps team owns the staging deploy hook every STG ticket
   uses, so its change shows a wide blast radius. Each alert also has **Talk to the owner**: the
   affected teams ask the owning team a question or propose a fix; the owner answers, approves or
   rejects, and an approved proposal becomes the fix in the affected tickets.

   **Let the agent apply the fix.** The agent plans the steps from a playbook for that kind of change
   (`seed/platforms.json`: no AI call, so planning costs nothing) and shows them before doing
   anything: switch the tickets' reads, update their suggestion or acceptance, file a request on an
   internal platform (Data Access Portal, Change Calendar, Data Quality Monitor), tell the owner in
   Slack. The affected team approves all remaining steps at once or one at a time, can skip a step or
   stop, and sees progress and each step's result. A platform step shows the form exactly as the
   agent filled it, with the request id it was filed as. To teach the agent another internal
   platform, describe it in `seed/platforms.json` (its URL, how to reach the form, the form's fields)
   and add it to a playbook. The platforms are fictional; a real one would be driven through its API
   or a browser, with screenshots attached. No code is changed.
5. **Activity log.** An append-only record of who did what, when, and from where (radar or Slack),
   searchable by keyword, time range and who did it, loaded 50 entries at a time.

6. **Teams and sign-in.** Everyone sees the same pages; your team decides which buttons work, and the
   server checks the same rules on every write. **Sign in** (top right) with your own username and
   password; every fictional employee has an account, and so does an **admin**, who can act as anyone
   (picked with a search and a team filter, built for thousands of people) and whose actions the log
   marks "by admin". Passwords are stored as scrypt hashes only; five wrong passwords lock an account
   for 15 minutes; anyone can change their password from the account menu. The site opens on the
   sign-in page (the API serves no data without a session), and signs you out after 30 minutes
   without activity, with a one-minute warning and a "Stay signed in" button; a session also ends
   12 hours after signing in. Only **Product** decides on ideas, confirms assumptions and drafts
   tickets; only the team that **owns a table** can change it (Simulate) and answer requests about
   it; only teams whose **tickets are affected** approve or hold a fix and propose one; anyone else
   can ask the owner a question. A disabled button says who can use it (the admin also gets a link to
   act as someone who can). The activity log names the person behind each action.

Agents only give suggestions in v1. They do not change code.

## How the estimate works

`src/evaluate.ts` (and its twin `backend/app/evaluate.py`, tested against the same cases in
`seed/evaluate-cases.json`) scores each past project by tag overlap with the idea, keeps shipped
projects above 25% similarity, and uses the top three:

- **Revenue range:** their annual revenue, weighted by similarity: the weighted mean ± the weighted
  spread, plus a margin that is wider when fewer projects count. Revenue, not profit.
- **Effort:** with the backend and a trained **effort model**, each ticket's likely (P50) and cautious
  (P90) days, learned from about 1,800 finished tickets; the idea's effort is the longest chain
  through the tickets' "after" links. Otherwise, the average weeks of the similar projects.
- **Feasibility:** starts at High; drops a level if a table the plan reads is being migrated, a
  column it needs has disappeared, or a similar project was cancelled.
- **Recommendation:** Pass if the best case is under $50k/year; otherwise Validate first until every
  assumption is confirmed; then Go. Fewer than two similar projects means “Not enough information”.

Training (`backend/app/train.py`) compares the per-area typical time, a linear model on log days and
gradient-boosted trees, trained on older projects and tested on the newest ones. A learned model is
used only if it beats the per-area baseline, and the simpler one wins a near tie. The decision card
shows how each did per ticket and per project under **How accurate is the effort estimate?** See
[docs/BACKEND.md](docs/BACKEND.md#measuring-accuracy) for the metrics and why R² isn't one of them.

## Run it locally

Frontend:

```bash
npm install
npm run dev
```

Open http://localhost:5173. On its own it shows the bundled sample (`seed/demo.json`), the header
says **Offline sample**, and the watcher runs in the browser every 3 seconds. (With the API, the
server scans as soon as a change is made and pushes the news to open pages; nothing polls.)

Backend (optional, in a second terminal; needs [uv](https://docs.astral.sh/uv/)):

```bash
cd backend
uv sync
uv run python scripts/dev.py
```

This starts a local Postgres (no install: the `pgserver` package), applies migrations, loads the
demo data and the ticket history, trains the effort model (a few seconds) and serves the API on port
8000. The frontend's dev server forwards `/api` to it and the header switches to **API**: ideas,
decisions, alerts, simulated changes and the activity log are stored in Postgres and survive a
reload. Run one scan by hand with `uv run python -m app.jobs`; retrain with
`uv run python -m app.train`.

**Demo accounts.** `seed/accounts.json` holds only password hashes. The passwords are in
`demo-accounts.local.md` (git-ignored) on the machine that ran
`uv run python scripts/make_demo_accounts.py`; running it again makes new ones (then
`uv run python -m app.accounts --reload` updates a database that already has accounts).

**Claude drafting (optional).** Put your key in `backend/.env` (git-ignored) and restart the backend:

```
ANTHROPIC_API_KEY=...
DRAFT_MODEL=claude-opus-5-5          # or claude-haiku-5-5, about 40x cheaper
CLAUDE_MONTHLY_BUDGET_USD=5          # calls stop once this month's spend reaches it
```

Without a key the "Draft tickets with Claude" button stays disabled. Slack setup is in
[docs/BACKEND.md](docs/BACKEND.md#connecting-slack-optional-about-10-minutes).

Tests:

```bash
npm test                          # frontend: watcher, estimate, shared cases
cd backend && uv run pytest       # backend: API, watcher, alerts, ideas, drafting, learning, log, Lambda
```

## Branches and deployment

Work happens on `feature/<name>` or `fix/<name>` branches and reaches `main` by pull request; CI runs
on every PR (frontend tests and build, backend lint, migrations and tests against Postgres 16, the
Lambda package run in AWS's Lambda image, and the Docker image). Merging a `release/<x.y.z>` PR into
`main` deploys to production after your approval in GitHub Actions. See
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

**Production** (about $0–1 a month at demo traffic):

| Part | Where |
| --- | --- |
| Frontend | S3 + CloudFront |
| API, migrations, an hourly safety-net scan | One AWS Lambda function behind API Gateway, at `/api/*` on the same CloudFront address |
| Live updates | API Gateway WebSocket at `/live` (with `EnableLive`): the server pushes "what changed" to open pages instead of them polling |
| Database | Neon Postgres (free plan) |
| Secrets | AWS SSM Parameter Store (`/ticket-radar/…`) |

A release uploads the API, migrates the database, publishes the frontend, then checks that both
`/health.json` and `/api/health` report the new version. To turn on Claude drafting in production,
add `/ticket-radar/ANTHROPIC_API_KEY` in SSM. To train the effort model there, add the repository
secret `DATABASE_URL` and run **Actions → Train effort model** (it then also runs weekly). The design
and the cost reasoning are in [docs/BACKEND.md](docs/BACKEND.md).

## Project layout

| Path | Purpose |
| --- | --- |
| `src/App.tsx` | State, watcher loop, tabs, alerts, Slack preview |
| `src/Radar.tsx` | The radar map (SVG + d3-force), its guide and focus |
| `src/DecisionCard.tsx` | The decision card, Claude drafting, model accuracy |
| `src/ActivityLog.tsx` | The activity log and its filters |
| `src/evaluate.ts`, `src/watcher.ts` | Estimate and recommendation; snapshot diff, impact tracing, alert levels |
| `src/access.ts`, `backend/app/access.py` | Teams, demo sign-in and who may do what |
| `src/api.ts` | The API client; falls back to the bundled sample when the API is unreachable |
| `seed/` | The fictional data and the shared test cases both the browser and the server must pass |
| `backend/app/` | FastAPI app: watcher, alerts, Slack, ideas, Claude drafting, effort model, activity log |
| `backend/migrations/` | Alembic migrations (0001–0011) |
| `backend/index.py` | The Lambda entry point: API requests, the scan schedule, migrations |
| `backend/scripts/` | `dev.py` (local backend), `build_lambda.py` (release package) |
| `infra/cloudformation.yml` | AWS: S3, CloudFront, the deploy role, the Lambda, API Gateway, schedule, alarms, budget |
| `.github/workflows/` | `pipeline.yml` (CI and releases), `train.yml` (weekly training) |
| `docs/` | `BACKEND.md` (design), `DEPLOYMENT.md` (releases and one-time setup) |

## Not built yet

- **Company login.** Demo accounts have passwords stored in the radar's own database. Real
  sign-in through the company's SSO (Cognito) would replace that step only; the team rules stay.
  Slack button clicks are verified by Slack but not yet mapped to a team.
- **Real catalogs.** The watcher diffs the catalog stored in the demo database; connecting it to a
  real `information_schema` or Databricks Unity Catalog is still to do.
- **Text similarity.** Ideas are matched to past projects by tag overlap; embedding similarity
  (stage 1 in docs/BACKEND.md) comes next.
- **A calibrated project-level P90.** Adding each ticket's P90 along the critical path is too
  cautious; simulating the path from the ticket distributions would fix it.
- **Pre-implementation previews** generated by Claude (milestone 6).
- Replaying the log on the radar.
