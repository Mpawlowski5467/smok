import { expect, it } from 'vitest';
import { notPassed } from './ResultCard';

it('says why the checks do not count', () => {
  expect(notPassed([{ status: 'failed' }, { status: 'missing' }])).toContain('failed');
  expect(notPassed([{ status: 'denied' }])).toContain('not allowed to run');
  expect(notPassed([{ status: 'missing' }])).toMatch(/^The check was never run/);
  expect(notPassed([{ status: 'passed' }, { status: 'missing' }])).toMatch(/^At least one check/);
  expect(notPassed([{ status: 'stale' }])).toContain('changed after the check ran');
  for (const status of ['unavailable', 'background_running'] as const)
    expect(notPassed([{ status }])).toContain('could not be confirmed');
});
