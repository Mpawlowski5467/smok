import type { Data, SmokEvent } from './api';
import { stepWords } from './steps';

export type ActivityPhase =
  | 'waiting'
  | 'thinking'
  | 'working'
  | 'writing'
  | 'approval'
  | 'complete'
  | 'stopped'
  | 'error'
  | 'reconnecting';

/** A second opinion that you asked for yourself, not one the model asked for in its turn. */
function alone(events: SmokEvent[], index: number) {
  if (events[index].type !== 'worker_started' || events[index].data.role !== 'oracle') return false;
  const before = events
    .slice(0, index)
    .reverse()
    .find((event) => ['turn_started', 'council_started', 'turn_finished'].includes(event.type));
  return !before || before.type === 'turn_finished';
}

/** Derive activity only from observed events in the latest main-agent turn. */
export function turnActivity(
  events: SmokEvent[],
  busy: boolean,
  pending: Data[],
  connected: boolean,
) {
  const main = events.filter((event) => !event.data.worker);
  let startIndex = -1;
  for (let i = main.length - 1; i >= 0; i--) {
    if (['turn_started', 'council_started'].includes(main[i].type) || alone(main, i)) {
      startIndex = i;
      break;
    }
  }
  const turn = startIndex >= 0 ? main.slice(startIndex) : main;
  const start = startIndex >= 0 ? main[startIndex] : undefined;
  const reverse = [...turn].reverse();
  const finish = reverse.find((event) => event.type === 'turn_finished');
  const error = reverse.find((event) =>
    ['error', 'budget_exhausted', 'turn_time_limit'].includes(event.type),
  );
  const results = new Map(
    turn
      .filter((event) => event.type === 'tool_result')
      .map((event) => [event.data.id, event.data]),
  );
  const refused = turn.filter(
    (event) => event.type === 'permission_resolved' && event.data.approved === false,
  );
  const ids = (events: SmokEvent[]) => new Set(events.map((event) => event.data.id));
  /** Refused by the person or a rule. The model gets an error, but nothing failed. */
  const denied = ids(refused.filter((event) => !event.data.unanswered));
  /** The same for a request that nobody answered in time. */
  const unanswered = ids(refused.filter((event) => event.data.unanswered));
  /** Those of them that Smok did not ask for, because an earlier one got no answer. */
  const unasked = ids(refused.filter((event) => event.data.asked === false));
  const calls = turn.filter((event) => event.type === 'tool_call');
  const activeCalls = busy && !finish ? calls.filter((event) => !results.has(event.data.id)) : [];
  const latest = reverse.find((event) =>
    [
      'model_started',
      'reasoning_delta',
      'text_delta',
      'tool_call',
      'tool_result',
      'model_retry',
    ].includes(event.type),
  );
  let phase: ActivityPhase = 'waiting';
  let label = 'Waiting for the model';
  let detail = '';
  const comparing = start?.type === 'council_started';
  const asking = start?.type === 'worker_started';
  const answer = asking && reverse.find((event) => event.type === 'worker_finished');
  if (!busy && asking) {
    phase = answer && answer.data.reason === 'complete' ? 'complete' : 'stopped';
    label = phase === 'complete' ? 'Finished' : 'Stopped';
    detail = phase === 'complete' ? 'The second opinion is here' : 'No second opinion arrived';
  } else if (!busy && comparing && ['complete', 'no_candidate'].includes(finish?.data.reason)) {
    phase = 'complete';
    label = 'Finished';
    detail =
      finish!.data.reason === 'complete' ? 'The versions are ready' : 'No version passed the check';
  } else if (!busy) {
    phase =
      finish?.data.reason === 'complete'
        ? 'complete'
        : error ||
            ['error', 'failed', 'time_limit', 'budget_limit', 'checks_unmet'].includes(
              finish?.data.reason,
            )
          ? 'error'
          : 'stopped';
    label =
      phase === 'complete'
        ? 'Finished'
        : phase === 'stopped'
          ? 'Stopped'
          : finish?.data.reason === 'checks_unmet'
            ? 'Finished, but a check did not pass'
            : 'Ended with an error';
  } else if (!connected) {
    phase = 'reconnecting';
    label = 'Reconnecting';
    detail = 'What happens meanwhile appears once it is back.';
  } else if (pending.length) {
    phase = 'approval';
    label = 'Waiting for your answer';
  } else if (error) {
    phase = 'error';
    label = 'Something went wrong';
    detail = String(error.data.message || '');
  } else if (asking) {
    phase = 'working';
    label = 'Getting a second opinion';
    detail = `Asking ${start.data.model || 'another model'}.`;
  } else if (comparing && !finish) {
    phase = 'working';
    label = 'Comparing models';
    detail = 'Each one works in its own copy.';
  } else if (activeCalls.length) {
    phase = 'working';
    ({ verb: label, detail } = stepWords(activeCalls.at(-1)!.data, 'now'));
  } else if (latest?.type === 'reasoning_delta') {
    phase = 'thinking';
    label = 'Thinking';
  } else if (latest?.type === 'text_delta') {
    phase = 'writing';
    label = 'Writing the answer';
  } else if (latest?.type === 'model_started' && latest.data.purpose === 'compaction') {
    phase = 'working';
    label = 'Summing up the older messages';
  } else if (latest?.type === 'model_retry') {
    label = 'Asking the model again';
    detail = String(latest.data.message || '');
  }
  const notes = turn.filter(
    (event) => event.type === 'reasoning_delta' && typeof event.data.text === 'string',
  );
  return {
    start,
    finish,
    turn,
    phase,
    label,
    detail,
    calls,
    results,
    denied,
    unanswered,
    unasked,
    notes,
    visible: busy || !!start || !!finish || !!notes.length,
    moving: ['waiting', 'thinking', 'working', 'writing'].includes(phase),
  };
}
