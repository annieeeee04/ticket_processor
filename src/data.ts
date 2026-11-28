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
}

// Every project follows the same frame: an Idea ticket first, the build work, then STG → QA → Prod.

function ideaTicket(id: string, project: string, title: string): TicketDraft {
  return {
    id,
    project,
    area: 'Idea',
    short: 'Idea approved',
    title: `Idea: ${title}. PM and TPM agree on scope and expected revenue.`,
    priority: 'major',
    uses: [],
    acceptance: 'Decision recorded with revenue estimate and assumptions.',
    suggestion: 'Use the decision card as the record.',
  };
}

function releaseTickets(prefix: string, start: number, project: string, buildIds: string[]): TicketDraft[] {
  const stg = `${prefix}-${start}`;
  const qa = `${prefix}-${start + 1}`;
  const prod = `${prefix}-${start + 2}`;
  return [
    {
      id: stg,
      project,
      area: 'STG',
      short: 'Deploy to staging',
      title: 'Deploy all changes to staging and run smoke tests',
      priority: 'medium',
      uses: [],
      after: buildIds,
      acceptance: 'Smoke tests pass on staging.',
      suggestion: 'Deploy behind a feature flag that is off by default.',
    },
    {
      id: qa,
      project,
      area: 'QA',
      short: 'QA sign-off',
      title: 'QA on staging: run the test plan and regression suite, then sign off',
      priority: 'medium',
      uses: [],
      after: [stg],
      acceptance: 'No open major bugs; QA sign-off recorded.',
      suggestion: 'Write the test plan from each ticket’s acceptance criteria.',
    },
    {
      id: prod,
      project,
      area: 'Prod',
      short: 'Release to prod',
      title: 'Release to production, turn on the feature flag, monitor for 24 hours',
      priority: 'major',
      uses: [],
      after: [qa],
      acceptance: 'No error-rate increase in the 24 hours after release.',
      suggestion: 'Roll out to 10% of accounts first.',
    },
  ];
}

const USAGE = 'Usage alerts';
const THEMES = 'Invoice themes';

