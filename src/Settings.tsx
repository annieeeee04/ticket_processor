import { useEffect, useState, type FormEvent } from 'react';
import { server, type AccountRequest, type AccountSettings, type ChangeLimit } from './api';
import { Modal } from './Modal';
import type { ThemeChoice } from './theme';

// Settings: how the page looks (kept in this browser), and your username and password. A change
// to either is a request the admin approves before it applies, and each is limited (the server
// says how many are left). The admin also decides other people's requests here.

const when = (iso: string) => new Date(iso).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });

function Appearance({ theme, onTheme }: { theme: ThemeChoice; onTheme: (t: ThemeChoice) => void }) {
  const options: [ThemeChoice, string, string][] = [
    ['dark', 'Dark', 'Light text on dark grey'],
    ['light', 'Light', 'Dark text on white'],
    ['system', 'Match this device', 'Follows your computer’s setting'],
  ];
  return (
    <section className="settings-section">
      <h3>Appearance</h3>
      <div className="theme-options" role="radiogroup" aria-label="Page colours">
        {options.map(([id, label, note]) => (
          <button key={id} role="radio" aria-checked={theme === id} className={`theme-option ${theme === id ? 'active' : ''}`} onClick={() => onTheme(id)}>
            <span className={`theme-swatch swatch-${id}`} aria-hidden />
            <b>{label}</b>
            <span className="muted small">{note}</span>
          </button>
        ))}
      </div>
      <p className="fineprint">
        Saved in this browser. Map colours change with it. Every state on the map has its own shape as well as colour (pulsing ring, dashed ring, double
        ring, a note), so it reads without telling red from green.
      </p>
    </section>
  );
}

function limitText(l: ChangeLimit) {
  const left = Math.max(0, l.max - l.used);
  const base = `${left} of ${l.max} left in ${l.window}`;
  return l.nextAt && left === 0 ? `${base} · next from ${when(l.nextAt)}` : base;
}

function RequestForm({
  kind,
  limit,
  pending,
  needsApproval,
  onDone,
}: {
  kind: 'username' | 'password';
  limit?: ChangeLimit;
  pending?: AccountRequest;
  needsApproval: boolean;
  onDone: (note: string) => void;
}) {
  const [value, setValue] = useState('');
  const [again, setAgain] = useState('');
  const [current, setCurrent] = useState('');
  const [state, setState] = useState<{ busy?: boolean; error?: string }>({});
  const none = !!limit && limit.used >= limit.max;
  const mismatch = kind === 'password' && again !== '' && again !== value;
  const short = kind === 'password' ? value.length < 10 : value.trim().length < 3;

  function submit(e: FormEvent) {
    e.preventDefault();
    setState({ busy: true });
    const body = kind === 'username' ? { kind, current, username: value.trim() } : { kind, current, password: value };
    server
      .requestChange(body)
      .then((r) => {
        setValue('');
        setAgain('');
        setCurrent('');
        setState({});
        onDone(r.status === 'approved' ? `Your ${kind} is changed.` : `Sent to the admin. Your ${kind} changes once they approve it.`);
      })
      .catch((err) => setState({ error: err instanceof Error ? err.message : String(err) }));
  }

  return (
    <form className="login settings-form" onSubmit={submit}>
      <div className="form-title">
        <b>Change {kind}</b>
        {limit && <span className={`limit ${none ? 'none' : ''}`}>{limitText(limit)}</span>}
      </div>
      {pending ? (
        <p className="muted small">
          A {kind} change {pending.newUsername ? <>to <b>{pending.newUsername}</b> </> : ''}is waiting for the admin (sent {when(pending.createdAt)}). Cancel it
          below to ask for a different one.
        </p>
      ) : (
        <>
          <label>
            {kind === 'username' ? 'New username' : 'New password'}{' '}
            <span className="muted small">{kind === 'username' ? '(3–32: a–z, 0–9, . - _)' : '(at least 10 characters)'}</span>
            <input
              type={kind === 'password' ? 'password' : 'text'}
              autoComplete={kind === 'password' ? 'new-password' : 'off'}
              value={value}
              onChange={(e) => setValue(kind === 'username' ? e.target.value.toLowerCase() : e.target.value)}
              disabled={none}
            />
          </label>
          {kind === 'password' && (
            <label>
              New password again
              <input type="password" autoComplete="new-password" value={again} onChange={(e) => setAgain(e.target.value)} disabled={none} />
            </label>
          )}
          <label>
            Current password <span className="muted small">(confirms it’s you)</span>
            <input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} disabled={none} />
          </label>
          {mismatch && <p className="form-error">The two new passwords differ.</p>}
          {state.error && <p className="form-error">{state.error}</p>}
          <button className="primary" disabled={state.busy || none || short || !current || (kind === 'password' && again !== value)}>
            {state.busy ? 'Sending…' : needsApproval ? 'Ask the admin' : `Change ${kind}`}
          </button>
        </>
      )}
    </form>
  );
}

