import { useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent as ReactPointerEvent } from 'react';
import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceSimulation,
  forceX,
  forceY,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from 'd3-force';
import { TEAMS, chainOf, keyNumber, teamOf, type Priority, type Source, type TeamKey, type Ticket } from './data';
import type { Change, Level } from './watcher';

// An Obsidian-style graph view laid out like a radar.
// Each team owns a slice of the circle, in the order work flows (Product → Database → Data
// Platform → Data Pipeline → Backend → Frontend → DevOps → QA), and each project is one ring,
// so a project's tickets go round its ring from team to team and the arrows stay connected
// across the team boundaries. Tables and services sit on the outer ring near their readers.
// With thousands of tickets the map shows a filtered, capped set; search finds the rest.

export type Hit = 'direct' | 'downstream';

/** A table change to call out on the map, with what it means. */
export interface MapChange {
  alertId: number;
  level: Level;
  status: 'open' | 'held' | 'approved' | 'logged';
  change: Change;
  direct: string[];
  downstream: string[];
  detectedAt: string;
}

export interface RadarFocus {
  /** Node ids to keep lit: tickets, tables and services, 'console'. */
  ids: Set<string>;
  title: string;
  /** Follows the title in the banner, e.g. ": its tickets and the tables they read." */
  note: string;
}

interface Props {
  tickets: Ticket[];
  sources: Source[];
  changedSources: Set<string>;
  /** Tables that changed but that no open ticket reads (Level 1): marked, not red. */
  loggedSources?: Set<string>;
  hits: Map<string, Hit>;
  selectedId: string | null;
  onSelect: (id: string) => void;
  /** What to single out (a picked idea's tickets, or an alert's table and tickets): everything else fades. */
  focus?: RadarFocus | null;
  onClearFocus?: () => void;
  /** Recent changes: each gets a note on the map saying what changed and what it affects. */
  changes?: MapChange[];
  onOpenChange?: (alertId: number) => void;
}

const GUIDE_SEEN = 'radar-guide-seen';
const CLOSED_NOTES = 'radar-closed-change-notes';

const KIND_LABEL: Record<Change['kind'], string> = {
  column_renamed: 'Column renamed',
  column_dropped: 'Column dropped',
  column_added: 'Column added',
  moved: 'Moved to another system',
  stale: 'Stopped updating',
};

function closedNotes(): Set<number> {
  try {
    return new Set(JSON.parse(sessionStorage.getItem(CLOSED_NOTES) ?? '[]') as number[]);
  } catch {
    return new Set();
  }
}

const NOTE_W = 272;
const NOTE_H = 250; // about the tallest a note gets; keeps notes apart and inside the map

/** The note on the map next to a changed table: what changed, who owns it, what it affects. */
function ChangeNote({
  c,
  source,
  readers,
  left,
  top,
  side,
  tip,
  onClose,
  onOpen,
  onPick,
}: {
  c: MapChange;
  source?: Source;
  readers: Ticket[];
  left: number;
  top: number;
  side: 'left' | 'right';
  /** How far down the note its table is, for the little pointer. */
  tip: number;
  onClose: () => void;
  onOpen?: () => void;
  onPick: (id: string) => void;
}) {
  const ch = c.change;
  const what =
    ch.kind === 'column_renamed' ? (
      <>
        <code>{ch.column}</code> → <code>{ch.newColumn}</code>
      </>
    ) : ch.kind === 'column_dropped' ? (
      <>
        <code>{ch.column}</code> removed
      </>
    ) : ch.kind === 'column_added' ? (
      <>
        new column <code>{ch.column}</code>
      </>
    ) : ch.kind === 'moved' ? (
      <>
        {ch.from} → {ch.to}
      </>
    ) : (
      <>last update {source?.lastUpdatedDaysAgo ?? '?'} days ago</>
    );
  const keys = (ids: string[]) =>
    ids.slice(0, 4).map((id) => (
      <button key={id} className="link note-key" onClick={() => onPick(id)}>
        {id}
      </button>
    ));
  const tag = c.level === 1 ? 'Level 1 · logged only' : `Level ${c.level} · ${c.status === 'held' ? 'on hold' : 'needs a decision'}`;
  return (
    <div className={`change-note level-${c.level} from-${side}`} style={{ left, top, width: NOTE_W, '--tip': `${tip}px` } as CSSProperties} role="note" aria-label={`Change to ${source?.name ?? ch.sourceId}`}>
      <div className="note-head">
        <span className="note-tag">{tag}</span>
        <button className="ghost note-close" onClick={onClose} aria-label="Close this note">
          ✕
        </button>
      </div>
      <div className="note-title">
        <b>{source?.name ?? ch.sourceId}</b> <span className="note-kind">{KIND_LABEL[ch.kind]}</span>
      </div>
      <div className="note-what">{what}</div>
      <dl className="note-facts">
        <dt>Upstream</dt>
        <dd>
          {source ? `${source.owner} · ${source.system}` : 'unknown owner'}
        </dd>
        <dt>Downstream</dt>
        <dd>
          {c.direct.length ? (
            <>
              {c.direct.length} read{c.direct.length === 1 ? 's' : ''} it: {keys(c.direct)}
              {c.direct.length > 4 ? ' …' : ''}
              {c.downstream.length ? `; ${c.downstream.length} more come after` : ''}
            </>
          ) : readers.length ? (
            <>
              nothing reads {ch.column ? <code>{ch.column}</code> : 'what changed'}; {readers.length} open ticket{readers.length === 1 ? '' : 's'} read
              other columns: {keys(readers.map((t) => t.id))}
            </>
          ) : (
            'no open ticket reads this table'
          )}
        </dd>
        <dt>Impact</dt>
        <dd>
          {c.level === 1
            ? 'None expected. Logged so the owners of those tickets know.'
            : c.level === 3
              ? 'Work that reads it may break now. Approve a fix or hold it.'
              : 'Tickets after it may need changes. Check before they start.'}
        </dd>
      </dl>
      <div className="note-foot">
        <span className="muted small">Found at {c.detectedAt}</span>
        {onOpen && (
          <button className="note-open" onClick={onOpen}>
            Open alert
          </button>
        )}
      </div>
    </div>
  );
}

