import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import {
  forceCollide,
  forceLink,
  forceManyBody,
  forceRadial,
  forceSimulation,
  forceX,
  forceY,
  type Simulation,
  type SimulationLinkDatum,
  type SimulationNodeDatum,
} from 'd3-force';
import type { Priority, Source, Ticket } from './data';

// An Obsidian-style graph view: round nodes sized by connections, thin gray links,
// hover to light up neighbors, drag nodes, scroll to zoom, drag the background to pan.
// A weak radial force keeps the "radar" structure: console in the center,
// tickets on the inner ring, tables and services on the outer ring.

interface Props {
  tickets: Ticket[];
  sources: Source[];
  alertSourceId: string | null;
  affectedIds: Set<string>;
  selectedId: string | null;
  onSelect: (id: string) => void;
}

type Kind = 'console' | 'ticket' | 'source';

interface GNode extends SimulationNodeDatum {
  id: string;
  kind: Kind;
  degree: number;
  hx: number; // home position on its ring, so the graph spreads evenly
  hy: number;
}

interface GLink extends SimulationLinkDatum<GNode> {
  id: string;
  kind: 'spoke' | 'dep';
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

export const PRIORITY_COLOR: Record<Priority, string> = {
  major: '#e9973f',
  medium: '#5aa9e6',
  low: '#8a8f98',
};
const ACCENT = '#8b6cef';
const ALERT = '#e5484d';
const SOURCE_FILL = '#6f6f78';
const BG = '#1e1e1e';
const RING: Record<Kind, number> = { console: 0, ticket: 140, source: 255 };

const radius = (n: GNode) => (n.kind === 'console' ? 16 : 5 + Math.sqrt(n.degree) * 3);
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));

