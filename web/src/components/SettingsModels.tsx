import { Check, Plus, RefreshCw } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { useSettings } from '@/hooks/useSettings';
import { api, type Data } from '@/lib/api';
import {
  changeModel,
  checkNewModel,
  hideModel,
  isAccountModel,
  listModels,
  modelPlace,
  modelSettings,
  modelState,
  readingSize,
  reasoningLevels,
  resetModel,
  setPrice,
  setProtocol,
  setReadingSize,
  showModel,
  setNewTaskModel,
} from '@/lib/model-settings';
import { ContextLimits } from './ContextLimits';
import type { ModelChoice } from './ModelPicker';
import {
  CheckSetting,
  ChoiceSetting,
  ConfirmButton,
  errorText,
  Issue,
  TextSetting,
  useSaving,
} from './SettingsField';
import { Button } from './ui/button';

const firstRows = 6;
const protocols: Record<string, string> = {
  openai_responses: 'OpenAI Responses',
  openai_compat: 'OpenAI-compatible Chat Completions',
  ollama: 'Ollama',
  anthropic: 'Anthropic Messages',
};
const count = new Intl.NumberFormat('en-US');
const wholeNumber = (minimum: number, optional: boolean) => (text: string) => {
  if (!text && optional) return undefined;
  const value = Number(text.replace(/[\s,]|tokens?$/gi, ''));
  if (!Number.isInteger(value) || value < minimum)
    throw Error(`Use a whole number, ${count.format(minimum)} or more.`);
  return value;
};
const decimal = (maximum: number | undefined, empty: unknown) => (text: string) => {
  if (!text) return empty;
  const value = Number(text);
  if (!Number.isFinite(value) || value < 0 || (maximum !== undefined && value > maximum))
    throw Error(
      maximum === undefined ? 'Use a number, 0 or more.' : `Use a number from 0 to ${maximum}.`,
    );
  return value;
};

