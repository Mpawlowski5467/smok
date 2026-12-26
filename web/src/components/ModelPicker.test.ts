import { describe, expect, it } from 'vitest';
import { type ModelChoice, problem } from './ModelPicker';

const model = (values: Partial<ModelChoice>) => ({ selector: 'a/b', ...values }) as ModelChoice;

describe('model warnings', () => {
  it('does not warn about a saved model nobody has asked yet', () => {
    expect(problem(model({ available: false, availability: 'unverified' }))).toBe(false);
  });

  it('does not warn about a model that has just answered', () => {
    for (const status of ['responded', 'tools_tested'])
      expect(
        problem(model({ available: false, runtime: { status } as ModelChoice['runtime'] })),
      ).toBe(false);
  });

  it('warns when the model is gone, cannot be used, or failed last time', () => {
    expect(problem(model({ available: false, availability: 'missing' }))).toBe(true);
    expect(problem(model({ available: true, selectable: false }))).toBe(true);
    for (const status of ['failed', 'unavailable', 'unsupported'])
      expect(
        problem(model({ available: true, runtime: { status } as ModelChoice['runtime'] })),
      ).toBe(true);
  });
});