export function Radar({ tickets, sources, alertSourceId, affectedIds, selectedId, onSelect }: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const simRef = useRef<Simulation<GNode, GLink> | null>(null);
  const nodesRef = useRef<GNode[]>([]);
  const linksRef = useRef<GLink[]>([]);
  const posRef = useRef(new Map<string, { x: number; y: number }>());
  const dragRef = useRef<Drag | null>(null);
  const [, setFrame] = useState(0);
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const [hovered, setHovered] = useState<string | null>(null);

  // Only the graph's shape restarts the physics; status or priority changes just re-render.
  const structure = useMemo(() => {
    const sourceIds = new Set(sources.map((s) => s.id));
    const nodes: { id: string; kind: Kind }[] = [
      { id: 'console', kind: 'console' },
      ...tickets.map((t) => ({ id: t.id, kind: 'ticket' as const })),
      ...sources.map((s) => ({ id: s.id, kind: 'source' as const })),
    ];
    const links = [
      ...tickets.map((t) => ({ id: `console>${t.id}`, s: 'console', t: t.id, kind: 'spoke' as const })),
      ...tickets.flatMap((t) =>
        t.dependsOn.filter((sid) => sourceIds.has(sid)).map((sid) => ({ id: `${t.id}>${sid}`, s: t.id, t: sid, kind: 'dep' as const })),
      ),
    ];
    return { nodes, links, key: [...nodes.map((n) => n.id), ...links.map((l) => l.id)].join('|') };
  }, [tickets, sources]);

  useEffect(() => {
    const degree = new Map<string, number>();
    for (const l of structure.links) {
      degree.set(l.s, (degree.get(l.s) ?? 0) + 1);
      degree.set(l.t, (degree.get(l.t) ?? 0) + 1);
    }
    // Home angles: sources evenly around the outer ring; each ticket sits near
    // the average angle of the sources it depends on, then tickets are spread evenly in that order.
    const sourceIds = structure.nodes.filter((n) => n.kind === 'source').map((n) => n.id);
    const sourceAngle = new Map(sourceIds.map((id, j) => [id, -Math.PI / 2 + (j / sourceIds.length) * Math.PI * 2]));
    const ticketDeps = new Map<string, string[]>();
    for (const l of structure.links) if (l.kind === 'dep') ticketDeps.set(l.s, [...(ticketDeps.get(l.s) ?? []), l.t]);
    const meanAngle = (ids: string[]) => {
      const sx = ids.reduce((s, id) => s + Math.cos(sourceAngle.get(id) ?? 0), 0);
      const sy = ids.reduce((s, id) => s + Math.sin(sourceAngle.get(id) ?? 0), 0);
      return Math.atan2(sy, sx);
    };
    const ticketIds = structure.nodes
      .filter((n) => n.kind === 'ticket')
      .map((n) => ({ id: n.id, a: meanAngle(ticketDeps.get(n.id) ?? []) }))
      .sort((p, q) => p.a - q.a)
      .map((p) => p.id);
    const start = ticketIds.length ? meanAngle(ticketDeps.get(ticketIds[0]) ?? []) : 0;
    const ticketAngle = new Map(ticketIds.map((id, i) => [id, start + (i / ticketIds.length) * Math.PI * 2]));

    const nodes: GNode[] = structure.nodes.map((n) => {
      const prev = posRef.current.get(n.id);
      const angle = n.kind === 'source' ? sourceAngle.get(n.id)! : n.kind === 'ticket' ? ticketAngle.get(n.id)! : 0;
      const hx = RING[n.kind] * Math.cos(angle);
      const hy = RING[n.kind] * Math.sin(angle);
      const node: GNode = {
        id: n.id,
        kind: n.kind,
        degree: degree.get(n.id) ?? 0,
        hx,
        hy,
        x: prev?.x ?? hx,
        y: prev?.y ?? hy,
      };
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
      .force('link', forceLink<GNode, GLink>(links).id((d) => d.id).distance((l) => (l.kind === 'spoke' ? 110 : 90)).strength(0.25))
      .force('charge', forceManyBody<GNode>().strength(-140))
      .force('collide', forceCollide<GNode>().radius((d) => radius(d) + 14))
      .force('radial', forceRadial<GNode>((d) => RING[d.kind], 0, 0).strength(0.3))
      .force('homeX', forceX<GNode>((d) => d.hx).strength(0.12))
      .force('homeY', forceY<GNode>((d) => d.hy).strength(0.12))
      .alpha(posRef.current.size ? 0.5 : 1)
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
  const lit = (id: string) => !hovered || id === hovered || neighbors.has(id);
  const zoomLabelAlpha = clamp((view.k - 0.55) / 0.35, 0, 1);

  return (
    <div className="graph-wrap">
      <svg
        ref={svgRef}
        className="graph"
        viewBox="-320 -310 640 620"
        role="img"
        aria-label="Dependency graph"
        onPointerDown={(e) => startDrag(e, 'pan')}
        onPointerMove={onMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
      >
        <g transform={`translate(${view.x} ${view.y}) scale(${view.k})`}>
          {[RING.ticket, RING.source].map((r) => (
            <circle key={r} cx={0} cy={0} r={r} className="ring" />
          ))}

          {links.map((l) => {
            const s = l.source as GNode;
            const t = l.target as GNode;
            const alert = l.kind === 'dep' && t.id === alertSourceId && affectedIds.has(s.id);
            const touches = !!hovered && (s.id === hovered || t.id === hovered);
            const draft = ticketById.get(s.id)?.status === 'draft' || ticketById.get(t.id)?.status === 'draft';
            const opacity = hovered ? (touches ? 1 : 0.07) : l.kind === 'spoke' ? 0.45 : 0.75;
            return (
              <line
                key={l.id}
                x1={s.x}
                y1={s.y}
                x2={t.x}
                y2={t.y}
                stroke={alert ? ALERT : touches ? ACCENT : l.kind === 'spoke' ? '#4a4a4a' : '#5c5c63'}
                strokeWidth={alert ? 2 : touches ? 1.6 : 1}
                strokeDasharray={alert ? undefined : draft ? '4 4' : undefined}
                opacity={alert ? 1 : opacity}
                className={alert ? 'edge-alert' : undefined}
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
            const alerted = n.id === alertSourceId || affectedIds.has(n.id);
            const draft = ticket?.status === 'draft';
            const color =
              n.kind === 'console' ? ACCENT : ticket ? PRIORITY_COLOR[ticket.priority] : n.id === alertSourceId ? ALERT : SOURCE_FILL;
            const emphasized = isHover || isSelected || alerted || n.kind === 'console';
            const labelOpacity = hovered ? (lit(n.id) ? 1 : 0.08) : emphasized ? 1 : zoomLabelAlpha;
            const label =
              n.kind === 'console'
                ? 'Console'
                : ticket
                  ? isHover || isSelected
                    ? `${ticket.id} · ${ticket.title}`
                    : ticket.id
                  : (source?.name ?? n.id);
            const sub = source && (isHover || isSelected || n.id === alertSourceId) ? `${source.system}${source.migratingTo ? ` → ${source.migratingTo}` : ''}` : null;

            return (
              <g
                key={n.id}
                className="gnode"
                opacity={lit(n.id) ? 1 : 0.18}
                onPointerDown={(e) => startDrag(e, 'node', n.id)}
                onPointerEnter={() => !dragRef.current && setHovered(n.id)}
                onPointerLeave={() => !dragRef.current && setHovered(null)}
              >
                {alerted && <circle cx={x} cy={y} r={r + 6} className="pulse" />}
                {(isSelected || isHover) && <circle cx={x} cy={y} r={r + 4} fill="none" stroke={ACCENT} strokeWidth={1.5} />}
                <circle
                  cx={x}
                  cy={y}
                  r={r}
                  fill={draft ? BG : color}
                  stroke={draft ? color : 'none'}
                  strokeWidth={draft ? 1.5 : 0}
                  strokeDasharray={draft ? '3 2' : undefined}
                />
                {ticket?.status === 'needs_review' && <circle cx={x + r * 0.8} cy={y - r * 0.8} r={3.5} fill={ALERT} />}
                <text x={x} y={y + r + 13} className={`glabel ${emphasized ? 'strong' : ''}`} opacity={labelOpacity}>
                  {label}
                </text>
                {sub && (
                  <text x={x} y={y + r + 26} className="gsub" opacity={labelOpacity}>
                    {sub}
                  </text>
                )}
              </g>
            );
          })}
        </g>
      </svg>
      <div className="graph-controls">
        <span>Scroll to zoom · drag to pan · drag nodes</span>
        <button onClick={() => setView({ x: 0, y: 0, k: 1 })}>Reset view</button>
      </div>
    </div>
  );
}
