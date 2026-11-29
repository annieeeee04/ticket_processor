import ideasSeed from '../seed/ideas.json';
import upstreamSeed from '../seed/upstream.json';

// Types plus the fictional ideas and upstream changes the demo still drives from the browser.
// Tables, tickets and past projects live in seed/demo.json: the backend seeds Postgres from
// it, and the frontend falls back to it when the API is offline (see src/api.ts).

export type Priority = 'major' | 'medium' | 'low';
export type System = 'Redshift' | 'MongoDB' | 'PostgreSQL' | 'Databricks' | 'Service';
export type Area =
  | 'Idea'
  | 'Frontend'
  | 'Backend'
  | 'Database'
  | 'Data platform'
  | 'Data pipeline'
  | 'STG'
  | 'QA'
  | 'Prod';
export type TicketStatus = 'draft' | 'todo' | 'in_progress' | 'done';

/** The order a project moves through, used for sorting and the ticket table. */
export const AREA_ORDER: Area[] = ['Idea', 'Database', 'Data platform', 'Data pipeline', 'Backend', 'Frontend', 'STG', 'QA', 'Prod'];

export const AREA_SHORT: Record<Area, string> = {
  Idea: 'IDEA',
  Frontend: 'FE',
  Backend: 'BE',
  Database: 'DB',
  'Data platform': 'DPLAT',
  'Data pipeline': 'DATA',
  STG: 'STG',
  QA: 'QA',
  Prod: 'PROD',
};

/** A table or service other teams own. The watcher compares snapshots of these. */
export interface Source {
  id: string;
  name: string; // as code refers to it
  system: System;
  owner: string; // upstream team
  columns: string[]; // for a service: its endpoints
  lastUpdatedDaysAgo: number;
  migratingTo?: System; // an announced migration
}

/** Which source a ticket reads, down to the columns, so a column change can be traced. */
export interface Use {
  source: string;
  columns: string[];
}

export interface Ticket {
  id: string;
  project: string;
  area: Area;
  short: string; // 2–4 words for the graph label
  title: string; // exactly what to do
  priority: Priority;
  status: TicketStatus;
  uses: Use[];
  after?: string[]; // tickets that must land first
  acceptance: string;
  suggestion: string; // agent's implementation advice (no code changes in v1)
}

export type TicketDraft = Omit<Ticket, 'status'>;

export interface HistoricalProject {
  id: string;
  name: string;
  tags: string[];
  annualRevenue: number; // USD per year, attributed by finance
  weeks: number; // actual engineering weeks
  outcome: 'shipped' | 'cancelled';
}

/** What the radar needs to start: served by GET /api/radar, or the bundled seed when the API is offline. */
export interface RadarData {
  sources: Source[];
  tickets: Ticket[];
  history: HistoricalProject[];
}

export interface Assumption {
  text: string;
  owner: 'PM' | 'TPM' | 'Dev';
}

export interface Idea {
  id: string;
  title: string;
  pitch: string;
  tags: string[];
  assumptions: Assumption[];
  tickets: TicketDraft[];
  /** Set when Claude drafted the build tickets (backend only); otherwise they come from the template. */
  draftedModel?: string;
}

/** Ideas to try, each with its drafted tickets from Idea to Prod (seed/ideas.json, shared with the backend). */
export const IDEAS = ideasSeed as Idea[];

/**
 * Changes other teams make without telling you; the watcher has to find them on its own.
 * Defined as data in seed/upstream.json so the backend applies exactly the same changes.
 */
export type UpstreamOp =
  | { type: 'move'; source: string; name: string; system: System }
  | { type: 'rename_column'; source: string; from: string; to: string }
  | { type: 'drop_column'; source: string; column: string }
  | { type: 'add_column'; source: string; column: string }
  | { type: 'stop_updates'; source: string; days: number };

export interface UpstreamAction {
  id: string;
  team: string;
  label: string;
  description: string;
  op: UpstreamOp;
}

export const UPSTREAM_ACTIONS = upstreamSeed as UpstreamAction[];

/** Returns the catalog after the change; the source list is otherwise untouched. */
export function applyUpstream(op: UpstreamOp, sources: Source[]): Source[] {
  return sources.map((s) => {
    if (s.id !== op.source) return s;
    switch (op.type) {
      case 'move':
        return { ...s, name: op.name, system: op.system };
      case 'rename_column':
        return { ...s, columns: s.columns.map((c) => (c === op.from ? op.to : c)) };
      case 'drop_column':
        return { ...s, columns: s.columns.filter((c) => c !== op.column) };
      case 'add_column':
        return { ...s, columns: [...s.columns, op.column] };
      case 'stop_updates':
        return { ...s, lastUpdatedDaysAgo: op.days };
    }
  });
}
