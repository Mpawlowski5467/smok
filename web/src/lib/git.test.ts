import { describe, expect, it } from 'vitest';
import type { RequiredCheck, SmokEvent, VerificationReport } from './api';
import { branchName, draftBody, draftMessage, laterSteps, standingChecks, taskFiles } from './git';

const event = (type: string, data: Record<string, unknown> = {}) => ({ type, data }) as SmokEvent;
const asked = (prompt: string, more = {}) => event('turn_started', { prompt, ...more });

describe('draftMessage', () => {
  it('starts from what the task is called', () => {
    expect(draftMessage([asked('fix the bug')], 'Fix the login page.')).toBe('Fix the login page');
    expect(draftMessage([asked('Fix the bug:\nit fails')], 'New session')).toBe('Fix the bug');
    expect(draftMessage([], '')).toBe('');
  });

  it('after a commit it starts from the next thing that was asked for', () => {
    const events = [asked('First'), event('git_step', { step: 'commit' })];
    expect(draftMessage(events, 'First')).toBe('');
    expect(
      draftMessage(
        [
          ...events,
          asked('Not from the user', { worker: 'a' }),
          asked('Nor this', { internal: true }),
          asked('Second'),
          event('git_step', { step: 'push' }),
          asked('Third'),
        ],
        'First',
      ),
    ).toBe('Second');
  });

  it('is cut between words', () => {
    const cut = draftMessage([], 'word '.repeat(30));
    expect(cut.length).toBeLessThanOrEqual(72);
    expect(cut).toMatch(/word$/);
    expect(draftMessage([], 'x'.repeat(100))).toHaveLength(72);
  });
});

describe('branchName', () => {
  it('uses only plain letters, digits and dashes', () => {
    expect(branchName('Fix the login page\n\nMore')).toBe('fix-the-login-page');
    expect(branchName('Zażółć gęślą JAŹŃ!')).toBe('zazolc-gesla-jazn');
    expect(branchName('Don’t crash (#12)')).toBe('dont-crash-12');
    expect(branchName('修复')).toBe('smok-changes');
    expect(branchName('')).toBe('smok-changes');
  });

  it('is cut between words', () => {
    const name = branchName('Make the parser accept every kind of quoted name there is');
    expect(name).toBe('make-the-parser-accept-every-kind-of');
    expect(branchName('x'.repeat(80))).toHaveLength(40);
  });
});

it('laterSteps are the ones since the last turn', () => {
  const [before, after] = [
    event('git_step', { step: 'commit' }),
    event('git_step', { step: 'push' }),
  ];
  const turn = [asked('Next'), asked('Copy', { worker: 'a' }), event('turn_finished')];
  expect(laterSteps([asked('First'), before, ...turn, after])).toEqual([after]);
  expect(laterSteps([before])).toEqual([before]);
  // An undo comes after the message it takes back, so it is one of them.
  const undone = event('checkpoint_restored', { id: 4, undone: true });
  expect(laterSteps([asked('First'), undone, ...turn, undone, after])).toEqual([undone, after]);
  expect(laterSteps([])).toEqual([]);
});

const report = (more: Partial<VerificationReport>) => more as VerificationReport;
const check = (command: string, status: RequiredCheck['status']) =>
  ({ command, status }) as RequiredCheck;

describe('what the task changed', () => {
  it('counts earlier results that still stand, but nothing that an undo put back', () => {
    expect([
      ...taskFiles(
        report({
          changed_files: ['a'],
          standing: [report({ changed_files: ['b', 'a'] })],
        }),
      ),
    ]).toEqual(['a', 'b']);
    expect([
      ...taskFiles(
        report({ action: 'undo', changed_files: ['a'], stands: report({ changed_files: ['b'] }) }),
      ),
    ]).toEqual(['b']);
    expect(taskFiles(undefined).size).toBe(0);
  });

  it('takes the checks of the last message, or else the ones that still stand', () => {
    const [now, before] = [[check('a', 'passed')], [check('b', 'failed')]];
    const stands = report({ required_checks: before });
    expect(standingChecks(report({ required_checks: now, stands }))).toBe(now);
    expect(standingChecks(report({ required_checks: [], stands }))).toBe(before);
    expect(standingChecks(undefined)).toEqual([]);
  });
});

describe('draftBody', () => {
  const [first, second] = [
    { id: '1', subject: 'First' },
    { id: '2', subject: 'Second' },
  ];

  it('lists several commits from the first to the last', () => {
    expect(draftBody([second, first], [], 0)).toBe('## Changes\n\n- First\n- Second');
    expect(draftBody([first], [], 0)).toBe('');
  });

  it('claims no more about a check than is known', () => {
    const checks = [
      check('pytest', 'passed'),
      check('echo `date`', 'failed'),
      check('lint', 'stale'),
      check('build', 'unavailable'),
    ];
    expect(draftBody([first], checks, 0)).toBe(
      [
        '## Checks\n',
        '- `pytest`: passed',
        '- `` echo `date` ``: did not pass',
        '- `lint`: was not run since the last change',
        '- `build`: not confirmed',
      ].join('\n'),
    );
    expect(draftBody([first], checks.slice(0, 1), 2)).toContain(
      'passed, in a folder with other changes that are not in this pull request',
    );
  });
});