function seenGuide(): boolean {
  try {
    return localStorage.getItem(GUIDE_SEEN) === '1';
  } catch {
    return false;
  }
}

/** Plain-language key to the map. Opens by itself the first time. */
function Guide({ onClose }: { onClose: () => void }) {
  return (
    <div className="guide" role="dialog" aria-label="How to read this map">
      <div className="guide-head">
        <strong>How to read this map</strong>
        <button className="ghost" onClick={onClose} aria-label="Close the guide">
          ✕
        </button>
      </div>
      <p>Every piece of planned or running work, and the data it depends on.</p>
      <ul>
        <li>
          <span className="key key-console" /> <b>Console</b> in the middle: every idea starts here and comes back here once released.
        </li>
        <li>
          <span className="key key-ticket" /> Each <b>dot is a ticket</b>, labelled with its key: the owning team’s letters and a number, e.g. BE-10003.
        </li>
        <li>
          Each <b>slice of the circle is one team</b> (name on the outer edge): PM product, DB database, DPLAT data platform, DATA data pipeline, BE
          backend, FE frontend, OPS DevOps (staging and release), QA testing.
        </li>
        <li>
          Each <b>ring is one project</b> (name at the top); its tickets go round the ring from team to team.
        </li>
        <li>
          <b>Dot colour is priority:</b> <span className="swatch" style={{ background: PRIORITY_COLOR.major }} /> major,{' '}
          <span className="swatch" style={{ background: PRIORITY_COLOR.medium }} /> medium,{' '}
          <span className="swatch" style={{ background: PRIORITY_COLOR.low }} /> low. A <span className="key key-draft" /> hollow dashed dot is a{' '}
          <b>draft</b> (the idea isn’t approved yet); faded dots are done.
        </li>
        <li>
          <b>Arrows show order:</b> an arrow points from a ticket to the one that waits for it. Purple arrows leave and return to the console.
        </li>
        <li>
          <span className="key key-source" /> <b>Grey dots on the outer ring are tables and services</b> other teams own. A dashed grey line means “this
          ticket reads that table”.
        </li>
        <li>
          <span className="key key-alert" /> <b>Red pulsing ring</b>: a table changed without notice, and the tickets that read it.{' '}
          <span className="key key-warn" /> <b>Yellow dashed ring</b>: tickets that come after those and may be affected.
        </li>
        <li>
          <span className="key key-logged" /> <b>Pink, with a double ring</b>: a table changed, but no open ticket reads what changed. Logged only.
        </li>
        <li>
          A <b>note beside each changed table</b> says what changed (renamed, dropped, moved…), who owns it, and which tickets it affects. ✕ folds it
          into a small <b>!</b>; click that to open it again.
        </li>
      </ul>
      <p className="muted">
        Hover a dot to see what it connects to; click it to see its whole chain, every ticket before and after it. The map shows open work by default; search
        a key or words, or pick a team, to find anything else. Scroll to zoom, drag to move.
      </p>
    </div>
  );
}

type Kind = 'console' | 'ticket' | 'source';
type LinkKind = 'start' | 'return' | 'reads' | 'after';

interface GNode extends SimulationNodeDatum {
  id: string;
  kind: Kind;
  degree: number;
  hx: number;
  hy: number;
}

interface GLink extends SimulationLinkDatum<GNode> {
  id: string;
  kind: LinkKind;
}

