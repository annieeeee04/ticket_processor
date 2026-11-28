import { useMemo, useState } from 'react';
import { EXISTING_TICKETS, HISTORY, IDEAS, ORDERS_MIGRATION, SOURCES, type Source, type Ticket } from './data';
import { DecisionCard, type Decision } from './DecisionCard';
import { evaluateIdea, type Recommendation } from './evaluate';
import { PRIORITY_COLOR, Radar } from './Radar';

type Tab = 'console' | 'alerts' | 'details' | 'log';

interface LogEntry {
  id: number;
  time: string;
  actor: 'system' | 'agent' | 'you';
  via?: 'radar' | 'slack';
  text: string;
}

interface Alert {
  sourceId: string;
  affected: string[];
  status: 'open' | 'held' | 'approved';
  time: string;
}

const REC_WORD: Record<Recommendation, string> = {
  go: 'Go',
  validate: 'Validate first',
  pass: 'Pass',
  insufficient: 'Not enough information',
};
const DECISION_WORD: Record<Decision, string> = { go: 'Go', validate: 'Validate first', pass: 'Pass' };
const STATUS_WORD: Record<Ticket['status'], string> = {
  draft: 'Draft — waiting for a decision',
  todo: 'To do',
  in_progress: 'In progress',
  needs_review: 'Needs review — upstream changed',
};

const now = () => new Date().toLocaleTimeString('en-US', { hour12: false });
let logSeq = 0;

function initialLog(): LogEntry[] {
  return [
    {
      id: ++logSeq,
      time: now(),
      actor: 'system',
      text: `Radar started. Watching ${SOURCES.length} sources and ${EXISTING_TICKETS.length} tickets.`,
    },
  ];
}

