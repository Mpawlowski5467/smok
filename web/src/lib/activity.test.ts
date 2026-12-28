import { describe, expect, it } from 'vitest';
import { turnActivity } from './activity';

describe('turnActivity', () => {
  const event = (type: string, data = {}) => ({ type, data });
  const comparison = [
    event('council_started', { task: 'Fix it' }),
    event('turn_finished', { reason: 'complete' }),
  ];
  const oracle = event('worker_started', { role: 'oracle', model: 'fixture/two' });
  const read = (events: ReturnType<typeof event>[], busy: boolean) =>
    turnActivity(events, busy, [], true);

  it('follows a comparison', () => {
    expect(read(comparison.slice(0, 1), true).label).toBe('Comparing models');
    expect(read(comparison, false)).toMatchObject({
      phase: 'complete',
      detail: 'The versions are ready',
    });
  });

  it('is about a second opinion once you ask for one yourself', () => {
    expect(read([...comparison, oracle], true)).toMatchObject({
      label: 'Getting a second opinion',
      detail: 'Asking fixture/two.',
    });
    expect(
      read([...comparison, oracle, event('worker_finished', { reason: 'complete' })], false),
    ).toMatchObject({ phase: 'complete', detail: 'The second opinion is here' });
    expect(
      read([...comparison, oracle, event('worker_finished', { reason: 'error' })], false),
    ).toMatchObject({ phase: 'stopped', detail: 'No second opinion arrived' });
  });

  it('says that older messages are being summed up', () => {
    const start = event('turn_started', { prompt: 'Go on' });
    const summing = event('model_started', { purpose: 'compaction' });
    expect(read([start, summing], true).label).toBe('Summing up the older messages');
    const next = [event('compaction_finished'), event('model_started', { purpose: 'main' })];
    expect(read([start, summing, ...next], true).label).toBe('Waiting for the model');
  });

  it('names the step that runs', () => {
    const events = [
      event('turn_started', { prompt: 'Look around' }),
      event('tool_call', { id: '1', name: 'read_file', arguments: '{"path":"hello.py"}' }),
    ];
    expect(read(events, true)).toMatchObject({
      phase: 'working',
      label: 'Reading',
      detail: 'hello.py',
    });
  });

  it('stays with the turn when the model asks for a second opinion in it', () => {
    const start = event('turn_started', { prompt: 'Look around' });
    expect(read([...comparison, start, oracle], true).start).toBe(start);
  });
});
