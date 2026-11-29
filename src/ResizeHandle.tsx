import { useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type RefObject } from 'react';

// Share of the width the radar takes; the side panel gets the rest.
const DEFAULT_PCT = 52;
const MIN_PCT = 25;
const MAX_PCT = 78;
const STORAGE_KEY = 'ticket-radar:split';

const clamp = (v: number) => Math.min(MAX_PCT, Math.max(MIN_PCT, v));

function readSaved(): number {
  try {
    const v = Number(localStorage.getItem(STORAGE_KEY));
    return v ? clamp(v) : DEFAULT_PCT;
  } catch {
    return DEFAULT_PCT; // storage blocked (private window etc.): just use the default
  }
}

/** The radar's width as a percentage, remembered in this browser between visits. */
export function useSplit() {
  const [pct, setPct] = useState(readSaved);
  useEffect(() => {
    try {
      localStorage.setItem(STORAGE_KEY, String(Math.round(pct)));
    } catch {
      /* not saved; the layout still works */
    }
  }, [pct]);
  return [pct, (v: number) => setPct(clamp(v))] as const;
}

/**
 * The bar between the radar and the side panel. Drag it, use the arrow keys when it has
 * focus (Shift for bigger steps, Home/End for the limits), or double-click to reset.
 */
export function ResizeHandle({
  containerRef,
  pct,
  onChange,
}: {
  containerRef: RefObject<HTMLElement | null>;
  pct: number;
  onChange: (pct: number) => void;
}) {
  const dragging = useRef(false);
  const [active, setActive] = useState(false);

  function pctAt(clientX: number) {
    const box = containerRef.current!.getBoundingClientRect();
    return ((clientX - box.left) / box.width) * 100;
  }

  function onPointerDown(e: PointerEvent<HTMLDivElement>) {
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    dragging.current = true;
    setActive(true);
  }

  function onPointerMove(e: PointerEvent<HTMLDivElement>) {
    if (dragging.current) onChange(pctAt(e.clientX));
  }

  function stop() {
    dragging.current = false;
    setActive(false);
  }

  function onKeyDown(e: KeyboardEvent<HTMLDivElement>) {
    const step = e.shiftKey ? 10 : 2;
    const next =
      e.key === 'ArrowLeft' ? pct - step
      : e.key === 'ArrowRight' ? pct + step
      : e.key === 'Home' ? MIN_PCT
      : e.key === 'End' ? MAX_PCT
      : null;
    if (next === null) return;
    e.preventDefault();
    onChange(next);
  }

  return (
    <div
      className={`resize-handle ${active ? 'active' : ''}`}
      role="separator"
      aria-orientation="vertical"
      aria-label="Resize the radar and the side panel"
      aria-valuemin={MIN_PCT}
      aria-valuemax={MAX_PCT}
      aria-valuenow={Math.round(pct)}
      tabIndex={0}
      title="Drag to resize · double-click to reset"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={stop}
      onPointerCancel={stop}
      onDoubleClick={() => onChange(DEFAULT_PCT)}
      onKeyDown={onKeyDown}
    >
      <span className="grip" aria-hidden="true" />
    </div>
  );
}