interface Drag {
  mode: 'node' | 'pan';
  id: string;
  sx: number;
  sy: number;
  vx: number;
  vy: number;
  moved: boolean;
}

// Colours are the theme's CSS variables (styles.css), so the map follows light and dark.
export const PRIORITY_COLOR: Record<Priority, string> = {
  major: 'var(--prio-major)',
  medium: 'var(--prio-medium)',
  low: 'var(--prio-low)',
};
const ACCENT = 'var(--accent)';
const ALERT = 'var(--alert)';
const WARN = 'var(--caution)';
const CHANGED = 'var(--changed)';
const SOURCE_FILL = 'var(--map-source)';
const EDGE = 'var(--map-edge)';
const BG = 'var(--bg)';
const SOURCE_R = 300;

const INNER_R = 70; // first project ring
const OUTER_R = 255; // last project ring
const TEAM_W = (Math.PI * 2) / TEAMS.length;
const TEAM_INDEX = new Map<TeamKey, number>(TEAMS.map((t, i) => [t.key, i]));
const teamStart = (i: number) => -Math.PI / 2 + i * TEAM_W;
/** Most tickets the map draws at once; past this it shows the newest and says so. */
export const MAP_LIMIT = 150;

type View = 'open' | 'all';

/** An SVG ring sector between two angles and radii. */
function sector(a0: number, a1: number, r0: number, r1: number) {
  const p = (r: number, a: number) => `${(r * Math.cos(a)).toFixed(1)} ${(r * Math.sin(a)).toFixed(1)}`;
  const big = a1 - a0 > Math.PI ? 1 : 0;
  return `M${p(r0, a0)} L${p(r1, a0)} A${r1} ${r1} 0 ${big} 1 ${p(r1, a1)} L${p(r0, a1)} A${r0} ${r0} 0 ${big} 0 ${p(r0, a0)}Z`;
}

const radius = (n: GNode) => (n.kind === 'console' ? 16 : n.kind === 'source' ? 6 + Math.sqrt(n.degree) * 2.5 : 5 + Math.sqrt(n.degree) * 2);
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

function circularMean(angles: number[]) {
  const x = angles.reduce((s, a) => s + Math.cos(a), 0);
  const y = angles.reduce((s, a) => s + Math.sin(a), 0);
  return Math.atan2(y, x);
}

