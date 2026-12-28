import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  api,
  mergeEvent,
  prependEarlierEvents,
  reconcileEventSnapshot,
  unreachable,
  type SmokEvent,
} from './api';

const event = (type: string, data: Record<string, unknown> = {}, uiKey?: number): SmokEvent =>
  uiKey === undefined ? { type, data } : { type, data, uiKey };
const counter = (start: number) => {
  let value = start;
  return () => ++value;
};
const keys = (events: SmokEvent[]) => events.map((item) => item.uiKey);

describe('mergeEvent', () => {
  it('appends events that are not streamed text without mutating the log', () => {
    const log = [event('turn_started', { prompt: 'Hi' }, 1)];
    const next = mergeEvent(log, event('tool_call', { id: 'a' }, 2));
    expect(next).toHaveLength(2);
    expect(next[1]).toEqual({ type: 'tool_call', data: { id: 'a' }, uiKey: 2 });
    expect(log).toHaveLength(1);
  });

  it('folds consecutive deltas into one row that keeps its identity and arrival state', () => {
    const log = [{ ...event('text_delta', { text: 'The work' }, 7), live: true }];
    const next = mergeEvent(log, { ...event('text_delta', { text: 'space' }, 8), live: false });
    expect(next).toEqual([
      { type: 'text_delta', data: { text: 'The workspace' }, uiKey: 7, live: true },
    ]);
    // The previous row object is replaced, never edited in place.
    expect(log[0].data.text).toBe('The work');
  });

  it('keeps reasoning, answers, workers, and reasoning kinds in separate rows', () => {
    const answer = event('text_delta', { text: 'Answer' }, 1);
    expect(mergeEvent([answer], event('reasoning_delta', { text: 'Why' }, 2))).toHaveLength(2);
    expect(mergeEvent([answer], event('text_delta', { text: 'B', worker: 'w1' }, 2))).toHaveLength(
      2,
    );
    const summary = event('reasoning_delta', { text: 'A', kind: 'summary' }, 1);
    expect(
      mergeEvent([summary], event('reasoning_delta', { text: 'B', kind: 'raw' }, 2)),
    ).toHaveLength(2);
    expect(
      mergeEvent([summary], event('reasoning_delta', { text: 'B', kind: 'summary' }, 2)),
    ).toHaveLength(1);
  });

  it('does not fold a delta into an earlier row once another event intervened', () => {
    const log = [event('text_delta', { text: 'First' }, 1), event('tool_call', { id: 'a' }, 2)];
    const next = mergeEvent(log, event('text_delta', { text: 'Second' }, 3));
    expect(next.map((item) => item.data.text)).toEqual(['First', undefined, 'Second']);
  });

  it('keeps only the newest 100,000 characters of a streamed row', () => {
    const log = [event('text_delta', { text: 'a'.repeat(99_999) }, 1)];
    const [row] = mergeEvent(log, event('text_delta', { text: 'bcd' }, 2));
    expect(row.data.text).toHaveLength(100_000);
    expect(row.data.text.endsWith('abcd')).toBe(true);
    expect(row.data.text.startsWith('aa')).toBe(true);
  });

  it('keeps only the newest 400 events', () => {
    const log = Array.from({ length: 400 }, (_, index) => event('tool_call', { id: index }, index));
    const next = mergeEvent(log, event('tool_call', { id: 400 }, 400));
    expect(next).toHaveLength(400);
    expect(next[0].data.id).toBe(1);
    expect(next.at(-1)?.data.id).toBe(400);
  });
});

