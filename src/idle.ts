import { useEffect, useRef, useState } from 'react';

// Signing out after a while without activity. Activity is what a person does (pointer, keys,
// scrolling, touch), not the page's own background refreshes. While someone is active the
// page tells the server every few minutes (a keepalive), so the server's session, which ends
// on its own after the same idle time, stays open. Several tabs share the last activity time,
// so working in one tab keeps the others signed in.

const SHARED_KEY = 'radar-last-active';
const KEEPALIVE_EVERY = 5 * 60_000;
const WARN_BEFORE = 60_000;
const ACTIVITY = ['pointerdown', 'keydown', 'wheel', 'touchstart', 'mousemove'] as const;

function shared(): number {
  try {
    return Number(localStorage.getItem(SHARED_KEY)) || 0;
  } catch {
    return 0;
  }
}

/**
 * Returns the seconds left before signing out once the warning is due (null before that) and
 * a function that counts as activity (the warning's "Stay signed in").
 */
export function useIdleSignOut({
  minutes,
  enabled,
  onIdle,
  keepalive,
}: {
  minutes: number;
  enabled: boolean;
  onIdle: () => void;
  keepalive?: () => Promise<unknown>;
}) {
  const last = useRef(Date.now());
  const lastSent = useRef(Date.now());
  const lastShared = useRef(0);
  const [secondsLeft, setSecondsLeft] = useState<number | null>(null);
  const onIdleRef = useRef(onIdle);
  onIdleRef.current = onIdle;
  const keepaliveRef = useRef(keepalive);
  keepaliveRef.current = keepalive;

  function active() {
    const now = Date.now();
    last.current = now;
    setSecondsLeft(null);
    if (now - lastShared.current > 15_000) {
      lastShared.current = now;
      try {
        localStorage.setItem(SHARED_KEY, String(now));
      } catch {
        // private mode: each tab keeps its own time
      }
    }
    if (keepaliveRef.current && now - lastSent.current > KEEPALIVE_EVERY) {
      lastSent.current = now;
      keepaliveRef.current().catch(() => {}); // a 401 is handled by whoever called the API next
    }
  }
  const activeRef = useRef(active);
  activeRef.current = active;

  useEffect(() => {
    if (!enabled) return;
    last.current = Date.now();
    lastSent.current = Date.now();
    const limit = minutes * 60_000;
    let lastMove = 0;
    const onActivity = (e: Event) => {
      if (e.type === 'mousemove') {
        const now = Date.now();
        if (now - lastMove < 5000) return; // mousemove fires a lot; once in 5 s is enough
        lastMove = now;
      }
      activeRef.current();
    };
    const check = () => {
      const idle = Date.now() - Math.max(last.current, shared());
      if (idle >= limit) {
        setSecondsLeft(null);
        onIdleRef.current();
      } else if (idle >= limit - WARN_BEFORE) {
        setSecondsLeft(Math.ceil((limit - idle) / 1000));
      } else {
        setSecondsLeft(null);
      }
    };
    for (const name of ACTIVITY) window.addEventListener(name, onActivity, { passive: true });
    document.addEventListener('visibilitychange', check); // timers sleep in hidden tabs
    const timer = setInterval(check, 1000);
    return () => {
      for (const name of ACTIVITY) window.removeEventListener(name, onActivity);
      document.removeEventListener('visibilitychange', check);
      clearInterval(timer);
    };
  }, [enabled, minutes]);

  return { secondsLeft, stay: () => activeRef.current() };
}
