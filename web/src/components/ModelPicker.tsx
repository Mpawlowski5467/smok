import { Check, ChevronDown, Circle, CircleAlert, LoaderCircle } from 'lucide-react';
import type { Ref } from 'react';
import type { ContextLimitsData, Data } from '@/lib/api';
import { contextDescription } from './ContextLimits';
import './model-picker.css';

export type ModelChoice = {
  selector: string;
  name: string;
  model: string;
  label: string;
  provider: string;
  provider_label?: string;
  engine: 'smok' | 'codex' | 'claude-code';
  source: 'local' | 'api' | 'native' | 'saved';
  available: boolean;
  local?: boolean;
  requires_api_billing?: boolean;
  selectable?: boolean;
  kind?: string;
  reason?: string;
  note?: string;
  availability?: 'installed' | 'listed' | 'missing' | 'unverified';
  tools?: boolean | null;
  vision?: boolean;
  context_limits?: ContextLimitsData;
  runtime?: {
    status: 'untested' | 'responded' | 'tools_tested' | 'failed' | 'unavailable' | 'unsupported';
    checked_at?: string;
    tools_tested_at?: string | null;
    source?: 'chat' | 'setup_check';
  };
};

export function readiness(model?: ModelChoice) {
  if (!model) return { label: 'Choose a model', detail: 'Pick one to start.' };
  if (model.kind === 'embedding')
    return { label: 'Embedding only', detail: 'This model can’t work on code.' };
  if (model.availability === 'missing')
    return { label: 'Not installed', detail: model.reason || 'Choose an installed model.' };
  if (model.tools === false)
    return {
      label: 'Tools unsupported',
      detail: 'This model says it can’t use tools, and Smok needs them to read and change files.',
    };
  const status = model.runtime?.status;
  if (status === 'unavailable')
    return {
      label: 'Access unavailable',
      detail:
        'The last request was rejected for model availability or account access. Check the connection or choose another model.',
    };
  if (status === 'unsupported')
    return {
      label: 'Tool format failed',
      detail:
        'The last request could not use Smok’s tool format. You can retry after updating the connection or choose another model.',
    };
  if (status === 'failed')
    return {
      label: model.runtime?.source === 'setup_check' ? 'Tool check failed' : 'Last message failed',
      detail:
        model.runtime?.source === 'setup_check'
          ? 'The explicit setup check did not successfully read its fixture and return the expected result. Check setup for details or choose another model.'
          : 'The last message did not get an answer. The conversation says why. Whether the model can use tools is still open.',
    };
  if (status === 'tools_tested' || model.runtime?.tools_tested_at)
    return {
      label: 'Tools exercised',
      detail: 'It has used a tool in real work. That says nothing about how good its work is.',
    };
  if (status === 'responded')
    return {
      label: 'Tools untested',
      detail: 'It has answered in real work, but has not used a tool yet.',
    };
  if (model.source === 'native')
    return {
      label: 'Access unverified',
      detail:
        'The account lists this model. Account access and tool execution are confirmed only when you use it.',
    };
  return {
    label: model.available ? 'Tools untested' : 'Availability unverified',
    detail:
      model.tools === true
        ? 'Installed model with advertised tool support. It has not yet executed a Smok tool in this project.'
        : 'Listing a model does not confirm generation or tool support. No test requests run automatically.',
  };
}

const groups = [
  ['native', 'Your accounts'],
  ['local', 'On this computer'],
  ['api', 'With an API key'],
  ['saved', 'Saved'],
] as const;

const answered = (model?: ModelChoice) =>
  ['responded', 'tools_tested'].includes(model?.runtime?.status || '');
/** Something to do about it. That nobody could ask a saved model's server is not a problem yet. */
export const problem = (model?: ModelChoice) =>
  model?.selectable === false ||
  ['failed', 'unavailable', 'unsupported'].includes(model?.runtime?.status || '') ||
  (model?.available === false && model.availability !== 'unverified' && !answered(model));

/** On the page for a new task: whether the chosen model is known to work. */
export function ModelReady({
  model,
  name,
  onSetup,
}: {
  model?: ModelChoice;
  name: string;
  onSetup: () => void;
}) {
  const works = !!model && !problem(model);
  const tools = model?.runtime?.status === 'tools_tested' || !!model?.runtime?.tools_tested_at;
  const answers = tools || model?.runtime?.status === 'responded';
  const Icon = !model || (works && !answers) ? Circle : works ? Check : CircleAlert;
  return (
    <p className={'model-ready' + (model && !works ? ' has-problem' : '')}>
      <Icon size={18} className={works && answers ? 'text-good' : undefined} aria-hidden="true" />
      <span>
        {!model
          ? 'Choose a model to start.'
          : !works
            ? `${name}: ${readiness(model).label.toLowerCase()}. ${readiness(model).detail}`
            : tools
              ? `Ready. ${name} answers and can use tools.`
              : answers
                ? `${name} answers. It has not used a tool yet.`
                : `${name} has not been tried yet.`}{' '}
        <button type="button" className="link-button" onClick={onSetup}>
          See setup
        </button>
      </span>
    </p>
  );
}

