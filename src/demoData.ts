// The fictional seed shared with the backend. Used as the offline fallback and by tests.
import seed from '../seed/demo.json';
import type { RadarData } from './data';

export const DEMO = seed as RadarData;
export const SOURCES = DEMO.sources;
export const EXISTING_TICKETS = DEMO.tickets;
export const HISTORY = DEMO.history;
