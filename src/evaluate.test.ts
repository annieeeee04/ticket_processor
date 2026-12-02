import { describe, expect, it } from 'vitest';
import { applyUpstream, IDEAS, UPSTREAM_ACTIONS } from './data';
import { HISTORY, SOURCES } from './demoData';
import { evaluateIdea, revenueRange } from './evaluate';

const usageAlerts = IDEAS.find((i) => i.id === 'usage-alerts')!;
const invoiceThemes = IDEAS.find((i) => i.id === 'invoice-themes')!;

describe('evaluateIdea', () => {
  it('estimates revenue from the three most similar shipped projects', () => {
    const ev = evaluateIdea(usageAlerts, HISTORY, SOURCES, []);
    expect(ev.similar.map((s) => s.project.id)).toEqual(['H-01', 'H-02', 'H-03']);
    // Weighted toward the closest match (H-01, $150k) and wider than the min–max of $110k–$150k.
    expect(ev.revenue).toEqual({ low: 100_000, high: 174_000 });
    expect(ev.weeks).toBe(6);
    expect(ev.weeksP90).toBeNull(); // no effort model offline
    expect(ev.feasibility).toBe('Medium'); // usage_events is mid-migration
  });

  it('recommends validating until every assumption is confirmed, then Go', () => {
    expect(evaluateIdea(usageAlerts, HISTORY, SOURCES, []).recommendation).toBe('validate');
    expect(evaluateIdea(usageAlerts, HISTORY, SOURCES, [true, true]).recommendation).toBe('go');
  });

  it('recommends passing when the best case is under $50k a year', () => {
    const ev = evaluateIdea(invoiceThemes, HISTORY, SOURCES, [true]);
    expect(ev.recommendation).toBe('pass');
    expect(ev.revenue?.high).toBe(15_000);
  });

  it('widens the revenue range when projects disagree or are few', () => {
    const p = (annualRevenue: number) => ({ id: 'x', name: 'x', tags: [], annualRevenue, weeks: 4, outcome: 'shipped' as const });
    const agree = revenueRange([1, 1, 1].map((score) => ({ project: p(100_000), score })));
    const disagree = revenueRange([50_000, 100_000, 150_000].map((r) => ({ project: p(r), score: 1 })));
    const few = revenueRange([{ project: p(100_000), score: 1 }]);
    expect(agree).toEqual({ low: 86_000, high: 114_000 });
    expect(disagree.high - disagree.low).toBeGreaterThan(agree.high - agree.low);
    expect(few).toEqual({ low: 75_000, high: 125_000 });
  });

  it('uses the effort model’s weeks when the server sends them', () => {
    const ev = evaluateIdea(usageAlerts, HISTORY, SOURCES, [], { p50Weeks: 4.5, p90Weeks: 7 });
    expect([ev.weeks, ev.weeksP90]).toEqual([4.5, 7]);
  });

  it('drops feasibility to Low when a column the plan reads disappears', () => {
    const dropped = applyUpstream(UPSTREAM_ACTIONS.find((a) => a.id === 'drop-feature')!.op, SOURCES);
    const ev = evaluateIdea(usageAlerts, HISTORY, dropped, [true, true]);
    expect(ev.feasibility).toBe('Low');
    expect(ev.recommendation).toBe('validate');
    expect(ev.risks.some((r) => r.includes('feature'))).toBe(true);
  });
});
