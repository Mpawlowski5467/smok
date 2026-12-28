import type { WorkbenchRun } from './api';

export const lines = (value: string) =>
  value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean);

export const plural = (count: number, one: string, many = one + 's') =>
  `${count.toLocaleString()} ${count === 1 ? one : many}`;
/** The time alone for today, with the day for anything older. */
export const clock = (seconds: number, now = new Date()) => {
  const at = new Date(seconds * 1000);
  return at.toLocaleString(undefined, {
    ...(at.toDateString() === now.toDateString() ? {} : { day: 'numeric', month: 'short' }),
    hour: '2-digit',
    minute: '2-digit',
  });
};

export const successful = (status?: string) => status === 'completed' || status === 'verified';

export const running = (run: WorkbenchRun) => run.status === 'running';

/** A task's state. The keys are the names the server keeps. */
export const taskStates: Record<string, string> = {
  planned: 'Not started',
  running: 'Working',
  blocked: 'Blocked',
  needs_review: 'Needs a look',
  completed: 'Done',
  verified: 'Checked',
  failed: 'Failed',
  denied: 'Not allowed',
  unanswered: 'No answer in time',
  timed_out: 'Ran out of time',
  inconclusive: 'No clear result',
  measured: 'Result recorded',
  preview: 'Preview ready',
  cancelled: 'Stopped',
};

/** What a finished or running check or question says about itself. */
const runStates: Record<string, string> = {
  ...taskStates,
  running: 'Running',
  verified: 'Passed',
  interrupted: 'Interrupted',
};
const words = (value: string) => {
  const text = value.replaceAll('_', ' ');
  return text.charAt(0).toUpperCase() + text.slice(1);
};
export const taskState = (status = '') => taskStates[status] || words(status);
export const runState = (status = '') => runStates[status] || words(status);

export type Mark = 'ok' | 'none' | 'warn' | 'bad' | 'busy';
export function mark(status = ''): Mark {
  if (status === 'running') return 'busy';
  if (successful(status)) return 'ok';
  if (['failed', 'denied', 'timed_out', 'interrupted'].includes(status)) return 'bad';
  if (['blocked', 'needs_review', 'inconclusive', 'unanswered'].includes(status)) return 'warn';
  return 'none';
}

const runNames: Record<string, string> = {
  consultation: 'Second opinion',
  undo: 'Undo just one part',
  promise: 'Kept check',
};
/** Older kinds, which Smok no longer runs, go by the server's name for them. */
export const runName = (run: WorkbenchRun) => runNames[run.kind] || words(run.kind);

/** Where a run is shown: on its page, or under one of the tabs of Review. */
export const runPlace = (run: WorkbenchRun) =>
  run.kind === 'consultation' ? 'opinion' : run.kind === 'undo' ? 'changes' : 'checks';

export type CheckEvidence = {
  command: string;
  ok: boolean;
  output?: string;
  stale?: boolean;
  taskId?: string | null;
};
/** The command a run tried, with its result, if it had one. */
export function runEvidence(run: WorkbenchRun): CheckEvidence[] {
  const check = run.result?.result;
  if (typeof check?.command !== 'string' || typeof check.ok !== 'boolean') return [];
  return [
    {
      command: check.command,
      ok: check.ok,
      output: check.output,
      taskId: run.task_id,
      stale: run.freshness ? !run.freshness.current : false,
    },
  ];
}