export default function App() {
  const [tab, setTab] = useState<Tab>('console');
  const [ideaId, setIdeaId] = useState<string | null>(null);
  const [confirmed, setConfirmed] = useState<Record<string, boolean[]>>({});
  const [decisions, setDecisions] = useState<Record<string, Decision>>({});
  const [tickets, setTickets] = useState<Ticket[]>(EXISTING_TICKETS);
  const [sources, setSources] = useState<Source[]>(SOURCES);
  const [alert, setAlert] = useState<Alert | null>(null);
  const [log, setLog] = useState<LogEntry[]>(initialLog);
  const [selected, setSelected] = useState<string | null>(null);

  const idea = IDEAS.find((i) => i.id === ideaId) ?? null;
  const decision = ideaId ? decisions[ideaId] : undefined;

  const shownTickets = useMemo(() => {
    if (!idea || decision === 'go' || decision === 'pass') return tickets;
    return [...tickets, ...idea.tickets.map((t) => ({ ...t, status: 'draft' as const }))];
  }, [tickets, idea, decision]);

  const openAlert = alert && alert.status !== 'approved' ? alert : null;
  const affectedIds = useMemo(() => new Set(openAlert?.affected ?? []), [openAlert]);

  function addLog(...entries: Omit<LogEntry, 'id' | 'time'>[]) {
    const time = now();
    setLog((prev) => [...entries.map((e) => ({ ...e, id: ++logSeq, time })).reverse(), ...prev]);
  }

  function chooseIdea(id: string) {
    const next = IDEAS.find((i) => i.id === id)!;
    setIdeaId(id);
    setSelected(null);
    setTab('console');
    if (decisions[id]) return;
    const ev = evaluateIdea(next, HISTORY, sources, confirmed[id] ?? []);
    addLog(
      { actor: 'you', via: 'radar', text: `Submitted idea: ${next.title}` },
      {
        actor: 'agent',
        text: `Compared with ${HISTORY.length} past projects (${ev.similar.length} similar). Drafted ${next.tickets.length} tickets. Recommendation: ${REC_WORD[ev.recommendation]}.`,
      },
    );
  }

  function toggleAssumption(index: number) {
    if (!idea) return;
    const current = confirmed[idea.id] ?? [];
    const next = [...current];
    next[index] = !next[index];
    setConfirmed({ ...confirmed, [idea.id]: next });
    const a = idea.assumptions[index];
    addLog({ actor: 'you', via: 'radar', text: `${next[index] ? 'Marked confirmed' : 'Reopened'} (${a.owner}): ${a.text}` });
  }

  function decide(d: Decision, rec: Recommendation) {
    if (!idea) return;
    setDecisions({ ...decisions, [idea.id]: d });
    const against = rec !== d && rec !== 'insufficient' ? ` (recommendation was ${REC_WORD[rec]})` : '';
    addLog({ actor: 'you', via: 'radar', text: `Decision on "${idea.title}": ${DECISION_WORD[d]}${against}` });
    if (d === 'go') {
      setTickets((prev) => [...prev, ...idea.tickets.map((t) => ({ ...t, status: 'todo' as const }))]);
      addLog({
        actor: 'agent',
        text: `Published ${idea.tickets.length} tickets with implementation suggestions. No code was changed.`,
      });
    } else if (d === 'validate') {
      const owners = [...new Set(idea.assumptions.map((a) => a.owner))].join(' and ');
      addLog({ actor: 'agent', text: `Asked ${owners} to confirm ${idea.assumptions.length} assumption(s). Tickets stay as drafts.` });
    } else {
      addLog({ actor: 'system', text: 'Idea archived with its evaluation, so it can be compared against future ideas.' });
    }
  }

  function simulateUpstreamChange() {
    if (alert) return;
    const m = ORDERS_MIGRATION;
    const old = sources.find((s) => s.id === m.sourceId)!;
    const affected = tickets.filter((t) => t.dependsOn.includes(m.sourceId)).map((t) => t.id);
    setSources((prev) => prev.map((s) => (s.id === m.sourceId ? { ...s, name: m.newName, system: m.newSystem } : s)));
    setTickets((prev) =>
      prev.map((t) =>
        affected.includes(t.id) ? { ...t, prevStatus: t.status, status: 'needs_review', outdated: true } : t,
      ),
    );
    setAlert({ sourceId: m.sourceId, affected, status: 'open', time: now() });
    setTab('alerts');
    addLog(
      {
        actor: 'system',
        text: `Detected: ${old.name} now lives in ${m.newSystem} as ${m.newName}. The ${old.system} table has not updated in ${m.staleDays} days. No one announced this.`,
      },
      { actor: 'agent', text: `Level 3: ${affected.join(', ')} depend on it. Their suggestions are marked outdated.` },
      { actor: 'system', via: 'slack', text: 'Sent an approval request to the ticket owner (test workspace).' },
    );
  }

  function resolveAlert(action: 'approve' | 'hold', via: 'radar' | 'slack') {
    if (!alert) return;
    if (action === 'hold') {
      setAlert({ ...alert, status: 'held' });
      addLog({ actor: 'you', via, text: 'Held the fix. Alert stays open; reminder in 24 hours. Nothing is approved by default.' });
      return;
    }
    setAlert({ ...alert, status: 'approved' });
    setTickets((prev) =>
      prev.map((t) =>
        alert.affected.includes(t.id)
          ? { ...t, status: t.prevStatus ?? 'todo', prevStatus: undefined, outdated: false, suggestion: ORDERS_MIGRATION.fixSuggestion }
          : t,
      ),
    );
    addLog(
      { actor: 'you', via, text: `Approved the suggested fix for ${alert.affected.join(', ')}.` },
      { actor: 'agent', text: 'Updated suggestions to read from sales.orders, with a 30-day comparison first.' },
    );
  }

  function reset() {
    setTab('console');
    setIdeaId(null);
    setConfirmed({});
    setDecisions({});
    setTickets(EXISTING_TICKETS);
    setSources(SOURCES);
    setAlert(null);
    setSelected(null);
    setLog(initialLog());
  }

  function select(id: string) {
    setSelected(id);
    setTab(id === 'console' ? 'console' : 'details');
  }

  return (
    <div className="app">
      <header>
        <div>
          <h1>Ticket Radar</h1>
          <span className="badge">Sample data — all fictional</span>
        </div>
        <div className="header-actions">
          <button onClick={simulateUpstreamChange} disabled={!!alert}>
            Simulate: upstream migrates orders
          </button>
          <button className="ghost" onClick={reset}>
            Reset demo
          </button>
        </div>
      </header>

      <main>
        <section className="radar-panel">
          <Radar
            tickets={shownTickets}
            sources={sources}
            alertSourceId={openAlert?.sourceId ?? null}
            affectedIds={affectedIds}
            selectedId={selected}
            onSelect={select}
          />
          <div className="legend">
            {(['major', 'medium', 'low'] as const).map((p) => (
              <span key={p}>
                <i style={{ background: PRIORITY_COLOR[p] }} /> {p}
              </span>
            ))}
            <span>
              <i className="legend-draft" /> draft
            </span>
            <span>
              <i className="legend-source" /> table / service
            </span>
            <span>
              <i className="legend-alert" /> changed upstream
            </span>
          </div>
        </section>

        <section className="side">
          <nav className="tabs">
            {(
              [
                ['console', 'Console'],
                ['alerts', `Alerts${openAlert ? ' (1)' : ''}`],
                ['details', 'Details'],
                ['log', 'Activity log'],
              ] as [Tab, string][]
            ).map(([id, label]) => (
              <button key={id} className={tab === id ? 'active' : ''} onClick={() => setTab(id)}>
                {label}
              </button>
            ))}
          </nav>

          {tab === 'console' && (
            <div>
              <p className="muted">Pick an idea to send to the console. It is scored against past projects and drafted into tickets.</p>
              <div className="ideas">
                {IDEAS.map((i) => (
                  <button key={i.id} className={`idea ${ideaId === i.id ? 'active' : ''}`} onClick={() => chooseIdea(i.id)}>
                    <strong>{i.title}</strong>
                    <span>{decisions[i.id] ? `Decided: ${DECISION_WORD[decisions[i.id]]}` : 'Not evaluated yet'}</span>
                  </button>
                ))}
              </div>
              {idea && (
                <DecisionCard
                  idea={idea}
                  sources={sources}
                  confirmed={confirmed[idea.id] ?? []}
                  decision={decision}
                  onToggleAssumption={toggleAssumption}
                  onDecide={decide}
                />
              )}
            </div>
          )}

          {tab === 'alerts' && <AlertsView alert={alert} tickets={tickets} onResolve={resolveAlert} />}

          {tab === 'details' && <DetailsView id={selected} tickets={shownTickets} sources={sources} />}

          {tab === 'log' && (
            <ol className="log">
              {log.map((e) => (
                <li key={e.id}>
                  <time>{e.time}</time>
                  <span className={`actor actor-${e.actor}`}>{e.actor}</span>
                  {e.via && <span className="via">via {e.via}</span>}
                  <p>{e.text}</p>
                </li>
              ))}
            </ol>
          )}
        </section>
      </main>
    </div>
  );
}

