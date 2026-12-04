import type { Permit } from './access';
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
  /** Shown in the side panel: pops the card out into its own window. */
  onExpand?: () => void;
  /** Only with the backend: Claude drafts the build tickets. */
  claude?: { budget: ClaudeBudget; onDraft: () => Promise<void> };
  /** Whether the signed-in person may decide, confirm assumptions and draft (Product only). */
  permit?: Permit;
}

/** "Drafted by …" and the button to (re)draft with Claude, with this month's spend. */
function ClaudeDraft({
  idea,
  budget,
  onDraft,
  locked,
  permit,
}: {
  idea: Idea;
  budget: ClaudeBudget;
  onDraft: () => Promise<void>;
  locked: boolean;
  permit: Permit;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const overBudget = budget.spentUsd >= budget.capUsd;
  const disabledWhy = !budget.configured
    ? 'Claude is not set up on this server (ANTHROPIC_API_KEY).'
    : overBudget
      ? 'This month’s Claude budget is used up.'
      : locked
        ? 'The decision is final; the tickets can no longer change.'
        : permit.ok
          ? null
          : (permit.why ?? null);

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

const DECISION_HELP: Record<Decision, string> = {
  go: 'Approve: the planned tickets are published for the teams, with implementation suggestions.',
  validate: 'Not yet: ask the owners to confirm the assumptions first. Tickets stay drafts.',
  pass: 'Don’t build it. The idea and its evaluation are kept for comparing future ideas.',
};

/** A small ⓘ that explains a number in plain words (hover, focus or tap). */
export function Info({ text }: { text: string }) {
  return (
    <span className="info" tabIndex={0} role="note" aria-label={text} data-tip={text}>
      i
    </span>
  );
}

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

export function DecisionCard({
  idea,
  history,
  sources,
  confirmed,
  decision,
  onToggleAssumption,
  onDecide,
  claude,
  effort,
  effortModel,
  onExpand,
  permit = { ok: true },
}: Props) {
  const ev = evaluateIdea(idea, history, sources, confirmed, effort);
  const ticketDays = new Map(effort?.tickets.map((t) => [t.id, t]));
  const finished = decision === 'go' || decision === 'pass';
  const ticketCount = idea.tickets.length;

  const revenueText = ev.revenue ? `${formatUsd(ev.revenue.low)} – ${formatUsd(ev.revenue.high)}` : 'Not enough history';
  const clearsBar = ev.revenue ? ev.revenue.high >= MIN_ANNUAL_REVENUE : null;
  const weeksText =
    ev.weeks === null ? '—' : ev.weeksP90 !== null && ev.weeksP90 > ev.weeks ? `${ev.weeks}–${ev.weeksP90} weeks` : `${ev.weeks} weeks`;

  return (
    <div className="card decision">
      <div className="decision-head">
        <h2>{idea.title}</h2>
        <div className="decision-actions">
          <span className={`rec rec-${ev.recommendation}`}>{REC_LABEL[ev.recommendation]}</span>
          {onExpand && (
            <button className="expand ghost" onClick={onExpand} title="Open in a larger window" aria-label="Open in a larger window">
              ⤢
            </button>
          )}
        </div>
      </div>
      <p className="muted pitch">{idea.pitch}</p>

      {/* The number the decision turns on, on its own. */}
      <div className={`hero ${clearsBar === null ? '' : clearsBar ? 'hero-ok' : 'hero-low'}`}>
        <div className="hero-label">
          Predicted annual revenue
          <Info text="What similar past projects earn per year once shipped, weighted toward the most similar ones. A range, not a promise: it widens when those projects disagree or there are few of them. Revenue, not profit." />
        </div>
        <div className="hero-value">{revenueText}</div>
        <div className="hero-note">
          {ev.revenue ? (
            <>
              From {ev.similar.length} similar past project{ev.similar.length === 1 ? '' : 's'}.{' '}
              {clearsBar ? 'Clears' : 'Below'} the {formatUsd(MIN_ANNUAL_REVENUE)}/year bar for going ahead.
            </>
          ) : (
            'Fewer than 2 similar shipped projects, so no range yet. Add customer demand data.'
          )}
        </div>
      </div>

      <div className="tiles tiles-2">
        <div className="tile">
          <div className="tile-label">
            How long it takes
            <Info
              text={
                effort
                  ? 'Likely – cautious: the longest chain of tickets that must happen one after another, using each ticket’s predicted days. Most projects finish near the first number; few go past the second.'
                  : 'The average length of similar past projects. With the backend running, a model trained on finished tickets estimates it instead.'
              }
            />
          </div>
          <div className="tile-value">{weeksText}</div>
          <div className="tile-note">{effort ? 'Learned from 1,800 finished tickets' : 'Average of similar projects'}</div>
        </div>
        <div className="tile">
          <div className="tile-label">
            Technical risk
            <Info text="High feasibility means nothing in the way. It drops when a table the plan reads is being migrated, a column it needs has disappeared, or a similar project was cancelled." />
          </div>
          <div className="tile-value">
            {ev.feasibility} feasibility
            <span className={`meter meter-${ev.feasibility.toLowerCase()}`}>
              <i />
              <i />
              <i />
            </span>
          </div>
          <div className="tile-note">{ev.risks.length ? `${ev.risks.length} risk${ev.risks.length === 1 ? '' : 's'} below` : 'No risks found'}</div>
        </div>
      </div>

      <p className={`reason reason-${ev.recommendation}`}>
        <strong>{REC_LABEL[ev.recommendation]}.</strong> {ev.reason}
      </p>

      {ev.risks.length > 0 && (
        <div className="section">
          <h3>Risks</h3>
          <ul className="plain">
            {ev.risks.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </div>
      )}

      {idea.assumptions.length > 0 && (
        <div className="section">
          <h3>
            Before deciding, confirm
            <Info text="What has to be true for the revenue to happen. The owner ticks it once checked; the recommendation stays “Validate first” until all are confirmed." />
          </h3>
          <ul className="assumptions">
            {idea.assumptions.map((a, i) => (
              <li key={a.text}>
                <label>
                  <input
                    type="checkbox"
                    checked={!!confirmed[i]}
                    disabled={finished || !permit.ok}
                    title={permit.ok ? undefined : permit.why}
                    onChange={() => onToggleAssumption(i)}
                  />
                  <span>{a.text}</span>
                </label>
                <span className={`owner ${confirmed[i] ? 'ok' : ''}`}>{confirmed[i] ? `Confirmed by ${a.owner}` : `${a.owner} to confirm`}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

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
                disabled={!permit.ok}
                title={permit.ok ? DECISION_HELP[d] : permit.why}
              >
                {d === 'go' ? 'Go' : d === 'validate' ? 'Validate first' : 'Pass'}
              </button>
            ))}
          </div>
          <p className="fineprint center">
            {permit.ok ? 'The highlighted button is the recommendation. You decide.' : `The highlighted button is the recommendation. ${permit.why}`}
          </p>
        </>
      )}

      <h3 className="more">More detail</h3>

      <details open={!!idea.draftedModel || undefined}>
        <summary>
          The plan: {ticketCount} ticket{ticketCount === 1 ? '' : 's'} from Idea to Prod
        </summary>
        {claude && <ClaudeDraft key={idea.id} idea={idea} budget={claude.budget} onDraft={claude.onDraft} locked={finished} permit={permit} />}
        <table className="evidence">
          <thead>
            <tr>
              <th>Ticket</th>
              <th>Kind of work</th>
              <th>What to do</th>
              <th title="Tickets that must finish first">Waits for</th>
              {effort && <th title="Predicted working days: likely – cautious">Days</th>}
            </tr>
          </thead>
          <tbody>
            {idea.tickets.map((t) => (
              <tr key={t.id}>
                <td>{t.id}</td>
                <td>
                  <span className="area" title={t.area}>
                    {AREA_SHORT[t.area]}
                  </span>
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

      <details>
        <summary>Where the revenue range comes from</summary>
        <table className="evidence">
          <thead>
            <tr>
              <th>Similar past project</th>
              <th title="How many of the idea’s tags it shares">Match</th>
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

      {effort && effortModel && <ModelAccuracy model={effortModel} />}

      <p className="fineprint">Sample data only: every project, table and number here is fictional.</p>
    </div>
  );
}