export function Radar({
  tickets: allTickets,
  sources,
  changedSources,
  loggedSources,
  hits,
  selectedId,
  onSelect,
  focus,
  onClearFocus,
  changes = [],
  onOpenChange,
}: Props) {
  const [guide, setGuide] = useState(() => !seenGuide());
  function closeGuide() {
    setGuide(false);
    try {
      localStorage.setItem(GUIDE_SEEN, '1');
    } catch {
      // Private mode: the guide just opens again next time.
    }
  }
  const svgRef = useRef<SVGSVGElement>(null);
  const wrapRef = useRef<HTMLDivElement>(null);
  const [closed, setClosed] = useState(closedNotes);
  const [front, setFront] = useState<number | null>(null); // a pin someone opened gets placed first
  function setNoteClosed(id: number, yes: boolean) {
    const next = new Set(closed);
    if (yes) next.add(id);
    else next.delete(id);
    setClosed(next);
    try {
      sessionStorage.setItem(CLOSED_NOTES, JSON.stringify([...next]));
    } catch {
      // private mode: closed for this visit only
    }
  }
  const simRef = useRef<Simulation<GNode, GLink> | null>(null);
  const nodesRef = useRef<GNode[]>([]);
  const linksRef = useRef<GLink[]>([]);
  const posRef = useRef(new Map<string, { x: number; y: number }>());
  const dragRef = useRef<Drag | null>(null);
  const [, setFrame] = useState(0);
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const [hovered, setHovered] = useState<string | null>(null);

  // What the map draws: open work (or everything), optionally one team, at most MAP_LIMIT,
  // newest first. A search shows the matches and their whole chains instead. Whatever is in
  // focus (a picked ticket's chain, an alert, an idea) is always drawn, so a chain is never cut.
  const [query, setQuery] = useState('');
  const [show, setShow] = useState<View>('open');
  const [team, setTeam] = useState<TeamKey | ''>('');
  const q = query.trim().toLowerCase();
  const matches = useMemo(
    () =>
      q
        ? allTickets
            .filter((t) => t.id.toLowerCase().includes(q) || t.title.toLowerCase().includes(q) || t.short.toLowerCase().includes(q))
            .sort((a, b) => keyNumber(b.id) - keyNumber(a.id))
        : [],
    [allTickets, q],
  );
  const { tickets, total } = useMemo(() => {
    let base: Ticket[];
    if (q) {
      const ids = new Set<string>();
      for (const m of matches.slice(0, 20)) for (const id of chainOf(m.id, allTickets)) ids.add(id);
      base = allTickets.filter((t) => ids.has(t.id));
    } else {
      base = allTickets.filter((t) => (show === 'all' || t.status !== 'done') && (!team || teamOf(t) === team));
    }
    const total = base.length;
    const shown = new Set([...base].sort((a, b) => keyNumber(b.id) - keyNumber(a.id)).slice(0, MAP_LIMIT).map((t) => t.id));
    for (const id of focus?.ids ?? []) shown.add(id);
    if (selectedId) shown.add(selectedId);
    return { tickets: allTickets.filter((t) => shown.has(t.id)), total };
  }, [allTickets, q, matches, show, team, focus, selectedId]);

  // One ring per project, in the order their newest ticket was created.
  const projects = useMemo(() => {
    const newest = new Map<string, number>();
    for (const t of tickets) newest.set(t.project, Math.max(newest.get(t.project) ?? 0, keyNumber(t.id)));
    return [...newest.keys()].sort((a, b) => newest.get(a)! - newest.get(b)!);
  }, [tickets]);
  const ringR = (p: number) => INNER_R + ((p + 0.5) * (OUTER_R - INNER_R)) / Math.max(projects.length, 1);

  // Only the graph's shape restarts the physics; status or priority changes just re-render.
  const structure = useMemo(() => {
    const ticketIds = new Set(tickets.map((t) => t.id));
    const sourceIds = new Set(sources.map((s) => s.id));
    const nodes: { id: string; kind: Kind }[] = [
      { id: 'console', kind: 'console' },
      ...tickets.map((t) => ({ id: t.id, kind: 'ticket' as const })),
      ...sources.map((s) => ({ id: s.id, kind: 'source' as const })),
    ];
    const links: { id: string; s: string; t: string; kind: LinkKind }[] = [];
    for (const t of tickets) {
      if (t.area === 'Idea') links.push({ id: `console>${t.id}`, s: 'console', t: t.id, kind: 'start' });
      if (t.area === 'Prod') links.push({ id: `${t.id}>console`, s: t.id, t: 'console', kind: 'return' });
      for (const u of t.uses) if (sourceIds.has(u.source)) links.push({ id: `${u.source}>${t.id}`, s: u.source, t: t.id, kind: 'reads' });
      for (const a of t.after ?? []) if (ticketIds.has(a)) links.push({ id: `${a}>${t.id}`, s: a, t: t.id, kind: 'after' });
    }
    return { nodes, links, key: [...nodes.map((n) => n.id), ...links.map((l) => l.id)].join('|') };
  }, [tickets, sources]);

  useEffect(() => {
    const degree = new Map<string, number>();
    for (const l of structure.links) {
      degree.set(l.s, (degree.get(l.s) ?? 0) + 1);
      degree.set(l.t, (degree.get(l.t) ?? 0) + 1);
    }

    // Home positions: each ticket in its team's slice, on its project's ring. Several tickets
    // of one team in one project spread across the slice, in key order.
    const home = new Map<string, { x: number; y: number; a: number }>();
    projects.forEach((project, p) => {
      const byTeam = new Map<TeamKey, Ticket[]>();
      for (const t of tickets) if (t.project === project) byTeam.set(teamOf(t), [...(byTeam.get(teamOf(t)) ?? []), t]);
      for (const [key, list] of byTeam) {
        list.sort((a, b) => keyNumber(a.id) - keyNumber(b.id));
        const step = Math.min(0.7 / list.length, 0.22) * TEAM_W;
        list.forEach((t, i) => {
          const a = teamStart(TEAM_INDEX.get(key)!) + TEAM_W / 2 + (i - (list.length - 1) / 2) * step;
          const r = ringR(p);
          home.set(t.id, { x: r * Math.cos(a), y: r * Math.sin(a), a });
        });
      }
    });
    // Sources sit on the outer ring, near the tickets that read them, kept apart so their
    // names don't overlap: sorted by the angle they want, then pushed to a minimum gap.
    const wanted = sources.map((s, j) => {
      const readers = tickets.filter((t) => t.uses.some((u) => u.source === s.id)).map((t) => home.get(t.id)!.a);
      return { id: s.id, a: readers.length ? circularMean(readers) : -Math.PI / 2 + (j / sources.length) * Math.PI * 2 };
    });
    wanted.sort((x, y) => x.a - y.a);
    const gap = Math.min(0.42, (Math.PI * 2) / Math.max(wanted.length, 1));
    for (let pass = 0; pass < 20; pass++)
      for (let i = 0; i < wanted.length; i++) {
        const next = wanted[(i + 1) % wanted.length];
        const d = (((next.a - wanted[i].a) % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2);
        if (wanted.length > 1 && d < gap) {
          wanted[i].a -= (gap - d) / 2;
          next.a += (gap - d) / 2;
        }
      }
    for (const w of wanted) home.set(w.id, { x: SOURCE_R * Math.cos(w.a), y: SOURCE_R * Math.sin(w.a), a: w.a });

    const nodes: GNode[] = structure.nodes.map((n) => {
      const h = home.get(n.id) ?? { x: 0, y: 0 };
      const prev = posRef.current.get(n.id);
      const node: GNode = { id: n.id, kind: n.kind, degree: degree.get(n.id) ?? 0, hx: h.x, hy: h.y, x: prev?.x ?? h.x, y: prev?.y ?? h.y };
      if (n.kind === 'console') {
        node.fx = 0;
        node.fy = 0;
      }
      return node;
    });
    const links: GLink[] = structure.links.map((l) => ({ id: l.id, kind: l.kind, source: l.s, target: l.t }));
    nodesRef.current = nodes;
    linksRef.current = links;

    const sim = forceSimulation<GNode>(nodes)
      .force('link', forceLink<GNode, GLink>(links).id((d) => d.id).strength(0.03))
      .force('charge', forceManyBody<GNode>().strength(-60))
      .force('collide', forceCollide<GNode>().radius((d) => radius(d) + 12))
      .force('homeX', forceX<GNode>((d) => d.hx).strength(0.22))
      .force('homeY', forceY<GNode>((d) => d.hy).strength(0.22))
      .alpha(posRef.current.size ? 0.6 : 1)
      .on('tick', () => {
        for (const n of nodes) posRef.current.set(n.id, { x: n.x ?? 0, y: n.y ?? 0 });
        setFrame((f) => f + 1);
      });
    simRef.current = sim;
    return () => {
      sim.stop();
    };
  }, [structure.key]); // eslint-disable-line react-hooks/exhaustive-deps

  function toSvg(clientX: number, clientY: number) {
    const svg = svgRef.current!;
    const pt = svg.createSVGPoint();
    pt.x = clientX;
    pt.y = clientY;
    return pt.matrixTransform(svg.getScreenCTM()!.inverse());
  }

  // The notes are placed in page pixels, so they move when the map's box changes size.
  useEffect(() => {
    const wrap = wrapRef.current;
    if (!wrap || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => setFrame((f) => f + 1));
    ro.observe(wrap);
    return () => ro.disconnect();
  }, []);

  // Scroll to zoom around the cursor. Needs a non-passive listener to stop page scroll.
  useEffect(() => {
    const svg = svgRef.current!;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const p = toSvg(e.clientX, e.clientY);
      setView((v) => {
        const k = clamp(v.k * Math.exp(-e.deltaY * 0.0015), 0.4, 3);
        return { k, x: p.x - (p.x - v.x) * (k / v.k), y: p.y - (p.y - v.y) * (k / v.k) };
      });
    };
    svg.addEventListener('wheel', onWheel, { passive: false });
    return () => svg.removeEventListener('wheel', onWheel);
  }, []);

  function startDrag(e: ReactPointerEvent, mode: Drag['mode'], id = '') {
    e.stopPropagation();
    svgRef.current!.setPointerCapture(e.pointerId);
    const p = toSvg(e.clientX, e.clientY);
    dragRef.current = { mode, id, sx: p.x, sy: p.y, vx: view.x, vy: view.y, moved: false };
  }

  function onMove(e: ReactPointerEvent) {
    const d = dragRef.current;
    if (!d) return;
    const p = toSvg(e.clientX, e.clientY);
    if (!d.moved && Math.hypot(p.x - d.sx, p.y - d.sy) > 3) {
      d.moved = true;
      if (d.mode === 'node') simRef.current?.alphaTarget(0.3).restart();
    }
    if (!d.moved) return;
    if (d.mode === 'pan') {
      setView((v) => ({ ...v, x: d.vx + p.x - d.sx, y: d.vy + p.y - d.sy }));
      return;
    }
    const n = nodesRef.current.find((node) => node.id === d.id);
    if (n && n.kind !== 'console') {
      n.fx = (p.x - view.x) / view.k;
      n.fy = (p.y - view.y) / view.k;
    }
  }

  function endDrag() {
    const d = dragRef.current;
    dragRef.current = null;
    if (!d || d.mode !== 'node') return;
    if (!d.moved) {
      onSelect(d.id);
      return;
    }
    const n = nodesRef.current.find((node) => node.id === d.id);
    if (n && n.kind !== 'console') {
      n.fx = null;
      n.fy = null;
    }
    simRef.current?.alphaTarget(0);
  }

  const ticketById = new Map(tickets.map((t) => [t.id, t]));
  const sourceById = new Map(sources.map((s) => [s.id, s]));
  const links = linksRef.current.filter((l) => typeof l.source === 'object' && typeof l.target === 'object');

  const neighbors = new Set<string>();
  if (hovered) {
    for (const l of links) {
      const s = (l.source as GNode).id;
      const t = (l.target as GNode).id;
      if (s === hovered) neighbors.add(t);
      if (t === hovered) neighbors.add(s);
    }
  }
  const focused = focus?.ids ?? new Set<string>();
  const inFocus = (id: string) => !focus || focused.has(id);
  const lit = (id: string) => (hovered ? id === hovered || neighbors.has(id) : inFocus(id));
  const zoomLabelAlpha = clamp((view.k - 0.55) / 0.35, 0, 1);

  // Where each change note goes: beside its table, on whichever side has room, never on top of
  // another note. Closed notes leave a small "!" on the table that opens them again.
  function toWrap(x: number, y: number) {
    const svg = svgRef.current;
    const wrap = wrapRef.current;
    const ctm = svg?.getScreenCTM();
    if (!svg || !wrap || !ctm) return null;
    const pt = svg.createSVGPoint();
    pt.x = view.x + x * view.k;
    pt.y = view.y + y * view.k;
    const p = pt.matrixTransform(ctm);
    const box = wrap.getBoundingClientRect();
    return { x: p.x - box.left, y: p.y - box.top, w: box.width, h: box.height };
  }
  const nodeById = new Map(nodesRef.current.map((n) => [n.id, n]));
  const placed: { top: number; left: number }[] = [];
  const notes = [...changes].sort((a, b) => Number(b.alertId === front) - Number(a.alertId === front)).flatMap((c) => {
    const n = nodeById.get(c.change.sourceId);
    const at = n && toWrap(n.x ?? 0, n.y ?? 0);
    if (!n || !at) return [];
    const gap = radius(n) * view.k + 14;
    const preferred: 'left' | 'right' = at.x + gap + NOTE_W <= at.w || at.x < at.w / 2 ? 'right' : 'left';
    const maxTop = Math.max(4, at.h - NOTE_H);
    const leftOf = (side: 'left' | 'right') => clamp(side === 'right' ? at.x + gap : at.x - gap - NOTE_W, 4, Math.max(4, at.w - NOTE_W - 4));
    const base = clamp(at.y - 40, 4, maxTop);
    // Beside the table on its roomier side, then a little above or below, then the other side.
    const tries = (['right', 'left'] as const)
      .slice()
      .sort((a) => (a === preferred ? -1 : 1))
      .flatMap((side) => [base, base - NOTE_H + 60, base + NOTE_H - 60].map((t) => ({ side, left: leftOf(side), top: clamp(t, 4, maxTop) })));
    const free = tries.find((t) => placed.every((p) => Math.abs(p.left - t.left) >= NOTE_W || Math.abs(p.top - t.top) >= NOTE_H));
    if (closed.has(c.alertId) || !free) return [{ c, at, left: 0, top: 0, side: preferred, pin: true }]; // no room: a pin
    placed.push(free);
    return [{ c, at, ...free, pin: false }];
  });

  return (
    <div className="graph-wrap" ref={wrapRef}>
      <div className="map-tools">
        <div className="map-search">
          <input
            type="search"
            value={query}
            placeholder="Find a ticket: key or words"
            aria-label="Find a ticket on the map by its key or words in its title"
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && matches[0]) {
                onSelect(matches[0].id);
                setQuery('');
              }
              if (e.key === 'Escape') setQuery('');
            }}
          />
          {q && (
            <ul className="map-results" role="listbox">
              {matches.length === 0 && <li className="muted">No ticket matches “{query.trim()}”.</li>}
              {matches.slice(0, 8).map((t) => (
                <li key={t.id}>
                  <button
                    role="option"
                    aria-selected={false}
                    onClick={() => {
                      onSelect(t.id);
                      setQuery('');
                    }}
                  >
                    <b>{t.id}</b> {t.short} <span className="muted">· {t.project} · {t.status.replace('_', ' ')}</span>
                  </button>
                </li>
              ))}
              {matches.length > 8 && <li className="muted">{matches.length - 8} more: type more of the key.</li>}
            </ul>
          )}
        </div>
        <select value={show} onChange={(e) => setShow(e.target.value as View)} aria-label="Which tickets the map shows">
          <option value="open">Open work</option>
          <option value="all">All tickets</option>
        </select>
        <select value={team} onChange={(e) => setTeam(e.target.value as TeamKey | '')} aria-label="Show one team's tickets">
          <option value="">All teams</option>
          {TEAMS.map((t) => (
            <option key={t.key} value={t.key}>
              {t.key} · {t.name}
            </option>
          ))}
        </select>
        <span className="map-count muted">
          {q
            ? `${matches.length} match${matches.length === 1 ? '' : 'es'}, with their chains`
            : total > MAP_LIMIT
              ? `Newest ${MAP_LIMIT} of ${total}: search for others`
              : `${total} ticket${total === 1 ? '' : 's'}`}
        </span>
        <span className="map-buttons">
          <button onClick={() => setGuide(true)}>How to read this map</button>
          <button onClick={() => setView({ x: 0, y: 0, k: 1 })}>Reset view</button>
        </span>
      </div>
      <svg
        ref={svgRef}
        className="graph"
        viewBox="-370 -360 740 720"
        role="img"
        aria-label="Dependency radar"
        onPointerDown={(e) => startDrag(e, 'pan')}
        onPointerMove={onMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
      >
        <defs>
          {[
            ['arrow', EDGE],
            ['arrow-accent', ACCENT],
            ['arrow-alert', ALERT],
            ['arrow-warn', WARN],
          ].map(([id, color]) => (
            <marker key={id} id={id} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse">
              <path d="M0 0L10 5L0 10z" style={{ fill: color }} />
            </marker>
          ))}
        </defs>
        <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
          <circle cx={0} cy={0} r={SOURCE_R} className="ring" />
          {TEAMS.map((t, i) => {
            const a0 = teamStart(i);
            const mid = a0 + TEAM_W / 2;
            const active = !team || team === t.key;
            return (
              <g key={t.key}>
                <path d={sector(a0, a0 + TEAM_W, 42, OUTER_R + 22)} className={`team-slice ${i % 2 ? 'odd' : ''} ${active ? '' : 'off'}`} />
                <line x1={42 * Math.cos(a0)} y1={42 * Math.sin(a0)} x2={340 * Math.cos(a0)} y2={340 * Math.sin(a0)} className="slice" />
                <text x={(OUTER_R + 10) * Math.cos(mid)} y={(OUTER_R + 10) * Math.sin(mid) + 4} className="project-label team-label" opacity={active ? 1 : 0.35}>
                  {t.key} · {t.name}
                </text>
              </g>
            );
          })}
          {projects.map((p, i) => (
            <g key={p}>
              <circle cx={0} cy={0} r={ringR(i)} className="project-ring" />
              <text x={4} y={-ringR(i) - 4} className="ring-label">
                {p}
              </text>
            </g>
          ))}

          {links.map((l) => {
            const s = l.source as GNode;
            const t = l.target as GNode;
            const sx = s.x ?? 0;
            const sy = s.y ?? 0;
            const tx = t.x ?? 0;
            const ty = t.y ?? 0;
            const len = Math.hypot(tx - sx, ty - sy) || 1;
            const gap = radius(t) + 3;
            const ex = tx - ((tx - sx) / len) * gap;
            const ey = ty - ((ty - sy) / len) * gap;

            const red = l.kind === 'reads' && changedSources.has(s.id) && hits.get(t.id) === 'direct';
            const amber = l.kind === 'after' && hits.has(s.id) && hits.get(t.id) === 'downstream';
            const touches = !!hovered && (s.id === hovered || t.id === hovered);
            const draft = ticketById.get(t.id)?.status === 'draft';
            const base = l.kind === 'start' || l.kind === 'return' ? ACCENT : EDGE;
            const stroke = red ? ALERT : amber ? WARN : touches ? ACCENT : base;
            const marker = red ? 'arrow-alert' : amber ? 'arrow-warn' : touches || l.kind === 'start' || l.kind === 'return' ? 'arrow-accent' : 'arrow';
            const quiet = l.kind === 'start' || l.kind === 'return' ? 0.35 : l.kind === 'reads' ? 0.45 : 0.75;
            const focusedLink = inFocus(s.id) && inFocus(t.id);
            const opacity =
              red || amber
                ? focus && !hovered && !focusedLink
                  ? 0.15 // an alert on another project: still there, but not competing with the focus
                  : 1
                : hovered
                  ? touches
                    ? 1
                    : 0.06
                  : focus
                    ? focusedLink
                      ? 0.9
                      : 0.05
                    : quiet;
            return (
              <line
                key={l.id}
                x1={sx}
                y1={sy}
                x2={ex}
                y2={ey}
                style={{ stroke }}
                strokeWidth={red || amber ? 2 : touches ? 1.6 : 1}
                strokeDasharray={red || amber ? undefined : draft || l.kind === 'reads' ? '4 4' : undefined}
                opacity={opacity}
                markerEnd={`url(#${marker})`}
                className={red ? 'edge-alert' : amber ? 'edge-warn' : undefined}
              />
            );
          })}

          {nodesRef.current.map((n) => {
            const ticket = ticketById.get(n.id);
            const source = sourceById.get(n.id);
            const r = radius(n);
            const x = n.x ?? 0;
            const y = n.y ?? 0;
            const isHover = n.id === hovered;
            const isSelected = n.id === selectedId;
            const hit = hits.get(n.id);
            const changed = changedSources.has(n.id);
            const logged = !changed && !!loggedSources?.has(n.id);
            const draft = ticket?.status === 'draft';
            const done = ticket?.status === 'done';
            const color =
              n.kind === 'console' ? ACCENT : ticket ? PRIORITY_COLOR[ticket.priority] : changed ? ALERT : SOURCE_FILL;
            const emphasized = isHover || isSelected || !!hit || changed || logged || n.kind === 'console' || (!!focus && focused.has(n.id));
            const labelOpacity = hovered ? (lit(n.id) ? 1 : 0.08) : focus && !focused.has(n.id) ? 0.15 : emphasized ? 1 : zoomLabelAlpha;
            // Like Obsidian: short tags by default, full names on hover, selection or when zoomed in.
            const full = isHover || isSelected || view.k >= 1.6;
            const label = n.kind === 'console' ? 'Console' : ticket ? (full ? `${ticket.id} · ${ticket.short}` : ticket.id) : (source?.name ?? n.id);
            const sub = ticket
              ? isHover || isSelected
                ? `${ticket.id} · ${ticket.status.replace('_', ' ')}`
                : null
              : logged
                ? 'changed · nothing reads it'
                : source && (isHover || isSelected || changed)
                  ? source.system
                  : null;

            return (
              <g
                key={n.id}
                className="gnode"
                opacity={lit(n.id) ? (done && !emphasized ? 0.55 : 1) : focus && !hovered ? 0.1 : 0.15}
                onPointerDown={(e) => startDrag(e, 'node', n.id)}
                onPointerEnter={() => !dragRef.current && setHovered(n.id)}
                onPointerLeave={() => !dragRef.current && setHovered(null)}
              >
                {(hit === 'direct' || changed) && <circle cx={x} cy={y} r={r + 6} className="pulse" />}
                {logged && (
                  <>
                    <circle cx={x} cy={y} r={r + 4} className="logged-ring" />
                    <circle cx={x} cy={y} r={r + 9} className="logged-halo" />
                  </>
                )}
                {hit === 'downstream' && <circle cx={x} cy={y} r={r + 4} fill="none" style={{ stroke: WARN }} strokeWidth={1.5} strokeDasharray="3 2" />}
                {(isSelected || isHover) && <circle cx={x} cy={y} r={r + 4} fill="none" style={{ stroke: ACCENT }} strokeWidth={1.5} />}
                <circle
                  cx={x}
                  cy={y}
                  r={r}
                  style={{ fill: draft ? BG : logged ? CHANGED : color, stroke: draft ? color : 'none' }}
                  strokeWidth={draft ? 1.5 : 0}
                  strokeDasharray={draft ? '3 2' : undefined}
                />
                {ticket?.status === 'in_progress' && <circle cx={x} cy={y} r={2.5} style={{ fill: BG }} />}
                <text x={x} y={y + r + 12} className={`glabel ${emphasized ? 'strong' : ''}`} opacity={labelOpacity}>
                  {label}
                </text>
                {sub && (
                  <text x={x} y={y + r + 24} className="gsub" opacity={labelOpacity}>
                    {sub}
                  </text>
                )}
              </g>
            );
          })}
        </g>
      </svg>
      {notes.map(({ c, at, left, top, side, pin }) =>
        pin ? (
          <button
            key={c.alertId}
            className={`note-pin level-${c.level}`}
            style={{ left: at.x + 8, top: at.y - 26 }}
            onClick={() => {
              setNoteClosed(c.alertId, false);
              setFront(c.alertId);
            }}
            title={`${c.change.summary}: show the note`}
            aria-label={`Show the note about ${c.change.summary}`}
          >
            !
          </button>
        ) : (
          <ChangeNote
            key={c.alertId}
            c={c}
            source={sourceById.get(c.change.sourceId)}
            readers={allTickets.filter((t) => t.status !== 'done' && t.uses.some((u) => u.source === c.change.sourceId))}
            left={left}
            top={top}
            side={side}
            tip={clamp(at.y - top - 5, 14, NOTE_H - 24)}
            onClose={() => setNoteClosed(c.alertId, true)}
            onOpen={onOpenChange && (() => onOpenChange(c.alertId))}
            onPick={onSelect}
          />
        ),
      )}
      {focus && (
        <div className="focus-banner">
          <span>
            Showing <b>{focus.title}</b>
            {focus.note} Everything else is faded.
          </span>
          {onClearFocus && (
            <button className="ghost" onClick={onClearFocus}>
              Show everything
            </button>
          )}
        </div>
      )}
      {guide && <Guide onClose={closeGuide} />}
    </div>
  );
}