function AlertsView({
  alert,
  tickets,
  onResolve,
}: {
  alert: Alert | null;
  tickets: Ticket[];
  onResolve: (action: 'approve' | 'hold', via: 'radar' | 'slack') => void;
}) {
  if (!alert) {
    return <p className="muted">No alerts. Use “Simulate: upstream migrates orders” to see what happens when an upstream team moves a table without telling you.</p>;
  }
  const m = ORDERS_MIGRATION;
  const affected = tickets.filter((t) => alert.affected.includes(t.id));
  const done = alert.status === 'approved';

  return (
    <div>
      <div className={`card alert ${done ? 'resolved' : ''}`}>
        <div className="alert-head">
          <span className="level">Level 3 · needs approval</span>
          <span className="muted">{alert.time}</span>
        </div>
        <h2>
          <code>orders</code> moved to {m.newSystem}
        </h2>
        <p>
          Now at <code>{m.newName}</code>. The old Redshift table stopped updating {m.staleDays} days ago. Nobody announced it — the radar found it by comparing table metadata.
        </p>
        <h3>Affected tickets</h3>
        <ul className="plain">
          {affected.map((t) => (
            <li key={t.id}>
              <strong>{t.id}</strong> {t.title} <span className={`prio prio-${t.priority}`}>{t.priority}</span>
            </li>
          ))}
        </ul>
        <h3>Suggested fix</h3>
        <p>{m.fixSuggestion}</p>
        {done ? (
          <div className="decided decided-go">Approved — suggestions updated</div>
        ) : (
          <>
            {alert.status === 'held' && <div className="decided decided-validate">On hold — reminder in 24 hours</div>}
            <div className="buttons">
              <button className="primary" onClick={() => onResolve('approve', 'radar')}>
                Approve fix
              </button>
              <button onClick={() => onResolve('hold', 'radar')} disabled={alert.status === 'held'}>
                Hold
              </button>
            </div>
          </>
        )}
      </div>

      <h3>Slack preview (test workspace)</h3>
      <div className="slack">
        <div className="slack-bot">Ticket Radar</div>
        <p>
          <strong>Needs your approval | major</strong>
          <br />
          <code>orders</code> moved to Databricks. Old table stale for {m.staleDays} days. {affected.length} of your tickets are affected; their suggestions are marked outdated.
          <br />
          Suggested: switch to <code>{m.newName}</code>, compare 30 days first.
        </p>
        <div className="slack-buttons">
          <button disabled={done} onClick={() => onResolve('approve', 'slack')}>
            Approve
          </button>
          <button disabled={done || alert.status === 'held'} onClick={() => onResolve('hold', 'slack')}>
            Hold
          </button>
          <button disabled>Open radar</button>
        </div>
      </div>
      <p className="fineprint">The Slack card is a local preview. Real Slack buttons need a backend that receives Slack callbacks.</p>
    </div>
  );
}

