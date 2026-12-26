import { useState } from 'react';
import { Plus, X } from 'lucide-react';
import { ContextLimits, exactTokens } from './ContextLimits';
import { Button } from './ui/button';
import { money, number, type Data, type SessionView } from '@/lib/api';

/** What the model has read, what stays pinned, and what the task has used. */
export function ReviewContext({
  view,
  model,
  editable,
  started,
  request,
  onCompact,
  onBudget,
}: {
  view?: SessionView;
  model: string;
  editable: boolean;
  /** The conversation has something to shorten. */
  started: boolean;
  request: (path: string, method: string, body: unknown) => Promise<SessionView | undefined>;
  onCompact: () => void;
  onBudget: () => void;
}) {
  const [pin, setPin] = useState('');
  const ctx = view?.context || {};
  const usage = view?.state?.usage || {};
  const fraction = ctx.fraction_with_output || 0;
  return (
    <>
      <section>
        <div className="row-between">
          <h2>Working context</h2>
          <span className="pill">{ctx.source === 'provider_count' ? 'Counted' : 'Estimate'}</span>
        </div>
        <div className="context-number">
          {exactTokens(ctx.input_tokens)}
          <span> / {exactTokens(ctx.working_context_limit)} tokens</span>
        </div>
        <div
          className="context-meter"
          role="meter"
          aria-label="Working context used"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.min(100, Math.max(0, Math.round(fraction * 100)))}
          aria-valuetext={Math.round(fraction * 100) + ' percent with output allowance'}
        >
          {Object.entries(ctx.breakdown_estimated_tokens || {}).map(([key, value], i) => (
            <span
              key={key}
              title={key}
              style={{
                width:
                  Math.max(0, (+String(value) / (ctx.working_context_limit || 32768)) * 100) + '%',
                background: [
                  'var(--good)',
                  'var(--warn)',
                  'var(--code-name)',
                  'var(--soft)',
                  'var(--bad)',
                  'var(--ink)',
                ][i % 6],
              }}
            />
          ))}
        </div>
        <div className="context-caption">
          {Math.round(fraction * 100)}% with output allowance
          {' · '}
          {ctx.context_limits?.mode === 'manual'
            ? 'Manual budget'
            : ctx.context_limits?.mode === 'auto'
              ? 'Automatic budget'
              : 'Configured budget'}
        </div>
        <ContextLimits
          limits={ctx.context_limits}
          workingTokens={ctx.working_context_limit}
          outputReserve={ctx.output_allowance}
        />
        <div className="context-breakdown">
          {Object.entries(ctx.breakdown_estimated_tokens || {})
            .filter(([, n]) => Number(n) > 0)
            .map(([k, n]) => (
              <div key={k}>
                <span>{k.replaceAll('_', ' ')}</span>
                <span>{number(Number(n))}</span>
              </div>
            ))}
        </div>
        <Button
          variant="ghost"
          className="text-button"
          size="sm"
          disabled={!editable || !started}
          onClick={() => onCompact()}
        >
          Shorten the conversation
        </Button>
      </section>
      <section>
        <div className="row-between">
          <h2>Pinned files</h2>
        </div>
        {(ctx.pinned_files || []).map((p: string) => (
          <div className="pin-row" key={p}>
            <code>{p}</code>
            <button
              disabled={!editable}
              aria-label={'Drop ' + p}
              onClick={() => request('/context', 'POST', { action: 'drop', target: p })}
            >
              <X size={16} />
            </button>
          </div>
        ))}
        {!ctx.pinned_files?.length && (
          <p className="muted small">Smok reads a pinned file with every message.</p>
        )}
        <form
          className="pin-form"
          onSubmit={(e) => {
            e.preventDefault();
            request('/context', 'POST', { action: 'pin', target: pin }).then((result) => {
              if (result) setPin('');
            });
          }}
        >
          <input
            aria-label="Pin file path"
            placeholder="path/to/file"
            value={pin}
            onChange={(e) => setPin(e.target.value)}
          />
          <Button size="icon" variant="outline" aria-label="Pin file" disabled={!editable || !pin}>
            <Plus size={18} />
          </Button>
        </form>
        <details className="context-groups">
          <summary>
            History groups <span>{ctx.groups?.length || 0}</span>
          </summary>
          {(ctx.groups || []).slice(-30).map((g: Data) => (
            <div key={g.id}>
              <span>
                {g.id} · {number(g.estimated_tokens)} tokens
              </span>
              <button
                disabled={!editable}
                aria-label={'Drop ' + g.id}
                onClick={() => request('/context', 'POST', { action: 'drop', target: g.id })}
              >
                Drop
              </button>
            </div>
          ))}
        </details>
      </section>
      <section>
        <div className="row-between">
          <h2>Model routing</h2>
        </div>
        <div className="routing-row">
          <span>{model.split('/').slice(1).join('/')}</span>
          <span className="small muted">Active</span>
        </div>
        {(view?.team?.ladder || []).map((m: string, i: number) => (
          <div className="ladder-row" key={m}>
            {i + 1}
            <span>{m}</span>
          </div>
        ))}
        {!view?.team?.ladder?.length && (
          <p className="muted small">
            Using the selected model. Role routes follow your team configuration.
          </p>
        )}
      </section>
      <section className="session-cost">
        <div className="row-between">
          <h2>Used by this task</h2>
        </div>
        <div className="cost-total">{money(usage.known_cost_usd)}</div>
        <div className="small muted">
          {usage.unpriced_requests
            ? `${usage.unpriced_requests} unpriced requests · total incomplete`
            : 'Recorded API cost · configured prices'}
        </div>
        <div className="usage-grid">
          <div>
            <strong>{number(usage.input_tokens)}</strong>
            <span>Input tokens</span>
          </div>
          <div>
            <strong>{number(usage.output_tokens)}</strong>
            <span>Output tokens</span>
          </div>
        </div>
        <div className="small muted">
          {usage.requests || 0} requests · {usage.estimated_requests || 0} estimated
        </div>
        <details className="context-groups">
          <summary>Next request estimate</summary>
          {(view?.estimates || []).map((m: Data) => (
            <div key={m.model}>
              <span>{m.model}</span>
              <strong>
                {m.estimated_request_usd === null ? 'Unpriced' : money(m.estimated_request_usd)}
              </strong>
            </div>
          ))}
        </details>
        <Button
          variant="ghost"
          size="sm"
          className="text-button"
          disabled={!editable}
          onClick={() => onBudget()}
        >
          Set limits
        </Button>
      </section>
      <div className="context-brand">
        Small dragon. Serious work.
        <img src="/brand/dragon_mascot_512.png" alt="" />
      </div>
    </>
  );
}
