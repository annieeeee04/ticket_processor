# Ticket Radar

A demo for B2B product teams: decide earlier whether an idea is worth building, and see every
upstream change that affects your tickets.

**All data is fictional.** The demo proves the workflow, not the accuracy of the estimates.

## What it shows

1. **Idea → decision card.** Pick an idea. The console compares it with past projects and shows
   estimated annual revenue, technical feasibility, effort, risks and the assumptions that still need
   an owner. You decide: Go, Validate first, or Pass. Ideas below a $50k/year best case are
   recommended to pass.
2. **Dependency radar.** An Obsidian-style graph view. The console sits in the center, tickets on
   the inner ring, tables and services on the outer ring. Lines show who depends on what; color
   shows priority (major / medium / low); node size grows with connections. Drafts are dashed until
   you decide. Hover a node to light up its neighbors, drag nodes, scroll to zoom, drag to pan.
3. **Upstream change.** “Simulate: upstream migrates orders” moves a table to Databricks without
   notice. The radar flags every ticket that depends on it, marks their suggestions outdated and sends
   an approval request (Slack preview). Nothing is approved by default.
4. **Activity log.** An append-only record of who did what, when, and from where (radar or Slack).

Agents only give suggestions in v1. They do not change code.

## Run it

```bash
npm install
npm run dev
```

Then open http://localhost:5173.

## How the estimate works

`src/evaluate.ts` scores each past project by tag overlap (Jaccard) with the idea, keeps shipped
projects above 25% similarity, and uses the top three:

- **Revenue range:** min to max annual revenue of those projects.
- **Effort:** their average engineering weeks.
- **Feasibility:** starts at High; drops a level if a dependency is mid-migration or a similar
  project was cancelled.
- **Recommendation:** Pass if the best case is under $50k/year; otherwise Validate first until every
  assumption is confirmed; then Go. Fewer than two similar projects means “Not enough information”.

## Project layout

| File | Purpose |
| --- | --- |
| `src/data.ts` | Fictional tickets, data sources, past projects and ideas |
| `src/evaluate.ts` | Revenue, feasibility and recommendation logic |
| `src/Radar.tsx` | The radar / dependency graph (SVG) |
| `src/DecisionCard.tsx` | The decision card |
| `src/App.tsx` | State, alerts, Slack preview, details and activity log |

## Not built yet

- Free-text ideas and ticket drafting with an LLM
- Real change detection (schema and freshness checks, repo and Jira watchers)
- Real Slack buttons (needs a backend for Slack callbacks)
- Replaying the log on the radar
