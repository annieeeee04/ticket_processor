import { describe, expect, it } from 'vitest';
import { affectedOnly, affectedTeams, notOwner, ownerOnly, PEOPLE, productOnly, teamOfOwner } from './access';
import { UPSTREAM_ACTIONS } from './data';
import demo from '../seed/demo.json';

const person = (id: string) => PEOPLE.find((p) => p.id === id)!;

describe('team rules (same as backend/app/access.py)', () => {
  it('every table owner and every simulated change belongs to a team someone can sign in as', () => {
    for (const owner of [...demo.sources.map((s) => s.owner), ...UPSTREAM_ACTIONS.map((a) => a.team)]) {
      const team = teamOfOwner(owner);
      expect(team, owner).toBeTruthy();
      expect(PEOPLE.some((p) => p.team === team), owner).toBe(true);
    }
  });

  it('nobody signed in may do anything, and is told to sign in', () => {
    expect(productOnly(null, 'decide').ok).toBe(false);
    expect(productOnly(null, 'decide').why).toMatch(/Sign in/);
  });

  it('only Product decides, only the owner changes a table', () => {
    expect(productOnly(person('omar'), 'decide').ok).toBe(true);
    expect(productOnly(person('lena'), 'decide').why).toBe('Only the Product team can decide. You are on Data Platform.');
    expect(ownerOnly(person('lena'), 'Data Platform team', 'change it').ok).toBe(true);
    expect(ownerOnly(person('tom'), 'Data Platform team', 'change it').ok).toBe(false);
  });

  it('affected teams come from the ticket keys; others may ask but not decide', () => {
    const teams = affectedTeams(['DATA-10001', 'BE-10001', 'FE-10001'], []);
    expect(teams).toEqual(['BE', 'DATA', 'FE']);
    expect(affectedOnly(person('raj'), teams, 'approve').ok).toBe(true);
    expect(affectedOnly(person('sam'), teams, 'approve').why).toBe('Only Backend, Data Pipeline or Frontend can approve: their tickets are affected.');
    expect(notOwner(person('sam'), 'Data Platform team').ok).toBe(true);
    expect(notOwner(person('lena'), 'Data Platform team').ok).toBe(false);
  });
});
