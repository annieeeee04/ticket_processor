import type { HistoricalProject, Idea, Source } from './data';

export type Recommendation = 'go' | 'validate' | 'pass' | 'insufficient';
export type Feasibility = 'High' | 'Medium' | 'Low';

export interface Evaluation {
  similar: { project: HistoricalProject; score: number }[];
  revenue: { low: number; high: number } | null;
  weeks: number | null;
  feasibility: Feasibility;
  risks: string[];
  recommendation: Recommendation;
  reason: string;
}

// Ideas whose best case earns less than this per year are recommended to pass.
export const MIN_ANNUAL_REVENUE = 50_000;
const SIMILARITY_THRESHOLD = 0.25;
const LEVELS: Feasibility[] = ['High', 'Medium', 'Low'];

function jaccard(a: string[], b: string[]): number {
  const setB = new Set(b);
  const shared = a.filter((t) => setB.has(t)).length;
  return shared / new Set([...a, ...b]).size;
}

export function formatUsd(n: number): string {
  if (n === 0) return '$0';
  return n >= 1000 ? `$${Math.round(n / 1000)}k` : `$${n}`;
}

export function evaluateIdea(
  idea: Idea,
  history: HistoricalProject[],
  sources: Source[],
  confirmed: boolean[],
): Evaluation {
  const scored = history
    .map((project) => ({ project, score: jaccard(idea.tags, project.tags) }))
    .filter((s) => s.score >= SIMILARITY_THRESHOLD)
    .sort((a, b) => b.score - a.score);

  const shipped = scored.filter((s) => s.project.outcome === 'shipped').slice(0, 3);
  const cancelled = scored.filter((s) => s.project.outcome === 'cancelled');

  const risks: string[] = [];
  let drop = 0;

  const uses = idea.tickets.flatMap((t) => t.uses);
  for (const src of sources) {
    const mine = uses.filter((u) => u.source === src.id);
    if (mine.length === 0) continue;
    if (src.migratingTo) {
      risks.push(`${src.name} is being migrated from ${src.system} to ${src.migratingTo}`);
      drop = Math.max(drop, 1);
    }
    // Columns the plan reads that no longer exist (an upstream team removed or renamed them).
    const missing = [...new Set(mine.flatMap((u) => u.columns))].filter((c) => !src.columns.includes(c));
    if (missing.length) {
      risks.push(`${src.name} no longer has ${missing.join(', ')}; the plan reads ${missing.length > 1 ? 'them' : 'it'}`);
      drop = 2;
    }
  }
  if (cancelled.length > 0) {
    risks.push(`Similar project cancelled before: ${cancelled.map((c) => c.project.name).join(', ')}`);
    drop = Math.min(drop + 1, 2);
  }
  const feasibility = LEVELS[Math.min(drop, 2)];

  if (shipped.length < 2) {
    return {
      similar: shipped,
      revenue: null,
      weeks: null,
      feasibility,
      risks,
      recommendation: 'insufficient',
      reason: 'Fewer than 2 similar shipped projects. The PM needs to add customer demand data before an estimate is useful.',
    };
  }

  const revenues = shipped.map((s) => s.project.annualRevenue);
  const revenue = { low: Math.min(...revenues), high: Math.max(...revenues) };
  const weeks = Math.round(shipped.reduce((sum, s) => sum + s.project.weeks, 0) / shipped.length);
  const unconfirmed = idea.assumptions.filter((_, i) => !confirmed[i]);

  let recommendation: Recommendation;
  let reason: string;
  if (revenue.high < MIN_ANNUAL_REVENUE) {
    recommendation = 'pass';
    reason = `Similar projects earned ${formatUsd(revenue.low)}–${formatUsd(revenue.high)} a year, below the ${formatUsd(MIN_ANNUAL_REVENUE)} bar for about ${weeks} engineering weeks.`;
  } else if (feasibility === 'Low') {
    recommendation = 'validate';
    reason = 'Revenue looks worth it, but technical risk is high. Resolve the risks first.';
  } else if (unconfirmed.length > 0) {
    recommendation = 'validate';
    reason = `Revenue looks worth it. ${unconfirmed.length} assumption${unconfirmed.length > 1 ? 's' : ''} still need${unconfirmed.length > 1 ? '' : 's'} an owner to confirm.`;
  } else {
    recommendation = 'go';
    reason = 'Revenue clears the bar and all assumptions are confirmed.';
  }

  return { similar: shipped, revenue, weeks, feasibility, risks, recommendation, reason };
}
