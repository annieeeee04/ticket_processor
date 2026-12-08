import type { Person } from './access';
import type { Idea, RadarData, Source } from './data';
import type { Change, Level } from './watcher';

export type DataOrigin = 'api' | 'sample';

/** An alert as the backend stores it (GET /api/alerts). */
export interface ServerAlert {
  id: number;
  change: Change;
  level: Level;
  direct: string[];
  downstream: string[];
  fix: string;
  status: 'open' | 'held' | 'approved' | 'logged';
  detectedAt: string; // ISO time
  latencySec?: number;
  resolvedBy?: string;
  resolvedVia?: 'radar' | 'slack';
  requests: AlertRequest[];
  runs: ChangeRun[];
}

/** One step of an agent change run (backend/app/runs.py). */
export interface RunStep {
  n: number;
  kind: 'radar' | 'platform' | 'notify';
  title: string;
  status: 'pending' | 'done' | 'skipped' | 'failed';
  platform?: string;
  fields?: { label: string; value: string }[];
  by?: string;
  at?: string;
  result?: {
    text: string;
    evidence?: { platform: string; url: string; how: string[]; fields: { label: string; value: string }[]; submit: string; requestId: string; simulated: boolean };
  };
}

/** The agent's plan to apply a fix, done all at once or step by step. */
export interface ChangeRun {
  id: number;
  alertId: number;
  status: 'planned' | 'running' | 'done' | 'stopped';
  createdBy: string;
  createdAt: string;
  steps: RunStep[];
}

/** An internal platform the agent knows (seed/platforms.json). */
export interface Platform {
  id: string;
  name: string;
  does: string;
  url: string;
  how: string[];
  submit: string;
}

/** Who is signed in: the account, and who actions are done as (the admin: whoever they act as). */
export interface SessionInfo {
  account?: string;
  isAdmin: boolean;
  me?: Person;
}

/** A request to change a username or password, approved by the admin. */
export interface AccountRequest {
  id: number;
  account: string;
  kind: 'username' | 'password';
  newUsername?: string;
  status: 'pending' | 'approved' | 'rejected' | 'cancelled';
  createdAt: string;
  decidedAt?: string;
  decidedBy?: string;
  note?: string;
}

/** How many changes of a kind are left in its window. */
export interface ChangeLimit {
  kind: 'username' | 'password';
  max: number;
  window: string;
  used: number;
  nextAt?: string;
}

export interface AccountSettings {
  username: string;
  limits: ChangeLimit[];
  requests: AccountRequest[];
  needsApproval: boolean;
  pendingForAdmin?: number;
}

/** A question to a table's owner, or a fix proposed for the owner to approve. */
export interface AlertRequest {
  id: number;
  kind: 'question' | 'proposal';
  text: string;
  by: string; // "Raj Patel (Data Pipeline)"
  team: string;
  at: string;
  status: 'open' | 'answered' | 'approved' | 'rejected';
  reply?: { by: string; text: string; at: string };
}