describe('reconcileEventSnapshot', () => {
  it('gives every row of a first snapshot a fresh key and marks it as history', () => {
    const next = reconcileEventSnapshot(
      [],
      [{ ...event('turn_started', { prompt: 'Hi' }), live: true }, event('text_delta', {})],
      counter(10),
    );
    expect(keys(next)).toEqual([11, 12]);
    expect(next.every((item) => item.live === false)).toBe(true);
  });

  it('keeps the keys of rows that are still present and numbers only the new ones', () => {
    const previous = [
      event('turn_started', { prompt: 'Hi' }, 1),
      event('model_started', { model: 'm' }, 2),
      event('text_delta', { text: 'Done.' }, 3),
      event('turn_finished', { reason: 'complete' }, 4),
    ];
    const incoming = [
      ...previous.map(({ type, data }) => ({ type, data })),
      event('turn_started', { prompt: 'Again' }),
    ];
    expect(keys(reconcileEventSnapshot(previous, incoming, counter(100)))).toEqual([
      1, 2, 3, 4, 101,
    ]);
  });

  it('follows a snapshot window that has dropped the oldest rows', () => {
    const previous = [
      event('model_started', { model: 'a' }, 1),
      event('model_started', { model: 'b' }, 2),
      event('model_started', { model: 'c' }, 3),
    ];
    const incoming = [
      event('model_started', { model: 'b' }),
      event('model_started', { model: 'c' }),
      event('model_started', { model: 'd' }),
    ];
    expect(keys(reconcileEventSnapshot(previous, incoming, counter(100)))).toEqual([2, 3, 101]);
  });

  it('keeps a streaming paragraph mounted when the snapshot carries more of its text', () => {
    const previous = [
      event('turn_started', { prompt: 'Hi' }, 1),
      { ...event('text_delta', { text: 'The work' }, 2), live: true },
    ];
    const incoming = [
      event('turn_started', { prompt: 'Hi' }),
      event('text_delta', { text: 'The workspace is ready.' }),
    ];
    const next = reconcileEventSnapshot(previous, incoming, counter(100));
    expect(keys(next)).toEqual([1, 2]);
    expect(next[1].data.text).toBe('The workspace is ready.');
    expect(next[1].live).toBe(false);
  });

  it('keeps a lone streaming paragraph only when the snapshot text continues it', () => {
    const previous = [{ ...event('text_delta', { text: 'Hello' }, 5), live: true }];
    expect(
      keys(
        reconcileEventSnapshot(
          previous,
          [event('text_delta', { text: 'Hello there' })],
          counter(100),
        ),
      ),
    ).toEqual([5]);
    expect(
      keys(
        reconcileEventSnapshot(previous, [event('text_delta', { text: 'Goodbye' })], counter(100)),
      ),
    ).toEqual([101]);
    expect(
      keys(
        reconcileEventSnapshot(
          previous,
          [event('reasoning_delta', { text: 'Hello there' })],
          counter(100),
        ),
      ),
    ).toEqual([101]);
  });

  it('recognises tool rows by id even when their payload and neighbours changed', () => {
    const previous = [
      event('tool_call', { id: 'read', name: 'read_file', arguments: '{"path":"a"}' }, 4),
      event('tool_result', { id: 'read', content: 'partial' }, 5),
    ];
    const incoming = [
      event('history_restored', { messages: [] }),
      event('tool_call', { id: 'read', name: 'read_file', arguments: '{"path":"a"}' }),
      event('tool_result', { id: 'read', content: 'complete', is_error: false }),
    ];
    expect(keys(reconcileEventSnapshot(previous, incoming, counter(100)))).toEqual([101, 4, 5]);
  });

  it('separates rows of different workers that share a tool id', () => {
    const previous = [event('tool_call', { id: 'read', worker: 'w1' }, 4)];
    const incoming = [
      event('tool_call', { id: 'read', worker: 'w2' }),
      event('tool_call', { id: 'read', worker: 'w1' }),
    ];
    expect(keys(reconcileEventSnapshot(previous, incoming, counter(100)))).toEqual([101, 4]);
  });

  it('recognises a turn by its start time', () => {
    const previous = [event('turn_started', { prompt: 'Hi', started_at: 12.5 }, 9)];
    const incoming = [
      event('checkpoint_restored', { marker: 1 }),
      event('turn_started', { prompt: 'Hi (edited)', started_at: 12.5 }),
    ];
    expect(keys(reconcileEventSnapshot(previous, incoming, counter(100)))).toEqual([101, 9]);
  });

  it('never gives one key to two rows when a provider reuses a tool id', () => {
    const previous = [event('tool_call', { id: 'call_0', name: 'read_file' }, 3)];
    const incoming = [
      event('tool_call', { id: 'call_0', name: 'read_file' }),
      event('tool_call', { id: 'call_0', name: 'read_file' }),
      event('tool_call', { id: 'call_0', name: 'read_file' }),
    ];
    const result = keys(reconcileEventSnapshot(previous, incoming, counter(100)));
    expect(new Set(result).size).toBe(3);
    expect(result).toContain(3);
  });

  it('returns an empty log for an empty snapshot', () => {
    expect(reconcileEventSnapshot([event('text_delta', { text: 'x' }, 1)], [], counter(0))).toEqual(
      [],
    );
  });
});

