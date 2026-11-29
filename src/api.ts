import type { RadarData, Source } from './data';
import { DEMO } from './demoData';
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

async function call<T>(method: 'GET' | 'POST', path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method,
    headers: { Accept: 'application/json', ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
    signal: AbortSignal.timeout(10000),
  });
  if (!res.ok) {
    const detail = await res.json().then((j) => j.detail as string, () => res.statusText);
    throw new ApiError(res.status, detail || `HTTP ${res.status}`);
  }
  return (res.status === 204 ? undefined : await res.json()) as T;
}

/** The server-side watcher. Used when the page loaded its data from the API. */
export const server = {
  scan: () => call<{ scannedAt: string; alerts: ServerAlert[]; sources: Source[] }>('POST', '/api/watcher/scan'),
  alerts: () => call<ServerAlert[]>('GET', '/api/alerts'),
  upstreamActions: () => call<ServerUpstreamAction[]>('GET', '/api/sim/upstream'),
  makeUpstreamChange: (id: string) => call<ServerUpstreamAction[]>('POST', `/api/sim/upstream/${id}`),
  resolve: (id: number, action: 'approve' | 'hold') => call<ServerAlert>('POST', `/api/alerts/${id}/resolve`, { action }),
  reset: () => call<void>('POST', '/api/sim/reset'),
};

/**
 * Loads tables, tickets and past projects from the backend. When the API is not
 * reachable (not deployed yet, or the dev server isn't running) the app keeps working
 * on the bundled sample and says so in the header.
 */
export async function loadRadarData(): Promise<{ data: RadarData; origin: DataOrigin }> {
  try {
    const res = await fetch('/api/radar', {
      headers: { Accept: 'application/json' },
      signal: AbortSignal.timeout(5000),
    });
    const type = res.headers.get('content-type') ?? '';
    if (!res.ok || !type.includes('application/json')) throw new Error(`API answered ${res.status} ${type}`);
    return { data: (await res.json()) as RadarData, origin: 'api' };
  } catch (err) {
    console.info('[api] using bundled sample data:', err instanceof Error ? err.message : err);
    return { data: DEMO, origin: 'sample' };
  }
}
