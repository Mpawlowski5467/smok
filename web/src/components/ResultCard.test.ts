import { expect, it } from 'vitest';
import { notPassed, ownTest, testOrigin } from './ResultCard';

it('says why the checks do not count', () => {
  expect(notPassed([{ status: 'failed' }, { status: 'missing' }])).toContain('failed');
  expect(notPassed([{ status: 'denied' }])).toContain('not allowed to run');
  expect(notPassed([{ status: 'unanswered' }])).toContain('Nobody answered in time');
  expect(notPassed([{ status: 'missing' }])).toMatch(/^The check was never run/);
  expect(notPassed([{ status: 'passed' }, { status: 'missing' }])).toMatch(/^At least one check/);
  expect(notPassed([{ status: 'stale' }])).toContain('changed after the check ran');
  for (const status of ['unavailable', 'background_running'] as const)
    expect(notPassed([{ status }])).toContain('could not be confirmed');
});

it('names a test the model ran itself only while it still counts', () => {
  const run = (command: string, extra = {}) => ({
    command,
    ok: true,
    source: 'shell',
    matches_current_files: true,
    ...extra,
  });
  expect(ownTest([run('python3 -m unittest -q'), run('pytest -q')])).toBe('pytest -q');
  for (const command of ['npm test', 'npm run test:unit', 'make check', 'cargo build', 'tsc -b'])
    expect(ownTest([run(command)]), command).toBe(command);
  // These succeed whatever the work is like.
  for (const command of ['ls -la', 'cat notes.txt', 'git status', 'echo latest'])
    expect(ownTest([run(command)]), command).toBeUndefined();
  for (const extra of [
    { ok: false },
    { matches_current_files: false },
    { matches_current_files: undefined },
    { source: 'worker' },
    { source: 'background' },
  ])
    expect(ownTest([run('pytest -q', extra)])).toBeUndefined();
});

it('does not call a check someone set before a choice of the model', () => {
  const before = [
    {
      action: 'prompt',
      changed_files: ['a.py'],
      required_checks: [{ command: 'pytest -q', status: 'passed' as const }],
    },
    { action: 'prompt', changed_files: ['b.py'] },
  ];
  expect(testOrigin('pytest -q', before)).toBe('You set it as a check earlier in this task.');
  expect(testOrigin('npm test', before, ['npm test'])).toBe(
    'It is one of the checks this project keeps.',
  );
  expect(testOrigin('ruff check .', before, ['npm test'])).toMatch(/^Smok chose that test itself/);
  expect(testOrigin('ruff check .')).toMatch(/^Smok chose that test itself/);
});
