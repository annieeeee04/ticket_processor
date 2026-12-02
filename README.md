# Ticket Radar

A demo for B2B product teams: decide earlier whether an idea is worth building, and see every
change another team makes to a table or service your tickets depend on.

**All data is fictional.** The demo proves the workflow, not the accuracy of the estimates.

## What it shows

1. **Idea → decision card.** Pick an idea. The console compares it with past projects and shows
   estimated annual revenue, technical feasibility, effort, risks and the assumptions that still need
   an owner. You decide: Go, Validate first, or Pass. Ideas below a $50k/year best case are
   recommended to pass.
2. **Concrete tickets.** Every project follows the same frame: an **Idea** ticket, the build work
   (**DB**, **Data platform**, **Data pipeline**, **BE**, **FE**), then **STG → QA → Prod**. Each ticket
   says exactly what to build, which table columns it reads and which tickets must finish first.
   The Tickets tab lists them so the breakdown can be checked.
3. **Dependency radar.** An Obsidian-style graph view. Each project gets a slice of the circle: the
   Idea starts near the console, data work sits out near the tables it reads, Backend and Frontend
   come back in, and STG → QA → Prod return to the console. Arrows mean “must finish first”; color
   shows priority. Hover a node to light up its neighbors, drag nodes, scroll to zoom, drag to pan.
4. **Automated alerts when another team changes something you read.** “Upstream” isn't a role: whoever
   owns a table or service is upstream of every ticket that reads it, and any team can be either. In a
   real company teams change what they own as part of normal work and the watcher notices on its own.
   The **Simulate** tab (last, marked demo) lets you play one team at a time, grouped by team (Data
   Platform, Accounts, Billing, Backend, DevOps), and make a change without telling anyone: move a
   table, rename or drop a column or endpoint, add a column, or let a table go stale. The DevOps team
   owns the staging deploy hook every STG ticket uses, so its change shows a wide blast radius.
   A watcher compares every table with its last snapshot every 3 seconds (`src/watcher.ts`), finds
   the change, traces which tickets read that exact column and which tickets come after them, and
   raises an alert:
   - Level 1: logged only (nothing reads it)
   - Level 2: heads-up in the Slack digest (stale data)
   - Level 3: Slack approval request (a read table or column moved, renamed or dropped)

   Nothing is approved by default.
5. **Activity log.** An append-only record of who did what, when, and from where (radar or Slack).

Agents only give suggestions in v1. They do not change code.

## Run it

Frontend:

```bash
npm install
npm run dev
```

Then open http://localhost:5173. On its own it shows the bundled sample (`seed/demo.json`) and the
header says **Offline sample**.

Backend (optional, in a second terminal; needs [uv](https://docs.astral.sh/uv/)):

```bash
cd backend
uv sync
uv run python scripts/dev.py
```

This starts a local Postgres (no install: the `pgserver` package), applies migrations, loads the
demo data and serves the API on port 8000. The frontend's dev server forwards `/api` to it and the
header switches to **API**. The watcher then runs on the server: upstream changes, alerts and
approvals are stored in Postgres and survive a reload. So are ideas: evaluations, confirmed
assumptions and decisions are stored, Go publishes the drafted tickets, you can submit your own
idea from the console, and the activity log is the server's append-only `events` table (searchable by keyword, time range
and who did it, loaded 50 entries at a time). Run one scan by hand with
`uv run python -m app.jobs`. Backend tests: `cd backend && uv run pytest`. Slack setup is in
[docs/BACKEND.md](docs/BACKEND.md#connecting-slack-optional-about-10-minutes).

**Claude drafting (optional).** To let Claude draft an idea's build tickets ("Draft tickets with
Claude" on the decision card), put your key in `backend/.env` (git-ignored) and restart the backend:

```
ANTHROPIC_API_KEY=...
DRAFT_MODEL=claude-opus-5-5          # or claude-haiku-5-5, about 40x cheaper
CLAUDE_MONTHLY_BUDGET_USD=5          # calls stop once this month's spend reaches it
```

Each draft is checked against the table catalog before it is saved, and its tokens and cost are
recorded. Without a key the button stays disabled.

```bash
npm test        # unit tests for the watcher and the estimate
```

## Branches and deployment

Work happens on `feature/<name>` or `fix/<name>` branches and reaches `main` by pull request; CI runs on
every PR. Merging a `release/<x.y.z>` PR into `main` deploys to AWS S3 + CloudFront. See
[docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## Backend in production

Releases can deploy the backend too: one AWS Lambda function behind API Gateway, served at `/api/*`
through the same CloudFront address, a 15-minute watcher schedule, and Neon Postgres, about $0 a
month at demo traffic. Secrets stay in AWS SSM Parameter Store. It is off until you do the one-time
setup in [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md#3-the-backend-optional-about-0-a-month-at-demo-traffic);
the design is in [docs/BACKEND.md](docs/BACKEND.md).

## How the estimate works

`src/evaluate.ts` (and its twin `backend/app/evaluate.py`) scores each past project by tag overlap
(Jaccard) with the idea, keeps shipped projects above 25% similarity, and uses the top three:

- **Revenue range:** their annual revenue, weighted by similarity: the weighted mean ± the weighted
  spread, plus a margin that is wider when fewer projects count.
- **Effort:** with the backend, an **effort model** trained on about 1,800 finished tickets predicts
  each ticket's likely (P50) and cautious (P90) days; the idea's effort is the longest chain through
  the tickets' "after" links. Offline, it is the average weeks of the similar projects.
- **Feasibility:** starts at High; drops a level if a dependency is mid-migration or a similar
  project was cancelled.
- **Recommendation:** Pass if the best case is under $50k/year; otherwise Validate first until every
  assumption is confirmed; then Go. Fewer than two similar projects means “Not enough information”.

The backend trains the effort model on first start (`scripts/dev.py`); retrain with
`cd backend && uv run python -m app.train`. Training compares the per-area typical time, a linear model
on log days and gradient-boosted trees on the newest past projects, and uses a learned model only if
it beats the baseline (the simpler one on a near tie). The decision card shows how each did, per
ticket and per project, under **How accurate is the effort estimate?** (see
[docs/BACKEND.md](docs/BACKEND.md#measuring-accuracy)).

## Project layout

| File | Purpose |
| --- | --- |
| `src/data.ts` | Fictional tickets, tables, past projects, ideas and the changes the Simulate tab can make |
| `src/evaluate.ts` | Revenue, feasibility and recommendation logic |
| `src/watcher.ts` | Snapshot diff, impact tracing and alert levels |
| `src/Radar.tsx` | The radar / dependency graph (SVG + d3-force) |
| `src/DecisionCard.tsx` | The decision card |
| `src/App.tsx` | State, watcher loop, tabs, alerts, Slack preview and activity log |

## Not built yet

- Real change detection against live catalogs (today the watcher diffs an in-memory catalog)
- Real Slack buttons (needs a backend for Slack callbacks)
- Replaying the log on the radar
