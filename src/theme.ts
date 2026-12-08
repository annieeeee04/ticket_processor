import { useEffect, useState } from 'react';

// Light or dark pages. The choice is kept in this browser (it's about the screen, not the
// account), and applied before the first render so the page never flashes the wrong colours.
// Every colour, the map's included, comes from CSS variables in styles.css, so switching is
// one attribute on <html>. Both palettes keep states apart by shape and text as well as hue,
// for people who don't see every colour.

export type ThemeChoice = 'dark' | 'light' | 'system';
const KEY = 'radar-theme';

export function storedTheme(): ThemeChoice {
  try {
    const v = localStorage.getItem(KEY);
    return v === 'light' || v === 'dark' || v === 'system' ? v : 'dark';
  } catch {
    return 'dark';
  }
}

function resolved(choice: ThemeChoice): 'dark' | 'light' {
  if (choice !== 'system') return choice;
  return window.matchMedia?.('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
}

export function applyTheme(choice: ThemeChoice) {
  document.documentElement.dataset.theme = resolved(choice);
}

export function useTheme(): [ThemeChoice, (c: ThemeChoice) => void] {
  const [choice, setChoice] = useState(storedTheme);
  useEffect(() => {
    applyTheme(choice);
    if (choice !== 'system') return;
    const mq = window.matchMedia?.('(prefers-color-scheme: light)');
    const follow = () => applyTheme('system');
    mq?.addEventListener('change', follow);
    return () => mq?.removeEventListener('change', follow);
  }, [choice]);
  return [
    choice,
    (c) => {
      setChoice(c);
      try {
        localStorage.setItem(KEY, c);
      } catch {
        // private mode: kept for this visit only
      }
    },
  ];
}
