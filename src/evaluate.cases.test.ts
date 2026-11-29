// The backend runs the same cases (backend/tests/test_evaluate.py), so the decision card the
// browser shows and the evaluation the server stores always agree.
import { describe, expect, it } from 'vitest';
import shared from '../seed/evaluate-cases.json';
import { applyUpstream, IDEAS, UPSTREAM_ACTIONS, type Idea, type Source } from './data';
import { HISTORY, SOURCES } from './demoData';
import { evaluateIdea } from './evaluate';

const ideas: Idea[] = [...IDEAS, ...(shared.extraIdeas as Idea[])];
const catalogs: Record<string, Source[]> = {
  seed: SOURCES,
  'drop-feature': applyUpstream(UPSTREAM_ACTIONS.find((a) => a.id === 'drop-feature')!.op, SOURCES),
};

describe('shared evaluation cases (seed/evaluate-cases.json)', () => {
  for (const c of shared.cases) {
    it(`${c.idea} · ${c.catalog} · confirmed [${c.confirmed}]`, () => {
      const ev = evaluateIdea(ideas.find((i) => i.id === c.idea)!, HISTORY, catalogs[c.catalog], c.confirmed);
      expect({ ...ev, similar: ev.similar.map((s) => ({ project: s.project.id, score: s.score })) }).toEqual(c.evaluation);
    });
  }
});