function DetailsView({ id, tickets, sources }: { id: string | null; tickets: Ticket[]; sources: Source[] }) {
  const ticket = tickets.find((t) => t.id === id);
  const source = sources.find((s) => s.id === id);
  const sourceName = (sid: string) => sources.find((s) => s.id === sid)?.name ?? sid;

  if (ticket) {
    return (
      <div className="card">
        <div className="decision-head">
          <h2>
            {ticket.id} · {ticket.title}
          </h2>
          <span className={`prio prio-${ticket.priority}`}>{ticket.priority}</span>
        </div>
        <dl>
          <dt>Status</dt>
          <dd>{STATUS_WORD[ticket.status]}</dd>
          <dt>Depends on</dt>
          <dd>{ticket.dependsOn.map(sourceName).join(', ')}</dd>
          {ticket.after && (
            <>
              <dt>Lands after</dt>
              <dd>{ticket.after.join(', ')}</dd>
            </>
          )}
          <dt>Acceptance</dt>
          <dd>{ticket.acceptance}</dd>
          <dt>Agent suggestion</dt>
          <dd className={ticket.outdated ? 'outdated' : ''}>
            {ticket.suggestion}
            {ticket.outdated && <em> Outdated: upstream changed.</em>}
          </dd>
        </dl>
      </div>
    );
  }

  if (source) {
    const users = tickets.filter((t) => t.dependsOn.includes(source.id));
    return (
      <div className="card">
        <h2>{source.name}</h2>
        <dl>
          <dt>System</dt>
          <dd>
            {source.system}
            {source.migratingTo ? ` (announced migration to ${source.migratingTo})` : ''}
          </dd>
          <dt>Used by</dt>
          <dd>{users.length ? users.map((t) => `${t.id} ${t.title}`).join(' · ') : 'No tickets'}</dd>
        </dl>
      </div>
    );
  }

  return <p className="muted">Click a ticket or a table on the radar to see its details.</p>;
}
