// The backend runs the same cases (backend/tests/test_watcher.py), so the browser watcher
// (offline mode) and the server watcher can never disagree about what a change breaks.
import { describe, expect, it } from 'vitest';
import cases from '../seed/watcher-cases.json';
import { applyUpstream, UPSTREAM_ACTIONS } from './data';
import { EXISTING_TICKETS, SOURCES } from './demoData';
import { analyzeImpact, diffSources } from './watcher';

describe('shared watcher cases (seed/watcher-cases.json)', () => {
  for (const c of cases) {
    it(c.action, () => {
      const action = UPSTREAM_ACTIONS.find((a) => a.id === c.action)!;
      const next = applyUpstream(action.op, SOURCES);
      const got = diffSources(SOURCES, next).map((change) => {
        const { fix, ...impact } = analyzeImpact(change, EXISTING_TICKETS, next.find((s) => s.id === change.sourceId)!);
        return { change, ...impact, fix };
      });
      expect(got).toEqual(c.changes);
    });
  }
});
