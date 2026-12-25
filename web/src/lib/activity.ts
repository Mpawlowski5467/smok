import type { Data, SmokEvent } from './api';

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

/** Tool arguments arrive as JSON text that may be partial, empty, or not an object. */
export function toolArguments(value: unknown): Data {
  let parsed = value;
  if (typeof value === 'string') {
    try {
      parsed = JSON.parse(value);
    } catch {
      return {};
    }
  }
  return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? (parsed as Data) : {};
}

/** The one argument that tells a person what a tool call is about. */
export function toolDetail(data: Data): string {
  const args = toolArguments(data.arguments);
  const text = (value: unknown) => (typeof value === 'string' ? value.trim() : '');
  const path = text(args.path) || text(args.file_path);
  const command = text(args.command) || text(args.cmd);
  const pattern = text(args.pattern) || text(args.query);
  const detail = command
    ? command.split('\n')[0] + (command.includes('\n') ? ' …' : '')
    : pattern
      ? pattern + (path ? ' in ' + path : '')
      : path || text(args.url);
  return detail.length > 180 ? detail.slice(0, 179) + '…' : detail;
}

export function toolActivity(data: Data) {
  const name = String(data.name || data.tool || 'Tool');
  const labels: Record<string, string> = {
    read_file: 'Reading a file',
    file_read: 'Reading a file',
    list_dir: 'Exploring files',
    grep: 'Searching the code',
    glob: 'Finding files',
    search: 'Searching the code',
    run_shell: 'Running a command',
    shell: 'Running a command',
    edit_file: 'Editing a file',
    write_file: 'Writing a file',
    apply_patch: 'Applying changes',
  };
  return { label: labels[name] || name.replaceAll('_', ' '), detail: toolDetail(data) };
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
    if (main[i].type === 'turn_started') {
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
  let detail = 'Activity will appear as Smok works.';
  if (!busy) {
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
      phase === 'complete' ? 'Finished' : phase === 'error' ? 'Needs attention' : 'Turn ended';
    detail =
      phase === 'complete'
        ? `${calls.length} tool ${calls.length === 1 ? 'action' : 'actions'} recorded`
        : String(error?.data.message || finish?.data.reason || 'No active run').replaceAll(
            '_',
            ' ',
          );
  } else if (!connected) {
    phase = 'reconnecting';
    label = 'Reconnecting';
    detail = 'Waiting for live updates to resume.';
  } else if (pending.length) {
    phase = 'approval';
    label = 'Your decision is needed';
    detail = `${pending.length} ${pending.length === 1 ? 'action is' : 'actions are'} waiting for permission.`;
  } else if (error) {
    phase = 'error';
    label = 'Needs attention';
    detail = String(error.data.message || 'The run reported an error.');
  } else if (activeCalls.length) {
    phase = 'working';
    ({ label, detail } = toolActivity(activeCalls.at(-1)!.data));
  } else if (latest?.type === 'reasoning_delta') {
    phase = 'thinking';
    label = 'Thinking';
    detail = 'Model notes are arriving.';
  } else if (latest?.type === 'text_delta') {
    phase = 'writing';
    label = 'Writing a response';
    detail = 'The answer is arriving above.';
  } else if (latest?.type === 'model_retry') {
    label = 'Retrying the model';
    detail = String(latest.data.message || 'Starting another attempt.');
  } else if (calls.length) {
    detail = `${results.size} of ${calls.length} tool actions returned.`;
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
    notes,
    visible: busy || !!start || !!finish || !!notes.length,
    moving: ['waiting', 'thinking', 'working', 'writing'].includes(phase),
  };
}
