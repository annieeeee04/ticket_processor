import type { Priority, Source, Ticket } from './data';

interface Props {
  tickets: Ticket[];
  sources: Source[];
  alertSourceId: string | null;
  affectedIds: Set<string>;
  selectedId: string | null;
  onSelect: (id: string) => void;
}

const C = 320;
const TICKET_R = 150;
const SOURCE_R = 262;

export const PRIORITY_COLOR: Record<Priority, string> = {
  major: '#f59e0b',
  medium: '#38bdf8',
  low: '#94a3b8',
};

function polar(r: number, deg: number) {
  const rad = (deg * Math.PI) / 180;
  return { x: C + r * Math.cos(rad), y: C + r * Math.sin(rad) };
}

export function Radar({ tickets, sources, alertSourceId, affectedIds, selectedId, onSelect }: Props) {
  const tPos = new Map(tickets.map((t, i) => [t.id, polar(TICKET_R, -90 + (360 * i) / tickets.length)]));
  const sPos = new Map(sources.map((s, j) => [s.id, polar(SOURCE_R, -60 + (360 * j) / sources.length)]));

  return (
    <svg className="radar" viewBox="-60 -20 760 700" role="img" aria-label="Dependency radar">
      <defs>
        <linearGradient id="sweep" x1="0" y1="0" x2="1" y2="0">
          <stop offset="0" stopColor="#22c55e" stopOpacity="0" />
          <stop offset="1" stopColor="#22c55e" stopOpacity="0.22" />
        </linearGradient>
      </defs>

      {[80, TICKET_R, SOURCE_R, 300].map((r) => (
        <circle key={r} cx={C} cy={C} r={r} className="ring" />
      ))}
      <line x1={C - 300} y1={C} x2={C + 300} y2={C} className="ring" />
      <line x1={C} y1={C - 300} x2={C} y2={C + 300} className="ring" />

      <g className="sweep">
        <path d={`M${C} ${C} L${C + 300} ${C} A300 300 0 0 0 ${polar(300, -40).x} ${polar(300, -40).y} Z`} fill="url(#sweep)" />
      </g>

      {/* spokes: console -> ticket */}
      {tickets.map((t) => {
        const p = tPos.get(t.id)!;
        return <line key={`spoke-${t.id}`} x1={C} y1={C} x2={p.x} y2={p.y} className={`spoke ${t.status === 'draft' ? 'draft' : ''}`} />;
      })}

      {/* dependency edges: ticket -> source */}
      {tickets.flatMap((t) =>
        t.dependsOn.map((sid) => {
          const a = tPos.get(t.id)!;
          const b = sPos.get(sid);
          if (!b) return null;
          const alert = sid === alertSourceId && affectedIds.has(t.id);
          return (
            <line
              key={`${t.id}-${sid}`}
              x1={a.x}
              y1={a.y}
              x2={b.x}
              y2={b.y}
              stroke={alert ? '#ef4444' : PRIORITY_COLOR[t.priority]}
              className={`edge ${t.status === 'draft' ? 'draft' : ''} ${alert ? 'edge-alert' : ''}`}
            />
          );
        }),
      )}

      {/* sources */}
      {sources.map((s) => {
        const p = sPos.get(s.id)!;
        const alert = s.id === alertSourceId;
        return (
          <g key={s.id} className="node" onClick={() => onSelect(s.id)}>
            {alert && <circle cx={p.x} cy={p.y} r={20} className="pulse" />}
            {selectedId === s.id && <circle cx={p.x} cy={p.y} r={24} className="selected-ring" />}
            <rect
              x={p.x - 13}
              y={p.y - 13}
              width={26}
              height={26}
              rx={6}
              className={`source ${s.migratingTo ? 'migrating' : ''} ${alert ? 'alerted' : ''}`}
            />
            <text x={p.x} y={p.y + 30} className="label">
              {s.name}
            </text>
            <text x={p.x} y={p.y + 45} className="sublabel">
              {s.system}
              {s.migratingTo ? ` → ${s.migratingTo}` : ''}
            </text>
          </g>
        );
      })}

      {/* tickets */}
      {tickets.map((t) => {
        const p = tPos.get(t.id)!;
        const affected = affectedIds.has(t.id);
        const draft = t.status === 'draft';
        return (
          <g key={t.id} className="node" onClick={() => onSelect(t.id)}>
            {affected && <circle cx={p.x} cy={p.y} r={22} className="pulse" />}
            {selectedId === t.id && <circle cx={p.x} cy={p.y} r={22} className="selected-ring" />}
            <circle
              cx={p.x}
              cy={p.y}
              r={13}
              fill={draft ? 'transparent' : PRIORITY_COLOR[t.priority]}
              stroke={PRIORITY_COLOR[t.priority]}
              strokeWidth={2}
              strokeDasharray={draft ? '4 3' : undefined}
            />
            {t.status === 'needs_review' && (
              <text x={p.x} y={p.y + 4.5} className="icon">
                !
              </text>
            )}
            {t.status === 'in_progress' && <circle cx={p.x} cy={p.y} r={4} fill="#0b1220" />}
            <text x={p.x} y={p.y + 30} className="label">
              {t.id}
            </text>
          </g>
        );
      })}

      <g className="node" onClick={() => onSelect('console')}>
        <circle cx={C} cy={C} r={36} className="console" />
        <text x={C} y={C + 5} className="console-text">
          Console
        </text>
      </g>
    </svg>
  );
}
