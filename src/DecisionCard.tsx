import { useState } from 'react';
import type { ClaudeBudget, ServerEffort, ServerModel } from './api';
import { AREA_SHORT, type HistoricalProject, type Idea, type Source } from './data';
import { evaluateIdea, formatUsd, MIN_ANNUAL_REVENUE, type Recommendation } from './evaluate';

export type Decision = 'go' | 'validate' | 'pass';

interface Props {
  idea: Idea;
  history: HistoricalProject[];
  sources: Source[];
  confirmed: boolean[];
  decision?: Decision;
  onToggleAssumption: (index: number) => void;
  onDecide: (decision: Decision, recommendation: Recommendation) => void;
  /** Only with the backend: the effort model's P50 / P90 estimate for this idea's tickets. */
  effort?: ServerEffort;
  /** The effort model in use and how it scored on held-out projects. */
  effortModel?: ServerModel;
  /** Only with the backend: Claude drafts the build tickets. */
  claude?: { budget: ClaudeBudget; onDraft: () => Promise<void> };
}

/** "Drafted by …" and the button to (re)draft with Claude, with this month's spend. */
function ClaudeDraft({ idea, budget, onDraft, locked }: { idea: Idea; budget: ClaudeBudget; onDraft: () => Promise<void>; locked: boolean }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const overBudget = budget.spentUsd >= budget.capUsd;
  const disabledWhy = !budget.configured
    ? 'Claude is not set up on this server (ANTHROPIC_API_KEY).'
    : overBudget
      ? 'This month’s Claude budget is used up.'
      : locked
        ? 'The decision is final; the tickets can no longer change.'
        : null;

  function run() {
    setBusy(true);
    setError(null);
    onDraft()
      .catch((err) => setError(err instanceof Error ? err.message : String(err)))
      .finally(() => setBusy(false));
  }

  return (
    <div className="claude-draft">
      <span className="muted">
        {idea.draftedModel ? (
          <>
            Build tickets drafted by <strong>Claude</strong> ({idea.draftedModel}), checked against the catalog.
          </>
        ) : (
          'Build tickets come from the team workflow template.'
        )}
      </span>
      <button onClick={run} disabled={busy || !!disabledWhy} title={disabledWhy ?? `Uses ${budget.model}`}>
        {busy ? 'Claude is drafting…' : idea.draftedModel ? 'Redraft with Claude' : 'Draft tickets with Claude'}
      </button>
      <span className="fineprint">
        {disabledWhy ?? `Claude spend this month: $${budget.spentUsd.toFixed(2)} of $${budget.capUsd.toFixed(2)}`}
      </span>
      {error && <span className="draft-error">{error}</span>}
    </div>
  );
}

const REC_LABEL: Record<Recommendation, string> = {
  go: 'Recommend: Go',
  validate: 'Recommend: Validate first',
  pass: 'Recommend: Pass',
  insufficient: 'Not enough information',
};

const DECISION_LABEL: Record<Decision, string> = {
  go: 'Approved — tickets sent to agents',
  validate: 'Validating — assumptions sent to owners',
  pass: 'Passed — kept on record',
};

const CANDIDATE_LABEL: Record<string, string> = {
  baseline: 'Per-area typical time (no learning)',
  loglinear: 'Linear model on log days',
  gbr: 'Gradient-boosted trees',
};

const pct = (x: number) => `${Math.round(x * 100)}%`;

