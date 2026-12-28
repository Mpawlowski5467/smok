import { expect, test } from '@playwright/test';
import { mergeEvent, reconcileEventSnapshot, type SmokEvent } from '../src/lib/api';
import { turnActivity } from '../src/lib/activity';

const event = (type: string, data: SmokEvent['data'], uiKey?: number): SmokEvent => ({
  type,
  data,
  uiKey,
  live: uiKey !== undefined,
});

function reconcile(previous: SmokEvent[], incoming: SmokEvent[]) {
  let sequence = Math.max(0, ...previous.map((item) => item.uiKey || 0));
  return reconcileEventSnapshot(previous, incoming, () => ++sequence);
}

test('reconnect snapshots preserve existing rows and clear live animation flags', () => {
  const previous = [
    event('turn_started', { prompt: 'Inspect the project', started_at: 100 }, 10),
    event('tool_call', { id: 'read-1', name: 'read_file', arguments: '{}' }, 11),
    event('tool_result', { id: 'read-1', content: 'File contents' }, 12),
    event('text_delta', { text: 'The project uses React.' }, 13),
  ];
  const result = reconcile(previous, JSON.parse(JSON.stringify(previous)));
  expect(result.map((item) => item.uiKey)).toEqual([10, 11, 12, 13]);
  expect(result.every((item) => item.live === false)).toBe(true);
});

test('snapshots and later live deltas extend the same streamed paragraph without replay', () => {
  for (const type of ['text_delta', 'reasoning_delta']) {
    const previous = [
      event('model_started', { iteration: 1 }, 20),
      event(type, { text: 'First', kind: 'summary' }, 21),
    ];
    const result = reconcile(previous, [
      event('model_started', { iteration: 1 }),
      event(type, { text: 'First, inspect the project.', kind: 'summary' }),
    ]);
    expect(result.at(-1)?.uiKey).toBe(21);
    const extended = mergeEvent(result, event(type, { text: ' Then test.', kind: 'summary' }, 22));
    expect(extended.at(-1)).toMatchObject({
      uiKey: 21,
      live: false,
      data: { text: 'First, inspect the project. Then test.' },
    });
  }
});

test('a sliding 400-event snapshot retains overlapping tool and text identities', () => {
  const previous = Array.from({ length: 399 }, (_, index) =>
    event('tool_call', { id: `tool-${index}`, name: 'read_file' }, index + 1),
  );
  previous.push(event('text_delta', { text: 'Reply' }, 400));
  const incoming = [
    ...previous.slice(3, -1),
    event('text_delta', { text: 'Reply continued' }),
    event('usage', { output_tokens: 20 }),
    event('turn_finished', { reason: 'complete' }),
    event('idle', {}),
  ];
  const result = reconcile(previous, incoming);
  expect(result).toHaveLength(400);
  expect(result.slice(0, 397).map((item) => item.uiKey)).toEqual(
    previous.slice(3).map((item) => item.uiKey),
  );
  expect(new Set(result.map((item) => item.uiKey)).size).toBe(400);
  expect(result.every((item) => !item.live)).toBe(true);
});

test('tool IDs survive snapshot context changes without mixing workers', () => {
  const previous = [
    event('tool_call', { id: 'read-1', name: 'read_file', worker: 'worker-a' }, 30),
    event('tool_call', { id: 'read-1', name: 'read_file' }, 31),
  ];
  const result = reconcile(previous, [
    event('history_restored', { messages: [] }),
    event('tool_call', { id: 'read-1', name: 'read_file', arguments: '{"path":"a"}' }),
    event('tool_call', { id: 'read-1', name: 'read_file', worker: 'worker-a' }),
  ]);
  expect(result.slice(1).map((item) => item.uiKey)).toEqual([31, 30]);
  expect(result[0].uiKey).toBeGreaterThan(31);
});

test('bounded streamed text keeps its identity after the leading text is truncated', () => {
  const oldText = 'A'.repeat(50000) + 'B'.repeat(50000);
  const newText = oldText.slice(500) + 'C'.repeat(500);
  const result = reconcile(
    [event('reasoning_delta', { text: oldText, kind: 'reasoning' }, 40)],
    [event('reasoning_delta', { text: newText, kind: 'reasoning' })],
  );
  expect(result[0]).toMatchObject({ uiKey: 40, live: false, data: { text: newText } });
});

test('repeated provider tool IDs cannot create duplicate row keys', () => {
  const previous = [event('tool_call', { id: 'call-0', name: 'read_file' }, 45)];
  const result = reconcile(previous, [
    event('history_restored', { messages: [] }),
    event('tool_call', { id: 'call-0', name: 'read_file' }),
    event('tool_call', { id: 'call-0', name: 'read_file' }),
  ]);
  expect(new Set(result.map((item) => item.uiKey)).size).toBe(3);
  expect(result[1].uiKey).toBe(45);
});

test('unrelated text and different reasoning kinds receive new identities', () => {
  const previous = [
    event('reasoning_delta', { text: 'A previous thought', kind: 'reasoning' }, 50),
  ];
  const result = reconcile(previous, [
    event('reasoning_delta', { text: 'New thought', kind: 'summary' }),
  ]);
  expect(result[0].uiKey).toBe(51);
});

test('activity belongs only to the latest main-agent turn', () => {
  const events = [
    event('turn_started', { started_at: 100 }),
    event('reasoning_delta', { text: 'Old notes' }),
    event('turn_finished', { reason: 'complete' }),
    event('turn_started', { started_at: 200 }),
    event('reasoning_delta', { text: 'Current notes' }),
    event('turn_started', { started_at: 201, worker: 'worker-a' }),
    event('reasoning_delta', { text: 'Worker notes', worker: 'worker-a' }),
    event('turn_finished', { reason: 'error', worker: 'worker-a' }),
  ];
  const activity = turnActivity(events, true, [], true);
  expect(activity.start?.data.started_at).toBe(200);
  expect(activity.notes.map((item) => item.data.text)).toEqual(['Current notes']);
  expect(activity.finish).toBeUndefined();
  expect(activity.phase).toBe('thinking');
});

test('a capped completed history remains visible with its recorded duration', () => {
  const activity = turnActivity(
    [event('turn_finished', { reason: 'complete', seconds: 82 })],
    false,
    [],
    true,
  );
  expect(activity.visible).toBe(true);
  expect(activity.phase).toBe('complete');
  expect(activity.finish?.data.seconds).toBe(82);
});

test('a failure finish is an error even without a separate error event', () => {
  const activity = turnActivity(
    [event('turn_started', { started_at: 100 }), event('turn_finished', { reason: 'error' })],
    false,
    [],
    true,
  );
  expect(activity.phase).toBe('error');
  expect(activity.moving).toBe(false);
});

test('reconnecting pauses activity motion despite a busy session', () => {
  const activity = turnActivity(
    [
      event('turn_started', { started_at: 100 }),
      event('tool_call', { id: 'read-1', name: 'read_file' }),
    ],
    true,
    [],
    false,
  );
  expect(activity.phase).toBe('reconnecting');
  expect(activity.moving).toBe(false);
});
