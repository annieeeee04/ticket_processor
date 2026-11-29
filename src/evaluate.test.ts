import { describe, expect, it } from 'vitest';
import { applyUpstream, IDEAS, UPSTREAM_ACTIONS } from './data';
import { HISTORY, SOURCES } from './demoData';
import { evaluateIdea } from './evaluate';

const usageAlerts = IDEAS.find((i) => i.id === 'usage-alerts')!;
const invoiceThemes = IDEAS.find((i) => i.id === 'invoice-themes')!;

describe('evaluateIdea', () => {
  it('estimates revenue from the three most similar shipped projects', () => {
    const ev = evaluateIdea(usageAlerts, HISTORY, SOURCES, []);
    expect(ev.revenue).toEqual({ low: 110_000, high: 150_000 });
    expect(ev.weeks).toBe(6);
    expect(ev.feasibility).toBe('Medium'); // usage_events is mid-migration
  });

  it('recommends validating until every assumption is confirmed, then Go', () => {
    expect(evaluateIdea(usageAlerts, HISTORY, SOURCES, []).recommendation).toBe('validate');
    expect(evaluateIdea(usageAlerts, HISTORY, SOURCES, [true, true]).recommendation).toBe('go');
  });

  it('recommends passing when the best case is under $50k a year', () => {
    const ev = evaluateIdea(invoiceThemes, HISTORY, SOURCES, [true]);
    expect(ev.recommendation).toBe('pass');
    expect(ev.revenue?.high).toBe(12_000);
  });

  it('drops feasibility to Low when a column the plan reads disappears', () => {
    const dropped = applyUpstream(UPSTREAM_ACTIONS.find((a) => a.id === 'drop-feature')!.op, SOURCES);
    const ev = evaluateIdea(usageAlerts, HISTORY, dropped, [true, true]);
    expect(ev.feasibility).toBe('Low');
    expect(ev.recommendation).toBe('validate');
    expect(ev.risks.some((r) => r.includes('feature'))).toBe(true);
  });
});
