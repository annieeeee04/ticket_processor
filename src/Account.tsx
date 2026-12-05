import { useEffect, useState, type FormEvent } from 'react';
import { PEOPLE, TEAM_LIST, type Person } from './access';
import { server, type SessionInfo } from './api';
import { Modal } from './Modal';

// Signing in. Everyone signs in with their own username and password. The admin can also act
// as anyone, picked with a search and a team filter (built for thousands of people, not eleven).
// The offline sample has no server to check passwords, so there you just pick a person.

export type AccountView = 'signin' | 'account' | 'act';

const PAGE = 25;

export function LoginForm({ onDone }: { onDone: (s: SessionInfo) => void }) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function submit(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    server
      .signIn(username, password)
      .then(onDone)
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setBusy(false));
  }

  return (
    <form className="login" onSubmit={submit}>
      <label>
        Username
        <input autoFocus autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
      </label>
      <label>
        Password
        <input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
      </label>
      {error && <p className="form-error">{error}</p>}
      <button className="primary" disabled={busy || !username || !password}>
        {busy ? 'Signing in…' : 'Sign in'}
      </button>
      <p className="fineprint">Demo accounts: everyone in the fictional company has one. Five wrong passwords lock an account for 15 minutes.</p>
    </form>
  );
}

function ChangePassword() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [state, setState] = useState<{ busy?: boolean; error?: string; done?: boolean }>({});
  function submit(e: FormEvent) {
    e.preventDefault();
    setState({ busy: true });
    server
      .changePassword(current, next)
      .then(() => {
        setState({ done: true });
        setCurrent('');
        setNext('');
      })
      .catch((err) => setState({ error: err instanceof Error ? err.message : String(err) }));
  }
  return (
    <details className="change-password">
      <summary>Change password</summary>
      <form className="login" onSubmit={submit}>
        <label>
          Current password
          <input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        </label>
        <label>
          New password <span className="muted small">(at least 10 characters)</span>
          <input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} />
        </label>
        {state.error && <p className="form-error">{state.error}</p>}
        {state.done && <p className="ok-note">Password changed.</p>}
        <button disabled={state.busy || !current || next.length < 10}>Change password</button>
      </form>
    </details>
  );
}

/** The admin's picker: search and a team filter, a page at a time from the server. */
function ActAsPicker({ me, onPick }: { me: Person | null; onPick: (p: Person | null) => void }) {
  const [q, setQ] = useState('');
  const [team, setTeam] = useState('');
  const [found, setFound] = useState<{ total: number; people: Person[] }>({ total: 0, people: [] });
  const [limit, setLimit] = useState(PAGE);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setLimit(PAGE), [q, team]);
  useEffect(() => {
    const t = setTimeout(() => {
      server
        .adminPeople({ q: q.trim(), team, limit })
        .then((res) => {
          setFound(res);
          setError(null);
        })
        .catch((err) => setError(err instanceof Error ? err.message : String(err)));
    }, 250); // wait for the typing to pause
    return () => clearTimeout(t);
  }, [q, team, limit]);

  return (
    <div className="act-as">
      <div className="filters">
        <input autoFocus type="search" placeholder="Search name, role, team or username" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={team} onChange={(e) => setTeam(e.target.value)} aria-label="Team">
          <option value="">All teams</option>
          {TEAM_LIST.map((t) => (
            <option key={t.key} value={t.key}>
              {t.name}
            </option>
          ))}
        </select>
      </div>
      <p className="muted small">
        {found.total} {found.total === 1 ? 'person' : 'people'}
        {found.people.length < found.total ? `, showing ${found.people.length}` : ''}
      </p>
      <ul className="people-list">
        {found.people.map((p) => (
          <li key={p.id}>
            <button className={me?.id === p.id ? 'active' : ''} onClick={() => onPick(p)}>
              <b>{p.name}</b>
              <span className="muted small">
                {p.teamName} · {p.role} · {p.id}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {found.people.length < found.total && (
        <button className="ghost" onClick={() => setLimit(limit + PAGE)}>
          Show more
        </button>
      )}
      {me && (
        <button className="ghost" onClick={() => onPick(null)}>
          Stop acting as {me.name}
        </button>
      )}
      {error && <p className="form-error">{error}</p>}
    </div>
  );
}

/** Offline sample only: no server to check passwords, so pick a person. */
export function OfflinePicker({ me, onPick }: { me: Person | null; onPick: (p: Person | null) => void }) {
  return (
    <div>
      <p className="muted">Offline sample: there is no server to check passwords, so pick who you are. With the backend you sign in with your own account.</p>
      <ul className="people-list">
        {PEOPLE.map((p) => (
          <li key={p.id}>
            <button className={me?.id === p.id ? 'active' : ''} onClick={() => onPick(p)}>
              <b>{p.name}</b>
              <span className="muted small">
                {p.teamName} · {p.role}
              </span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function AccountDialog({
  view,
  serverMode,
  session,
  me,
  onSession,
  onActAs,
  onSignOut,
  onPickOffline,
  onView,
  onClose,
}: {
  view: AccountView;
  serverMode: boolean;
  session: SessionInfo | null;
  me: Person | null;
  onSession: (s: SessionInfo) => void;
  onActAs: (p: Person | null) => void;
  onSignOut: () => void;
  onPickOffline: (p: Person | null) => void;
  onView: (v: AccountView) => void;
  onClose: () => void;
}) {
  const title = view === 'act' ? 'Act as someone' : view === 'account' ? 'Your account' : 'Sign in';
  return (
    <Modal title={title} onClose={onClose}>
      <div className="card account">
        <h2>{title}</h2>
        {!serverMode ? (
          <OfflinePicker me={me} onPick={onPickOffline} />
        ) : view === 'signin' || !session?.account ? (
          <LoginForm onDone={onSession} />
        ) : view === 'act' ? (
          <ActAsPicker me={me} onPick={onActAs} />
        ) : (
          <>
            <p>
              Signed in as <b>{session.account}</b>
              {session.isAdmin ? ' (admin)' : ''}.{' '}
              {me ? (
                <>
                  Actions are done as <b>{me.name}</b> ({me.teamName}){session.isAdmin ? ', marked “by admin” in the log' : ''}.
                </>
              ) : (
                'Pick someone to act as before changing anything.'
              )}
            </p>
            <div className="buttons">
              {session.isAdmin && (
                <button className="primary" onClick={() => onView('act')}>
                  {me ? 'Act as someone else' : 'Act as someone'}
                </button>
              )}
              <button className="ghost" onClick={onSignOut}>
                Sign out
              </button>
            </div>
            <ChangePassword />
          </>
        )}
      </div>
    </Modal>
  );
}

/** The first thing you see: sign in before the radar opens. */
export function SignInScreen({
  offline,
  note,
  onSession,
  onPickOffline,
}: {
  offline: boolean;
  note?: string;
  onSession: (s: SessionInfo) => void;
  onPickOffline: (p: Person) => void;
}) {
  return (
    <div className="signin-screen">
      <div className="card signin-card">
        <h1>Ticket Radar</h1>
        <p className="muted">
          Ideas, tickets and the tables they depend on, for product and engineering teams. <span className="badge">Sample data — all fictional</span>
        </p>
        {note && <p className="signin-note">{note}</p>}
        {offline ? <OfflinePicker me={null} onPick={(p) => p && onPickOffline(p)} /> : <LoginForm onDone={onSession} />}
      </div>
    </div>
  );
}
