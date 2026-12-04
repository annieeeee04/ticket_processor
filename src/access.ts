import peopleSeed from '../seed/people.json';
import { teamOf, type Area } from './data';

// Who is signed in and what their team may do. The same rules are in backend/app/access.py,
// which checks them again on every write: a disabled button is never the only guard.
// The demo signs in by picking one of the fictional people below; in production the
// company's SSO says who you are, and your team comes from your account.

export interface Team {
  key: string;
  name: string;
  does: string;
}

export interface Person {
  id: string;
  name: string;
  team: string;
  teamName: string;
  role: string;
}

export const TEAM_LIST: Team[] = peopleSeed.teams;
const TEAM_BY_KEY = new Map(TEAM_LIST.map((t) => [t.key, t]));
export const PEOPLE: Person[] = peopleSeed.people.map((p) => ({ ...p, teamName: TEAM_BY_KEY.get(p.team)!.name }));
export const PRODUCT = 'PM';

/** Whether a button works for the signed-in person, and if not, why (shown as its tooltip). */
export interface Permit {
  ok: boolean;
  why?: string;
}

const OK: Permit = { ok: true };
const SIGN_IN: Permit = { ok: false, why: 'Sign in first: pick who you are at the top right.' };

/** "Lena Park (Data Platform)": how the activity log names people. */
export const labelOf = (p: Person) => `${p.name} (${p.teamName})`;

/** A table's owner as the catalog writes it ("Data Platform team") → its team key. */
export function teamOfOwner(owner: string): string | undefined {
  const name = owner.replace(/ team$/, '');
  return TEAM_LIST.find((t) => t.name === name)?.key;
}

function names(keys: string[]): string {
  const list = [...new Set(keys)].map((k) => TEAM_BY_KEY.get(k)?.name).filter(Boolean) as string[];
  if (!list.length) return 'nobody';
  return list.length === 1 ? list[0] : `${list.slice(0, -1).join(', ')} or ${list[list.length - 1]}`;
}

/** Teams whose tickets read a change or wait on those that do. */
export function affectedTeams(ids: string[], tickets: { id: string; area: Area }[]): string[] {
  const byId = new Map(tickets.map((t) => [t.id, t]));
  return [...new Set(ids.map((id) => (byId.get(id) ? teamOf(byId.get(id)!) : id.split('-')[0])))].sort();
}

export function productOnly(me: Person | null, what: string): Permit {
  if (!me) return SIGN_IN;
  return me.team === PRODUCT ? OK : { ok: false, why: `Only the Product team can ${what}. You are on ${me.teamName}.` };
}

export function ownerOnly(me: Person | null, owner: string, what: string): Permit {
  if (!me) return SIGN_IN;
  return me.team === teamOfOwner(owner) ? OK : { ok: false, why: `Only the ${owner} can ${what}. You are on ${me.teamName}.` };
}

export function affectedOnly(me: Person | null, teams: string[], what: string): Permit {
  if (!me) return SIGN_IN;
  return teams.includes(me.team) ? OK : { ok: false, why: `Only ${names(teams)} can ${what}: their tickets are affected.` };
}

export function notOwner(me: Person | null, owner: string): Permit {
  if (!me) return SIGN_IN;
  return me.team === teamOfOwner(owner)
    ? { ok: false, why: `You are on the ${owner}: it owns this table, so you answer requests here.` }
    : OK;
}

const STORAGE_KEY = 'radar-person';

/** Offline sample only: who is signed in is remembered in this browser. */
export function rememberedPerson(): Person | null {
  try {
    return PEOPLE.find((p) => p.id === localStorage.getItem(STORAGE_KEY)) ?? null;
  } catch {
    return null;
  }
}

export function rememberPerson(p: Person | null) {
  try {
    if (p) localStorage.setItem(STORAGE_KEY, p.id);
    else localStorage.removeItem(STORAGE_KEY);
  } catch {
    // Private mode: sign in again next time.
  }
}