export const IDEAS: Idea[] = [
  {
    id: 'usage-alerts',
    title: 'Usage alerts for enterprise customers',
    pitch: 'Email enterprise admins when their team reaches 80% of a plan limit, so they upgrade instead of getting blocked.',
    tags: ['alerts', 'usage', 'enterprise', 'notifications'],
    assumptions: [
      { text: 'At least 3 existing enterprise customers would pay for it', owner: 'PM' },
      { text: 'Usage data is reliable in Databricks after the migration', owner: 'TPM' },
    ],
    tickets: [
      ideaTicket('UA-0', USAGE, 'Usage alerts for enterprise customers'),
      {
        id: 'UA-1',
        project: USAGE,
        area: 'Database',
        short: 'Plan limits table',
        title: 'Create plan_limits table (plan_id, metric, limit) and seed defaults for every plan',
        priority: 'major',
        uses: [{ source: 'accounts', columns: ['plan_id'] }],
        after: ['UA-0'],
        acceptance: 'Every plan has a limit for every billed metric.',
        suggestion: 'Add a migration with plan_limits; seed from the current pricing page.',
      },
      {
        id: 'UA-2',
        project: USAGE,
        area: 'Data platform',
        short: 'Databricks access',
        title: 'Get read access to usage_events in Databricks and a scheduled job cluster',
        priority: 'major',
        uses: [{ source: 'usage_events', columns: ['account_id', 'feature', 'quantity', 'ts'] }],
        after: ['UA-0'],
        acceptance: 'Service account can read usage_events in Databricks.',
        suggestion: 'Request access from the Data Platform team; MongoDB is being retired.',
      },
      {
        id: 'UA-3',
        project: USAGE,
        area: 'Data pipeline',
        short: 'Daily usage job',
        title: 'Daily job: sum usage_events per account and feature into usage_daily',
        priority: 'major',
        uses: [{ source: 'usage_events', columns: ['account_id', 'feature', 'quantity', 'ts'] }],
        after: ['UA-2'],
        acceptance: 'Daily totals match raw events within 0.1% for 7 days.',
        suggestion: 'Build it on the Databricks copy of usage_events.',
      },
      {
        id: 'UA-4',
        project: USAGE,
        area: 'Backend',
        short: 'Limit check service',
        title: 'Service: after the daily job, compare usage_daily with plan_limits and record accounts over 80%',
        priority: 'major',
        uses: [],
        after: ['UA-1', 'UA-3'],
        acceptance: 'Fires once per account and metric per billing period.',
        suggestion: 'Store fired alerts in usage_alerts to avoid duplicates.',
      },
      {
        id: 'UA-5',
        project: USAGE,
        area: 'Backend',
        short: 'Alert settings API',
        title: 'API: GET and PUT /settings/usage-alerts (threshold %, recipients)',
        priority: 'medium',
        uses: [{ source: 'accounts', columns: ['account_id', 'admin_email'] }],
        after: ['UA-0'],
        acceptance: 'Only account admins can change settings; changes are audited.',
        suggestion: 'Default recipients to admin_email; reuse the settings permission check.',
      },
      {
        id: 'UA-6',
        project: USAGE,
        area: 'Backend',
        short: 'Send alert emails',
        title: 'Send the alert email to the configured recipients through notification-service',
        priority: 'medium',
        uses: [{ source: 'notify_svc', columns: ['POST /send'] }],
        after: ['UA-4', 'UA-5'],
        acceptance: 'Email arrives within 15 minutes of the check.',
        suggestion: 'Reuse the low-balance alert email template.',
      },
      {
        id: 'UA-7',
        project: USAGE,
        area: 'Frontend',
        short: 'Alert settings page',
        title: 'Settings page: usage alert section to set the threshold and recipients',
        priority: 'low',
        uses: [],
        after: ['UA-5'],
        acceptance: 'Works with keyboard only; shows saved state.',
        suggestion: 'Add a section to the existing notifications settings page.',
      },
      ...releaseTickets('UA', 8, USAGE, ['UA-6', 'UA-7']),
    ],
  },
  {
    id: 'invoice-themes',
    title: 'Custom color themes for invoice PDFs',
    pitch: 'Let customers pick brand colors and a logo for the invoices we send on their behalf.',
    tags: ['branding', 'invoices', 'cosmetic'],
    assumptions: [{ text: 'Customers would pay extra for branded invoices', owner: 'PM' }],
    tickets: [
      ideaTicket('IT-0', THEMES, 'Custom color themes for invoice PDFs'),
      {
        id: 'IT-1',
        project: THEMES,
        area: 'Database',
        short: 'Theme columns',
        title: 'Add brand_color and logo_url columns to accounts',
        priority: 'medium',
        uses: [{ source: 'accounts', columns: ['account_id'] }],
        after: ['IT-0'],
        acceptance: 'Migration runs with no downtime.',
        suggestion: 'Nullable columns; no backfill needed.',
      },
      {
        id: 'IT-2',
        project: THEMES,
        area: 'Backend',
        short: 'Themed PDF render',
        title: 'Invoice PDF renderer reads the account theme',
        priority: 'medium',
        uses: [
          { source: 'invoices', columns: ['invoice_id', 'account_id'] },
          { source: 'billing_svc', columns: ['POST /invoices/render'] },
        ],
        after: ['IT-1'],
        acceptance: 'Rendered PDF matches the preview.',
        suggestion: 'Pass theme tokens into the existing invoice template.',
      },
      {
        id: 'IT-3',
        project: THEMES,
        area: 'Frontend',
        short: 'Theme picker',
        title: 'Billing settings: color picker and logo upload with live invoice preview',
        priority: 'low',
        uses: [],
        after: ['IT-1'],
        acceptance: 'Rejects colors with too little contrast.',
        suggestion: 'Render the preview client-side with the same template.',
      },
      ...releaseTickets('IT', 4, THEMES, ['IT-2', 'IT-3']),
    ],
  },
];

/** Changes other teams make without telling you. The watcher has to find them on its own. */
export interface UpstreamAction {
  id: string;
  team: string;
  label: string;
  description: string;
  apply: (sources: Source[]) => Source[];
}

const edit = (id: string, f: (s: Source) => Source) => (sources: Source[]) =>
  sources.map((s) => (s.id === id ? f(s) : s));

export const UPSTREAM_ACTIONS: UpstreamAction[] = [
  {
    id: 'migrate-orders',
    team: 'Data Platform team',
    label: 'Move orders to Databricks',
    description: 'public.orders becomes sales.orders in Databricks. The Redshift copy stops updating.',
    apply: edit('orders', (s) => ({ ...s, name: 'sales.orders', system: 'Databricks' })),
  },
  {
    id: 'rename-amount',
    team: 'Data Platform team',
    label: 'Rename orders.amount_usd to amount',
    description: 'A naming cleanup. Any query that reads amount_usd will fail.',
    apply: edit('orders', (s) => ({ ...s, columns: s.columns.map((c) => (c === 'amount_usd' ? 'amount' : c)) })),
  },
  {
    id: 'drop-feature',
    team: 'Data Platform team',
    label: 'Drop usage_events.feature',
    description: 'Removed as part of the MongoDB to Databricks migration.',
    apply: edit('usage_events', (s) => ({ ...s, columns: s.columns.filter((c) => c !== 'feature') })),
  },
  {
    id: 'add-region',
    team: 'Accounts team',
    label: 'Add accounts.region',
    description: 'A new column. Nothing reads it yet, so it should only be logged.',
    apply: edit('accounts', (s) => ({ ...s, columns: [...s.columns, 'region'] })),
  },
  {
    id: 'stale-invoices',
    team: 'Billing team',
    label: 'invoices stops updating',
    description: 'A broken sync job. No schema change, but the data goes stale.',
    apply: edit('invoices', (s) => ({ ...s, lastUpdatedDaysAgo: 3 })),
  },
];
