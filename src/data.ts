// All data in this file is fictional. It stands in for a company's Jira history,
// revenue records and data catalog until real sources are connected.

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

export const SOURCES: Source[] = [
  {
    id: 'orders',
    name: 'public.orders',
    system: 'Redshift',
    owner: 'Data Platform team',
    columns: ['order_id', 'account_id', 'amount_usd', 'status', 'created_at'],
    lastUpdatedDaysAgo: 0,
  },
  {
    id: 'usage_events',
    name: 'usage_events',
    system: 'MongoDB',
    owner: 'Data Platform team',
    columns: ['event_id', 'account_id', 'feature', 'quantity', 'ts'],
    lastUpdatedDaysAgo: 0,
    migratingTo: 'Databricks',
  },
  {
    id: 'accounts',
    name: 'accounts',
    system: 'PostgreSQL',
    owner: 'Accounts team',
    columns: ['account_id', 'name', 'plan_id', 'admin_email'],
    lastUpdatedDaysAgo: 0,
  },
  {
    id: 'invoices',
    name: 'invoices',
    system: 'PostgreSQL',
    owner: 'Billing team',
    columns: ['invoice_id', 'account_id', 'total_usd', 'issued_at'],
    lastUpdatedDaysAgo: 0,
  },
  {
    id: 'billing_svc',
    name: 'billing-service',
    system: 'Service',
    owner: 'Billing team',
    columns: ['POST /invoices/render'],
    lastUpdatedDaysAgo: 0,
  },
  {
    id: 'notify_svc',
    name: 'notification-service',
    system: 'Service',
    owner: 'Platform team',
    columns: ['POST /send'],
    lastUpdatedDaysAgo: 0,
  },
];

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

const withStatus = (drafts: TicketDraft[], status: (t: TicketDraft) => TicketStatus): Ticket[] =>
  drafts.map((t) => ({ ...t, status: status(t) }));

const REVENUE = 'Revenue report';
const CHURN = 'Churn risk';

// Two projects already in flight.
export const EXISTING_TICKETS: Ticket[] = [
  ...withStatus(
    [
      ideaTicket('RR-0', REVENUE, 'Monthly revenue report for Finance'),
      {
        id: 'RR-1',
        project: REVENUE,
        area: 'Data pipeline',
        short: 'Monthly revenue job',
        title: 'Nightly job: sum orders into monthly revenue per account (revenue_monthly table)',
        priority: 'major',
        uses: [{ source: 'orders', columns: ['account_id', 'amount_usd', 'created_at'] }],
        after: ['RR-0'],
        acceptance: 'Monthly totals match the finance close within 0.5%.',
        suggestion: 'Read public.orders incrementally by created_at; upsert into revenue_monthly.',
      },
      {
        id: 'RR-2',
        project: REVENUE,
        area: 'Backend',
        short: 'Revenue API',
        title: 'API: GET /reports/revenue?month= returns revenue per account with account names',
        priority: 'major',
        uses: [{ source: 'accounts', columns: ['account_id', 'name'] }],
        after: ['RR-1'],
        acceptance: 'Responds in under 500 ms for a full month.',
        suggestion: 'Join revenue_monthly with accounts on account_id; cache per month.',
      },
      {
        id: 'RR-3',
        project: REVENUE,
        area: 'Frontend',
        short: 'Revenue report page',
        title: 'Revenue report page: month picker, table by account, CSV download',
        priority: 'medium',
        uses: [],
        after: ['RR-2'],
        acceptance: 'CSV opens in Excel with correct currency formatting.',
        suggestion: 'Reuse the existing table component; stream the CSV from the API.',
      },
      ...releaseTickets('RR', 4, REVENUE, ['RR-3']),
    ],
    (t) => (t.id === 'RR-0' ? 'done' : t.id === 'RR-1' ? 'in_progress' : 'todo'),
  ),
  ...withStatus(
    [
      ideaTicket('CR-0', CHURN, 'Show churn risk on the account page'),
      {
        id: 'CR-1',
        project: CHURN,
        area: 'Backend',
        short: 'Churn score API',
        title: 'API: GET /accounts/:id/churn-risk scores the last 90 days of orders and usage',
        priority: 'medium',
        uses: [
          { source: 'orders', columns: ['account_id', 'status', 'created_at'] },
          { source: 'usage_events', columns: ['account_id', 'quantity', 'ts'] },
        ],
        after: ['CR-0'],
        acceptance: 'Score is between 0 and 100 and documented in the API spec.',
        suggestion: 'Compute the score on request; cache it for 24 hours per account.',
      },
      {
        id: 'CR-2',
        project: CHURN,
        area: 'Frontend',
        short: 'Churn badge',
        title: 'Account page: churn risk badge (low / medium / high) next to the plan name',
        priority: 'low',
        uses: [],
        after: ['CR-1'],
        acceptance: 'Badge loads without delaying the rest of the page.',
        suggestion: 'Fetch the score lazily after the page renders.',
      },
      ...releaseTickets('CR', 3, CHURN, ['CR-2']),
    ],
    (t) => (t.id === 'CR-0' ? 'done' : t.id === 'CR-1' ? 'in_progress' : 'todo'),
  ),
];

export const HISTORY: HistoricalProject[] = [
  { id: 'H-01', name: 'Low-balance email alerts', tags: ['alerts', 'notifications', 'enterprise'], annualRevenue: 150_000, weeks: 5, outcome: 'shipped' },
  { id: 'H-02', name: 'Admin usage dashboard', tags: ['usage', 'enterprise', 'analytics'], annualRevenue: 140_000, weeks: 7, outcome: 'shipped' },
  { id: 'H-03', name: 'API quota warnings', tags: ['alerts', 'usage', 'api'], annualRevenue: 110_000, weeks: 6, outcome: 'shipped' },
  { id: 'H-04', name: 'Slack integration for reports', tags: ['integration', 'notifications', 'reports'], annualRevenue: 60_000, weeks: 4, outcome: 'shipped' },
  { id: 'H-05', name: 'Custom report branding', tags: ['branding', 'reports', 'cosmetic'], annualRevenue: 9_000, weeks: 3, outcome: 'shipped' },
  { id: 'H-06', name: 'Invoice template editor', tags: ['branding', 'invoices', 'cosmetic'], annualRevenue: 12_000, weeks: 5, outcome: 'shipped' },
  { id: 'H-07', name: 'Portal dark mode', tags: ['cosmetic', 'ui'], annualRevenue: 0, weeks: 4, outcome: 'shipped' },
  { id: 'H-08', name: 'Predictive churn scoring', tags: ['ml', 'analytics', 'enterprise'], annualRevenue: 0, weeks: 12, outcome: 'cancelled' },
  { id: 'H-09', name: 'Enterprise SSO', tags: ['enterprise', 'security'], annualRevenue: 260_000, weeks: 8, outcome: 'shipped' },
  { id: 'H-10', name: 'PDF export of dashboards', tags: ['reports', 'export'], annualRevenue: 35_000, weeks: 3, outcome: 'shipped' },
];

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
