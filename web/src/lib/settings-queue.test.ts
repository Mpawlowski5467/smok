import { describe, expect, it, vi } from 'vitest';
import type { Data } from './api';
import { createSettingsQueue } from './settings-queue';

/** A server that numbers its settings and refuses a change made on older ones. */
function fixture(options: { retry?: number; shownFor?: number } = {}) {
  let saved: Data = { revision: 1, a: 1, secrets: [{ name: 'KEY', configured: false }] };
  const problems: Error[] = [];
  const write = vi.fn(async (body: Data) => {
    const problem = problems.shift();
    if (problem) throw problem;
    if (body.revision !== saved.revision) throw Error('Settings changed in another client. Reload');
    const { revision, secrets: _secrets, ...changes } = body;
    saved = { ...saved, ...changes, revision: revision + 1 };
    return saved;
  });
  const read = vi.fn(async () => saved);
  const queue = createSettingsQueue({ read, write, retry: 1, shownFor: 20, ...options });
  queue.load(saved);
  return {
    queue,
    read,
    write,
    problems,
    saved: () => saved,
    elsewhere(changes: Data) {
      saved = { ...saved, ...changes, revision: saved.revision + 1 };
    },
  };
}

describe('the settings queue', () => {
  it('saves changes one at a time, each on top of the one before', async () => {
    const { queue, write, saved } = fixture();
    const first = queue.save((value) => ({ a: value.a + 1 }));
    const second = queue.save((value) => ({ a: value.a * 10 }));
    // Both show at once, although neither is saved yet.
    expect(queue.snapshot().shown).toMatchObject({ a: 20 });
    expect(queue.snapshot().settings).toMatchObject({ a: 1 });
    expect(write).toHaveBeenCalledTimes(1);
    await Promise.all([first, second]);
    expect(write.mock.calls.map(([body]) => body.revision)).toEqual([1, 2]);
    expect(saved()).toMatchObject({ a: 20, revision: 3 });
    expect(queue.snapshot()).toMatchObject({ status: 'saved', settings: { a: 20 } });
    await vi.waitFor(() => expect(queue.snapshot().status).toBe('idle'));
  });

  it('waits while a task runs and then saves', async () => {
    const { queue, write, problems, saved } = fixture();
    problems.push(
      Error('Wait for the active action or stop it first.'),
      Error('Wait for the connected agent run or stop it in Settings first.'),
    );
    const seen = new Set<string>();
    queue.subscribe(() => seen.add(queue.snapshot().status));
    await queue.save(() => ({ a: 2 }));
    expect(write).toHaveBeenCalledTimes(3);
    expect([...seen].filter((status) => status !== 'idle')).toEqual(['saving', 'waiting', 'saved']);
    expect(saved().a).toBe(2);
  });

  it('makes a change again on newer settings from another window', async () => {
    const { queue, read, elsewhere, saved } = fixture();
    elsewhere({ b: 'theirs', a: 5 });
    await queue.save((value) => ({ a: value.a + 1 }));
    expect(read).toHaveBeenCalledTimes(1);
    expect(saved()).toMatchObject({ a: 6, b: 'theirs' });
  });

  it('takes back what could not be saved and goes on with the rest', async () => {
    const { queue, problems, saved } = fixture();
    problems.push(Error('Use a number.'));
    const refused = queue.save(() => ({ a: 'x' }));
    const accepted = queue.save((value) => ({ b: value.a }));
    await expect(refused).rejects.toThrow('Use a number.');
    await accepted;
    expect(saved()).toMatchObject({ a: 1, b: 1 });
    expect(queue.snapshot().shown).toMatchObject({ a: 1, b: 1 });
  });

  it('reports a change that cannot be made on these settings', async () => {
    const { queue, write } = fixture();
    const save = queue.save(() => {
      throw Error('Another server already has this name.');
    });
    expect(queue.snapshot().shown).toMatchObject({ a: 1 });
    await expect(save).rejects.toThrow('already has this name');
    expect(write).not.toHaveBeenCalled();
    expect(queue.snapshot().status).toBe('idle');
  });

  it('sends keys without ever showing them', async () => {
    const { queue, write } = fixture();
    const save = queue.save(() => ({ secrets: { KEY: 'fixture-secret' } }));
    expect(JSON.stringify(queue.snapshot())).not.toContain('fixture-secret');
    await save;
    expect(write.mock.calls[0][0].secrets).toEqual({ KEY: 'fixture-secret' });
  });

  it('rereads quietly', async () => {
    const { queue, elsewhere } = fixture();
    elsewhere({ a: 9 });
    const seen = new Set<string>();
    queue.subscribe(() => seen.add(queue.snapshot().status));
    await queue.refresh();
    expect(queue.snapshot().shown).toMatchObject({ a: 9 });
    expect([...seen]).toEqual(['idle']);
  });
});