/** How well each candidate predicted the newest past projects, so a PM can judge the estimate. */
function ModelAccuracy({ model }: { model: ServerModel }) {
  const { split, candidates, chosen } = model.metrics;
  if (!split || !candidates) return null;
  return (
    <details>
      <summary>How accurate is the effort estimate?</summary>
      <p className="muted small">
        Trained on {split.trainRows} finished tickets from before {split.testFrom}, then tested on the {split.testProjects} newest
        projects ({split.testRows} tickets) it had never seen. The estimate on this card uses{' '}
        <strong>{CANDIDATE_LABEL[chosen ?? ''] ?? model.version}</strong>.
      </p>
      <table className="evidence accuracy">
        <thead>
          <tr>
            <th rowSpan={2}>Model</th>
            <th colSpan={3}>Whole project (what you decide on)</th>
            <th colSpan={3}>Single ticket</th>
          </tr>
          <tr>
            <th title="Average gap between the likely (P50) estimate and the actual length">Off by</th>
            <th title="Share of likely (P50) estimates within ±25% of the actual">Within ±25%</th>
            <th title="Share that finished within the cautious (P90) estimate; about 90% is right, much more means too cautious">Within P90</th>
            <th>Off by</th>
            <th>Within ±25%</th>
            <th>Within P90</th>
          </tr>
        </thead>
        <tbody>
          {/* Simplest first (Postgres JSONB doesn't keep key order). */}
          {Object.entries(candidates)
            .sort(([a], [b]) => Object.keys(CANDIDATE_LABEL).indexOf(a) - Object.keys(CANDIDATE_LABEL).indexOf(b))
            .map(([kind, s]) => (
            <tr key={kind} className={kind === chosen ? 'chosen' : ''}>
              <td>
                {CANDIDATE_LABEL[kind] ?? kind}
                {kind === chosen ? ' ✓' : ''}
              </td>
              <td>{s.project.maeWeeks} wk</td>
              <td>{pct(s.project.pred25)}</td>
              <td>{pct(s.project.p90Coverage)}</td>
              <td>{s.maeDays} d</td>
              <td>{pct(s.pred25)}</td>
              <td>{pct(s.p90Coverage)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="fineprint">
        A model is used only if it beats the per-area typical time on held-out projects (quantile loss); when two are about
        as good, the simpler one is kept. R² is not used: it compares with guessing the overall average, a bar that is too
        easy here. Sample data only.
      </p>
    </details>
  );
}

export function DecisionCard({ idea, history, sources, confirmed, decision, onToggleAssumption, onDecide, claude, effort, effortModel }: Props) {
  const ev = evaluateIdea(idea, history, sources, confirmed, effort);
  const ticketDays = new Map(effort?.tickets.map((t) => [t.id, t]));
  const finished = decision === 'go' || decision === 'pass';
  const ticketCount = idea.tickets.length;

  return (
    <div className="card decision">
      <div className="decision-head">
        <h2>{idea.title}</h2>
        <span className={`rec rec-${ev.recommendation}`}>{REC_LABEL[ev.recommendation]}</span>
      </div>
      <p className="muted">{idea.pitch}</p>

      <div className="tiles">
        <div className="tile">
          <div className="tile-label">Estimated annual revenue</div>
          <div className="tile-value">
            {ev.revenue ? `${formatUsd(ev.revenue.low)}–${formatUsd(ev.revenue.high)}` : '—'}
          </div>
          <div className="tile-note">
            Weighted by similarity across {ev.similar.length} past project{ev.similar.length === 1 ? '' : 's'} · bar is {formatUsd(MIN_ANNUAL_REVENUE)}
          </div>
        </div>
        <div className="tile">
          <div className="tile-label">Technical feasibility</div>
          <div className="tile-value">
            {ev.feasibility}
            <span className={`meter meter-${ev.feasibility.toLowerCase()}`}>
              <i />
              <i />
              <i />
            </span>
          </div>
          <div className="tile-note">{ev.risks.length} risk{ev.risks.length === 1 ? '' : 's'} found</div>
        </div>
        <div className="tile">
          <div className="tile-label">Estimated effort</div>
          <div className="tile-value">
            {ev.weeks === null ? '—' : ev.weeksP90 !== null && ev.weeksP90 > ev.weeks ? `${ev.weeks}–${ev.weeksP90} weeks` : `${ev.weeks} weeks`}
          </div>
          <div className="tile-note">
            {effort ? (
              <span title={`Critical path through the tickets. Model ${effort.model}, trained on finished tickets.`}>
                Likely–cautious (P50–P90) from the effort model ·{' '}
              </span>
            ) : (
              'Average of similar projects · '
            )}
            {ticketCount} {decision === 'go' ? 'tickets published' : decision === 'pass' ? 'tickets, not created' : 'draft tickets on the radar'}
          </div>
        </div>
      </div>

      <p className="reason">{ev.reason}</p>

      <h3>Assumptions to confirm</h3>
      <ul className="assumptions">
        {idea.assumptions.map((a, i) => (
          <li key={a.text}>
            <label>
              <input type="checkbox" checked={!!confirmed[i]} disabled={finished} onChange={() => onToggleAssumption(i)} />
              <span>{a.text}</span>
            </label>
            <span className={`owner ${confirmed[i] ? 'ok' : ''}`}>{confirmed[i] ? `Confirmed by ${a.owner}` : `${a.owner} to confirm`}</span>
          </li>
        ))}
      </ul>

      {ev.risks.length > 0 && (
        <>
          <h3>Risks</h3>
          <ul className="plain">
            {ev.risks.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </>
      )}

      {claude && <ClaudeDraft key={idea.id} idea={idea} budget={claude.budget} onDraft={claude.onDraft} locked={finished} />}

      <details open={!!idea.draftedModel || undefined}>
        <summary>Planned tickets ({ticketCount})</summary>
        <table className="evidence">
          <thead>
            <tr>
              <th>Ticket</th>
              <th>Area</th>
              <th>What to do</th>
              <th>After</th>
              {effort && <th title="Predicted working days: likely (P50) – cautious (P90)">Days</th>}
            </tr>
          </thead>
          <tbody>
            {idea.tickets.map((t) => (
              <tr key={t.id}>
                <td>{t.id}</td>
                <td>
                  <span className="area">{AREA_SHORT[t.area]}</span>
                </td>
                <td>{t.title}</td>
                <td>{t.after?.join(', ') ?? '—'}</td>
                {effort && (
                  <td className="days">{ticketDays.has(t.id) ? `${ticketDays.get(t.id)!.p50Days}–${ticketDays.get(t.id)!.p90Days}` : '—'}</td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </details>

      {effort && effortModel && <ModelAccuracy model={effortModel} />}

      <details>
        <summary>Evidence: similar past projects</summary>
        <table className="evidence">
          <thead>
            <tr>
              <th>Project</th>
              <th>Match</th>
              <th>Revenue / yr</th>
              <th>Weeks</th>
            </tr>
          </thead>
          <tbody>
            {ev.similar.map(({ project, score }) => (
              <tr key={project.id}>
                <td>{project.name}</td>
                <td>{Math.round(score * 100)}%</td>
                <td>{formatUsd(project.annualRevenue)}</td>
                <td>{project.weeks}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>

      {finished ? (
        <div className={`decided decided-${decision}`}>{DECISION_LABEL[decision!]}</div>
      ) : (
        <>
          {decision === 'validate' && <div className="decided decided-validate">{DECISION_LABEL.validate}</div>}
          <div className="buttons">
            {(['go', 'validate', 'pass'] as Decision[]).map((d) => (
              <button
                key={d}
                className={ev.recommendation === d ? 'primary' : ''}
                onClick={() => onDecide(d, ev.recommendation)}
              >
                {d === 'go' ? 'Go' : d === 'validate' ? 'Validate first' : 'Pass'}
              </button>
            ))}
          </div>
        </>
      )}
      <p className="fineprint">Revenue is an estimate of annual revenue, not profit. Sample data only.</p>
    </div>
  );
}
