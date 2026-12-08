import { StrictMode, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { SignInScreen } from './Account';
import { rememberedPerson, rememberPerson, type Person } from './access';
import { server, type SessionInfo } from './api';
import type { RadarData } from './data';
import { DEMO } from './demoData';
import './styles.css';
import { applyTheme, storedTheme } from './theme';

applyTheme(storedTheme()); // before the first paint

// Sign in first, then open the radar. The API answers who is signed in (GET /api/people); its
// data needs a session. Without a reachable API the bundled sample opens instead (still behind
// a sign-in, where you pick a person, since there is no server to check passwords).

type Boot =
  | { kind: 'loading' }
  | { kind: 'signin'; offline: boolean; note?: string }
  | { kind: 'app'; data: RadarData; origin: 'api' | 'sample'; session?: SessionInfo; idleMinutes: number };

const NOTE: Record<string, string> = {
  idle: 'You were signed out after a while without activity. Sign in again to continue.',
  expired: 'Your session ended. Sign in again to continue.',
  'signed-out': 'You are signed out.',
};

function Root() {
  const [boot, setBoot] = useState<Boot>({ kind: 'loading' });
  const [idleMinutes, setIdleMinutes] = useState(30);

  function open(session: SessionInfo, minutes = idleMinutes) {
    server
      .radar()
      .then((data) => setBoot({ kind: 'app', data, origin: 'api', session, idleMinutes: minutes }))
      .catch(() => setBoot({ kind: 'signin', offline: false, note: NOTE.expired }));
  }

  useEffect(() => {
    server
      .people()
      .then((r) => {
        setIdleMinutes(r.idleMinutes ?? 30);
        if (r.session?.account) open(r.session, r.idleMinutes ?? 30);
        else setBoot({ kind: 'signin', offline: false });
      })
      .catch(() => {
        // No API: the bundled sample, offline.
        if (rememberedPerson()) setBoot({ kind: 'app', data: DEMO, origin: 'sample', idleMinutes: 30 });
        else setBoot({ kind: 'signin', offline: true });
      });
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  if (boot.kind === 'loading') return <p className="loading">Loading…</p>;
  if (boot.kind === 'signin')
    return (
      <SignInScreen
        offline={boot.offline}
        note={boot.note}
        onSession={(s) => open(s)}
        onPickOffline={(p: Person) => {
          rememberPerson(p);
          setBoot({ kind: 'app', data: DEMO, origin: 'sample', idleMinutes: 30 });
        }}
      />
    );
  return (
    <App
      key={boot.session?.account ?? 'offline'}
      initial={boot.data}
      origin={boot.origin}
      initialSession={boot.session}
      idleMinutes={boot.idleMinutes}
      onSignedOut={(why) => {
        if (boot.origin === 'sample') rememberPerson(null);
        setBoot({ kind: 'signin', offline: boot.origin === 'sample', note: NOTE[why] });
      }}
    />
  );
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <Root />
  </StrictMode>,
);
