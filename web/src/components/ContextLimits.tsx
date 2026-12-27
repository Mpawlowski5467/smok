import type { ContextLimitsData } from '@/lib/api';

export const exactTokens = (value?: number | null) =>
  typeof value === 'number' && Number.isFinite(value)
    ? new Intl.NumberFormat('en-US').format(value)
    : 'Unknown';

export function contextDescription(limits?: ContextLimitsData) {
  if (!limits) return 'Context capacity has not been reported.';
  return `Working context ${exactTokens(limits.working_tokens)} tokens. Model capacity ${exactTokens(limits.model_max_tokens)}${limits.model_max_tokens == null ? '.' : ' tokens.'}`;
}

export function ContextLimits({
  limits,
  workingTokens,
  outputReserve,
}: {
  limits?: ContextLimitsData;
  workingTokens?: number;
  outputReserve?: number;
}) {
  const cliDefault = /^(Installed Codex model catalog|Codex model\/list):/.test(
    limits?.runtime_configured_source || '',
  );
  const rows = [
    ['Model capacity', limits?.model_max_tokens, limits?.model_max_source],
    ['Last reported allocation', limits?.runtime_context_tokens, limits?.runtime_source],
    [
      cliDefault ? 'CLI default context' : 'Runtime configured',
      limits?.runtime_configured_tokens,
      limits?.runtime_configured_source,
    ],
    ['Requested for next call', limits?.requested_context_tokens, null],
    [limits?.tested ? 'Tested ceiling' : 'Manual ceiling', limits?.manual_context_tokens, null],
    [
      'Smok working budget',
      limits?.working_tokens ?? workingTokens,
      limits?.tested && limits.source === 'Manual working budget'
        ? 'Smok’s tested settings for this model'
        : limits?.source,
    ],
    ['Response allowance', limits?.output_reserve_tokens ?? outputReserve, null],
    ['Model output maximum', limits?.max_output_tokens, limits?.output_source],
  ] as const;
  return (
    <details className="context-limits">
      <summary>Context limits and sources</summary>
      <dl>
        {rows
          .filter(
            ([label, value]) =>
              !['Requested for next call', 'Manual ceiling', 'Tested ceiling'].includes(label) ||
              value != null,
          )
          .map(([label, value, source]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>
                <span>
                  {exactTokens(value)}
                  {value != null ? ' tokens' : ''}
                </span>
                {source && <small>{source}</small>}
              </dd>
            </div>
          ))}
      </dl>
      {limits?.effective_context_percent != null && (
        <p>Usable share of reported model capacity: {limits.effective_context_percent}%.</p>
      )}
      <p>
        The working budget includes space reserved for the response. Unknown means the connection
        has not reported that limit.
      </p>
      {limits?.notes?.map((note, index) => (
        <p key={index}>{note}</p>
      ))}
    </details>
  );
}