export function SettingsModels({
  catalog,
  active,
  loading,
  issue,
  onRefresh,
  onAccounts,
}: {
  catalog: ModelChoice[];
  /** The model of the chat behind this page. */
  active?: string;
  loading: boolean;
  issue: string;
  onRefresh: () => void;
  onAccounts: () => void;
}) {
  const { settings } = useSettings();
  const saving = useSaving();
  const models = useMemo(() => listModels(settings, catalog, active), [settings, catalog, active]);
  const [all, setAll] = useState(false);
  const [filter, setFilter] = useState('');
  const [picked, setPicked] = useState('');
  const [adding, setAdding] = useState(false);
  const detail = useRef<HTMLHeadingElement>(null);
  const words = filter.trim().toLowerCase();
  const matching = words
    ? models.filter((model) =>
        `${model.label} ${model.selector} ${modelPlace(model)}`.toLowerCase().includes(words),
      )
    : models;
  const rows = all ? matching : matching.slice(0, firstRows);
  const chosen =
    models.find((model) => model.selector === picked) ||
    models.find((model) => model.selector === settings.default_model) ||
    models[0];
  const open = (selector: string) => {
    setPicked(selector);
    requestAnimationFrame(() => {
      detail.current?.focus({ preventScroll: true });
      detail.current?.scrollIntoView({ block: 'nearest' });
    });
  };
  const hidden: string[] = (settings.hidden_models || []).filter(
    (name: string) => name !== settings.default_model,
  );
  return (
    <>
      <Issue>{issue}</Issue>
      <Issue>{saving.issue}</Issue>
      {all && models.length > 10 && (
        <input
          className="settings-filter"
          type="search"
          aria-label="Find a model"
          placeholder="Find a model"
          value={filter}
          onChange={(event) => setFilter(event.target.value)}
        />
      )}
      <ul className="settings-list" aria-label="Models">
        {rows.map((model) => {
          const state = modelState(model);
          const isDefault = model.selector === settings.default_model;
          return (
            <li
              key={model.selector}
              className="setting-row"
              data-model={model.selector}
              data-open={model === chosen || undefined}
            >
              <div className="setting-line">
                <div className="setting-text">
                  <button
                    type="button"
                    className="model-name"
                    aria-pressed={model === chosen}
                    title={'Change the settings of ' + model.label}
                    onClick={() => open(model.selector)}
                  >
                    {model.label}
                  </button>
                  <div>
                    {modelPlace(model)}
                    {model.selector === active ? ' · Used in this task' : ''}
                  </div>
                </div>
                <div className="setting-actions">
                  <span className={'model-state ' + (state.tone || '')}>{state.label}</span>
                  {isDefault ? (
                    <span className="model-default">
                      <Check size={16} aria-hidden="true" />
                      Default
                    </span>
                  ) : (
                    <Button
                      variant="outline"
                      disabled={model.selectable === false}
                      aria-label={'Use for new tasks: ' + model.label}
                      onClick={() => void saving.save(setNewTaskModel(model.selector))}
                    >
                      Use for new tasks
                    </Button>
                  )}
                </div>
              </div>
            </li>
          );
        })}
      </ul>
      {!models.length && (
        <div className="settings-empty">
          <p>
            {loading
              ? 'Looking for models…'
              : 'No models yet. Install one in Ollama, or connect an account.'}
          </p>
          {!loading && (
            <Button variant="outline" onClick={onAccounts}>
              Accounts and keys
            </Button>
          )}
        </div>
      )}
      {all && !matching.length && models.length > 0 && <p>No model matches “{filter}”.</p>}
      <div className="settings-buttons">
        {models.length > firstRows && (
          <Button
            variant="outline"
            onClick={() => {
              setAll(!all);
              setFilter('');
            }}
          >
            {all ? 'Show fewer' : `Show all ${models.length} models`}
          </Button>
        )}
        <Button variant="outline" disabled={loading} onClick={onRefresh}>
          <RefreshCw size={15} aria-hidden="true" />
          {loading ? 'Looking…' : 'Look again'}
        </Button>
        {!adding && (
          <Button variant="outline" onClick={() => setAdding(true)}>
            <Plus size={16} aria-hidden="true" />
            Add a model
          </Button>
        )}
      </div>
      {adding && (
        <AddModel
          onClose={() => setAdding(false)}
          onAdded={(name) => {
            setAdding(false);
            open(name);
          }}
        />
      )}
      {chosen && (
        <ModelDetail
          key={chosen.selector}
          choice={chosen}
          heading={detail}
          onAccounts={onAccounts}
        />
      )}
      {hidden.length > 0 && (
        <section aria-labelledby="hidden-models">
          <h2 id="hidden-models">Hidden models</h2>
          <ul className="settings-list">
            {hidden.map((name) => (
              <li className="setting-row" key={name}>
                <div className="setting-line">
                  <div className="setting-text">
                    <strong>{name.replace(/^native:/, '')}</strong>
                    <div>Keeps its settings, but isn’t offered</div>
                  </div>
                  <Button
                    variant="outline"
                    aria-label={'Show ' + name}
                    onClick={() => void saving.save(showModel(name))}
                  >
                    Show
                  </Button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </>
  );
}

function AddModel({ onAdded, onClose }: { onAdded: (name: string) => void; onClose: () => void }) {
  const { settings } = useSettings();
  const saving = useSaving();
  const [name, setName] = useState('');
  const [address, setAddress] = useState('');
  const [busy, setBusy] = useState(false);
  return (
    <form
      className="settings-card"
      aria-label="Add a model"
      onSubmit={async (event) => {
        event.preventDefault();
        const selector = name.trim();
        setBusy(true);
        const added = await saving.perform(async () => {
          checkNewModel(settings, selector);
        });
        if (
          added &&
          (await saving.save(
            changeModel(selector, {
              context_mode: 'auto',
              max_output_tokens: 4096,
              ...(address.trim() && !isAccountModel(selector) ? { base_url: address.trim() } : {}),
            }),
          ))
        )
          return onAdded(selector);
        setBusy(false);
      }}
    >
      <h2>Add a model</h2>
      <p>
        Models in Ollama and from your accounts appear by themselves. Add any other by its name.
      </p>
      <div className="settings-grid">
        <label>
          Name
          <input
            autoFocus
            value={name}
            onChange={(event) => setName(event.target.value)}
            placeholder="provider/model"
            spellCheck={false}
            autoComplete="off"
          />
        </label>
        <label>
          Address, if it isn’t the usual one
          <input
            value={address}
            onChange={(event) => setAddress(event.target.value)}
            placeholder="http://127.0.0.1:8000/v1"
            spellCheck={false}
            autoComplete="off"
          />
        </label>
      </div>
      <Issue>{saving.issue}</Issue>
      <div className="settings-buttons">
        <Button disabled={busy || !name.trim()}>Add it</Button>
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function ModelDetail({
  choice,
  heading,
  onAccounts,
}: {
  choice: ModelChoice;
  heading: React.Ref<HTMLHeadingElement>;
  onAccounts: () => void;
}) {
  const { settings } = useSettings();
  const saving = useSaving();
  const name = choice.selector;
  const saved = modelSettings(settings, name);
  const [found, setFound] = useState<Data>();
  const [problem, setProblem] = useState('');
  const missing = !saved;
  // Models found by discovery have no saved settings yet; ask what applies to them.
  useEffect(() => {
    if (!missing) return;
    let alive = true;
    api('/settings/model?name=' + encodeURIComponent(name))
      .then((row) => {
        if (alive) setFound(row);
      })
      .catch((error) => {
        if (alive) setProblem(errorText(error));
      });
    return () => {
      alive = false;
    };
  }, [name, missing]);
  const model = saved || modelSettings(settings, name, found);
  const own = !!settings.profiles?.[name];
  const isDefault = settings.default_model === name;
  // Without its own settings this model would no longer be known at all.
  const removable = own && choice.source === 'saved' && !choice.available;
  const account = isAccountModel(name) || model?.adapter === 'native_cli';
  const size = model && readingSize(model, settings.profiles?.[name]?.context_window !== undefined);
  const change = (field: string) => (value: unknown) => changeModel(name, { [field]: value });
  return (
    <section className="model-detail" aria-label={'Settings for ' + choice.label}>
      <h2 ref={heading} tabIndex={-1}>
        {choice.label}
      </h2>
      <Issue>{problem}</Issue>
      {!model && !problem && <p>Loading its settings…</p>}
      {model && size && (
        <>
          <div className="settings-grid">
            <TextSetting
              label="How much it can read at once"
              value={size.tokens ? count.format(size.tokens) : ''}
              unit="tokens"
              numeric
              hint={size.manual ? `${size.hint}. Empty means automatic` : size.hint}
              parse={wholeNumber(1024, true)}
              edit={(tokens) => setReadingSize(name, tokens)}
            />
            <TextSetting
              label="Longest answer"
              value={count.format(model.max_output_tokens || 4096)}
              unit="tokens"
              numeric
              hint="Longer answers take more time"
              parse={wholeNumber(1, false)}
              edit={change('max_output_tokens')}
            />
          </div>
          <details className="settings-advanced">
            <summary>
              {account
                ? 'Advanced: tool set, instructions, pictures'
                : 'Advanced: address, temperature, tool set, prices'}
            </summary>
            <div className="settings-advanced-body">
              <p>
                Full name <code>{name}</code>
              </p>
              {account && (
                <p>
                  The official app manages this account’s address, thinking and temperature. It uses
                  your subscription, so Smok shows no price.{' '}
                  <button type="button" className="text-button" onClick={onAccounts}>
                    Accounts and keys
                  </button>
                </p>
              )}
              <div className="settings-grid">
                {!account && (
                  <>
                    <TextSetting
                      label="Address"
                      value={model.base_url || ''}
                      placeholder="http://127.0.0.1:11434/v1"
                      parse={(text) => text || undefined}
                      edit={change('base_url')}
                    />
                    <ChoiceSetting
                      label="Protocol"
                      value={settings.profiles?.[name]?.adapter || ''}
                      options={[
                        [
                          '',
                          own && settings.profiles[name].adapter
                            ? 'The provider’s usual one'
                            : `The usual one: ${protocols[model.adapter] || 'automatic'}`,
                        ],
                        ...Object.entries(protocols),
                      ]}
                      edit={(adapter) => setProtocol(model, adapter || undefined)}
                    />
                  </>
                )}
                {!account && model.adapter !== 'anthropic' && (
                  <>
                    <ChoiceSetting
                      label="Thinking"
                      value={model.reasoning_effort ?? ''}
                      options={[
                        ['', 'The model’s usual amount'],
                        ...reasoningLevels(model.adapter).map((level) => [level, level] as const),
                      ]}
                      hint="Less thinking is faster and can lower the quality"
                      edit={(level) => changeModel(name, { reasoning_effort: level || null })}
                    />
                    <TextSetting
                      label="Temperature"
                      value={model.temperature == null ? '' : String(model.temperature)}
                      placeholder="The model’s usual"
                      numeric
                      hint="0 is steady, 2 is loose"
                      parse={decimal(2, null)}
                      edit={change('temperature')}
                    />
                    <TextSetting
                      label="Top-p"
                      value={model.top_p == null ? '' : String(model.top_p)}
                      placeholder="The model’s usual"
                      numeric
                      hint="From 0 to 1"
                      parse={decimal(1, null)}
                      edit={change('top_p')}
                    />
                  </>
                )}
                <ChoiceSetting
                  label="Tool set"
                  value={model.tool_set || 'full'}
                  options={[
                    ['full', 'Every tool'],
                    ['coding', 'Coding tools'],
                    ['minimal', 'Files and commands only'],
                  ]}
                  hint="Fewer tools leave small models more room"
                  edit={change('tool_set')}
                />
                <ChoiceSetting
                  label="Edits"
                  value={model.edit_format || 'both'}
                  options={[
                    ['both', 'Small edits or whole files'],
                    ['exact', 'Small edits to existing files'],
                    ['whole_file', 'Whole files'],
                  ]}
                  edit={change('edit_format')}
                />
                <ChoiceSetting
                  label="Instructions from Smok"
                  value={model.prompt_style || 'full'}
                  options={[
                    ['full', 'Full'],
                    ['lean', 'Short'],
                  ]}
                  edit={change('prompt_style')}
                />
                {!account && (
                  <>
                    <TextSetting
                      label="Price to read, $ per million tokens"
                      value={model.prices?.input == null ? '' : String(model.prices.input)}
                      placeholder="Not known"
                      numeric
                      parse={decimal(undefined, undefined)}
                      edit={(price) => setPrice(model, 'input', price)}
                    />
                    <TextSetting
                      label="Price to answer, $ per million tokens"
                      value={model.prices?.output == null ? '' : String(model.prices.output)}
                      placeholder="Not known"
                      numeric
                      parse={decimal(undefined, undefined)}
                      edit={(price) => setPrice(model, 'output', price)}
                    />
                  </>
                )}
              </div>
              <CheckSetting
                label="Can look at pictures"
                hint="Turn this on only if the model supports images"
                checked={!!model.vision}
                edit={change('vision')}
              />
              {!account && (
                <CheckSetting
                  label="Runs on this computer"
                  hint="Counted as free"
                  checked={!!model.local}
                  edit={change('local')}
                />
              )}
              <ContextLimits
                limits={model.context_limits}
                workingTokens={model.context_window}
                outputReserve={model.max_output_tokens}
              />
              <Issue>{saving.issue}</Issue>
              <div className="settings-buttons">
                {own &&
                  (removable ? (
                    <ConfirmButton
                      label="Remove"
                      name={choice.label}
                      question="Remove this model and its settings?"
                      confirm="Remove it"
                      disabled={isDefault}
                      onConfirm={() => void saving.save(resetModel(name))}
                    />
                  ) : (
                    <ConfirmButton
                      label="Reset"
                      name={choice.label}
                      question="Go back to the settings it came with?"
                      confirm="Reset it"
                      onConfirm={() => void saving.save(resetModel(name))}
                    />
                  ))}
                <Button
                  variant="outline"
                  disabled={isDefault}
                  aria-label={'Hide ' + choice.label}
                  onClick={() => void saving.save(hideModel(name))}
                >
                  Hide
                </Button>
                {isDefault && (
                  <span className="settings-progress">
                    New tasks use this model, so it can’t be hidden
                  </span>
                )}
              </div>
            </div>
          </details>
        </>
      )}
    </section>
  );
}
