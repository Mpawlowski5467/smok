import { describe, expect, it } from 'vitest';
import type { VerificationReport } from './api';
import {
  endingWords,
  groupTasks,
  openTaskState,
  resultState,
  taskNote,
  type TaskState,
} from './task-state';

const event = (type: string, data = {}) => ({ type, data });
const report = (checks: string[], changed: string[] = [], action = '') =>
  ({
    action,
    changed_files: changed,
    required_checks: checks.map((status) => ({ command: 'pytest -q', status })),
  }) as unknown as VerificationReport;

describe('groupTasks', () => {
  it('puts what waits for you first and keeps the order inside a group', () => {
    const rows = (
      [
        'checked',
        'interrupted',
        'working',
        'question',
        'new',
        'failed',
        'waiting',
        'undone',
        'error',
        'stopped',
      ] as TaskState[]
    ).map((state) => ({ state }));
    expect(groupTasks(rows)).toEqual([
      { name: 'Needs you', tasks: [{ state: 'question' }, { state: 'waiting' }] },
      { name: 'Working', tasks: [{ state: 'working' }] },
      {
        name: 'Not finished',
        tasks: [
          { state: 'interrupted' },
          { state: 'failed' },
          { state: 'error' },
          { state: 'stopped' },
        ],
      },
      { name: 'Not started', tasks: [{ state: 'new' }] },
      { name: 'Done', tasks: [{ state: 'checked' }, { state: 'undone' }] },
    ]);
  });

  it('leaves out empty groups', () => {
    expect(groupTasks([{ state: 'answered' as TaskState }]).map((group) => group.name)).toEqual([
      'Done',
    ]);
    expect(groupTasks([])).toEqual([]);
  });
});

describe('taskNote', () => {
  it('counts the versions of a comparison', () => {
    expect(taskNote('choose', 2)).toBe('Two versions to pick from');
    expect(taskNote('choose', 1)).toBe('One version to pick from');
    expect(taskNote('choose', 9)).toBe('9 versions to pick from');
    expect(taskNote('choose')).toBe('Versions to pick from');
    expect(taskNote('checked', 2)).toBe('Checked');
  });
});

describe('resultState', () => {
  it.each([
    ['checked', report(['passed'], ['a.py'])],
    ['failed', report(['passed', 'failed'], ['a.py'])],
    ['stale', report(['stale'], ['a.py'])],
    ['unchecked', report([], ['a.py'])],
    ['answered', report([])],
    ['undone', report(['passed'], [], 'undo')],
    // It tried to change something: with nothing changed at all, that is not an answer.
    ['interrupted', { ...report([]), unmade: ['a.py'] }],
    ['interrupted', { ...report(['passed']), unmade: ['a.py'] }],
    ['failed', { ...report(['failed']), unmade: ['a.py'] }],
    ['checked', { ...report(['passed'], ['b.py']), unmade: ['a.py'] }],
    // The person said no, and nothing else came of it.
    ['declined', { ...report([]), turned_down: ['a.py'] }],
    ['declined', { ...report(['passed']), turned_down: ['a.py'] }],
    ['failed', { ...report(['failed']), turned_down: ['a.py'] }],
    ['interrupted', { ...report([]), unmade: ['a.py'], turned_down: ['b.py'] }],
    ['checked', { ...report(['passed'], ['b.py']), turned_down: ['a.py'] }],
  ])('is %s', (state, value) => {
    expect(resultState(value)).toBe(state);
  });
});

describe('openTaskState', () => {
  const ask = event('turn_started', { prompt: 'Fix it' });
  const read = (
    events: ReturnType<typeof event>[],
    more: Partial<Parameters<typeof openTaskState>[0]> = {},
  ) => openTaskState({ events, busy: false, waiting: false, question: false, ...more });

  it('lets what needs you win over what runs', () => {
    expect(read([ask], { busy: true, waiting: true, question: true }).state).toBe('waiting');
    expect(read([ask], { busy: true, question: true }).state).toBe('working');
    expect(read([ask], { question: true }).state).toBe('question');
  });

  it('is new until something was asked', () => {
    expect(read([]).state).toBe('new');
  });

  it('says how the last message ended', () => {
    const end = (reason: string) => read([ask, event('turn_finished', { reason })]).state;
    expect(end('cancelled')).toBe('stopped');
    expect(end('checks_unmet')).toBe('failed');
    expect(end('time_limit')).toBe('interrupted');
    expect(end('error')).toBe('error');
    expect(read([ask]).state).toBe('interrupted');
  });

  it('goes by the saved result once it is there', () => {
    const events = [ask, event('turn_finished', { reason: 'complete' })];
    expect(read(events).state).toBeUndefined();
    expect(read(events, { report: report(['passed'], ['a.py']) }).state).toBe('checked');
  });

  it('stays where an earlier message brought it after a question or an undo', () => {
    const events = [ask, event('turn_finished', { reason: 'complete' })];
    const stands = report(['stale'], ['a.py']);
    expect(read(events, { report: { ...report([]), stands } })).toEqual({
      state: 'stale',
      last: 'answered',
    });
    expect(read(events, { report: { ...report([], ['b.py'], 'undo'), stands } })).toEqual({
      state: 'stale',
      last: 'undone',
    });
  });

  it('offers the versions of a comparison until one is used', () => {
    const events = [
      event('council_started', { task: 'Fix it' }),
      event('council_finished', {
        candidates: [{ check: { ok: true } }, { check: { ok: false } }],
      }),
      event('turn_finished', { reason: 'complete' }),
    ];
    expect(read(events)).toEqual({ state: 'choose', versions: 2 });
    expect(
      read([...events, event('candidate_accepted')], { report: report([], ['a.py']) }).state,
    ).toBe('unchecked');
  });

  it('is not fooled by what a helper does', () => {
    const helper = event('turn_finished', { reason: 'error', worker: 'w1' });
    expect(
      read([ask, event('turn_finished', { reason: 'complete' }), helper], { report: report([]) })
        .state,
    ).toBe('answered');
  });
});

describe('endingWords', () => {
  it('has plain words for the usual reasons and shows the others as they are', () => {
    expect(endingWords('cancelled')).toBe('Stopped here.');
    expect(endingWords('model_gone')).toBe('Ended early: model gone.');
    expect(endingWords()).toBe('Ended early: no reason given.');
  });
});
