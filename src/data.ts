// All data in this file is fictional. It stands in for a company's Jira history,
// revenue records and data catalog until real sources are connected.

export type Priority = 'major' | 'medium' | 'low';
export type System = 'Redshift' | 'MongoDB' | 'PostgreSQL' | 'Databricks' | 'Service';
export type TicketStatus = 'draft' | 'todo' | 'in_progress' | 'needs_review';

export interface Source {
  id: string;
  name: string; // table or service name as code refers to it
  system: System;
  migratingTo?: System; // known, announced migration
}

export interface Ticket {
  id: string;
  title: string;
  priority: Priority;
  status: TicketStatus;
  dependsOn: string[]; // source ids
  after?: string[]; // ticket ids that should land first
  acceptance: string;
  suggestion: string; // the agent's implementation advice (no code changes in v1)
  outdated?: boolean; // suggestion invalidated by an upstream change
  prevStatus?: TicketStatus;
  ideaId?: string;
}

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
  tickets: Omit<Ticket, 'status'>[];
}

export const SOURCES: Source[] = [
  { id: 'orders', name: 'public.orders', system: 'Redshift' },
  { id: 'usage_events', name: 'usage_events', system: 'MongoDB', migratingTo: 'Databricks' },
  { id: 'accounts', name: 'accounts', system: 'PostgreSQL' },
  { id: 'invoices', name: 'invoices', system: 'PostgreSQL' },
  { id: 'billing_svc', name: 'billing-service', system: 'Service' },
  { id: 'notify_svc', name: 'notification-service', system: 'Service' },
];

export const EXISTING_TICKETS: Ticket[] = [
  {
    id: 'T-101',
    title: 'Monthly revenue report refresh',
    priority: 'major',
    status: 'in_progress',
    dependsOn: ['orders', 'accounts'],
    acceptance: 'Report totals match finance close within 0.5%.',
    suggestion: 'Keep reading public.orders in Redshift; add a freshness check before each run.',
  },
  {
    id: 'T-102',
    title: 'Churn risk dashboard',
    priority: 'medium',
    status: 'todo',
    dependsOn: ['orders', 'usage_events'],
    acceptance: 'Dashboard loads in under 3s for the top 50 accounts.',
    suggestion: 'Join orders with usage_events by account_id; cache daily.',
  },
  {
    id: 'T-103',
    title: 'Finance CSV export',
    priority: 'low',
    status: 'todo',
    dependsOn: ['orders', 'invoices'],
    acceptance: 'Export opens in Excel with correct currency formatting.',
    suggestion: 'Stream rows from public.orders joined to invoices; paginate by month.',
  },
  {
    id: 'T-104',
    title: 'Account settings cleanup',
    priority: 'low',
    status: 'in_progress',
    dependsOn: ['accounts'],
    acceptance: 'No regressions in the settings e2e suite.',
    suggestion: 'Remove unused legacy fields behind a feature flag first.',
  },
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

export const IDEAS: Idea[] = [
  {
    id: 'usage-alerts',
    title: 'Usage alerts for enterprise customers',
    pitch: 'Notify enterprise admins when their team is about to hit plan limits, so they upgrade instead of getting blocked.',
    tags: ['alerts', 'usage', 'enterprise', 'notifications'],
    assumptions: [
      { text: 'At least 3 existing enterprise customers would pay for it', owner: 'PM' },
      { text: 'Usage data is reliable in Databricks after the migration', owner: 'TPM' },
    ],
    tickets: [
      {
        id: 'UA-1',
        title: 'Usage thresholds per plan',
        priority: 'major',
        dependsOn: ['accounts'],
        acceptance: 'Every plan has a default threshold; admins can override it.',
        suggestion: 'Add a plan_thresholds table keyed by plan_id; seed defaults from current plan limits.',
        ideaId: 'usage-alerts',
      },
      {
        id: 'UA-2',
        title: 'Daily usage aggregation job',
        priority: 'major',
        dependsOn: ['usage_events'],
        acceptance: 'Daily totals match raw events within 0.1% for 7 days.',
        suggestion: 'Build it on the Databricks copy of usage_events; MongoDB is mid-migration and will be retired.',
        ideaId: 'usage-alerts',
      },
      {
        id: 'UA-3',
        title: 'Alert rules engine',
        priority: 'medium',
        dependsOn: ['accounts', 'usage_events'],
        after: ['UA-1', 'UA-2'],
        acceptance: 'Fires once per threshold crossing; no duplicates in a 24h window.',
        suggestion: 'Evaluate rules after the daily job; store fired alerts to deduplicate.',
        ideaId: 'usage-alerts',
      },
      {
        id: 'UA-4',
        title: 'Email and in-app delivery',
        priority: 'medium',
        dependsOn: ['notify_svc'],
        after: ['UA-3'],
        acceptance: 'Alerts arrive within 15 minutes of the rule firing.',
        suggestion: 'Reuse the notification-service templates used by low-balance alerts.',
        ideaId: 'usage-alerts',
      },
      {
        id: 'UA-5',
        title: 'Admin settings for recipients',
        priority: 'low',
        dependsOn: ['accounts'],
        after: ['UA-1'],
        acceptance: 'Admins can add or remove recipients; changes are audited.',
        suggestion: 'Extend the existing account settings page; reuse its permission checks.',
        ideaId: 'usage-alerts',
      },
    ],
  },
  {
    id: 'invoice-themes',
    title: 'Custom color themes for invoice PDFs',
    pitch: 'Let customers pick brand colors and a logo for the invoices we send on their behalf.',
    tags: ['branding', 'invoices', 'cosmetic'],
    assumptions: [{ text: 'Customers would pay extra for branded invoices', owner: 'PM' }],
    tickets: [
      {
        id: 'IT-1',
        title: 'Theme settings model',
        priority: 'medium',
        dependsOn: ['accounts'],
        acceptance: 'Theme saved per account and validated for contrast.',
        suggestion: 'Store theme as JSON on the account; validate colors server-side.',
        ideaId: 'invoice-themes',
      },
      {
        id: 'IT-2',
        title: 'PDF renderer theming',
        priority: 'medium',
        dependsOn: ['invoices', 'billing_svc'],
        after: ['IT-1'],
        acceptance: 'Rendered PDFs match the theme preview.',
        suggestion: 'Pass theme tokens into the existing invoice template.',
        ideaId: 'invoice-themes',
      },
    ],
  },
];

// What the upstream team silently did in the demo scenario.
export const ORDERS_MIGRATION = {
  sourceId: 'orders',
  newName: 'sales.orders',
  newSystem: 'Databricks' as System,
  staleDays: 2,
  fixSuggestion:
    'Switch reads to sales.orders in Databricks. Before switching, compare 30 days of row counts and revenue totals between the two tables.',
};