/** A simulated upstream change and whether it was made (GET /api/sim/upstream). */
export interface ServerUpstreamAction {
  id: string;
  appliedAt?: string;
  alertId?: number;
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(method: 'GET' | 'POST' | 'PUT' | 'DELETE', path: string, body?: unknown, timeoutMs = 10000): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: { Accept: 'application/json', ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(timeoutMs),
  });
  if (!res.ok) {
    const detail = await res.json().then((j) => j.detail as string, () => res.statusText);
    throw new ApiError(res.status, detail || `HTTP ${res.status}`);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

/** An idea as the backend stores it (GET /api/ideas): the frontend Idea plus its stored state. */
export interface ServerIdea extends Omit<Idea, 'assumptions'> {
  project: string;
  assumptions: (Idea['assumptions'][number] & { confirmed: boolean })[];
  origin: 'seed' | 'radar';
  decision?: 'go' | 'validate' | 'pass';
  evaluation?: ServerEvaluation;
  draftedModel?: string;
}

/** The effort model's estimate for an idea: the critical path through its tickets, P50 and P90. */
export interface ServerEffort {
  model: string;
  p50Weeks: number;
  p90Weeks: number;
  tickets: { id: string; p50Days: number; p90Days: number }[];
}

/** How one candidate model did on the held-out (newest) projects. */
export interface CandidateScore {
  pinballP50: number;
  pinballP90: number;
  maeDays: number;
  pred25: number;
  p90Coverage: number;
  r2: number;
  project: { maeWeeks: number; pred25: number; p90Coverage: number };
}

/** A trained model in the registry (GET /api/models). */
export interface ServerModel {
  version: string;
  name: string;
  trainedAt: string;
  rows: number;
  promoted: boolean;
  metrics: {
    split?: { kind: string; testFrom: string; trainRows: number; testRows: number; testProjects: number };
    candidates?: Record<string, CandidateScore>;
    chosen?: string | null;
  };
}

/** A stored evaluation (POST /api/ideas/:id/evaluate). */
export interface ServerEvaluation {
  id: number;
  modelVersion: string;
  recommendation: string;
  createdAt: string;
  effort?: ServerEffort;
}

/** Whether Claude drafting is set up, and this month's spend against the cap (GET /api/claude/budget). */
export interface ClaudeBudget {
  configured: boolean;
  model: string;
  spentUsd: number;
  capUsd: number;
}

/** Filters and paging for GET /api/events. */
export interface EventQuery {
  q?: string;
  since?: string;
  until?: string;
  actor?: string;
  limit?: number;
  before?: number;
  after?: number;
}

/** One line of the activity log (GET /api/events). */
export interface ServerEvent {
  id: number;
  at: string;
  actor: 'system' | 'agent' | 'you' | 'upstream';
  via?: 'radar' | 'slack';
  kind: string;
  text: string;
  person?: string;
}

/** The server-side watcher, ideas and log. Used when the page loaded its data from the API. */
export const server = {
  radar: () => call<RadarData>('GET', '/api/radar'),
  ideas: () => call<ServerIdea[]>('GET', '/api/ideas'),
  submitIdea: (idea: { title: string; pitch: string; tags: string[] }) => call<ServerIdea>('POST', '/api/ideas', idea),
  evaluateIdea: (id: string) => call<ServerEvaluation>('POST', `/api/ideas/${id}/evaluate`),
  setAssumption: (id: string, position: number, confirmed: boolean) =>
    call<ServerIdea>('PUT', `/api/ideas/${id}/assumptions/${position}`, { confirmed }),
  decide: (id: string, decision: 'go' | 'validate' | 'pass') =>
    call<{ idea: ServerIdea; published: string[] }>('POST', `/api/ideas/${id}/decision`, { decision }),
  // Claude can take a while (and retries once on a bad plan), so this one waits longer.
  draft: (id: string) => call<ServerIdea>('POST', `/api/ideas/${id}/draft`, undefined, 120000),
  models: () => call<ServerModel[]>('GET', '/api/models'),
  claudeBudget: () => call<ClaudeBudget>('GET', '/api/claude/budget'),
  /** A page of the log, newest first. `before` pages back; `after` gets only what is newer. */
  events: (params: EventQuery = {}) => {
    const qs = new URLSearchParams(
      Object.entries(params).flatMap(([k, v]) => (v === undefined || v === '' ? [] : [[k, String(v)]])),
    ).toString();
    return call<ServerEvent[]>('GET', `/api/events${qs ? `?${qs}` : ''}`);
  },
  scan: () => call<{ scannedAt: string; alerts: ServerAlert[]; sources: Source[] }>('POST', '/api/watcher/scan'),
  alerts: () => call<ServerAlert[]>('GET', '/api/alerts'),
  upstreamActions: () => call<ServerUpstreamAction[]>('GET', '/api/sim/upstream'),
  makeUpstreamChange: (id: string) => call<ServerUpstreamAction[]>('POST', `/api/sim/upstream/${id}`),
  resolve: (id: number, action: 'approve' | 'hold') => call<ServerAlert>('POST', `/api/alerts/${id}/resolve`, { action }),
  reset: () => call<void>('POST', '/api/sim/reset'),
  startRun: (alertId: number) => call<ServerAlert>('POST', `/api/alerts/${alertId}/runs`),
  runStep: (runId: number, action: 'run' | 'skip' | 'all', step?: number) =>
    call<ServerAlert>('POST', `/api/runs/${runId}/steps`, { action, step }),
  stopRun: (runId: number) => call<ServerAlert>('POST', `/api/runs/${runId}/stop`),
  platforms: () => call<{ platforms: Platform[] }>('GET', '/api/platforms'),
  ask: (id: number, kind: AlertRequest['kind'], text: string) =>
    call<ServerAlert>('POST', `/api/alerts/${id}/requests`, { kind, text }),
  reply: (id: number, requestId: number, decision: 'answer' | 'approve' | 'reject', text: string) =>
    call<ServerAlert>('POST', `/api/alerts/${id}/requests/${requestId}/reply`, { decision, text }),
  /** Who is signed in (demo sign-in; production uses the company's SSO). */
  session: () => call<{ session?: SessionInfo }>('GET', '/api/people').then((r) => r.session ?? { isAdmin: false }),
  /** Who is signed in, and after how many idle minutes the page signs out. Fails when there is no API. */
  people: () => {
    return fetch('/api/people', { headers: { Accept: 'application/json' }, signal: AbortSignal.timeout(5000) }).then((res) => {
      if (!res.ok || !(res.headers.get('content-type') ?? '').includes('application/json')) throw new Error(`API answered ${res.status}`);
      return res.json() as Promise<{ session?: SessionInfo; idleMinutes?: number }>;
    });
  },
  keepalive: () => call<void>('POST', '/api/session/keepalive'),
  signIn: (username: string, password: string) => call<SessionInfo>('POST', '/api/session', { username, password }),
  signOut: () => call<void>('DELETE', '/api/session'),
  /** Your username, changes left, and your requests (Settings). */
  accountSettings: () => call<AccountSettings>('GET', '/api/account/settings'),
  /** Ask to change your username or password; the admin approves it before it applies. */
  requestChange: (body: { kind: 'username'; current: string; username: string } | { kind: 'password'; current: string; password: string }) =>
    call<AccountRequest>('POST', '/api/account/requests', body),
  cancelRequest: (id: number) => call<void>('POST', `/api/account/requests/${id}/cancel`),
  /** Admin only: username and password changes waiting for a decision. */
  accountRequests: () => call<AccountRequest[]>('GET', '/api/admin/account-requests'),
  decideRequest: (id: number, approve: boolean, note?: string) =>
    call<AccountRequest>('POST', `/api/admin/account-requests/${id}`, { approve, note }),
  /** Admin only: everyone they can act as, searched and filtered on the server. */
  adminPeople: (params: { q?: string; team?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams(Object.entries(params).flatMap(([k, v]) => (v === undefined || v === '' ? [] : [[k, String(v)]]))).toString();
    return call<{ total: number; people: Person[] }>('GET', `/api/admin/people${qs ? `?${qs}` : ''}`);
  },
  actAs: (personId: string | null) => call<SessionInfo>('POST', '/api/admin/act-as', { personId }),
};
