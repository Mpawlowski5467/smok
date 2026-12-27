import { describe, expect, it } from 'vitest';
import type { Data, SmokEvent } from './api';
import { asked, readComparison } from './comparison';

const event = (type: string, data: Data = {}) => ({ type, data }) as SmokEvent;
const place = (run: string, index: number) => `/p/.smok/team/runs/${run}/candidate-${index}`;
const started = (id = 'one', task = 'Repair the total.') =>
  event('council_started', { id, task, models: ['local/a', 'local/b'] });
const evidence = (id: string, index: number, diff = `diff ${index}`) =>
  event('worker_evidence', {
    workspace: place(id, index),
    changed_files: [`file${index}.py`],
    diff,
  });
const row = (candidate: number, more: Data = {}) => ({
  candidate,
  model: candidate ? 'local/b' : 'local/a',
  reason: 'complete',
  summary: `Did ${candidate}`,
  errors: [],
  denied: false,
  check: { ok: true, output: 'passed' },
  patch_chars: 10,
  ...more,
});
const finished = (candidates: Data[], id = 'one') =>
  event('council_finished', { id, task: 'Repair the total.', status: 'complete', candidates });
const both = [started(), evidence('one', 0), evidence('one', 1), finished([row(0), row(1)])];

describe('asked', () => {
  it('leaves out the notes that are added for the models', () => {
    expect(asked('Repair it.\n\nProject workbench guidance: small')).toBe('Repair it.');
    expect(asked(undefined)).toBe('');
  });
});

describe('readComparison', () => {
  it('finds nothing in a chat without one', () => {
    expect(readComparison([event('turn_started')], false)).toBeUndefined();
  });

  it('lists the models while they work, and tells a stop from a wait', () => {
    const running = readComparison([started()], true)!;
    expect(running).toMatchObject({ id: 'one', task: 'Repair the total.', state: 'running' });
    expect(running.versions.map((item) => [item.letter, item.model, item.finished])).toEqual([
      ['A', 'local/a', false],
      ['B', 'local/b', false],
    ]);
    expect(readComparison([started()], false)!.state).toBe('stopped');
    // The chat is busy again, but with something else.
    const later = [started(), event('turn_finished', { reason: 'cancelled' }), event('idle')];
    expect(readComparison([...later, event('turn_started')], true)!.state).toBe('stopped');
  });

  it('puts each model together with the changes from its own copy', () => {
    const { state, versions } = readComparison(both, false)!;
    expect(state).toBe('ready');
    expect(versions[1]).toMatchObject({
      letter: 'B',
      model: 'local/b',
      summary: 'Did 1',
      diff: 'diff 1',
      files: ['file1.py'],
      usable: true,
      problem: '',
    });
  });

  it.each([
    ['a failed check', { check: { ok: false, output: 'no' } }, ''],
    ['no changes', { patch_chars: 0 }, ''],
    ['a time limit', { reason: 'timeout' }, 'It ran out of time.'],
    ['a repeated step', { reason: 'stalled' }, 'It kept repeating the same step.'],
    ['a refusal', { denied: true }, 'Something it asked for was not allowed.'],
    [
      'a request nobody answered',
      { denied: true, unanswered: true },
      'It asked for something, and nobody answered in time.',
    ],
    ['an error', { errors: ['The model went away.'] }, 'The model went away.'],
    ['a patch that could not be made', { patch_error: 'Too large.' }, 'Too large.'],
  ])('does not offer a version with %s', (_, more, problem) => {
    const events = [started(), finished([row(0, more), row(1)])];
    const [first, second] = readComparison(events, false)!.versions;
    expect(first.usable).toBe(false);
    expect(first.problem).toBe(problem);
    expect(second.usable).toBe(true);
  });

  it('knows which version is in the files, and until when one undo takes it out', () => {
    const accepted = event('candidate_accepted', { id: 'one', candidate: 1, checkpoint: 4 });
    const read = (...more: SmokEvent[]) => readComparison([...both, accepted, ...more], false)!;
    expect(read()).toMatchObject({ used: 1, undoable: true });
    const restored = event('checkpoint_restored', { checkpoint: 4 });
    expect(read(restored)).toMatchObject({ used: undefined, undoable: false });
    // Later work would be undone instead.
    const turn = event('turn_started', { prompt: 'Go on.' });
    expect(read(turn)).toMatchObject({ used: 1, undoable: false });
    expect(read(turn, restored)).toMatchObject({ used: 1, undoable: false });
    // Nothing was saved to go back to.
    const plain = event('candidate_accepted', { id: 'one', candidate: 1, checkpoint: null });
    expect(readComparison([...both, plain], false)).toMatchObject({ used: 1, undoable: false });
  });

  it('reports what went wrong until something else happens', () => {
    const failed = event('error', { message: 'workspace changed since the council started' });
    expect(readComparison([...both, failed], false)!.issue).toContain('workspace changed');
    const next = event('turn_started', { prompt: 'Go on.' });
    expect(readComparison([...both, failed, next], false)!.issue).toBe('');
  });

  it('shows the newest one unless an earlier one is asked for', () => {
    const events = [...both, started('two', 'Another task.')];
    expect(readComparison(events, true)).toMatchObject({ id: 'two', state: 'running' });
    expect(readComparison(events, true, 'one')).toMatchObject({ id: 'one', state: 'ready' });
  });

  it('works from the report alone once the beginning is no longer in the chat', () => {
    const only = readComparison([finished([row(0), row(1)])], false)!;
    expect(only).toMatchObject({ id: 'one', task: 'Repair the total.', state: 'ready' });
    expect(only.versions).toHaveLength(2);
  });
});