describe('api', () => {
  afterEach(() => vi.unstubAllGlobals());
  const respond = (body: string | null, status = 200) => {
    const fetchMock = vi.fn(async () => new Response(body, { status }));
    vi.stubGlobal('fetch', fetchMock);
    return fetchMock;
  };

  it('requests under /api and returns the parsed body', async () => {
    const fetchMock = respond('{"id":"s1"}');
    await expect(api('/sessions')).resolves.toEqual({ id: 's1' });
    expect(fetchMock).toHaveBeenCalledWith('/api/sessions', {
      method: 'GET',
      headers: {},
      body: undefined,
    });
  });

  it('sends a JSON body with its content type', async () => {
    const fetchMock = respond('{}');
    await api('/sessions/s1/actions', 'POST', { action: 'prompt' });
    expect(fetchMock).toHaveBeenCalledWith('/api/sessions/s1/actions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{"action":"prompt"}',
    });
  });

  it('accepts an empty 204 response', async () => {
    respond(null, 204);
    await expect(api('/sessions/s1', 'DELETE')).resolves.toBeNull();
  });

  it('reports a successful response it cannot read instead of a parser error', async () => {
    respond('<!doctype html><title>Proxy</title>');
    await expect(api('/bootstrap')).rejects.toThrow(
      'Smok returned an unreadable response. Retry, or restart the app.',
    );
    respond('');
    await expect(api('/bootstrap')).rejects.toThrow('Smok returned an unreadable response.');
  });

  it('reports the status of a failure without a readable body', async () => {
    respond('Bad Gateway', 502);
    await expect(api('/bootstrap')).rejects.toThrow(
      'The request failed (HTTP 502). Retry, or restart the app.',
    );
  });

  it('surfaces the detail the server gave for a failure', async () => {
    respond('{"detail":"Session is busy."}', 409);
    await expect(api('/sessions/s1/actions', 'POST', {})).rejects.toThrow('Session is busy.');
  });

  it('replaces structured validation details with a readable message', async () => {
    respond('{"detail":[{"loc":["body","model"],"msg":"field required"}]}', 422);
    await expect(api('/sessions', 'POST', {})).rejects.toThrow(
      'The request could not be completed. Check the form values.',
    );
    respond('{}', 500);
    await expect(api('/sessions', 'POST', {})).rejects.toThrow(
      'The request could not be completed. Check the form values.',
    );
  });

  it('says that Smok does not answer instead of what the browser calls it', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        throw new TypeError('Failed to fetch');
      }),
    );
    const failure = await api('/bootstrap').catch((error) => error);
    expect(String(failure)).toBe('Error: ' + unreachable);
    expect(String(failure.cause)).toBe('TypeError: Failed to fetch');
  });
});

