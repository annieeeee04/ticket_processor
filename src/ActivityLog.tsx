import { useEffect, useState, type ReactNode } from 'react';

export type Actor = 'system' | 'agent' | 'you' | 'upstream';

export interface LogEntry {
  id: number;
  at: string; // ISO time, for the time filter
  time: string; // shown
  actor: Actor;
  via?: 'radar' | 'slack';
  text: string;
  serverId?: number; // events.id, for paging (API mode)
  person?: string; // who, when a signed-in person did it: "Lena Park (Data Platform)"
}

/** The log is fetched a page at a time, and the page never holds more than this many entries. */
export const LOG_PAGE = 50;
export const MAX_LOG_ENTRIES = 500;

export type Range = 'all' | 'hour' | 'day' | 'week' | 'custom';

export interface LogFilter {
  q: string;
  range: Range;
  from: string; // datetime-local, for 'custom'
  to: string;
  actor: Actor | '';
}

export const NO_FILTER: LogFilter = { q: '', range: 'all', from: '', to: '', actor: '' };

const RANGE_LABEL: Record<Range, string> = {
  all: 'Any time',
  hour: 'Last hour',
  day: 'Last 24 hours',
  week: 'Last 7 days',
  custom: 'Custom range…',
};

const ACTOR_LABEL: Record<Actor, string> = {
  system: 'System',
  agent: 'Agent',
  you: 'People',
  upstream: 'Teams’ changes (simulated)',
};

/** The filter's time window as ISO strings (either end may be open). */
export function timeWindow(f: LogFilter, now = new Date()): { since?: string; until?: string } {
  const back = { hour: 3600e3, day: 86400e3, week: 7 * 86400e3 } as const;
  if (f.range === 'all') return {};
  if (f.range === 'custom') {
    return {
      since: f.from ? new Date(f.from).toISOString() : undefined,
      until: f.to ? new Date(f.to).toISOString() : undefined,
    };
  }
  return { since: new Date(now.getTime() - back[f.range]).toISOString() };
}

export function isFiltered(f: LogFilter) {
  return f.q.trim() !== '' || f.range !== 'all' || f.actor !== '';
}

/** The same rules the server applies, for the offline sample's in-page log. */
export function matches(e: LogEntry, f: LogFilter, now = new Date()): boolean {
  const text = `${e.text} ${e.person ?? ''}`.toLowerCase();
  if (!f.q.toLowerCase().split(/\s+/).filter(Boolean).every((w) => text.includes(w))) return false;
  if (f.actor && e.actor !== f.actor) return false;
  const { since, until } = timeWindow(f, now);
  if (since && e.at < since) return false;
  if (until && e.at >= until) return false;
  return true;
}

function highlight(text: string, q: string): ReactNode {
  const words = q.split(/\s+/).filter(Boolean).map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
  if (!words.length) return text;
  return text.split(new RegExp(`(${words.join('|')})`, 'gi')).map((part, i) => (i % 2 ? <mark key={i}>{part}</mark> : part));
}

interface Props {
  entries: LogEntry[];
  filter: LogFilter;
  onFilter: (f: LogFilter) => void;
  /** API mode: the server filters; the page shows what it sent. Offline: filtered here. */
  serverFiltered: boolean;
  hasMore: boolean;
  loading: boolean;
  onLoadOlder: () => void;
}

export function ActivityLog({ entries, filter, onFilter, serverFiltered, hasMore, loading, onLoadOlder }: Props) {
  // Typing waits a moment before searching, so each keystroke isn't a request.
  const [typed, setTyped] = useState(filter.q);
  useEffect(() => setTyped(filter.q), [filter.q]);
  useEffect(() => {
    if (typed === filter.q) return;
    const t = setTimeout(() => onFilter({ ...filter, q: typed }), 300);
    return () => clearTimeout(t);
  }, [typed]); // eslint-disable-line react-hooks/exhaustive-deps

  const shown = serverFiltered ? entries : entries.filter((e) => matches(e, filter));
  const atCap = entries.length >= MAX_LOG_ENTRIES;
  const filtered = isFiltered(filter);

  return (
    <div className="activity">
      <div className="filters" role="search">
        <input
          type="search"
          placeholder="Search the log (e.g. usage_events, approved)"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          aria-label="Search the log"
        />
        <select value={filter.range} onChange={(e) => onFilter({ ...filter, range: e.target.value as Range })} aria-label="Time range">
          {(Object.keys(RANGE_LABEL) as Range[]).map((r) => (
            <option key={r} value={r}>
              {RANGE_LABEL[r]}
            </option>
          ))}
        </select>
        <select value={filter.actor} onChange={(e) => onFilter({ ...filter, actor: e.target.value as Actor | '' })} aria-label="Who">
          <option value="">Everyone</option>
          {(Object.keys(ACTOR_LABEL) as Actor[]).map((a) => (
            <option key={a} value={a}>
              {ACTOR_LABEL[a]}
            </option>
          ))}
        </select>
        {filter.range === 'custom' && (
          <div className="custom-range">
            <label>
              From <input type="datetime-local" value={filter.from} onChange={(e) => onFilter({ ...filter, from: e.target.value })} />
            </label>
            <label>
              To <input type="datetime-local" value={filter.to} onChange={(e) => onFilter({ ...filter, to: e.target.value })} />
            </label>
          </div>
        )}
      </div>

      <p className="log-summary">
        {loading
          ? 'Loading…'
          : shown.length === 0
            ? filtered
              ? 'Nothing matches these filters.'
              : 'Nothing logged yet.'
            : `${shown.length} ${filtered ? 'matching ' : ''}entr${shown.length === 1 ? 'y' : 'ies'}, newest first`}
        {filtered && (
          <button className="link" onClick={() => onFilter(NO_FILTER)}>
            Clear filters
          </button>
        )}
      </p>

      <ol className="log">
        {shown.map((e) => (
          <li key={e.id}>
            <time dateTime={e.at} title={new Date(e.at).toLocaleString()}>
              {e.time}
            </time>
            <span className={`actor actor-${e.actor}`}>{e.actor === 'upstream' ? 'team' : e.actor === 'you' ? 'person' : e.actor}</span>
            {e.person && <span className="person">{e.person}</span>}
            {e.via && <span className="via">via {e.via}</span>}
            <p>{highlight(e.text, filter.q)}</p>
          </li>
        ))}
      </ol>

      {serverFiltered &&
        (atCap ? (
          <p className="fineprint">
            Showing the newest {MAX_LOG_ENTRIES}. To keep the page light it doesn’t load more: narrow the search or time range to reach older
            entries.
          </p>
        ) : (
          hasMore && (
            <button className="load-older" onClick={onLoadOlder} disabled={loading}>
              Load {LOG_PAGE} older
            </button>
          )
        ))}
      {!serverFiltered && atCap && <p className="fineprint">This page keeps the newest {MAX_LOG_ENTRIES} entries.</p>}
    </div>
  );
}
