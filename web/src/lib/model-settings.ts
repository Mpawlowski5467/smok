import type { ModelChoice } from '@/components/ModelPicker';
import type { Data } from './api';
import type { SettingsEdit } from './settings-queue';

export const reasoningLevels = (adapter?: string) =>
  adapter === 'ollama'
    ? ['none', 'low', 'medium', 'high']
    : ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'];

export const isAccountModel = (name: string) =>
  /^native:(codex|claude-code):[A-Za-z0-9][A-Za-z0-9._:/+-]*$/.test(name) && name.length <= 200;

/** A model's settings: what the server worked out, with the project's own choices on top. */
export function modelSettings(settings: Data, name: string, found?: Data): Data | undefined {
  const row =
    (settings.all_models || settings.models || []).find((item: Data) => item.name === name) ||
    found;
  if (!row) return;
  // A size set by hand can be larger than what the model allows right now; show both.
  const manual = row.context_limits?.mode === 'manual' && row.context_limits.manual_context_tokens;
  return {
    ...row,
    ...(manual ? { context_window: manual } : {}),
    ...settings.profiles?.[name],
  };
}

/** `own` is false for a size that came with the model's settings instead of from the user. */
export function readingSize(
  model: Data,
  own = true,
): { manual: boolean; tokens?: number; hint: string } {
  const limits = model.context_limits || {};
  const allowed: number | undefined = limits.working_tokens ?? model.context_window;
  if ((model.context_mode || limits.mode) !== 'manual')
    return {
      manual: false,
      tokens: allowed,
      hint: /^Conservative/.test(limits.source || '')
        ? 'The model didn’t report a size, so Smok uses a careful one'
        : 'Found automatically',
    };
  const limited = limits.mode === 'manual' && allowed && allowed < model.context_window;
  const origin = own ? 'Set by you' : 'Comes with the settings for this model';
  return {
    manual: true,
    tokens: model.context_window,
    hint: limited
      ? `${origin}. The model allows ${allowed.toLocaleString('en-US')} right now`
      : origin,
  };
}

/** Changes some of a model's own settings; undefined removes one. */
export const changeModel =
  (name: string, changes: Data): SettingsEdit =>
  (settings) => {
    const profile = { ...settings.profiles?.[name], ...changes };
    for (const key of Object.keys(profile)) if (profile[key] === undefined) delete profile[key];
    return { profiles: { ...settings.profiles, [name]: profile } };
  };

export const setReadingSize = (name: string, tokens?: number) =>
  changeModel(
    name,
    tokens === undefined
      ? { context_mode: 'auto', context_window: undefined }
      : { context_mode: 'manual', context_window: tokens },
  );

/** Some protocols have no temperature or thinking levels; drop what would be refused. */
export const setProtocol = (model: Data, adapter?: string) =>
  changeModel(model.name, {
    adapter,
    ...(adapter === 'anthropic'
      ? { reasoning_effort: null, temperature: null, top_p: null }
      : adapter === 'ollama' && !reasoningLevels('ollama').includes(model.reasoning_effort)
        ? { reasoning_effort: null }
        : {}),
  });

export const setPrice = (model: Data, side: 'input' | 'output', price?: number) => {
  const prices = { ...model.prices, [side]: price };
  if (price === undefined) delete prices[side];
  return changeModel(model.name, { prices });
};

/** Back to the settings that come with Smok, a configuration file or discovery. */
export const resetModel =
  (name: string): SettingsEdit =>
  (settings) => {
    const { [name]: _own, ...profiles } = settings.profiles || {};
    return { profiles };
  };

export const hideModel =
  (name: string): SettingsEdit =>
  (settings) => ({
    hidden_models: [
      ...(settings.hidden_models || []).filter((item: string) => item !== name),
      name,
    ],
  });

export const showModel =
  (name: string): SettingsEdit =>
  (settings) => ({
    hidden_models: (settings.hidden_models || []).filter((item: string) => item !== name),
  });

export const setNewTaskModel =
  (name: string): SettingsEdit =>
  (settings) => ({ default_model: name, ...showModel(name)(settings) });

export function checkNewModel(settings: Data, name: string) {
  if (!/^[^\s/]+\/\S+$/.test(name) && !isAccountModel(name))
    throw Error('Write it as provider/model, such as ollama/qwen3:8b.');
  if ((settings.all_models || settings.models || []).some((item: Data) => item.name === name))
    throw Error('That model is already here.');
}

const thisComputer = () =>
  typeof navigator !== 'undefined' && /Mac/.test(navigator.platform || navigator.userAgent)
    ? 'On this Mac'
    : 'On this computer';

export function modelPlace(model: ModelChoice) {
  if (model.source === 'native') return `Your ${model.provider_label || 'connected account'}`;
  if (model.source === 'local') return thisComputer();
  if (model.source === 'api') return model.provider_label || model.provider;
  return model.local ? `${thisComputer()}, not found yet` : model.provider_label || model.provider;
}

export type ModelState = { label: string; tone?: 'good' | 'warn' };
export function modelState(model: ModelChoice): ModelState {
  if (model.availability === 'missing') return { label: 'Not installed', tone: 'warn' };
  if (model.tools === false) return { label: 'Can’t use tools', tone: 'warn' };
  switch (model.runtime?.status) {
    case 'unavailable':
      return { label: 'Not available to you', tone: 'warn' };
    case 'unsupported':
      return { label: 'Can’t use tools', tone: 'warn' };
    case 'failed':
      return {
        label: model.runtime.source === 'setup_check' ? 'Last test failed' : 'Last task failed',
        tone: 'warn',
      };
    case 'tools_tested':
      return { label: 'Tested with Smok', tone: 'good' };
    case 'responded':
      return { label: 'Answers, tools not tested' };
  }
  if (model.runtime?.tools_tested_at) return { label: 'Tested with Smok', tone: 'good' };
  if (model.source === 'native' && model.available) return { label: 'Connected' };
  return { label: model.available ? 'Not tested yet' : 'Not found yet' };
}

/** Models that can do tasks, the ones in use and tested first. */
export function listModels(settings: Data, catalog: ModelChoice[], active?: string) {
  const hidden = new Set<string>(settings.hidden_models || []);
  hidden.delete(settings.default_model);
  const known = new Map(
    catalog.filter((model) => model.kind !== 'embedding').map((model) => [model.selector, model]),
  );
  for (const row of settings.models || [])
    if (!known.has(row.name) && !catalog.some((model) => model.selector === row.name))
      known.set(row.name, {
        selector: row.name,
        name: row.name,
        model: row.model || row.name,
        label: row.model || row.name.replace(/^[^/]+\//, ''),
        provider: row.name.split('/')[0],
        engine: 'smok',
        source: 'saved',
        available: false,
        local: row.local,
        context_limits: row.context_limits,
      });
  const rank = (model: ModelChoice) =>
    model.selector === settings.default_model
      ? 0
      : model.selector === active
        ? 1
        : modelState(model).tone === 'good'
          ? 2
          : model.available && model.selectable !== false
            ? { native: 3, local: 4, api: 5, saved: 6 }[model.source]
            : 7;
  return [...known.values()]
    .filter((model) => !hidden.has(model.selector))
    .map((model, index) => ({ model, index, rank: rank(model) }))
    .sort((a, b) => a.rank - b.rank || a.index - b.index)
    .map(({ model }) => model);
}