/** What picking these does, instead of choosing a model. */
const lookAgain = ':look';
const addModel = ':add';

export function ModelPicker({
  models,
  value,
  disabled,
  editable,
  refreshing,
  sources,
  issue,
  onSelect,
  onRefresh,
  onAdd,
  selectRef,
}: {
  models: ModelChoice[];
  value: string;
  disabled: boolean;
  editable: boolean;
  refreshing: boolean;
  sources: Data[];
  issue: string;
  onSelect: (choice: ModelChoice) => void;
  onRefresh: () => void;
  onAdd: () => void;
  /** Lets the surrounding screen move focus here, for example after a failed turn. */
  selectRef?: Ref<HTMLSelectElement>;
}) {
  const active = models.find((row) => row.selector === value);
  const activeReadiness = readiness(active);
  const needsAttention = problem(active);
  const warnings = sources.filter(
    (source) =>
      (source.status === 'error' && (source.id === 'native' || source.id?.startsWith('native:'))) ||
      (active?.available === false &&
        ['error', 'unavailable'].includes(source.status) &&
        source.id === active?.provider),
  );
  return (
    <>
      <div className="model-picker">
        <span className="model-picker-name" aria-hidden="true">
          {active?.label || active?.name || value}
        </span>
        {refreshing ? (
          <LoaderCircle size={16} className="model-refreshing" aria-hidden="true" />
        ) : (
          <ChevronDown size={16} aria-hidden="true" />
        )}
        {/* The list is the system's own; the name above it stays short. */}
        <select
          ref={selectRef}
          aria-label="Active model"
          title={activeReadiness.detail}
          disabled={disabled}
          value={value}
          onChange={(event) => {
            if (event.target.value === lookAgain) return onRefresh();
            if (event.target.value === addModel) return onAdd();
            const choice = models.find((row) => row.selector === event.target.value);
            if (choice) onSelect(choice);
          }}
        >
          {!models.some((row) => row.selector === value) && <option value={value}>{value}</option>}
          {groups.map(([source, label]) => {
            const rows = models.filter((row) => row.source === source);
            return rows.length ? (
              <optgroup key={source} label={label}>
                {rows.map((row) => (
                  <option
                    key={row.selector}
                    value={row.selector}
                    disabled={row.selectable === false || !editable}
                    title={`${readiness(row).detail}${row.vision ? ' Images supported.' : ''} ${contextDescription(row.context_limits)}`}
                  >
                    {row.label || row.name || row.model}
                    {row.source === 'native' ? ` · ${row.provider_label || row.provider}` : ''}
                    {row.availability || row.runtime || row.kind === 'embedding' || !row.available
                      ? ` · ${readiness(row).label.toLowerCase()}`
                      : ''}
                    {row.vision ? ' · images' : ''}
                  </option>
                ))}
              </optgroup>
            ) : null;
          })}
          <optgroup label="More">
            <option value={lookAgain} disabled={refreshing}>
              Look for models again
            </option>
            <option value={addModel}>Add a model…</option>
          </optgroup>
        </select>
      </div>
      {needsAttention && (
        <details className="model-readiness needs-attention">
          <summary aria-label="Model readiness">
            <CircleAlert size={18} aria-hidden="true" />
            {activeReadiness.label}
          </summary>
          <div role="status">
            <p>{activeReadiness.detail}</p>
            {active?.runtime?.checked_at && (
              <p>Last tried: {new Date(active.runtime.checked_at).toLocaleString()}</p>
            )}
          </div>
        </details>
      )}
      {(issue || warnings.length > 0) && (
        <details className="model-catalog-issues">
          <summary aria-label="Model discovery status">
            <CircleAlert size={18} aria-hidden="true" />
            Check the connection
          </summary>
          <div role="status">
            {issue && <p>{issue}</p>}
            {warnings.map((source) => (
              <p key={source.id}>
                <strong>{source.label}:</strong>{' '}
                {source.error ||
                  'Not responding. Start the model server, then look for models again.'}
              </p>
            ))}
          </div>
        </details>
      )}
    </>
  );
}
