import { describe, expect, it } from 'vitest';
import type { ModelChoice } from '@/components/ModelPicker';
import {
  changeModel,
  checkNewModel,
  hideModel,
  listModels,
  modelSettings,
  modelState,
  readingSize,
  resetModel,
  setNewTaskModel,
  setPrice,
  setProtocol,
  setReadingSize,
} from './model-settings';

const name = 'ollama/fixture';
const settings = {
  profiles: { [name]: { tool_set: 'coding', context_window: 65536, context_mode: 'manual' } },
  hidden_models: ['ollama/old'],
  all_models: [
    {
      name,
      model: 'fixture',
      adapter: 'ollama',
      context_window: 32768,
      context_limits: { mode: 'manual', manual_context_tokens: 65536, working_tokens: 32768 },
    },
  ],
};

describe('model settings', () => {
  it('shows a size set by hand and what the model allows now', () => {
    expect(readingSize(modelSettings(settings, name)!)).toEqual({
      manual: true,
      tokens: 65536,
      hint: 'Set by you. The model allows 32,768 right now',
    });
    expect(readingSize(modelSettings(settings, name)!, false).hint).toBe(
      'Comes with the settings for this model. The model allows 32,768 right now',
    );
    const automatic = setReadingSize(name)(settings);
    expect(automatic.profiles[name]).toEqual({ tool_set: 'coding', context_mode: 'auto' });
    expect(setReadingSize(name, 8192)(settings).profiles[name]).toMatchObject({
      context_mode: 'manual',
      context_window: 8192,
    });
    expect(
      readingSize({ context_limits: { mode: 'auto', working_tokens: 4096, source: 'Ollama' } }),
    ).toEqual({ manual: false, tokens: 4096, hint: 'Found automatically' });
  });

  it('changes one model and leaves the others', () => {
    const others = { ...settings.profiles, 'local/other': { vision: true } };
    const changed = changeModel(name, { tool_set: undefined, vision: true })({
      ...settings,
      profiles: others,
    });
    expect(changed.profiles['local/other']).toEqual({ vision: true });
    expect(changed.profiles[name]).toEqual({
      context_window: 65536,
      context_mode: 'manual',
      vision: true,
    });
    expect(resetModel(name)({ profiles: others }).profiles).toEqual({
      'local/other': { vision: true },
    });
  });

  it('drops settings another protocol would refuse', () => {
    const model = { name, adapter: 'openai_responses', reasoning_effort: 'xhigh', temperature: 1 };
    const saved = (adapter: string) => setProtocol(model, adapter)({}).profiles[name];
    expect(saved('anthropic')).toEqual({
      adapter: 'anthropic',
      reasoning_effort: null,
      temperature: null,
      top_p: null,
    });
    expect(saved('ollama')).toEqual({ adapter: 'ollama', reasoning_effort: null });
    expect(saved('openai_compat')).toEqual({ adapter: 'openai_compat' });
  });

  it('forgets an emptied price instead of calling it free', () => {
    const model = { name, prices: { input: 1, output: 2 } };
    expect(setPrice(model, 'input')({}).profiles[name].prices).toEqual({ output: 2 });
    expect(setPrice(model, 'input', 0)({}).profiles[name].prices).toEqual({ input: 0, output: 2 });
  });

  it('shows a hidden model again when new tasks should use it', () => {
    expect(setNewTaskModel('ollama/old')(settings)).toEqual({
      default_model: 'ollama/old',
      hidden_models: [],
    });
    expect(hideModel(name)(settings).hidden_models).toEqual(['ollama/old', name]);
  });

  it('checks the name of a new model', () => {
    expect(() => checkNewModel(settings, 'fixture')).toThrow('provider/model');
    expect(() => checkNewModel(settings, name)).toThrow('already here');
    expect(() => checkNewModel(settings, 'openai/another')).not.toThrow();
    expect(() => checkNewModel(settings, 'native:codex:gpt-fixture')).not.toThrow();
  });

  it('lists the default model first and leaves hidden ones out', () => {
    const choice = (selector: string, extra = {}) =>
      ({ selector, label: selector, available: true, source: 'local', ...extra }) as ModelChoice;
    const listed = listModels({ ...settings, default_model: 'ollama/b' }, [
      choice('ollama/a'),
      choice('ollama/b'),
      choice('ollama/old'),
    ]).map((model) => model.selector);
    expect(listed[0]).toBe('ollama/b');
    expect(listed).toContain('ollama/a');
    expect(listed).not.toContain('ollama/old');
  });

  it('says in plain words how a model stands', () => {
    const state = (extra: object) => modelState({ available: true, ...extra } as ModelChoice);
    expect(state({ runtime: { status: 'tools_tested' } })).toEqual({
      label: 'Tested with Smok',
      tone: 'good',
    });
    expect(state({ runtime: { status: 'failed', source: 'setup_check' } }).label).toBe(
      'Last test failed',
    );
    expect(state({ source: 'native' }).label).toBe('Connected');
    expect(state({ availability: 'missing' }).label).toBe('Not installed');
    expect(state({}).label).toBe('Not tested yet');
  });
});
