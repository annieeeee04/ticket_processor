import type { Source, Ticket } from './data';

// The watcher's logic. It never hears about changes from upstream teams:
// it only compares the previous snapshot of each table with the current one.

export type ChangeKind = 'moved' | 'column_renamed' | 'column_dropped' | 'column_added' | 'stale';

export interface Change {
  sourceId: string;
  kind: ChangeKind;
  column?: string; // the old column, for renamed and dropped; the new one for added
  newColumn?: string; // for renamed
  from?: string; // old location, for moved
  to?: string; // new location, for moved
  summary: string;
}

export type Level = 1 | 2 | 3;

export interface Impact {
  direct: string[]; // tickets that read the changed table or column
  downstream: string[]; // tickets that come after a direct one
  level: Level;
  fix: string;
}

const STALE_AFTER_DAYS = 1;

export function diffSources(prev: Source[], next: Source[]): Change[] {
  const changes: Change[] = [];
  for (const after of next) {
    const before = prev.find((s) => s.id === after.id);
    if (!before) continue;

    if (before.name !== after.name || before.system !== after.system) {
      changes.push({
        sourceId: after.id,
        kind: 'moved',
        from: `${before.system} ${before.name}`,
        to: `${after.system} ${after.name}`,
        summary: `${before.name} moved to ${after.system} as ${after.name}; the ${before.system} copy stopped updating`,
      });
    }

    const removed = before.columns.filter((c) => !after.columns.includes(c));
    const added = after.columns.filter((c) => !before.columns.includes(c));
    // One column out and one in at the same position reads as a rename.
    if (removed.length === 1 && added.length === 1 && before.columns.indexOf(removed[0]) === after.columns.indexOf(added[0])) {
      changes.push({
        sourceId: after.id,
        kind: 'column_renamed',
        column: removed[0],
        newColumn: added[0],
        summary: `${after.name}.${removed[0]} was renamed to ${added[0]}`,
      });
    } else {
      for (const c of removed) {
        changes.push({ sourceId: after.id, kind: 'column_dropped', column: c, summary: `${after.name}.${c} was dropped` });
      }
      for (const c of added) {
        changes.push({ sourceId: after.id, kind: 'column_added', column: c, summary: `${after.name}.${c} was added` });
      }
    }

    if (before.lastUpdatedDaysAgo <= STALE_AFTER_DAYS && after.lastUpdatedDaysAgo > STALE_AFTER_DAYS) {
      changes.push({
        sourceId: after.id,
        kind: 'stale',
        summary: `${after.name} has not updated in ${after.lastUpdatedDaysAgo} days`,
      });
    }
  }
  return changes;
}

/** Which tickets a change touches: directly by the column they read, then everything after them. */
export function analyzeImpact(change: Change, tickets: Ticket[], source: Source): Impact {
  const live = tickets.filter((t) => t.status !== 'done');
  const direct = live
    .filter((t) =>
      t.uses.some(
        (u) =>
          u.source === change.sourceId &&
          (change.kind === 'moved' || change.kind === 'stale' || (change.column !== undefined && u.columns.includes(change.column))),
      ),
    )
    .map((t) => t.id);

  const downstream: string[] = [];
  const seen = new Set(direct);
  const queue = [...direct];
  while (queue.length) {
    const id = queue.shift()!;
    for (const t of live) {
      if (t.after?.includes(id) && !seen.has(t.id)) {
        seen.add(t.id);
        downstream.push(t.id);
        queue.push(t.id);
      }
    }
  }

  let level: Level;
  if (direct.length === 0 || change.kind === 'column_added') level = 1;
  else if (change.kind === 'stale') level = 2;
  else level = 3;

  return { direct, downstream, level, fix: direct.length ? suggestFix(change, source) : nothingReads(change, source) };
}

/** With no open ticket reading the change, the fix is only to note it, whatever the change was. */
function nothingReads(change: Change, source: Source): string {
  if (change.kind === 'column_added') return 'No action needed. Logged for reference.';
  const what = change.column !== undefined ? `${source.name}.${change.column}` : source.name;
  return `No open ticket reads ${what}, so nothing needs to change. Logged for reference.`;
}

function suggestFix(change: Change, source: Source): string {
  switch (change.kind) {
    case 'moved':
      return `Switch reads to ${source.name} in ${source.system}. Before switching, compare 30 days of row counts and totals between the old and new tables.`;
    case 'column_renamed':
      return `Replace ${change.column} with ${change.newColumn} in every query that reads ${source.name}, then rerun the ticket's acceptance check.`;
    case 'column_dropped':
      return `Ask the ${source.owner} what replaces ${change.column}. Until then, these tickets cannot be built as written.`;
    case 'stale':
      return `Ask the ${source.owner} when ${source.name} will update again, and add a freshness check that fails the job when data is older than 1 day.`;
    case 'column_added':
      return 'No action needed. Logged for reference.';
  }
}
