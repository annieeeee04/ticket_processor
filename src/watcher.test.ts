import { describe, expect, it } from 'vitest';
import { applyUpstream, UPSTREAM_ACTIONS } from './data';
import { EXISTING_TICKETS, SOURCES } from './demoData';
import { analyzeImpact, diffSources } from './watcher';

const apply = (id: string) => applyUpstream(UPSTREAM_ACTIONS.find((a) => a.id === id)!.op, SOURCES);

function detect(actionId: string) {
  const next = apply(actionId);
  const changes = diffSources(SOURCES, next);
  return changes.map((c) => ({ change: c, impact: analyzeImpact(c, EXISTING_TICKETS, next.find((s) => s.id === c.sourceId)!) }));
}

describe('diffSources', () => {
  it('finds nothing when nothing changed', () => {
    expect(diffSources(SOURCES, SOURCES)).toEqual([]);
  });

  it('reads one column out and one in at the same position as a rename', () => {
    const [{ change }] = detect('rename-amount');
    expect(change).toMatchObject({ kind: 'column_renamed', column: 'amount_usd', newColumn: 'amount' });
  });

  it('detects a moved table, a dropped column, an added column and stale data', () => {
    expect(detect('migrate-orders')[0].change.kind).toBe('moved');
    expect(detect('drop-feature')[0].change).toMatchObject({ kind: 'column_dropped', column: 'feature' });
    expect(detect('add-region')[0].change).toMatchObject({ kind: 'column_added', column: 'region' });
    expect(detect('stale-invoices')[0].change.kind).toBe('stale');
  });
});

describe('analyzeImpact', () => {
  it('flags only tickets that read the renamed column, plus everything after them', () => {
    const [{ impact }] = detect('rename-amount');
    expect(impact.level).toBe(3);
    expect(impact.direct).toEqual(['DATA-10001']); // BE-10002 reads orders but not amount_usd
    expect(impact.downstream).toEqual(['BE-10001', 'FE-10001', 'OPS-10001', 'QA-10001', 'OPS-10002']);
  });

  it('flags every reader of a moved table', () => {
    const [{ impact }] = detect('migrate-orders');
    expect(impact.level).toBe(3);
    expect(impact.direct.sort()).toEqual(['BE-10002', 'DATA-10001']);
  });

  it('only logs changes nobody reads', () => {
    for (const id of ['add-region', 'drop-feature', 'stale-invoices']) {
      const [{ impact }] = detect(id);
      expect(impact.level).toBe(1);
      expect(impact.direct).toEqual([]);
    }
  });

  it('ignores tickets that are already done', () => {
    const done = EXISTING_TICKETS.map((t) => (t.id === 'DATA-10001' ? { ...t, status: 'done' as const } : t));
    const next = apply('rename-amount');
    const [change] = diffSources(SOURCES, next);
    expect(analyzeImpact(change, done, next[0]).direct).toEqual([]);
  });
});
