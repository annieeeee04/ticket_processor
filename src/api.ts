import type { RadarData } from './data';
import { DEMO } from './demoData';

export type DataOrigin = 'api' | 'sample';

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
