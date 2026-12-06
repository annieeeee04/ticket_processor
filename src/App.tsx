import { useEffect, useMemo, useRef, useState, type CSSProperties, type FormEvent } from 'react';
import {
  ApiError,
  server,
  type ClaudeBudget,
  type DataOrigin,
  type AlertRequest,
  type ChangeRun,
  type RunStep,
  type ServerAlert,
  type ServerEffort,
  type ServerEvent,
  type ServerIdea,
  type ServerModel,
  type ServerUpstreamAction,
  type SessionInfo,
} from './api';
import { applyUpstream, AREA_ORDER, AREA_SHORT, chainOf, IDEAS, keyNumber, UPSTREAM_ACTIONS, type Idea, type RadarData, type Source, type Ticket } from './data';
import {
  affectedOnly,
  affectedTeams,
  labelOf,
  notOwner,
  ownerOnly,
  PEOPLE,
  productOnly,
  rememberedPerson,
  rememberPerson,
  teamOfOwner,
  type Permit,
  type Person,
} from './access';
import { ActivityLog, LOG_PAGE, MAX_LOG_ENTRIES, NO_FILTER, timeWindow, type LogEntry, type LogFilter } from './ActivityLog';
import { AccountDialog, type AccountView } from './Account';
import { SettingsDialog } from './Settings';
import { useTheme } from './theme';
import { useIdleSignOut } from './idle';
import { Modal } from './Modal';
import { ResizeHandle, useSplit } from './ResizeHandle';
import { DecisionCard, type Decision } from './DecisionCard';
import { evaluateIdea, type Recommendation } from './evaluate';
import { PRIORITY_COLOR, Radar, type Hit, type MapChange, type RadarFocus } from './Radar';
import { analyzeImpact, diffSources, type Change, type Level } from './watcher';

type Tab = 'console' | 'tickets' | 'alerts' | 'details' | 'log' | 'simulate';


interface Alert {
  id: number;
  change: Change;
  level: Level;
  direct: string[];
  downstream: string[];
  fix: string;
  status: 'open' | 'held' | 'approved' | 'logged';
  detectedAt: string;
  detectedMs: number; // for "recent" on the map
  latencySec: number | null;
  resolvedBy?: string;
  requests: AlertRequest[];
  runs: ChangeRun[];
}

const SCAN_SECONDS = 3;

const REC_WORD: Record<Recommendation, string> = {
  go: 'Go',
  validate: 'Validate first',
  pass: 'Pass',
  insufficient: 'Not enough information',
};
const DECISION_WORD: Record<Decision, string> = { go: 'Go', validate: 'Validate first', pass: 'Pass' };
const STATUS_WORD: Record<Ticket['status'], string> = {
  draft: 'Draft',
  todo: 'To do',
  in_progress: 'In progress',
  done: 'Done',
};
const LEVEL_WORD: Record<Level, string> = {
  1: 'Level 1 · logged only',
  2: 'Level 2 · heads-up',
  3: 'Level 3 · needs approval',
};

const now = () => new Date().toLocaleTimeString('en-US', { hour12: false });
const timeOf = (iso: string) => new Date(iso).toLocaleTimeString('en-US', { hour12: false });
let seq = 0;

function fromServer(a: ServerAlert): Alert {
  return {
    id: a.id,
    change: a.change,
    level: a.level,
    direct: a.direct,
    downstream: a.downstream,
    fix: a.fix,
    status: a.status,
    detectedAt: timeOf(a.detectedAt),
    detectedMs: Date.parse(a.detectedAt),
    latencySec: a.latencySec ?? null,
    resolvedBy: a.resolvedBy,
    requests: a.requests ?? [],
    runs: a.runs ?? [],
  };
}

function toIdea(i: ServerIdea): Idea {
  return {
    id: i.id,
    title: i.title,
    pitch: i.pitch,
    tags: i.tags,
    assumptions: i.assumptions.map(({ text, owner }) => ({ text, owner })),
    tickets: i.tickets,
    draftedModel: i.draftedModel,
  };
}

// Server log ids are negative so they never clash with this page's own entries.
function eventToLog(e: ServerEvent): LogEntry {
  return { id: -e.id, serverId: e.id, at: e.at, time: timeOf(e.at), actor: e.actor, via: e.via, text: e.text, person: e.person };
}

function appliedFromServer(list: ServerUpstreamAction[]): Record<string, { at: string; alertId?: number }> {
  const out: Record<string, { at: string; alertId?: number }> = {};
  for (const a of list) if (a.appliedAt) out[a.id] = { at: timeOf(a.appliedAt), alertId: a.alertId };
  return out;
}

function initialLog(sourceCount: number, origin: DataOrigin): LogEntry[] {
  return [
    {
      id: ++seq,
      at: new Date().toISOString(),
      time: now(),
      actor: 'system',
      text: `Loaded ${origin === 'api' ? 'data from the API' : 'the built-in sample (API offline)'}. Watcher started: scanning ${sourceCount} tables and services every ${SCAN_SECONDS} seconds.`,
    },
  ];
}

