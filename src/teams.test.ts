import { describe, expect, it } from 'vitest';
import { chainOf, keyNumber, TEAM_OF_AREA, TEAMS, teamOf, type RadarData } from './data';
import demo from '../seed/demo.json';

const tickets = (demo as unknown as RadarData).tickets;

describe('ticket keys', () => {
  it('every seed ticket has its team’s letters and five digits', () => {
    for (const t of tickets) {
      expect(t.id).toMatch(/^[A-Z]+-\d{5}$/);
      expect(teamOf(t)).toBe(TEAM_OF_AREA[t.area]);
    }
  });

  it('every area belongs to exactly one team', () => {
    expect(TEAMS.flatMap((t) => t.areas).sort()).toEqual(Object.keys(TEAM_OF_AREA).sort());
  });

  it('reads the number for newest-first ordering', () => {
    expect(keyNumber('BE-10003')).toBe(10003);
    expect(keyNumber('no-key')).toBe(0);
  });
});

describe('chainOf', () => {
  it('holds every ticket before and after, but not a parallel branch', () => {
    const t = (id: string, after: string[] = []) => ({ id, after });
    const graph = [t('PM'), t('DB', ['PM']), t('BE', ['DB']), t('FE', ['PM']), t('STG', ['BE', 'FE']), t('QA', ['STG'])];
    expect([...chainOf('BE', graph)].sort()).toEqual(['BE', 'DB', 'PM', 'QA', 'STG']); // FE runs alongside: not in BE's chain
    expect(chainOf('QA', graph).size).toBe(6); // the last step depends on everything
  });
});
