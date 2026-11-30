import { ChevronDown, RefreshCw } from 'lucide-react';
import { useEffect, useRef, useState, type Ref } from 'react';
import { Button } from './ui/button';
import type { ContextLimitsData, Data } from '@/lib/api';
import { contextDescription, ContextLimits } from './ContextLimits';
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

function readiness(model?: ModelChoice) {
  if (!model) return { label: 'Choose a model', detail: 'Select a model to start chatting.' };
  if (model.kind === 'embedding')
    return { label: 'Embedding only', detail: 'This model cannot run coding chats.' };
  if (model.availability === 'missing')
    return { label: 'Not installed', detail: model.reason || 'Choose an installed model.' };
  if (model.tools === false)
    return {
      label: 'Tools unsupported',
      detail: 'This model does not advertise tool support, which Smok coding chat requires.',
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
      label: model.runtime?.source === 'setup_check' ? 'Tool check failed' : 'Last turn failed',
      detail:
        model.runtime?.source === 'setup_check'
          ? 'The explicit setup check did not successfully read its fixture and return the expected result. Check setup for details or choose another model.'
          : 'The last turn did not finish successfully. Check the chat for details. This does not establish whether the model supports tools.',
    };
  if (status === 'tools_tested' || model.runtime?.tools_tested_at)
    return {
      label: 'Tools exercised',
      detail:
        'A real chat successfully executed a Smok tool with this model and route. This does not certify the accuracy of its work.',
    };
  if (status === 'responded')
    return {
      label: 'Tools untested',
      detail: 'The model responded in a real chat. Tool execution has not been confirmed.',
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
  ['native', 'Connected accounts'],
  ['local', 'Local models'],
  ['api', 'API models'],
  ['saved', 'Saved profiles'],
] as const;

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
  /** Lets the surrounding screen move focus here, for example after a failed turn. */
  selectRef?: Ref<HTMLSelectElement>;
}) {
  const requestedModel = useRef<string | null>(null);
  const previousModel = useRef(value);
  const [changed, setChanged] = useState(false);
  useEffect(() => {
    // Only celebrate a confirmed selection, not loading a session or refreshing
    // discovery. A failed selection must not flash the previous model.
    if (previousModel.current !== value) {
      setChanged(requestedModel.current === value);
      previousModel.current = value;
      requestedModel.current = null;
    }
    if (!disabled && requestedModel.current !== value) requestedModel.current = null;
  }, [value, disabled]);
  useEffect(() => {
    if (!changed) return;
    const timer = setTimeout(() => setChanged(false), 850);
    return () => clearTimeout(timer);
  }, [changed]);
  const active = models.find((row) => row.selector === value);
  const activeReadiness = readiness(active);
  const needsAttention =
    active?.available === false ||
    active?.selectable === false ||
    ['failed', 'unavailable', 'unsupported'].includes(active?.runtime?.status || '');
  const warnings = sources.filter(
    (source) =>
      (source.status === 'error' && (source.id === 'native' || source.id?.startsWith('native:'))) ||
      (active?.available === false &&
        ['error', 'unavailable'].includes(source.status) &&
        source.id === active?.provider),
  );
  return (
    <>
      <div className={'model-picker' + (changed ? ' model-just-changed' : '')}>
        <span className={needsAttention ? 'offline-dot' : 'local-dot'} />
        <select
          ref={selectRef}
          aria-label="Active model"
          disabled={disabled}
          value={value}
          onChange={(event) => {
            const choice = models.find((row) => row.selector === event.target.value);
            if (choice) {
              requestedModel.current = choice.selector;
              setChanged(false);
              onSelect(choice);
            }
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
        </select>
        <ChevronDown size={13} />
      </div>
      <Button
        variant="ghost"
        size="icon"
        aria-label="Refresh models"
        title="Refresh connected accounts and installed local models"
        disabled={refreshing || disabled}
        onClick={onRefresh}
      >
        <RefreshCw size={13} className={refreshing ? 'model-refreshing' : ''} />
      </Button>
      {(active?.runtime || active?.availability) && (
        <details className={`model-readiness ${needsAttention ? 'needs-attention' : ''}`}>
          <summary aria-label="Model readiness">{activeReadiness.label}</summary>
          <div role="status">
            <p>{activeReadiness.detail}</p>
            <p>{active?.vision ? 'Images enabled for this model.' : 'Text input only.'}</p>
            {active?.runtime?.checked_at && (
              <p>Last observed: {new Date(active.runtime.checked_at).toLocaleString()}</p>
            )}
            {active?.context_limits && <ContextLimits limits={active.context_limits} />}
          </div>
        </details>
      )}
      {(issue || warnings.length > 0) && (
        <details className="model-catalog-issues">
          <summary aria-label="Model discovery status">Check model connection</summary>
          <div role="status">
            {issue && <p>{issue}</p>}
            {warnings.map((source) => (
              <p key={source.id}>
                <strong>{source.label}:</strong>{' '}
                {source.error || 'Not responding. Start the model server, then refresh.'}
              </p>
            ))}
          </div>
        </details>
      )}
    </>
  );
}