function MyRequests({ requests, onCancel }: { requests: AccountRequest[]; onCancel: (id: number) => void }) {
  if (!requests.length) return null;
  return (
    <div>
      <h4 className="settings-sub">Your requests</h4>
      <ul className="account-requests">
        {requests.map((r) => (
          <li key={r.id} className={`account-request ${r.status}`}>
            <span>
              {r.kind === 'username' ? (
                <>
                  Username → <b>{r.newUsername}</b>
                </>
              ) : (
                'New password'
              )}
              <span className="muted small"> · {when(r.createdAt)}</span>
            </span>
            <span className={`req-status ${r.status}`}>{r.status === 'pending' ? 'waiting for the admin' : r.status}</span>
            {r.note && <span className="muted small req-note">Admin: “{r.note}”</span>}
            {r.status === 'pending' && (
              <button className="ghost req-cancel" onClick={() => onCancel(r.id)}>
                Cancel
              </button>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** The admin's queue: approve applies the change at once; reject can say why. */
function AdminQueue({ onDecided }: { onDecided: () => void }) {
  const [queue, setQueue] = useState<AccountRequest[] | null>(null);
  const [notes, setNotes] = useState<Record<number, string>>({});
  const [error, setError] = useState<string | null>(null);
  const load = () =>
    server
      .accountRequests()
      .then(setQueue)
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  useEffect(() => {
    load();
  }, []);
  function decide(id: number, approve: boolean) {
    server
      .decideRequest(id, approve, notes[id])
      .then(() => {
        load();
        onDecided();
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }
  return (
    <section className="settings-section">
      <h3>Requests to approve</h3>
      {error && <p className="form-error">{error}</p>}
      {queue === null ? (
        <p className="muted small">Loading…</p>
      ) : queue.length === 0 ? (
        <p className="muted small">Nothing waiting. New username and password requests appear here.</p>
      ) : (
        <ul className="account-requests">
          {queue.map((r) => (
            <li key={r.id} className="account-request pending">
              <span>
                <b>{r.account}</b> wants{' '}
                {r.kind === 'username' ? (
                  <>
                    the username <b>{r.newUsername}</b>
                  </>
                ) : (
                  'a new password'
                )}
                <span className="muted small"> · {when(r.createdAt)}</span>
              </span>
              <input
                className="req-note-input"
                placeholder="Note (optional, shown to them)"
                value={notes[r.id] ?? ''}
                maxLength={300}
                onChange={(e) => setNotes({ ...notes, [r.id]: e.target.value })}
              />
              <span className="req-buttons">
                <button className="primary" onClick={() => decide(r.id, true)}>
                  Approve
                </button>
                <button onClick={() => decide(r.id, false)}>Reject</button>
              </span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function SettingsDialog({
  serverMode,
  isAdmin,
  theme,
  onTheme,
  onAccountChanged,
  onClose,
}: {
  serverMode: boolean;
  isAdmin: boolean;
  theme: ThemeChoice;
  onTheme: (t: ThemeChoice) => void;
  /** The admin decided something, or your username changed: refresh what the header shows. */
  onAccountChanged: () => void;
  onClose: () => void;
}) {
  const [data, setData] = useState<AccountSettings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const load = () =>
    server
      .accountSettings()
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  useEffect(() => {
    if (serverMode) load();
  }, [serverMode]); // eslint-disable-line react-hooks/exhaustive-deps

  const limit = (k: 'username' | 'password') => data?.limits.find((l) => l.kind === k);
  const pending = (k: 'username' | 'password') => data?.requests.find((r) => r.kind === k && r.status === 'pending');
  function done(msg: string) {
    setNote(msg);
    load();
    onAccountChanged();
  }

  return (
    <Modal title="Settings" onClose={onClose}>
      <div className="card settings">
        <h2>Settings</h2>
        <Appearance theme={theme} onTheme={onTheme} />
        <section className="settings-section">
          <h3>Account</h3>
          {!serverMode ? (
            <p className="muted small">The offline sample has no accounts. With the backend you can change your username and password here.</p>
          ) : error ? (
            <p className="form-error">{error}</p>
          ) : !data ? (
            <p className="muted small">Loading…</p>
          ) : (
            <>
              <p className="muted small">
                Signed in as <b>{data.username}</b>.{' '}
                {data.needsApproval
                  ? 'Changing your username or password needs the admin’s approval; nothing changes until then.'
                  : 'As the admin, your own changes apply at once.'}
              </p>
              {note && <p className="ok-note">{note}</p>}
              <div className="settings-forms">
                <RequestForm kind="username" limit={limit('username')} pending={pending('username')} needsApproval={data.needsApproval} onDone={done} />
                <RequestForm kind="password" limit={limit('password')} pending={pending('password')} needsApproval={data.needsApproval} onDone={done} />
              </div>
              <MyRequests
                requests={data.requests}
                onCancel={(id) =>
                  server
                    .cancelRequest(id)
                    .then(() => done('Request cancelled.'))
                    .catch((err) => setError(err instanceof Error ? err.message : String(err)))
                }
              />
            </>
          )}
        </section>
        {serverMode && isAdmin && <AdminQueue onDecided={() => done('Decision saved.')} />}
      </div>
    </Modal>
  );
}