export default function App({
  initial,
  origin,
  initialSession,
  idleMinutes,
  onSignedOut,
}: {
  initial: RadarData;
  origin: DataOrigin;
  /** API mode: who signed in on the sign-in screen. */
  initialSession?: SessionInfo;
  /** Sign out after this many minutes without activity. */
  idleMinutes: number;
  /** Back to the sign-in screen, saying why. */
  onSignedOut: (why: 'idle' | 'expired' | 'signed-out') => void;
}) {
  const [tab, setTab] = useState<Tab>('console');
  const [ideaId, setIdeaId] = useState<string | null>(null);
  const [ideaExpanded, setIdeaExpanded] = useState(false); // the idea popped out into its own window
  const [confirmed, setConfirmed] = useState<Record<string, boolean[]>>({});
  const [decisions, setDecisions] = useState<Record<string, Decision>>({});
  const [tickets, setTickets] = useState<Ticket[]>(initial.tickets);
  const [sources, setSources] = useState<Source[]>(initial.sources);
  const [alerts, setAlerts] = useState<Alert[]>([]);
  const alertsRef = useRef(alerts);
  alertsRef.current = alerts;
  const loadedRef = useRef(false); // the first load from the server is done: later new alerts are news
  const [fixNotes, setFixNotes] = useState<Record<string, string>>({});
  const [applied, setApplied] = useState<Record<string, { at: string; alertId?: number }>>({});
  const [log, setLog] = useState<LogEntry[]>(() => initialLog(initial.sources.length, origin));
  const [logFilter, setLogFilter] = useState<LogFilter>(NO_FILTER);
  const [ticketFilter, setTicketFilter] = useState<TicketFilter>(NO_TICKET_FILTER); // kept across tab switches
  const [logHasMore, setLogHasMore] = useState(false);
  const [logLoading, setLogLoading] = useState(false);
  const logRef = useRef(log);
  logRef.current = log;
  const logFilterRef = useRef(logFilter);
  logFilterRef.current = logFilter;
  const [selected, setSelected] = useState<string | null>(null);
  const [splitPct, setSplitPct] = useSplit();
  // Who is signed in. The demo picks a fictional person; production uses the company's SSO.
  const [me, setMe] = useState<Person | null>(() => (origin === 'api' ? (initialSession?.me ?? null) : rememberedPerson()));
  const [session, setSession] = useState<SessionInfo | null>(initialSession ?? null); // API mode: the signed-in account
  // The admin first picks someone to act as.
  const [accountView, setAccountView] = useState<AccountView | null>(initialSession?.isAdmin && !initialSession.me ? 'act' : null);
  const { secondsLeft, stay } = useIdleSignOut({
    minutes: idleMinutes,
    enabled: origin !== 'api' || !!initialSession?.account,
    keepalive: origin === 'api' ? server.keepalive : undefined,
    onIdle: () => {
      if (origin === 'api') server.signOut().catch(() => {});
      onSignedOut('idle');
    },
  });
  const meLabel = me ? labelOf(me) : undefined;
  const mainRef = useRef<HTMLElement>(null);
  const [lastScan, setLastScan] = useState(now());
  const [countdown, setCountdown] = useState(SCAN_SECONDS);

  // The watcher runs on a timer and reads the latest state through refs.
  const sourcesRef = useRef(sources);
  const ticketsRef = useRef(tickets);
  const snapshotRef = useRef<Source[]>(initial.sources);
  const pendingRef = useRef<{ actionId: string; sourceId: string; at: number }[]>([]);
  const countdownRef = useRef(SCAN_SECONDS);
  sourcesRef.current = sources;
  ticketsRef.current = tickets;

  const [ideaList, setIdeaList] = useState<Idea[]>(IDEAS);
  const [claudeBudget, setClaudeBudget] = useState<ClaudeBudget | null>(null);
  // The server's effort model estimate per idea (API mode only; offline uses past projects' weeks).
  const [efforts, setEfforts] = useState<Record<string, ServerEffort | undefined>>({});
  const [effortModel, setEffortModel] = useState<ServerModel | undefined>();
  const idea = ideaList.find((i) => i.id === ideaId) ?? null;
  const decision = ideaId ? decisions[ideaId] : undefined;

  const shownTickets = useMemo(() => {
    if (!idea || decision === 'go' || decision === 'pass') return tickets;
    return [...tickets, ...idea.tickets.map((t) => ({ ...t, status: 'draft' as const }))];
  }, [tickets, idea, decision]);

  const activeAlerts = alerts.filter((a) => a.status === 'open' || a.status === 'held');
  const hits = useMemo(() => {
    const m = new Map<string, Hit>();
    for (const a of activeAlerts) for (const id of a.downstream) if (!m.has(id)) m.set(id, 'downstream');
    for (const a of activeAlerts) for (const id of a.direct) m.set(id, 'direct');
    return m;
  }, [activeAlerts]);
  const changedSources = useMemo(() => new Set(activeAlerts.map((a) => a.change.sourceId)), [activeAlerts]);
  // Level 1: changed, but no open ticket reads what changed. Marked on the map, not red.
  const loggedSources = useMemo(() => new Set(alerts.filter((a) => a.status === 'logged').map((a) => a.change.sourceId)), [alerts]);
  // Notes on the map: open changes, and Level 1 changes from the last day (newest first, at most 4).
  const mapChanges = useMemo(
    (): MapChange[] =>
      alerts
        .filter((a) => a.status === 'open' || a.status === 'held' || (a.status === 'logged' && Date.now() - a.detectedMs < 24 * 3600_000))
        .sort((a, b) => b.detectedMs - a.detectedMs)
        .filter((a, i, all) => all.findIndex((b) => b.change.sourceId === a.change.sourceId) === i) // one note per table
        .slice(0, 4)
        .map((a) => ({ alertId: a.id, level: a.level, status: a.status, change: a.change, direct: a.direct, downstream: a.downstream, detectedAt: a.detectedAt })),
    [alerts],
  );
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [theme, setTheme] = useTheme();
  const [pendingForAdmin, setPendingForAdmin] = useState(0);
  const [shownAlertId, setShownAlertId] = useState<number | null>(null);
  const shownAlert = alerts.find((a) => a.id === shownAlertId) ?? null;

  // What the map singles out: an alert someone asked to see, else the picked idea.
  const radarFocus = useMemo((): RadarFocus | null => {
    if (shownAlert) {
      const source = sources.find((s) => s.id === shownAlert.change.sourceId);
      const reads = shownAlert.direct.length;
      return {
        ids: new Set([shownAlert.change.sourceId, ...shownAlert.direct, ...shownAlert.downstream]),
        title: shownAlert.change.summary,
        note: reads
          ? `: ${source?.name ?? 'the table'}, the ${reads === 1 ? 'ticket that reads' : `${reads} tickets that read`} it${shownAlert.downstream.length ? ' and what comes after them' : ''}.`
          : `: no open ticket reads it, so nothing else is affected.`,
      };
    }
    // A picked ticket: its whole chain, every ticket before and after it, and what they read.
    const picked = selected ? shownTickets.find((t) => t.id === selected) : undefined;
    if (picked) {
      const chain = chainOf(picked.id, shownTickets);
      const ids = new Set<string>(['console', ...chain]);
      for (const t of shownTickets) if (chain.has(t.id)) for (const u of t.uses) ids.add(u.source);
      return {
        ids,
        title: `${picked.id} ${picked.short}`,
        note: `: its chain of ${chain.size} ticket${chain.size === 1 ? '' : 's'}, every one that comes before and after it, and the tables they read.`,
      };
    }
    if (!idea) return null;
    const project = idea.tickets[0]?.project ?? idea.title;
    const ids = new Set<string>(['console']);
    for (const t of shownTickets)
      if (t.project === project) {
        ids.add(t.id);
        for (const u of t.uses) ids.add(u.source);
      }
    return {
      ids,
      title: idea.title,
      note: decision !== 'go' ? ': its draft tickets (dashed) and the tables they read.' : ': its tickets and the tables they read.',
    };
  }, [shownAlert, sources, selected, idea, shownTickets, decision]);

  function addLog(...entries: Omit<LogEntry, 'id' | 'time' | 'at'>[]) {
    const time = now();
    const at = new Date().toISOString();
    const stamped = entries.map((e) => ({ ...e, id: ++seq, at, time })).reverse();
    setLog((prev) => [...stamped, ...prev].slice(0, MAX_LOG_ENTRIES)); // keep the page light
  }

  // ---- The watcher -------------------------------------------------------
  // With the API, the backend owns the watcher (src/api.ts `server`): this page asks it to
  // scan every few seconds while open, and a schedule scans when nobody is looking. With the
  // offline sample, the same logic (src/watcher.ts) runs here in the browser.
  const serverMode = origin === 'api';

  // Settings: the admin sees how many username or password requests wait for them.
  function refreshAccount() {
    if (!serverMode) return;
    server
      .session()
      .then((s) => s.account && setSession(s))
      .catch(() => {});
    if (session?.isAdmin)
      server
        .accountSettings()
        .then((a) => setPendingForAdmin(a.pendingForAdmin ?? 0))
        .catch(() => {});
  }
  useEffect(() => {
    if (serverMode && session?.isAdmin) refreshAccount();
  }, [serverMode, session?.isAdmin]); // eslint-disable-line react-hooks/exhaustive-deps
  const [serverReadOnly, setServerReadOnly] = useState(false);

  function announce(created: Alert[]) {
    for (const a of serverMode ? [] : created) {
      addLog({ actor: 'system', text: `Scan found a change nobody announced: ${a.change.summary}.` });
      if (a.level === 1) {
        addLog({ actor: 'agent', text: a.direct.length ? 'Level 1: logged only.' : 'Level 1: no ticket reads it. Logged only.' });
      } else {
        addLog(
          {
            actor: 'agent',
            text: `Level ${a.level}: ${a.direct.join(', ')} read it directly${a.downstream.length ? `; ${a.downstream.join(', ')} come after them` : ''}.`,
          },
          a.level === 3
            ? { actor: 'system', via: 'slack', text: 'Sent an approval request to the ticket owners.' }
            : { actor: 'system', via: 'slack', text: 'Posted a heads-up to Slack.' },
        );
      }
    }
    setAlerts((prev) => [...[...created].reverse(), ...prev]);
    if (created.some((a) => a.level > 1)) setTab('alerts');
  }

  // With the API the activity log lives on the server (append-only `events`); the page shows it.
  // Only a page at a time is fetched, through the current filter, and the page holds at most
  // MAX_LOG_ENTRIES, so a long log never weighs on the browser.
  function logQuery(f: LogFilter) {
    return { q: f.q.trim(), actor: f.actor, ...timeWindow(f), limit: LOG_PAGE };
  }

  function loadLog(f: LogFilter) {
    if (!serverMode) return;
    setLogLoading(true);
    server
      .events(logQuery(f))
      .then((list) => {
        if (logFilterRef.current !== f) return; // a newer filter took over
        setLog(list.map(eventToLog));
        setLogHasMore(list.length === LOG_PAGE);
      })
      .catch((err) => serverFailed('Loading the log', err))
      .finally(() => setLogLoading(false));
  }

  function filterLog(f: LogFilter) {
    setLogFilter(f);
    logFilterRef.current = f;
    loadLog(f);
  }

  function loadOlderLog() {
    const oldest = logRef.current[logRef.current.length - 1]?.serverId;
    if (!serverMode || oldest === undefined) return;
    const f = logFilterRef.current;
    setLogLoading(true);
    server
      .events({ ...logQuery(f), before: oldest })
      .then((list) => {
        if (logFilterRef.current !== f) return;
        setLog((prev) => [...prev, ...list.map(eventToLog)].slice(0, MAX_LOG_ENTRIES));
        setLogHasMore(list.length === LOG_PAGE);
      })
      .catch((err) => serverFailed('Loading older entries', err))
      .finally(() => setLogLoading(false));
  }

  // After an action: fetch only what is newer than what the page has.
  function refreshLog() {
    if (!serverMode) return;
    const f = logFilterRef.current;
    const newest = logRef.current[0]?.serverId;
    if (newest === undefined) return loadLog(f);
    server
      .events({ ...logQuery(f), after: newest })
      .then((list) => {
        if (logFilterRef.current !== f || !list.length) return;
        setLog((prev) => [...list.map(eventToLog), ...prev].slice(0, MAX_LOG_ENTRIES));
      })
      .catch(() => {});
  }

  function serverFailed(what: string, err: unknown) {
    if (err instanceof ApiError && err.status === 401) {
      onSignedOut('expired'); // the session ended on the server: sign in again
      return;
    }
    if (err instanceof ApiError && err.status === 403 && !err.message.includes('DEMO_WRITES')) {
      addLog({ actor: 'system', text: `${what} not allowed: ${err.message}` });
      return;
    }
    if (err instanceof ApiError && err.status === 403) {
      setServerReadOnly(true);
      addLog({ actor: 'system', text: 'This server has demo changes turned off. The watcher still runs on its schedule.' });
      return;
    }
    addLog({ actor: 'system', text: `${what} failed: ${err instanceof Error ? err.message : String(err)}` });
  }

  // ---- Staying in sync with the server -----------------------------------
  // The page doesn't poll the watcher. The server scans as soon as a change is made and
  // pushes "what changed" over a WebSocket (/live, see backend/app/live.py); the page then
  // fetches only that. Without /live (locally, or EnableLive off) it checks once a minute,
  // and only while the tab is visible.
  const [live, setLive] = useState<'live' | 'polling'>('polling');
  const liveRef = useRef(live);
  liveRef.current = live;

  function syncFromServer(what: string[]) {
    const all = what.includes('all');
    const has = (k: string) => all || what.includes(k);
    setLastScan(now());
    if (has('alerts'))
      server
        .alerts()
        .then((stored) => {
          const known = new Set(alertsRef.current.map((a) => a.id));
          const fresh = stored.filter((a) => !known.has(a.id));
          setAlerts(stored.map(fromServer));
          const notes: Record<string, string> = {};
          for (const a of stored) if (a.status === 'approved') for (const id of a.direct) notes[id] ??= a.fix;
          setFixNotes(notes);
          if (loadedRef.current && fresh.some((a) => a.level > 1)) setTab('alerts');
        })
        .catch(() => {});
    if (has('sources') || has('tickets'))
      server
        .radar()
        .then((r) => {
          setSources(r.sources);
          setTickets(r.tickets);
        })
        .catch(() => {});
    if (has('sim')) server.upstreamActions().then((list) => setApplied(appliedFromServer(list)), () => {});
    if (has('ideas'))
      server
        .ideas()
        .then((stored) => {
          setIdeaList(stored.map(toIdea));
          setConfirmed(Object.fromEntries(stored.map((i) => [i.id, i.assumptions.map((a) => a.confirmed)])));
          setDecisions(Object.fromEntries(stored.flatMap((i) => (i.decision ? [[i.id, i.decision]] : []))));
        })
        .catch(() => {});
    if (has('log')) refreshLog();
  }
  const syncRef = useRef(syncFromServer);
  syncRef.current = syncFromServer;

  useEffect(() => {
    if (!serverMode) return;
    let socket: WebSocket | null = null;
    let retry = 2000;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    const connect = () => {
      if (stopped || document.visibilityState !== 'visible') return;
      socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/live`);
      socket.onopen = () => {
        retry = 2000;
        setLive('live');
      };
      socket.onmessage = (e) => {
        try {
          const msg = JSON.parse(e.data) as { type: string; what: string[] };
          if (msg.type === 'changed') syncRef.current(msg.what);
        } catch {
          // not ours: ignore
        }
      };
      socket.onclose = () => {
        setLive('polling');
        socket = null;
        // API Gateway closes idle sockets after 10 minutes: reconnect, backing off up to a minute.
        timer = setTimeout(connect, retry);
        retry = Math.min(retry * 2, 60000);
      };
    };
    const onVisible = () => {
      if (document.visibilityState !== 'visible') return;
      syncRef.current(['alerts', 'sources', 'sim', 'log']); // catch up on what happened while hidden
      if (!socket) connect();
    };
    // Fallback: once a minute while visible and not connected.
    const poll = setInterval(() => {
      if (document.visibilityState === 'visible' && liveRef.current !== 'live') syncRef.current(['alerts', 'sources', 'sim', 'log']);
    }, 60000);
    connect();
    document.addEventListener('visibilitychange', onVisible);
    return () => {
      stopped = true;
      clearTimeout(timer);
      clearInterval(poll);
      document.removeEventListener('visibilitychange', onVisible);
      socket?.close();
    };
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Coming back to the page: alerts and simulated changes are stored on the server.
  useEffect(() => {
    if (!serverMode) return;
    Promise.all([server.alerts(), server.upstreamActions(), server.ideas(), server.events()])
      .then(([stored, actions, storedIdeas, log]) => {
        setAlerts(stored.map(fromServer));
        loadedRef.current = true;
        setApplied(appliedFromServer(actions));
        setIdeaList(storedIdeas.map(toIdea));
        setEfforts(Object.fromEntries(storedIdeas.map((i) => [i.id, i.evaluation?.effort])));
        setConfirmed(Object.fromEntries(storedIdeas.map((i) => [i.id, i.assumptions.map((a) => a.confirmed)])));
        setDecisions(Object.fromEntries(storedIdeas.flatMap((i) => (i.decision ? [[i.id, i.decision]] : []))));
        setLog(log.map(eventToLog));
        setLogHasMore(log.length === LOG_PAGE);
        const notes: Record<string, string> = {};
        for (const a of stored) if (a.status === 'approved') for (const id of a.direct) notes[id] ??= a.fix;
        setFixNotes(notes);
      })
      .catch((err) => serverFailed('Loading alerts', err));
    server.claudeBudget().then(setClaudeBudget, () => setClaudeBudget(null));
    server.models().then((list) => setEffortModel(list.find((m) => m.name === 'effort' && m.promoted)), () => {});
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function scan() {
    if (serverMode) return; // the server scans on change and pushes; see syncFromServer
    setLastScan(now());
    const prev = snapshotRef.current;
    const next = sourcesRef.current;
    if (prev === next) return;
    snapshotRef.current = next;
    const changes = diffSources(prev, next);
    if (changes.length === 0) return;

    const created: Alert[] = [];
    const appliedUpdates: Record<string, number> = {};
    for (const change of changes) {
      const source = next.find((s) => s.id === change.sourceId)!;
      const impact = analyzeImpact(change, ticketsRef.current, source);
      const pending = pendingRef.current.filter((p) => p.sourceId === change.sourceId);
      const latency = pending.length ? Math.round((Date.now() - Math.min(...pending.map((p) => p.at))) / 1000) : null;
      const alert: Alert = {
        id: ++seq,
        change,
        ...impact,
        status: impact.level === 1 ? 'logged' : 'open',
        detectedAt: now(),
        detectedMs: Date.now(),
        latencySec: latency,
        requests: [],
        runs: [],
      };
      created.push(alert);
      for (const p of pending) appliedUpdates[p.actionId] = alert.id;
    }
    pendingRef.current = pendingRef.current.filter((p) => !changes.some((c) => c.sourceId === p.sourceId));
    setApplied((prevApplied) => {
      const copy = { ...prevApplied };
      for (const [actionId, alertId] of Object.entries(appliedUpdates)) copy[actionId] = { ...copy[actionId], alertId };
      return copy;
    });
    announce(created);
  }

  const scanRef = useRef(scan);
  scanRef.current = scan;
  useEffect(() => {
    const timer = setInterval(() => {
      countdownRef.current -= 1;
      if (countdownRef.current <= 0) {
        countdownRef.current = SCAN_SECONDS;
        scanRef.current();
      }
      setCountdown(countdownRef.current);
    }, 1000);
    return () => clearInterval(timer);
  }, []);

  // ---- Signing in (demo) -------------------------------------------------
  function applySession(s: SessionInfo) {
    setSession(s);
    setMe(s.me ?? null);
  }

  /** After signing in: an employee is done; the admin goes on to pick someone to act as. */
  function signedIn(s: SessionInfo) {
    applySession(s);
    setAccountView(s.isAdmin && !s.me ? 'act' : null);
    refreshLog();
  }

  function signOut() {
    server
      .signOut()
      .catch(() => {})
      .finally(() => onSignedOut('signed-out'));
  }

  /** The admin acts as someone (or stops). Also used by the "act as …" shortcuts. */
  function actAs(p: Person | null) {
    server
      .actAs(p?.id ?? null)
      .then((s) => {
        applySession(s);
        setAccountView(null);
        refreshLog();
      })
      .catch((err) => serverFailed('Acting as', err));
  }

  /** Offline sample: no passwords to check, so pick a person. */
  function pickOffline(p: Person | null) {
    setAccountView(null);
    if (!p) return onSignedOut('signed-out');
    setMe(p);
    rememberPerson(p);
  }

  // "Sign in as … / act as …" shortcuts on disabled buttons: only the admin (or the offline
  // sample) can switch people; everyone else signs in as themselves.
  const switchTo = !serverMode ? pickOffline : session?.isAdmin ? actAs : undefined;

  /** Offline the page is the only guard, so its handlers check the same rules as the buttons. */
  function allowed(permit: Permit, what: string): boolean {
    if (!permit.ok) addLog({ actor: 'system', text: `${what} not allowed: ${permit.why}` });
    return permit.ok;
  }

  // ---- Simulated team changes (demo) -------------------------------------
  function makeUpstreamChange(actionId: string) {
    const action = UPSTREAM_ACTIONS.find((a) => a.id === actionId)!;
    const said = `${action.team}: ${action.label}. (Simulated: the teams that read it are not told.)`;
    if (!serverMode && !allowed(ownerOnly(me, action.team, 'change its tables'), 'Change')) return;
    if (serverMode) {
      server
        .makeUpstreamChange(actionId)
        .then((list) => {
          setApplied(appliedFromServer(list));
          // The server already scanned. With /live connected the push brings the rest.
          if (liveRef.current !== 'live') syncFromServer(['alerts', 'sources', 'log']);
        })
        .catch((err) => serverFailed('Upstream change', err));
      return;
    }
    const next = applyUpstream(action.op, sourcesRef.current);
    const changedId = next.find((s, i) => s !== sourcesRef.current[i])?.id;
    sourcesRef.current = next;
    setSources(next);
    if (changedId) pendingRef.current.push({ actionId, sourceId: changedId, at: Date.now() });
    setApplied((a) => ({ ...a, [actionId]: { at: now() } }));
    addLog({ actor: 'upstream', person: meLabel, text: said });
  }

  // ---- Ideas and decisions ----------------------------------------------
  // The card evaluates on the page with the server's effort estimate; the server stores its own copy.
  function evaluateOnServer(id: string) {
    return server
      .evaluateIdea(id)
      .then((ev) => {
        setEfforts((all) => ({ ...all, [id]: ev.effort }));
        refreshLog();
      })
      .catch((err) => serverFailed('Evaluation', err));
  }

  function chooseIdea(id: string) {
    setIdeaId(id);
    setIdeaExpanded(false);
    setShownAlertId(null); // the map follows the idea now
    setSelected(null);
    setTab('console');
    if (decisions[id]) return;
    if (serverMode) {
      // The card evaluates on the page; the server stores its own copy of the evaluation.
      evaluateOnServer(id);
      return;
    }
    const next = ideaList.find((i) => i.id === id)!;
    const ev = evaluateIdea(next, initial.history, sources, confirmed[id] ?? []);
    addLog(
      { actor: 'you', via: 'radar', person: meLabel, text: `Submitted idea: ${next.title}` },
      {
        actor: 'agent',
        text: `Compared with ${initial.history.length} past projects (${ev.similar.length} similar). Drafted ${next.tickets.length} tickets from Idea to Prod. Recommendation: ${REC_WORD[ev.recommendation]}.`,
      },
    );
  }

  function submitIdea(form: { title: string; pitch: string; tags: string[] }): Promise<void> {
    return server.submitIdea(form).then((created) => {
      setIdeaList((all) => [...all, toIdea(created)]);
      setConfirmed((all) => ({ ...all, [created.id]: [] }));
      chooseIdea(created.id);
    });
  }

  /** Claude drafts the build tickets; the server validates them against the catalog first. */
  function draftWithClaude(): Promise<void> {
    if (!idea) return Promise.resolve();
    const id = idea.id;
    return server
      .draft(id)
      .then((drafted) => {
        setIdeaList((all) => all.map((i) => (i.id === id ? toIdea(drafted) : i)));
        return evaluateOnServer(id); // new tickets, new effort estimate
      })
      .finally(() => {
        refreshLog();
        server.claudeBudget().then(setClaudeBudget, () => {});
      });
  }

  function toggleAssumption(index: number) {
    if (!idea) return;
    if (!serverMode && !allowed(productOnly(me, 'confirm assumptions'), 'Confirming')) return;
    const next = [...(confirmed[idea.id] ?? [])];
    next[index] = !next[index];
    setConfirmed({ ...confirmed, [idea.id]: next });
    const a = idea.assumptions[index];
    if (serverMode) {
      const before = confirmed[idea.id] ?? [];
      server
        .setAssumption(idea.id, index, !!next[index])
        .then(refreshLog)
        .catch((err) => {
          setConfirmed((all) => ({ ...all, [idea.id]: before }));
          serverFailed('Saving the assumption', err);
        });
      return;
    }
    addLog({ actor: 'you', via: 'radar', person: meLabel, text: `${next[index] ? 'Marked confirmed' : 'Reopened'} (${a.owner}): ${a.text}` });
  }

  function decide(d: Decision, rec: Recommendation) {
    if (!idea) return;
    if (!serverMode && !allowed(productOnly(me, 'decide on ideas'), 'Decision')) return;
    if (serverMode) {
      server
        .decide(idea.id, d)
        .then((res) => {
          setDecisions((all) => ({ ...all, [idea.id]: d }));
          refreshLog();
          // Go published the drafts as real tickets: reload them from the server.
          if (res.published.length) return server.radar().then((r) => setTickets(r.tickets));
        })
        .catch((err) => serverFailed('Decision', err));
      return;
    }
    setDecisions({ ...decisions, [idea.id]: d });
    const against = rec !== d && rec !== 'insufficient' ? ` (recommendation was ${REC_WORD[rec]})` : '';
    addLog({ actor: 'you', via: 'radar', person: meLabel, text: `Decision on "${idea.title}": ${DECISION_WORD[d]}${against}` });
    if (d === 'go') {
      setTickets((prev) => [...prev, ...idea.tickets.map((t) => ({ ...t, status: t.area === 'Idea' ? ('done' as const) : ('todo' as const) }))]);
      addLog({ actor: 'agent', text: `Published ${idea.tickets.length} tickets with implementation suggestions. No code was changed.` });
    } else if (d === 'validate') {
      const owners = [...new Set(idea.assumptions.map((a) => a.owner))].join(' and ');
      addLog({ actor: 'agent', text: `Asked ${owners} to confirm ${idea.assumptions.length} assumption(s). Tickets stay as drafts.` });
    } else {
      addLog({ actor: 'system', text: 'Idea archived with its evaluation, so it can be compared against future ideas.' });
    }
  }

  // ---- Alerts -------------------------------------------------------------
  function resolveAlert(alertId: number, action: 'approve' | 'hold', via: 'radar' | 'slack') {
    const alert = alerts.find((a) => a.id === alertId);
    if (!alert) return;
    const affected = affectedTeams([...alert.direct, ...alert.downstream], tickets);
    if (!serverMode && !allowed(affectedOnly(me, affected, 'approve or hold this fix'), action === 'approve' ? 'Approve' : 'Hold')) return;
    if (serverMode) {
      // The in-page Slack card is a preview; on the server this is recorded as the radar.
      server
        .resolve(alertId, action)
        .then((stored) => {
          setAlerts((all) => all.map((a) => (a.id === alertId ? fromServer(stored) : a)));
          afterResolve(alert, action, 'radar');
          refreshLog();
        })
        .catch((err) => serverFailed(action === 'approve' ? 'Approve' : 'Hold', err));
      return;
    }
    setAlerts((all) =>
      all.map((a) => (a.id === alertId ? { ...a, status: action === 'approve' ? 'approved' : 'held', resolvedBy: meLabel } : a)),
    );
    afterResolve(alert, action, via);
  }

  function afterResolve(alert: Alert, action: 'approve' | 'hold', via: 'radar' | 'slack') {
    if (action === 'hold') {
      if (!serverMode) addLog({ actor: 'you', via, person: meLabel, text: `Held: ${alert.change.summary}. Stays open; reminder in 24 hours. Nothing is approved by default.` });
      return;
    }
    setFixNotes((notes) => {
      const copy = { ...notes };
      for (const id of alert.direct) copy[id] = alert.fix;
      return copy;
    });
    if (!serverMode)
      addLog(
      { actor: 'you', via, person: meLabel, text: `Approved the fix for ${alert.direct.join(', ')}.` },
      { actor: 'agent', text: `Updated the suggestions on ${alert.direct.join(', ')}. No code was changed.` },
    );
  }

  // ---- Asking the owner, proposing a fix ---------------------------------
  function ownerOf(alert: Alert) {
    return sources.find((s) => s.id === alert.change.sourceId)?.owner ?? '';
  }

  function askOwner(alertId: number, kind: AlertRequest['kind'], text: string): Promise<void> {
    const alert = alerts.find((a) => a.id === alertId)!;
    const owner = ownerOf(alert);
    if (serverMode)
      return server.ask(alertId, kind, text).then((stored) => {
        setAlerts((all) => all.map((a) => (a.id === alertId ? fromServer(stored) : a)));
        refreshLog();
      });
    const permit = kind === 'question' ? notOwner(me, owner) : affectedOnly(me, affectedTeams([...alert.direct, ...alert.downstream], tickets), 'propose a fix');
    if (!permit.ok) return Promise.reject(new Error(permit.why));
    const request: AlertRequest = {
      id: alert.requests.length + 1,
      kind,
      text: text.trim(),
      by: meLabel!,
      team: me!.team,
      at: new Date().toISOString(),
      status: 'open',
    };
    setAlerts((all) => all.map((a) => (a.id === alertId ? { ...a, requests: [...a.requests, request] } : a)));
    addLog(
      { actor: 'you', via: 'radar', person: meLabel, text: `${kind === 'question' ? 'Asked' : 'Proposed a fix to'} the ${owner} about ${alert.change.summary}: “${request.text}”` },
      { actor: 'system', via: 'slack', text: `Sent to the ${owner}’s Slack channel.` },
    );
    return Promise.resolve();
  }

  function replyToRequest(alertId: number, requestId: number, decision: 'answer' | 'approve' | 'reject', text: string): Promise<void> {
    const alert = alerts.find((a) => a.id === alertId)!;
    if (serverMode)
      return server.reply(alertId, requestId, decision, text).then((stored) => {
        const updated = fromServer(stored);
        setAlerts((all) => all.map((a) => (a.id === alertId ? updated : a)));
        if (decision === 'approve') afterResolve(updated, 'approve', 'radar');
        refreshLog();
      });
    const permit = ownerOnly(me, ownerOf(alert), 'answer requests about this table');
    if (!permit.ok) return Promise.reject(new Error(permit.why));
    const request = alert.requests.find((r) => r.id === requestId)!;
    const status = decision === 'answer' ? 'answered' : decision === 'approve' ? 'approved' : 'rejected';
    const replied: AlertRequest = { ...request, status, reply: { by: meLabel!, text: text.trim(), at: new Date().toISOString() } };
    const next: Alert = {
      ...alert,
      requests: alert.requests.map((r) => (r.id === requestId ? replied : r)),
      ...(decision === 'approve' ? { status: 'approved' as const, fix: request.text, resolvedBy: meLabel } : {}),
    };
    setAlerts((all) => all.map((a) => (a.id === alertId ? next : a)));
    const verb = decision === 'answer' ? 'Answered' : decision === 'approve' ? 'Approved' : 'Rejected';
    addLog({
      actor: 'you',
      via: 'radar',
      person: meLabel,
      text: `${verb} ${request.by}’s ${request.kind === 'question' ? 'question' : 'proposed fix'}${text.trim() ? `: “${text.trim()}”` : '.'}`,
    });
    if (decision === 'approve') {
      setFixNotes((notes) => ({ ...notes, ...Object.fromEntries(alert.direct.map((id) => [id, request.text])) }));
      addLog({ actor: 'agent', text: `Updated the suggestions on ${alert.direct.join(', ')} with the approved fix. No code was changed.` });
    }
    return Promise.resolve();
  }

  // ---- The agent applies a fix, step by step -----------------------------
  function runAction(job: () => Promise<ServerAlert>): Promise<void> {
    return job().then((stored) => {
      setAlerts((all) => all.map((a) => (a.id === stored.id ? fromServer(stored) : a)));
      syncFromServer(['tickets', 'log']); // steps may change tickets' reads and suggestions
    });
  }

  function reset() {
    if (serverMode) {
      server
        .reset()
        .then(() => window.location.reload())
        .catch((err) => serverFailed('Reset', err));
      return;
    }
    setTab('console');
    setIdeaId(null);
    setShownAlertId(null);
    setConfirmed({});
    setDecisions({});
    setTickets(initial.tickets);
    setSources(initial.sources);
    sourcesRef.current = initial.sources;
    snapshotRef.current = initial.sources;
    pendingRef.current = [];
    setAlerts([]);
    setFixNotes({});
    setApplied({});
    setSelected(null);
    setLog(initialLog(initial.sources.length, origin));
  }

  function select(id: string) {
    setSelected(id);
    setShownAlertId(null); // the map follows the picked ticket's chain now
    setTab(id === 'console' ? 'console' : 'details');
  }

  const openCount = alerts.filter((a) => a.status === 'open').length;

  return (
    <div className="app">
      <header>
        <div>
          <h1>Ticket Radar</h1>
          <span className="badge">Sample data — all fictional</span>
          <span
            className={`origin origin-${origin}`}
            title={origin === 'api' ? 'Loaded from GET /api/radar' : 'The API is not reachable, so the bundled sample is shown'}
          >
            {origin === 'api' ? 'API' : 'Offline sample'}
          </span>
          <span className="version" title={`Commit ${__APP_COMMIT__}`}>
            v{__APP_VERSION__}
          </span>
        </div>
        <div className="header-actions">
          <span
            className="watcher"
            title={
              serverMode
                ? live === 'live'
                  ? 'The server scans as soon as a table changes and pushes the result to this page (no polling)'
                  : 'The server scans as soon as a table changes; this page checks for news once a minute while visible'
                : 'The watcher (in this browser) compares every table with its last snapshot'
            }
          >
            <i className={serverMode ? (live === 'live' ? 'on' : '') : countdown === SCAN_SECONDS ? 'blink' : ''} />
            {serverMode
              ? live === 'live'
                ? `Server watcher · live · updated ${lastScan}`
                : `Server watcher · checks every minute · updated ${lastScan}`
              : `Watcher · last scan ${lastScan} · next in ${countdown}s`}
          </span>
          <button onClick={() => setTab('simulate')} disabled={serverReadOnly} title="Demo: play one of the teams and change a table or service it owns">
            Simulate a team’s change
          </button>
          <button className="ghost" onClick={reset}>
            Reset demo
          </button>
          <button
            className={`signed-in ${me || session?.account ? '' : 'primary'}`}
            onClick={() => setAccountView(serverMode && session?.account ? 'account' : 'signin')}
            title={session?.isAdmin ? 'Admin: act as someone, or sign out' : me ? 'Your account' : 'Sign in'}
          >
            {session?.isAdmin && <span className="admin-badge">Admin</span>}
            {me ? (
              <>
                {session?.isAdmin && 'as '}
                <b>{me.name}</b> · {me.teamName}
              </>
            ) : session?.isAdmin ? (
              'pick someone'
            ) : (
              'Sign in'
            )}
          </button>
          <button
            className="settings-button"
            onClick={() => {
              setSettingsOpen(true);
              refreshAccount();
            }}
            title="Settings: page colours, your username and password"
          >
            <span aria-hidden>⚙</span> Settings
            {session?.isAdmin && pendingForAdmin > 0 && (
              <span className="count-badge" title={`${pendingForAdmin} request${pendingForAdmin === 1 ? '' : 's'} to approve`}>
                {pendingForAdmin}
              </span>
            )}
          </button>
        </div>
      </header>
      {settingsOpen && (
        <SettingsDialog
          serverMode={serverMode && !!session?.account}
          isAdmin={!!session?.isAdmin}
          theme={theme}
          onTheme={setTheme}
          onAccountChanged={refreshAccount}
          onClose={() => {
            setSettingsOpen(false);
            refreshAccount();
          }}
        />
      )}
      {secondsLeft !== null && (
        <div className="idle-warning" role="alert">
          <span>
            No activity for a while: signing out in <b>{secondsLeft}s</b>.
          </span>
          <button className="primary" onClick={stay}>
            Stay signed in
          </button>
        </div>
      )}
      {accountView && (
        <AccountDialog
          view={accountView}
          serverMode={serverMode}
          session={session}
          me={me}
          onSession={signedIn}
          onActAs={actAs}
          onSignOut={signOut}
          onPickOffline={pickOffline}
          onView={setAccountView}
          onOpenSettings={() => {
            setAccountView(null);
            setSettingsOpen(true);
          }}
          onClose={() => setAccountView(null)}
        />
      )}

      <main ref={mainRef} style={{ '--split': `${splitPct}%` } as CSSProperties}>
        <section className="radar-panel">
          <Radar
            tickets={shownTickets}
            sources={sources}
            changedSources={changedSources}
            loggedSources={loggedSources}
            hits={hits}
            selectedId={selected}
            onSelect={select}
            focus={radarFocus}
            changes={mapChanges}
            onOpenChange={(id) => {
              setShownAlertId(id);
              setTab('alerts');
            }}
            onClearFocus={() => {
              if (shownAlert) return setShownAlertId(null); // back to the ticket or idea, if one is picked
              if (selected && selected !== 'console') return setSelected(null);
              setIdeaId(null);
              setIdeaExpanded(false);
            }}
          />
          <div className="legend">
            <span className="legend-group">Ticket priority:</span>
            {(['major', 'medium', 'low'] as const).map((p) => (
              <span key={p}>
                <i style={{ background: PRIORITY_COLOR[p] }} /> {p}
              </span>
            ))}
            <span>
              <i className="legend-draft" /> draft (not approved)
            </span>
            <span>
              <i className="legend-source" /> table or service
            </span>
            <span>
              <i className="legend-alert" /> changed table and its readers
            </span>
            <span>
              <i className="legend-warn" /> may be affected next
            </span>
            <span>
              <i className="legend-logged" /> changed, nothing reads it
            </span>
            <span>→ points to the ticket that waits</span>
          </div>
        </section>

        <ResizeHandle containerRef={mainRef} pct={splitPct} onChange={setSplitPct} />

        <section className="side">
          <nav className="tabs">
            {(
              [
                ['console', 'Console'],
                ['tickets', 'Tickets'],
                ['alerts', `Alerts${openCount ? ` (${openCount})` : ''}`],
                ['details', 'Details'],
                ['log', 'Activity log'],
                ['simulate', 'Simulate'],
              ] as [Tab, string][]
            ).map(([id, label]) => (
              <button key={id} className={`${tab === id ? 'active' : ''} ${id === 'simulate' ? 'tab-demo' : ''}`} onClick={() => setTab(id)}>
                {label}
                {id === 'simulate' && <span className="demo-badge">demo</span>}
              </button>
            ))}
          </nav>

          {tab === 'console' && (
            <div>
              <p className="muted">
                Ideas waiting for a decision. Pick one to see its predicted revenue, how long it would take and its risks below, then decide.
                Its tickets light up on the map. ⤢ opens it in a larger window.
              </p>
              <div className="ideas">
                {ideaList.map((i) => (
                  <button key={i.id} className={`idea ${ideaId === i.id ? 'active' : ''}`} onClick={() => chooseIdea(i.id)}>
                    <span className="idea-text">
                      <strong>{i.title}</strong>
                      <span>{decisions[i.id] ? `Decided: ${DECISION_WORD[decisions[i.id]]}` : 'No decision yet'}</span>
                    </span>
                    <span className="idea-open" aria-hidden>
                      View ›
                    </span>
                  </button>
                ))}
              </div>
              {serverMode && !serverReadOnly ? (
                <NewIdeaForm
                  onSubmit={submitIdea}
                  knownTags={[...new Set(initial.history.flatMap((h) => h.tags))].sort()}
                  permit={productOnly(me, 'submit ideas')}
                />
              ) : (
                <p className="fineprint">Submitting your own idea needs the backend (see the README).</p>
              )}
              {idea && (
                <DecisionCard
                  onExpand={() => setIdeaExpanded(true)}
                  idea={idea}
                  history={initial.history}
                  sources={sources}
                  confirmed={confirmed[idea.id] ?? []}
                  decision={decision}
                  onToggleAssumption={toggleAssumption}
                  onDecide={decide}
                  effort={serverMode ? efforts[idea.id] : undefined}
                  effortModel={effortModel}
                  claude={serverMode && !serverReadOnly && claudeBudget ? { budget: claudeBudget, onDraft: draftWithClaude } : undefined}
                  permit={productOnly(me, 'decide on ideas, confirm assumptions or draft tickets')}
                />
              )}
              {idea && ideaExpanded && (
                <Modal title={idea.title} onClose={() => setIdeaExpanded(false)}>
                  <DecisionCard
                  idea={idea}
                  history={initial.history}
                  sources={sources}
                  confirmed={confirmed[idea.id] ?? []}
                  decision={decision}
                  onToggleAssumption={toggleAssumption}
                  onDecide={decide}
                  effort={serverMode ? efforts[idea.id] : undefined}
                  effortModel={effortModel}
                  claude={serverMode && !serverReadOnly && claudeBudget ? { budget: claudeBudget, onDraft: draftWithClaude } : undefined}
                  permit={productOnly(me, 'decide on ideas, confirm assumptions or draft tickets')}
                />
                </Modal>
              )}
            </div>
          )}

          {tab === 'tickets' && (
            <TicketsView tickets={shownTickets} sources={sources} hits={hits} onSelect={select} filter={ticketFilter} onFilter={setTicketFilter} />
          )}

          {tab === 'simulate' && (
            <SimulateView
              sources={sources}
              applied={applied}
              alerts={alerts}
              onChange={makeUpstreamChange}
              onOpenAlerts={() => setTab('alerts')}
              me={me}
              onSignInAs={switchTo}
            />
          )}

          {tab === 'alerts' && (
            <AlertsView
              alerts={alerts}
              tickets={tickets}
              sources={sources}
              onResolve={resolveAlert}
              me={me}
              onSignInAs={switchTo}
              onAsk={askOwner}
              onReply={replyToRequest}
              onRun={serverMode ? runAction : undefined}
              shownId={shownAlertId}
              onShow={(id) => setShownAlertId((cur) => (cur === id ? null : id))}
            />
          )}

          {tab === 'details' && <DetailsView id={selected} tickets={shownTickets} sources={sources} hits={hits} fixNotes={fixNotes} onSelect={select} />}

          {tab === 'log' && (
            <ActivityLog
              entries={log}
              filter={logFilter}
              onFilter={serverMode ? filterLog : setLogFilter}
              serverFiltered={serverMode}
              hasMore={logHasMore}
              loading={logLoading}
              onLoadOlder={loadOlderLog}
            />
          )}
        </section>
      </main>
    </div>
  );
}

function hitLabel(hit: Hit | undefined) {
  if (hit === 'direct') return <span className="flag flag-direct">reads changed data</span>;
  if (hit === 'downstream') return <span className="flag flag-downstream">at risk</span>;
  return null;
}

export interface TicketFilter {
  q: string;
  priority: Ticket['priority'][];
  area: Ticket['area'][];
  status: Ticket['status'][];
}
const NO_TICKET_FILTER: TicketFilter = { q: '', priority: [], area: [], status: [] };

/** Toggle chips: nothing picked means "all". */
function Chips<T extends string>({ label, all, picked, word, onChange }: { label: string; all: readonly T[]; picked: T[]; word: (v: T) => string; onChange: (v: T[]) => void }) {
  return (
    <div className="chips" role="group" aria-label={label}>
      <span className="chip-label">{label}</span>
      {all.map((v) => {
        const on = picked.includes(v);
        return (
          <button key={v} className={`chip ${on ? 'on' : ''}`} aria-pressed={on} onClick={() => onChange(on ? picked.filter((p) => p !== v) : [...picked, v])}>
            {word(v)}
          </button>
        );
      })}
    </div>
  );
}

function TicketsView({
  tickets,
  sources,
  hits,
  onSelect,
  filter,
  onFilter,
}: {
  tickets: Ticket[];
  sources: Source[];
  hits: Map<string, Hit>;
  onSelect: (id: string) => void;
  filter: TicketFilter;
  onFilter: (f: TicketFilter) => void;
}) {
  const sourceName = (id: string) => sources.find((s) => s.id === id)?.name ?? id;
  const words = filter.q.toLowerCase().split(/\s+/).filter(Boolean);
  const shown = tickets.filter(
    (t) =>
      (!filter.priority.length || filter.priority.includes(t.priority)) &&
      (!filter.area.length || filter.area.includes(t.area)) &&
      (!filter.status.length || filter.status.includes(t.status)) &&
      words.every((w) => `${t.id} ${t.title} ${t.short} ${t.project}`.toLowerCase().includes(w)),
  );
  const projects = [...new Set(shown.map((t) => t.project))];
  const filtered = filter !== NO_TICKET_FILTER && (filter.q.trim() || filter.priority.length || filter.area.length || filter.status.length);
  const statuses = (['draft', 'todo', 'in_progress', 'done'] as const).filter((st) => tickets.some((t) => t.status === st));
  return (
    <div>
      <p className="muted">Every project runs Idea → build (DB, data platform, data pipeline, BE, FE) → STG → QA → Prod. “After” is what must finish first. Click a row to see it on the radar.</p>
      <div className="ticket-filters">
        <div className="filters">
          <input type="search" placeholder="Search tickets (id, title, project)" value={filter.q} onChange={(e) => onFilter({ ...filter, q: e.target.value })} aria-label="Search tickets" />
        </div>
        <Chips label="Priority" all={['major', 'medium', 'low'] as const} picked={filter.priority} word={(p) => p} onChange={(priority) => onFilter({ ...filter, priority })} />
        <Chips label="Type" all={AREA_ORDER} picked={filter.area} word={(a) => AREA_SHORT[a]} onChange={(area) => onFilter({ ...filter, area })} />
        <Chips label="Status" all={statuses} picked={filter.status} word={(st) => STATUS_WORD[st]} onChange={(status) => onFilter({ ...filter, status })} />
        <p className="log-summary">
          {filtered ? `${shown.length} of ${tickets.length} tickets match` : `${tickets.length} tickets`}
          {filtered ? (
            <button className="link" onClick={() => onFilter(NO_TICKET_FILTER)}>
              Clear filters
            </button>
          ) : null}
        </p>
      </div>
      {projects.length === 0 && <p className="muted">No tickets match these filters.</p>}
      {projects.map((p) => (
        <div key={p} className="project">
          <h3>{p}</h3>
          <table className="tickets">
            <thead>
              <tr>
                <th>ID</th>
                <th>Area</th>
                <th>What to do</th>
                <th>After</th>
                <th>Reads</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              {shown
                .filter((t) => t.project === p)
                .sort((a, b) => AREA_ORDER.indexOf(a.area) - AREA_ORDER.indexOf(b.area))
                .map((t) => (
                  <tr key={t.id} onClick={() => onSelect(t.id)}>
                    <td className="nowrap">
                      <span className="dot" style={{ background: PRIORITY_COLOR[t.priority] }} title={t.priority} /> {t.id}
                    </td>
                    <td>
                      <span className="area">{AREA_SHORT[t.area]}</span>
                    </td>
                    <td>{t.title}</td>
                    <td className="nowrap">{t.after?.join(', ') ?? '—'}</td>
                    <td>{t.uses.length ? t.uses.map((u) => `${sourceName(u.source)} (${u.columns.join(', ')})`).join('; ') : '—'}</td>
                    <td>
                      {STATUS_WORD[t.status]}
                      {hitLabel(hits.get(t.id))}
                    </td>
                  </tr>
                ))}
            </tbody>
          </table>
        </div>
      ))}
    </div>
  );
}

function SimulateView({
  sources,
  applied,
  alerts,
  onChange,
  onOpenAlerts,
  me,
  onSignInAs,
}: {
  sources: Source[];
  applied: Record<string, { at: string; alertId?: number }>;
  alerts: Alert[];
  onChange: (actionId: string) => void;
  onOpenAlerts: () => void;
  me: Person | null;
  onSignInAs?: (p: Person) => void;
}) {
  // One section per team that owns something or has a change to make.
  const teams = [...new Set([...sources.map((src) => src.owner), ...UPSTREAM_ACTIONS.map((a) => a.team)])].filter((team) =>
    UPSTREAM_ACTIONS.some((a) => a.team === team),
  );
  return (
    <div>
      <div className="sim-intro">
        <strong>This tab is a simulation.</strong> In a real company nobody presses these buttons: teams change the tables and services they own as
        part of their normal work, and the watcher notices on its own by comparing each one with its last snapshot.
        <ul>
          <li>
            <b>“Upstream” isn’t a role.</b> Whoever owns a table is upstream of every ticket that reads it, and downstream of whatever it reads
            itself. Any team can be either.
          </li>
          <li>
            Here you play one team at a time and make a change <b>without telling anyone</b>. Then watch which tickets are hit directly (red),
            which come after them (yellow), and which alert or Slack message it triggers.
          </li>
          <li>
            Only the team that owns a table can change it: sign in as someone on that team (each section has a button for it).
          </li>
        </ul>
      </div>
      {teams.map((team) => {
        const permit = ownerOnly(me, team, 'change its tables');
        const member = PEOPLE.find((p) => p.team === teamOfOwner(team));
        return (
        <section key={team} className="team-block">
          <h3 className="team-name">{team}</h3>
          <p className="muted small">Owns {sources.filter((src) => src.owner === team).map((src) => src.name).join(', ') || 'nothing in the catalog'}</p>
          {!permit.ok && member && (
            <p className="permit-note">
              {me ? `You are on ${me.teamName}; only the ${team} can change these.` : 'Sign in to make changes.'}{' '}
              {onSignInAs ? (
                <button className="link" onClick={() => onSignInAs(member)}>
                  Act as {member.name} ({member.teamName})
                </button>
              ) : (
                `Sign in as someone on the ${team}.`
              )}
            </p>
          )}
          <div className="actions">
            {UPSTREAM_ACTIONS.filter((a) => a.team === team).map((a) => {
              const state = applied[a.id];
              const alert = state?.alertId ? alerts.find((x) => x.id === state.alertId) : undefined;
              return (
                <div key={a.id} className="card action">
                  <div className="decision-head">
                    <strong>{a.label}</strong>
                    <button
                      className={state ? '' : 'primary'}
                      disabled={!!state || !permit.ok}
                      title={state ? undefined : permit.why}
                      onClick={() => onChange(a.id)}
                    >
                      {state ? 'Changed' : 'Make change'}
                    </button>
                  </div>
                  <p className="muted">{a.description}</p>
                  {state && (
                    <p className="action-status">
                      Changed at {state.at}.{' '}
                      {alert ? (
                        <>
                          Watcher found it at {alert.detectedAt}
                          {alert.latencySec !== null ? ` (${alert.latencySec}s later)` : ''}: {LEVEL_WORD[alert.level]}.{' '}
                          <button className="link" onClick={onOpenAlerts}>
                            View alert
                          </button>
                        </>
                      ) : (
                        <span className="waiting">Waiting for the next scan…</span>
                      )}
                    </p>
                  )}
                </div>
              );
            })}
          </div>
        </section>
        );
      })}

      <h3>What the watcher sees now</h3>
      <table className="tickets">
        <thead>
          <tr>
            <th>Table / service</th>
            <th>System</th>
            <th>Columns</th>
            <th>Updated</th>
          </tr>
        </thead>
        <tbody>
          {sources.map((s) => (
            <tr key={s.id}>
              <td className="nowrap">{s.name}</td>
              <td>{s.system}</td>
              <td>{s.columns.join(', ')}</td>
              <td className="nowrap">{s.lastUpdatedDaysAgo === 0 ? 'today' : `${s.lastUpdatedDaysAgo} days ago`}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface AlertProps {
  tickets: Ticket[];
  sources: Source[];
  onResolve: (id: number, action: 'approve' | 'hold', via: 'radar' | 'slack') => void;
  /** Single the alert out on the map (the same id again turns it off). */
  onShow: (id: number) => void;
  shownId: number | null;
  me: Person | null;
  onSignInAs?: (p: Person) => void;
  onAsk: (id: number, kind: AlertRequest['kind'], text: string) => Promise<void>;
  onReply: (id: number, requestId: number, decision: 'answer' | 'approve' | 'reject', text: string) => Promise<void>;
  /** The agent's change runs. Undefined offline: they need the backend. */
  onRun?: (job: () => Promise<ServerAlert>) => Promise<void>;
}

const STEP_ICON: Record<RunStep['status'], string> = { pending: '○', done: '✓', skipped: '–', failed: '✕' };
const RUN_WORD: Record<ChangeRun['status'], string> = {
  planned: 'Planned: nothing done yet',
  running: 'In progress',
  done: 'Done',
  stopped: 'Stopped',
};

/** What the agent filed, or will file, on an internal platform: the form as it was filled. */
function FormSnapshot({ step }: { step: RunStep }) {
  const ev = step.result?.evidence;
  const fields = ev?.fields ?? step.fields ?? [];
  return (
    <div className={`form-snapshot ${ev ? 'filed' : 'planned'}`}>
      <div className="snapshot-bar">
        <span className="dots" aria-hidden>
          ● ● ●
        </span>
        <span className="snapshot-url">{ev?.url ?? 'internal platform'}</span>
      </div>
      <div className="snapshot-body">
        <div className="snapshot-title">{ev?.platform ?? step.title}</div>
        {fields.map((f) => (
          <div key={f.label} className="snapshot-field">
            <span>{f.label}</span>
            <span className="snapshot-value">{f.value || '—'}</span>
          </div>
        ))}
        {ev && (
          <div className="snapshot-foot">
            <span className="snapshot-submit">{ev.submit}</span>
            <span className="snapshot-id">Filed as {ev.requestId}</span>
          </div>
        )}
      </div>
      <div className="fineprint">
        {ev ? `How: ${ev.how.join(' → ')}. ` : 'Will be filled like this. '}
        Fictional platform: the form as the agent filled it stands in for a screenshot.
      </div>
    </div>
  );
}

/** The agent applies the fix: it shows every step first, then does them all or one at a time. */
function AgentRun({ a, me, affected, onRun }: { a: Alert; me: Person | null; affected: string[]; onRun?: AlertProps['onRun'] }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<number | null>(null);
  const permit = affectedOnly(me, affected, 'let the agent apply the fix');
  const run = a.runs[a.runs.length - 1];
  const next = run?.steps.find((s) => s.status === 'pending');
  const finished = run ? run.steps.filter((s) => s.status !== 'pending').length : 0;

  function go(job: () => Promise<ServerAlert>) {
    if (!onRun) return;
    setBusy(true);
    setError(null);
    onRun(job)
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setBusy(false));
  }

  return (
    <div className="agent-run">
      <h3>Let the agent apply the fix</h3>
      {!onRun ? (
        <p className="fineprint">Needs the backend (see the README): the agent records each step on the server.</p>
      ) : !run || run.status === 'stopped' ? (
        <>
          <p className="muted small">
            The agent plans the steps from a playbook for this kind of change (no AI call, so no cost) and shows them first. Nothing happens until
            you approve, all at once or one step at a time. No code is changed.
          </p>
          <button className="primary" disabled={busy || !permit.ok} title={permit.why} onClick={() => go(() => server.startRun(a.id))}>
            {run ? 'Plan again' : 'Plan the steps'}
          </button>
        </>
      ) : null}
      {run && (
        <div className={`run run-${run.status}`}>
          <div className="run-head">
            <b>{RUN_WORD[run.status]}</b>
            <span className="muted small">
              Planned by the agent for {run.createdBy} · {finished} of {run.steps.length} steps
            </span>
          </div>
          <div className="run-progress" aria-label={`${finished} of ${run.steps.length} steps`}>
            <span style={{ width: `${(finished / run.steps.length) * 100}%` }} />
          </div>
          <ol className="run-steps">
            {run.steps.map((st) => (
              <li key={st.n} className={`run-step ${st.status} ${next?.n === st.n ? 'next' : ''}`}>
                <div className="run-step-head">
                  <span className="step-icon">{STEP_ICON[st.status]}</span>
                  <span className={`step-kind kind-${st.kind}`}>{st.kind === 'platform' ? 'Platform' : st.kind === 'notify' ? 'Slack' : 'Radar'}</span>
                  <span className="step-title">{st.title}</span>
                  {st.kind === 'platform' && (
                    <button className="link" onClick={() => setOpen(open === st.n ? null : st.n)}>
                      {open === st.n ? 'Hide form' : st.result?.evidence ? 'See what was filed' : 'Preview the form'}
                    </button>
                  )}
                </div>
                {st.result && (
                  <p className="step-result">
                    {st.result.text}
                    {st.by && <span className="muted small"> · approved by {st.by}</span>}
                  </p>
                )}
                {st.status === 'skipped' && <p className="step-result muted">Skipped by {st.by}.</p>}
                {open === st.n && <FormSnapshot step={st} />}
                {next?.n === st.n && run.status !== 'stopped' && (
                  <div className="buttons step-buttons">
                    <button disabled={busy || !permit.ok} title={permit.why} onClick={() => go(() => server.runStep(run.id, 'run', st.n))}>
                      Approve this step
                    </button>
                    <button className="ghost" disabled={busy || !permit.ok} title={permit.why} onClick={() => go(() => server.runStep(run.id, 'skip', st.n))}>
                      Skip
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ol>
          {next && run.status !== 'stopped' && (
            <div className="buttons">
              <button className="primary" disabled={busy || !permit.ok} title={permit.why} onClick={() => go(() => server.runStep(run.id, 'all'))}>
                {busy ? 'Working…' : 'Approve all remaining steps'}
              </button>
              <button className="ghost" disabled={busy || !permit.ok} title={permit.why} onClick={() => go(() => server.stopRun(run.id))}>
                Stop
              </button>
            </div>
          )}
          {!permit.ok && me && <p className="fineprint">{permit.why}</p>}
        </div>
      )}
      {error && <p className="form-error">{error}</p>}
    </div>
  );
}

/** A first draft of the question, so asking is one click. */
function defaultQuestion(a: Alert): string {
  const c = a.change;
  switch (c.kind) {
    case 'column_dropped':
      return `What replaces ${c.column}? Until we know, the tickets that read it can't be built as written.`;
    case 'column_renamed':
      return `Is ${c.newColumn} the same data as ${c.column}, and can the old name stay as an alias for a while?`;
    case 'moved':
      return 'Is the new location the source of truth now, and when does the old copy stop?';
    case 'stale':
      return 'When will this update again?';
    default:
      return 'Anything we should know about this change?';
  }
}

const REQUEST_STATUS: Record<AlertRequest['status'], string> = {
  open: 'Waiting for the owner',
  answered: 'Answered',
  approved: 'Approved by the owner',
  rejected: 'Rejected by the owner',
};

/** Questions and fix proposals between the affected teams and the table's owner. */
function OwnerThread({ a, owner, me, affected, onAsk, onReply, onSignInAs }: {
  a: Alert;
  owner: string;
  me: Person | null;
  affected: string[];
  onAsk: AlertProps['onAsk'];
  onReply: AlertProps['onReply'];
  onSignInAs?: (p: Person) => void;
}) {
  const [draft, setDraft] = useState(() => defaultQuestion(a));
  const [answer, setAnswer] = useState<Record<number, string>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const isOwner = !!me && me.team === teamOfOwner(owner);
  const ask = notOwner(me, owner);
  const propose = affectedOnly(me, affected, 'propose a fix');
  const ownerPerson = PEOPLE.find((p) => p.team === teamOfOwner(owner));

  function run(job: Promise<void>, after?: () => void) {
    setBusy(true);
    setError(null);
    job
      .then(after)
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setBusy(false));
  }

  return (
    <div className="owner-thread">
      <h3>Talk to the {owner}</h3>
      {a.requests.length === 0 && <p className="muted small">Nothing asked yet.</p>}
      <ul className="requests">
        {a.requests.map((r) => (
          <li key={r.id} className={`request ${r.status}`}>
            <div className="request-head">
              <span className={`kind kind-${r.kind}`}>{r.kind === 'question' ? 'Question' : 'Proposed fix'}</span>
              <span className="muted small">
                {r.by} · {timeOf(r.at)}
              </span>
              <span className={`request-status ${r.status}`}>{REQUEST_STATUS[r.status]}</span>
            </div>
            <p>{r.text}</p>
            {r.reply && (
              <p className="reply">
                <b>{r.reply.by}:</b> {r.reply.text || (r.status === 'approved' ? 'Approved.' : 'Rejected.')}
              </p>
            )}
            {r.status === 'open' && isOwner && (
              <div className="reply-form">
                <textarea
                  rows={2}
                  value={answer[r.id] ?? ''}
                  placeholder={r.kind === 'question' ? 'Your answer' : 'A note (optional)'}
                  onChange={(e) => setAnswer({ ...answer, [r.id]: e.target.value })}
                />
                <div className="buttons">
                  {r.kind === 'question' ? (
                    <button className="primary" disabled={busy || !(answer[r.id] ?? '').trim()} onClick={() => run(onReply(a.id, r.id, 'answer', answer[r.id] ?? ''))}>
                      Answer
                    </button>
                  ) : (
                    <>
                      <button
                        className="primary"
                        disabled={busy || a.status === 'approved'}
                        title="Makes this the fix and writes it into the affected tickets' suggestions"
                        onClick={() => run(onReply(a.id, r.id, 'approve', answer[r.id] ?? ''))}
                      >
                        Approve this fix
                      </button>
                      <button disabled={busy} onClick={() => run(onReply(a.id, r.id, 'reject', answer[r.id] ?? ''))}>
                        Reject
                      </button>
                    </>
                  )}
                </div>
              </div>
            )}
            {r.status === 'open' && !isOwner && <p className="fineprint">Only the {owner} can answer.</p>}
          </li>
        ))}
      </ul>

      {a.status !== 'approved' && !isOwner && (
        <div className="ask-form">
          <textarea rows={2} value={draft} onChange={(e) => setDraft(e.target.value)} disabled={!ask.ok} aria-label={`Message to the ${owner}`} />
          <div className="buttons">
            <button
              className="primary"
              disabled={busy || !ask.ok || !draft.trim()}
              title={ask.why ?? `Sends a question to the ${owner}`}
              onClick={() => run(onAsk(a.id, 'question', draft), () => setDraft(''))}
            >
              Ask the {owner}
            </button>
            <button
              disabled={busy || !propose.ok || !draft.trim()}
              title={propose.why ?? `The ${owner} approves or rejects it; approved, it becomes the fix`}
              onClick={() => run(onAsk(a.id, 'proposal', draft), () => setDraft(''))}
            >
              Propose as the fix
            </button>
          </div>
          {!me && <p className="fineprint">Sign in to ask the owner or propose a fix.</p>}
          {me && !propose.ok && <p className="fineprint">{propose.why} You can still ask a question.</p>}
        </div>
      )}
      {isOwner && a.requests.every((r) => r.status !== 'open') && <p className="fineprint">You own this table: questions and proposals from the affected teams show up here.</p>}
      {!isOwner && ownerPerson && a.requests.some((r) => r.status === 'open') && (
        <p className="fineprint">
          To answer as the owner:{' '}
          {onSignInAs ? (
            <button className="link" onClick={() => onSignInAs(ownerPerson)}>
              act as {ownerPerson.name} ({ownerPerson.teamName})
            </button>
          ) : (
            `sign in as someone on the ${owner}.`
          )}
        </p>
      )}
      {error && <p className="form-error">{error}</p>}
    </div>
  );
}

function AlertsView({ alerts, ...props }: AlertProps & { alerts: Alert[] }) {
  const [expanded, setExpanded] = useState<number | null>(null);
  const big = alerts.find((a) => a.id === expanded);
  if (alerts.length === 0) {
    return <p className="muted">No alerts yet. Open the Simulate tab and change something as one of the teams; the watcher will find it within {SCAN_SECONDS} seconds.</p>;
  }
  return (
    <div className="alerts">
      {alerts.map((a) => (
        <AlertCard key={a.id} a={a} {...props} onExpand={() => setExpanded(a.id)} />
      ))}
      {big && (
        <Modal title={big.change.summary} onClose={() => setExpanded(null)}>
          <AlertCard a={big} {...props} />
        </Modal>
      )}
      <p className="fineprint">Slack messages are local previews. Real Slack buttons need a backend that receives Slack callbacks.</p>
    </div>
  );
}

function AlertCard({
  a,
  tickets,
  sources,
  onResolve,
  onShow,
  shownId,
  onExpand,
  me,
  onSignInAs,
  onAsk,
  onReply,
  onRun,
}: AlertProps & { a: Alert; onExpand?: () => void }) {
  const ticket = (id: string) => tickets.find((t) => t.id === id);
  const source = sources.find((s) => s.id === a.change.sourceId)!;
  const affected = affectedTeams([...a.direct, ...a.downstream], tickets);
  const decide = affectedOnly(me, affected, 'approve or hold this fix');
  const affectedPerson = PEOPLE.find((p) => affected.includes(p.team));
  const steps: { label: string; state: 'done' | 'wait' | 'none' }[] = [
    { label: 'Detected', state: 'done' },
    { label: 'Impact traced', state: 'done' },
    { label: a.level === 3 ? 'Slack sent' : a.level === 2 ? 'Added to digest' : 'Logged', state: 'done' },
    {
      label: a.level === 1 ? 'No action' : a.status === 'approved' ? 'Approved' : a.status === 'held' ? 'On hold' : 'Waiting for the affected teams',
      state: a.level === 1 || a.status === 'approved' ? 'done' : a.status === 'held' ? 'wait' : 'wait',
    },
  ];
  return (
    <div className={`card alert level-${a.level} ${a.status}`}>
      <div className="alert-head">
        <span className="level">{LEVEL_WORD[a.level]}</span>
        <span className="alert-actions">
          <span className="muted">{a.detectedAt}</span>
          <button
            className={`ghost show-on-map ${shownId === a.id ? 'active' : ''}`}
            onClick={() => onShow(a.id)}
            aria-pressed={shownId === a.id}
            title="Single out the changed table and the tickets it touches on the map"
          >
            {shownId === a.id ? 'Shown on map' : 'Show on map'}
          </button>
          {onExpand && (
            <button className="expand ghost" onClick={onExpand} title="Open in a larger window" aria-label="Open in a larger window">
              ⤢
            </button>
          )}
        </span>
      </div>
      <h2>{a.change.summary}</h2>
      <p className="muted">
        Found by the watcher{a.latencySec !== null ? ` ${a.latencySec}s after the change` : ''}. Owner: {source.owner}. Nobody announced it.
      </p>
      <ol className="pipeline">
        {steps.map((s) => (
          <li key={s.label} className={s.state}>
            {s.label}
          </li>
        ))}
      </ol>

      {a.direct.length > 0 && (
        <>
          <h3>Reads the changed data</h3>
          <ul className="plain">
            {a.direct.map((id) => {
              const t = ticket(id);
              return (
                <li key={id}>
                  <strong>{id}</strong> <span className="area">{t ? AREA_SHORT[t.area] : ''}</span> {t?.title}
                </li>
              );
            })}
          </ul>
        </>
      )}
      {a.downstream.length > 0 && (
        <>
          <h3>Comes after them (at risk)</h3>
          <div className="chips">
            {a.downstream.map((id) => {
              const t = ticket(id);
              return (
                <span key={id} className="chip">
                  {id} <span className="area">{t ? AREA_SHORT[t.area] : ''}</span>
                </span>
              );
            })}
          </div>
        </>
      )}
      <h3>Suggested fix</h3>
      <p>{a.fix}</p>

      {a.level > 1 && a.status !== 'approved' && (
        <>
          {a.status === 'held' && <div className="decided decided-validate">On hold — reminder in 24 hours</div>}
          <div className="buttons two">
            <button className="primary" onClick={() => onResolve(a.id, 'approve', 'radar')} disabled={!decide.ok} title={decide.why}>
              Approve fix
            </button>
            <button onClick={() => onResolve(a.id, 'hold', 'radar')} disabled={a.status === 'held' || !decide.ok} title={decide.why}>
              Hold
            </button>
          </div>
          {!decide.ok && (
            <p className="permit-note">
              {decide.why}{' '}
              {affectedPerson && onSignInAs && (
                <button className="link" onClick={() => onSignInAs(affectedPerson)}>
                  Act as {affectedPerson.name} ({affectedPerson.teamName})
                </button>
              )}
            </p>
          )}
        </>
      )}
      {a.status === 'approved' && (
        <div className="decided decided-go">Approved{a.resolvedBy ? ` by ${a.resolvedBy}` : ''} — suggestions updated</div>
      )}

      {a.direct.length > 0 && <AgentRun a={a} me={me} affected={affected} onRun={onRun} />}

      <OwnerThread a={a} owner={source.owner} me={me} affected={affected} onAsk={onAsk} onReply={onReply} onSignInAs={onSignInAs} />

      {a.level === 3 && (
        <details>
          <summary>Slack message (test workspace preview)</summary>
          <div className="slack">
            <div className="slack-bot">Ticket Radar</div>
            <p>
              <strong>Needs your approval</strong>
              <br />
              {a.change.summary}. {a.direct.length} ticket{a.direct.length > 1 ? 's' : ''} read it ({a.direct.join(', ')})
              {a.downstream.length ? ` and ${a.downstream.length} come after them` : ''}.
              <br />
              Suggested: {a.fix}
            </p>
            <div className="slack-buttons">
              <button disabled={a.status === 'approved' || !decide.ok} title={decide.why} onClick={() => onResolve(a.id, 'approve', 'slack')}>
                Approve
              </button>
              <button disabled={a.status !== 'open' || !decide.ok} title={decide.why} onClick={() => onResolve(a.id, 'hold', 'slack')}>
                Hold
              </button>
              <button disabled>Open radar</button>
            </div>
          </div>
        </details>
      )}
    </div>
  );
}

function DetailsView({
  id,
  tickets,
  sources,
  hits,
  fixNotes,
  onSelect,
}: {
  id: string | null;
  tickets: Ticket[];
  sources: Source[];
  hits: Map<string, Hit>;
  fixNotes: Record<string, string>;
  onSelect: (id: string) => void;
}) {
  const link = (tid: string) => (
    <button key={tid} className="link key-link" onClick={() => onSelect(tid)}>
      {tid}
    </button>
  );
  const ticket = tickets.find((t) => t.id === id);
  const source = sources.find((s) => s.id === id);

  if (ticket) {
    const unblocks = tickets.filter((t) => t.after?.includes(ticket.id));
    const hit = hits.get(ticket.id);
    return (
      <div className="card">
        <div className="decision-head">
          <h2>
            {ticket.id} · {ticket.short}
          </h2>
          <span className={`prio prio-${ticket.priority}`}>{ticket.priority}</span>
        </div>
        <dl>
          <dt>Area</dt>
          <dd>
            {ticket.area} · {ticket.project}
          </dd>
          <dt>What to do</dt>
          <dd>{ticket.title}</dd>
          <dt>Status</dt>
          <dd>
            {STATUS_WORD[ticket.status]}
            {hitLabel(hit)}
          </dd>
          <dt>Reads</dt>
          <dd>
            {ticket.uses.length
              ? ticket.uses.map((u) => {
                  const s = sources.find((x) => x.id === u.source);
                  return (
                    <div key={u.source}>
                      {s?.name ?? u.source}:{' '}
                      {u.columns.map((c, i) => (
                        <span key={c} className={s && !s.columns.includes(c) ? 'missing' : ''}>
                          {c}
                          {i < u.columns.length - 1 ? ', ' : ''}
                        </span>
                      ))}
                    </div>
                  );
                })
              : 'Nothing directly'}
          </dd>
          <dt>After</dt>
          <dd>{ticket.after?.length ? ticket.after.map(link) : '—'}</dd>
          <dt>Unblocks</dt>
          <dd>{unblocks.length ? unblocks.map((t) => link(t.id)) : '—'}</dd>
          <dt>Acceptance</dt>
          <dd>{ticket.acceptance}</dd>
          <dt>Agent suggestion</dt>
          <dd className={hit === 'direct' ? 'outdated' : ''}>
            {fixNotes[ticket.id] ?? ticket.suggestion}
            {hit === 'direct' && <em> Outdated: a table it reads changed.</em>}
          </dd>
        </dl>
        <WorkflowList ticket={ticket} tickets={tickets} hits={hits} onSelect={onSelect} />
      </div>
    );
  }

  if (source) {
    const readers = tickets.filter((t) => t.uses.some((u) => u.source === source.id));
    return (
      <div className="card">
        <h2>{source.name}</h2>
        <dl>
          <dt>System</dt>
          <dd>
            {source.system}
            {source.migratingTo ? ` (announced migration to ${source.migratingTo})` : ''}
          </dd>
          <dt>Owner</dt>
          <dd>{source.owner}</dd>
          <dt>Columns</dt>
          <dd>{source.columns.join(', ')}</dd>
          <dt>Updated</dt>
          <dd>{source.lastUpdatedDaysAgo === 0 ? 'today' : `${source.lastUpdatedDaysAgo} days ago`}</dd>
          <dt>Read by</dt>
          <dd>
            {readers.length
              ? readers.map((t) => (
                  <div key={t.id}>
                    {link(t.id)} {AREA_SHORT[t.area]} · {t.uses.find((u) => u.source === source.id)!.columns.join(', ')}
                  </div>
                ))
              : 'No tickets'}
          </dd>
        </dl>
      </div>
    );
  }

  return <p className="muted">Click a ticket or a table on the radar, or a row in the Tickets tab, to see its details.</p>;
}

/** Work order: a ticket comes after everything it waits for; ties by area, then key. */
function workflowOrder(list: Ticket[]): Ticket[] {
  const byId = new Map(list.map((t) => [t.id, t]));
  const depth = new Map<string, number>();
  const depthOf = (t: Ticket, seen = new Set<string>()): number => {
    if (depth.has(t.id)) return depth.get(t.id)!;
    if (seen.has(t.id)) return 0; // a cycle can't happen (the server refuses it), but don't loop
    seen.add(t.id);
    const d = Math.max(-1, ...(t.after ?? []).flatMap((a) => (byId.has(a) ? [depthOf(byId.get(a)!, seen)] : []))) + 1;
    depth.set(t.id, d);
    return d;
  };
  return [...list].sort(
    (a, b) => depthOf(a) - depthOf(b) || AREA_ORDER.indexOf(a.area) - AREA_ORDER.indexOf(b.area) || keyNumber(a.id) - keyNumber(b.id),
  );
}

/** Every ticket of the picked ticket's project, in work order; its chain stands out. */
function WorkflowList({ ticket, tickets, hits, onSelect }: { ticket: Ticket; tickets: Ticket[]; hits: Map<string, Hit>; onSelect: (id: string) => void }) {
  const chain = chainOf(ticket.id, tickets);
  const project = workflowOrder(tickets.filter((t) => t.project === ticket.project));
  const doneCount = project.filter((t) => t.status === 'done').length;
  return (
    <div className="workflow">
      <h3>
        {ticket.project}: the whole workflow{' '}
        <span className="muted small">
          · {project.length} tickets, {doneCount} done · <b>{chain.size}</b> in this ticket’s chain
        </span>
      </h3>
      <ol className="workflow-list">
        {project.map((t) => {
          const role = t.id === ticket.id ? 'this' : chain.has(t.id) ? 'chain' : 'parallel';
          return (
            <li key={t.id} className={`wf ${role} ${t.status}`}>
              <button onClick={() => onSelect(t.id)} aria-current={role === 'this' || undefined} title={t.title}>
                <span className="wf-key">{t.id}</span>
                <span className="area">{AREA_SHORT[t.area]}</span>
                <span className="wf-short">{t.short}</span>
                <span className="wf-status">{STATUS_WORD[t.status]}</span>
                {hits.get(t.id) && <span className={`wf-hit ${hits.get(t.id)}`}>{hits.get(t.id) === 'direct' ? 'reads a change' : 'at risk'}</span>}
              </button>
            </li>
          );
        })}
      </ol>
      <p className="fineprint">Bold: this ticket’s chain, everything before and after it. Faded: work that runs alongside it. Click any ticket to open it.</p>
    </div>
  );
}

function NewIdeaForm({
  onSubmit,
  knownTags,
  permit,
}: {
  onSubmit: (form: { title: string; pitch: string; tags: string[] }) => Promise<void>;
  knownTags: string[];
  permit: Permit;
}) {
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState('');
  const [pitch, setPitch] = useState('');
  const [tags, setTags] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!open) {
    return (
      <button className="ghost new-idea-toggle" onClick={() => setOpen(true)} disabled={!permit.ok} title={permit.why}>
        + Submit your own idea
      </button>
    );
  }

  function submit(e: FormEvent) {
    e.preventDefault();
    const tagList = tags.split(',').map((t) => t.trim()).filter(Boolean);
    if (!title.trim() || !pitch.trim() || tagList.length === 0) {
      setError('Add a title, a one-line pitch and at least one tag.');
      return;
    }
    setBusy(true);
    setError(null);
    onSubmit({ title: title.trim(), pitch: pitch.trim(), tags: tagList })
      .then(() => {
        setOpen(false);
        setTitle('');
        setPitch('');
        setTags('');
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setBusy(false));
  }

  return (
    <form className="card new-idea" onSubmit={submit}>
      <h3>New idea</h3>
      <label>
        Title
        <input value={title} onChange={(e) => setTitle(e.target.value)} placeholder="Slack digest for alerts" maxLength={120} />
      </label>
      <label>
        Pitch
        <textarea value={pitch} onChange={(e) => setPitch(e.target.value)} placeholder="One sentence: who it helps and why they would pay." maxLength={600} rows={2} />
      </label>
      <label>
        Tags <span className="muted">(comma separated; matched against past projects)</span>
        <input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="notifications, slack, enterprise" />
      </label>
      <p className="fineprint">
        Past project tags: {knownTags.join(', ')}. Drafting the build tickets comes with Claude in milestone 4.
      </p>
      {error && <p className="form-error">{error}</p>}
      <div className="buttons two">
        <button className="primary" type="submit" disabled={busy}>
          {busy ? 'Submitting…' : 'Submit and evaluate'}
        </button>
        <button type="button" onClick={() => setOpen(false)} disabled={busy}>
          Cancel
        </button>
      </div>
    </form>
  );
}