describe('prependEarlierEvents', () => {
  const row = (name: string, uiKey?: number) => event('model_started', { model: name }, uiKey);
  const names = (events: SmokEvent[]) => events.map((item) => item.data.model ?? item.data.text);

  it('adds the older rows in front and keeps the rows on screen untouched', () => {
    const previous = [row('p1', 1), { ...row('p2', 2), live: true }];
    const next = prependEarlierEvents(
      previous,
      [row('o1'), row('o2'), row('p1'), row('p2')],
      counter(100),
    )!;
    expect(names(next)).toEqual(['o1', 'o2', 'p1', 'p2']);
    expect(keys(next)).toEqual([101, 102, 1, 2]);
    // The same objects, so memoized rows do not re-render and stay open.
    expect(next[2]).toBe(previous[0]);
    expect(next[3]).toBe(previous[1]);
    expect(next[0].live).toBe(false);
  });

  it('keeps events that arrived live after the history was read', () => {
    const previous = [row('p1', 1), row('p2', 2), row('new', 3)];
    const next = prependEarlierEvents(previous, [row('o1'), row('p1'), row('p2')], counter(100))!;
    expect(names(next)).toEqual(['o1', 'p1', 'p2', 'new']);
    expect(keys(next)).toEqual([101, 1, 2, 3]);
  });

  it('does not duplicate events the history already contains beyond the rows on screen', () => {
    const previous = [row('p1', 1), row('p2', 2)];
    const next = prependEarlierEvents(
      previous,
      [row('o1'), row('p1'), row('p2'), row('ahead')],
      counter(100),
    )!;
    // The newer event will arrive over the socket; it is not added twice.
    expect(names(next)).toEqual(['o1', 'p1', 'p2']);
  });

  it('keeps a paragraph that is still streaming exactly as the page holds it', () => {
    const streaming = {
      ...event('text_delta', { text: 'The answer so far and more' }, 3),
      live: true,
    };
    const previous = [row('p1', 1), row('p2', 2), streaming];
    const next = prependEarlierEvents(
      previous,
      [row('o1'), row('p1'), row('p2'), event('text_delta', { text: 'The answer so far' })],
      counter(100),
    )!;
    expect(names(next)).toEqual(['o1', 'p1', 'p2', 'The answer so far and more']);
    expect(next.at(-1)).toBe(streaming);
  });

  it('never reuses a key that a row on screen already has', () => {
    const previous = [row('p1', 101), row('p2', 102)];
    const next = prependEarlierEvents(previous, [row('o1'), row('p1'), row('p2')], counter(100))!;
    expect(new Set(keys(next)).size).toBe(3);
  });

  it('adds nothing when the history holds no older rows', () => {
    const previous = [row('p1', 1), row('p2', 2)];
    expect(prependEarlierEvents(previous, [row('p1'), row('p2')], counter(100))).toEqual(previous);
  });

  it('takes the whole history when nothing is on screen', () => {
    const next = prependEarlierEvents([], [row('o1'), row('o2')], counter(100))!;
    expect(keys(next)).toEqual([101, 102]);
  });

  it('declines when the two windows share no rows', () => {
    expect(
      prependEarlierEvents([row('p1', 1)], [row('x1'), row('x2')], counter(100)),
    ).toBeUndefined();
    expect(
      prependEarlierEvents(
        [event('text_delta', { text: 'only streaming' }, 1)],
        [row('o1')],
        counter(100),
      ),
    ).toBeUndefined();
  });
});

describe('mergeEvent with a raised cap', () => {
  it('keeps a longer loaded history instead of trimming it to the default', () => {
    const log = Array.from({ length: 1200 }, (_, index) =>
      event('tool_call', { id: index }, index),
    );
    expect(mergeEvent(log, event('tool_call', { id: 1200 }, 1200), 1200)).toHaveLength(1200);
    expect(mergeEvent(log, event('tool_call', { id: 1200 }, 1200), 3600)).toHaveLength(1201);
    expect(mergeEvent(log, event('tool_call', { id: 1200 }, 1200))).toHaveLength(400);
  });
});
