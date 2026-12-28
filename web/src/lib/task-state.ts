import type { Data, SmokEvent, VerificationReport } from './api';
import { overallCheck } from './required-checks';

/** How a task ended, or what it waits for. The names are the ones the server sends. */
export type TaskState =
  | 'waiting'
  | 'question'
  | 'choose'
  | 'working'
  | 'new'
  | 'checked'
  | 'answered'
  | 'unchecked'
  | 'stale'
  | 'failed'
  | 'declined'
  | 'undone'
  | 'stopped'
  | 'interrupted'
  | 'error';

export const taskWords: Record<TaskState, string> = {
  waiting: 'Waiting for you',
  question: 'Has a question for you',
  choose: 'Versions to pick from',
  working: 'Working',
  new: 'Not started',
  checked: 'Checked',
  answered: 'Answered',
  unchecked: 'Done, not checked',
  stale: 'Check out of date',
  failed: 'Check not passed',
  declined: 'Change turned down',
  undone: 'Undone',
  stopped: 'Stopped',
  interrupted: 'Not finished',
  error: 'Ended with an error',
};

export type TaskMark = 'you' | 'busy' | 'good' | 'warn' | 'bad' | 'plain';
const marks: Partial<Record<TaskState, TaskMark>> = {
  waiting: 'you',
  question: 'you',
  choose: 'you',
  working: 'busy',
  checked: 'good',
  answered: 'good',
  stale: 'warn',
  failed: 'bad',
  error: 'bad',
};
export const taskMark = (state: TaskState): TaskMark => marks[state] || 'plain';

/** The words for one row; a comparison also says how many versions there are. */
export function taskNote(state: TaskState, versions = 0) {
  if (state !== 'choose' || !versions) return taskWords[state];
  const count = ['', 'One', 'Two', 'Three', 'Four', 'Five'][versions] || String(versions);
  return `${count} ${versions === 1 ? 'version' : 'versions'} to pick from`;
}

/** Ended without getting to the end, or with a check that says the work is not right. */
const unfinished: TaskState[] = ['interrupted', 'declined', 'stopped', 'error', 'failed'];
const groups = [
  ['Needs you', (state: TaskState) => taskMark(state) === 'you'],
  ['Working', (state: TaskState) => state === 'working'],
  ['Not finished', (state: TaskState) => unfinished.includes(state)],
  ['Not started', (state: TaskState) => state === 'new'],
  ['Done', () => true],
] as const;

/** Rows in the order they matter: what waits for the person first, then what runs. */
export function groupTasks<T extends { state: TaskState }>(rows: T[]) {
  const left = [...rows];
  return groups
    .map(([name, belongs]) => {
      const tasks = left.filter((row) => belongs(row.state));
      for (const row of tasks) left.splice(left.indexOf(row), 1);
      return { name, tasks };
    })
    .filter((group) => group.tasks.length);
}

const started = ['turn_started', 'council_started'];
const endings: Record<string, TaskState> = {
  cancelled: 'stopped',
  checks_unmet: 'failed',
  no_candidate: 'failed',
  action_finished: 'stopped',
  running: 'interrupted',
  stalled: 'interrupted',
  iteration_limit: 'interrupted',
  budget_limit: 'interrupted',
  time_limit: 'interrupted',
};

/** What the saved result of one message says about the files as they are now. */
export function resultState(
  report: Pick<
    VerificationReport,
    'action' | 'changed_files' | 'required_checks' | 'unmade' | 'turned_down'
  >,
): TaskState {
  if (report.action === 'undo') return 'undone';
  const check = overallCheck(report.required_checks);
  // It tried to change something and changed nothing: no check can make that done.
  if (check !== 'failed' && !report.changed_files.length) {
    if (report.unmade?.length) return 'interrupted';
    if (report.turned_down?.length) return 'declined';
  }
  if (check === 'passed') return 'checked';
  if (check === 'failed' || check === 'stale') return check;
  return check !== 'none' || report.changed_files.length ? 'unchecked' : 'answered';
}

/** The state of the open task, which is known sooner here than on the server. */
export function openTaskState({
  events,
  busy,
  waiting,
  question,
  report,
}: {
  events: SmokEvent[];
  busy: boolean;
  /** An approval card is in front. */
  waiting: boolean;
  question: boolean;
  report?: VerificationReport;
}): {
  state?: TaskState;
  versions?: number;
  /** What came of the last message alone, where the task as a whole stands elsewhere. */
  last?: TaskState;
} {
  if (waiting) return { state: 'waiting' };
  if (busy) return { state: 'working' };
  if (question) return { state: 'question' };
  let versions: number | undefined;
  let ending: string | undefined;
  for (let i = events.length - 1; i >= 0; i--) {
    const { type, data } = events[i];
    if (data.worker) continue;
    if (type === 'candidate_accepted') versions ??= 0;
    else if (type === 'council_finished') {
      const all: Data[] = data.candidates || [];
      versions ??= all.some((item) => item.check?.ok) ? all.length : 0;
    } else if (type === 'turn_finished') ending ??= data.reason || 'complete';
    else if (type === 'error') ending ??= 'error';
    else if (type === 'action_result' || type === 'history_restored') ending ??= 'complete';
    else if (started.includes(type) && !data.internal) {
      ending ??= 'running';
      break;
    }
  }
  if (versions) return { state: 'choose', versions };
  if (!ending) return { state: 'new' };
  if (endings[ending]) return { state: endings[ending] };
  if (ending !== 'complete') return { state: 'error' };
  if (!report) return {};
  // A question or an undo leaves the task where an earlier message brought it.
  return report.stands
    ? { state: resultState(report.stands), last: resultState(report) }
    : { state: resultState(report) };
}

/** Why a turn stopped before it was done, where the conversation shows it. */
const reasons: Record<string, string> = {
  cancelled: 'Stopped here.',
  checks_unmet: 'Finished, but a check did not pass.',
  stalled: 'Smok stopped because it was repeating itself.',
  iteration_limit: 'Smok reached the limit of steps for one message.',
  budget_limit: 'Smok reached the limit you set.',
  time_limit: 'Smok ran out of time.',
  error: 'Ended with an error.',
};
export const endingWords = (reason = '') =>
  reasons[reason] || `Ended early: ${reason.replaceAll('_', ' ') || 'no reason given'}.`;
/** Endings that a person can't tell from being stuck unless the conversation says so. */
export const ranOut = (reason = '') =>
  ['iteration_limit', 'budget_limit', 'time_limit'].includes(reason);
