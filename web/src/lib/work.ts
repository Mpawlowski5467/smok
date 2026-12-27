import type { Data, WorkbenchRun } from './api';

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

export const running = (run: WorkbenchRun) =>
  ['running', 'starting', 'awaiting_approval'].includes(run.status);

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

/** What a finished or running experiment, hand-off or consultation says about itself. */
const runStates: Record<string, string> = {
  ...taskStates,
  running: 'Running',
  starting: 'Starting',
  awaiting_approval: 'Waiting for your answer',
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
  if (['running', 'starting', 'awaiting_approval'].includes(status)) return 'busy';
  if (successful(status)) return 'ok';
  if (['failed', 'denied', 'timed_out', 'interrupted'].includes(status)) return 'bad';
  if (['blocked', 'needs_review', 'inconclusive', 'unanswered'].includes(status)) return 'warn';
  return 'none';
}

/** The ways to try something, in the order they are offered. */
export const experiments = [
  {
    kind: 'hypotheses',
    title: 'Test two explanations',
    note: 'Run one command and see which explanation its result fits.',
  },
  {
    kind: 'undo',
    title: 'Undo just one part',
    note: 'Take some files back to an earlier point and keep later work. You see the result first.',
  },
  {
    kind: 'compare',
    title: 'Check an earlier version',
    note: 'Run the same command on your files now and on an earlier version of them.',
  },
  {
    kind: 'browser',
    title: 'Try it in a browser',
    note: 'Open your running app, click through it, and keep the pictures and a test.',
  },
  {
    kind: 'promise',
    title: 'Try out a check',
    note: 'See that a command passes now, and that it fails on a version broken on purpose.',
  },
  {
    kind: 'consumers',
    title: 'Check what depends on this',
    note: 'Try a change in copies of folders that use this code and run their own checks.',
  },
  {
    kind: 'failure',
    title: 'Rehearse a failure',
    note: 'Make a command, a process or a server fail in a copy, and see what gets recorded.',
  },
] as const;
export type ExperimentKind = (typeof experiments)[number]['kind'];
export const isExperiment = (run: WorkbenchRun) =>
  experiments.some((item) => item.kind === run.kind);

const agents: Record<string, string> = { codex: 'Codex', 'claude-code': 'Claude Code' };
export const agentName = (engine = '') => agents[engine] || 'The other app';
export function runName(run: WorkbenchRun) {
  if (run.kind === 'handoff')
    return run.engine ? `Hand-off to ${agentName(run.engine)}` : 'Hand-off';
  if (run.kind === 'consultation') return 'Second opinion';
  return experiments.find((item) => item.kind === run.kind)?.title || words(run.kind);
}

/** The page that shows a run. */
export const runPage = (run: WorkbenchRun) =>
  run.kind === 'handoff' ? 'handoff' : run.kind === 'consultation' ? 'opinion' : 'experiment';

export type CheckEvidence = {
  command: string;
  ok: boolean;
  output?: string;
  /** The experiment that ran it. */
  run?: WorkbenchRun;
  stale?: boolean;
  taskId?: string | null;
};
/** The commands an experiment ran, wherever its result keeps them. */
export function experimentChecks(run: WorkbenchRun): CheckEvidence[] {
  const found: CheckEvidence[] = [];
  const visit = (value: Data | Data[] | undefined, depth = 0) => {
    if (!value || typeof value !== 'object' || depth > 4) return;
    if (Array.isArray(value)) {
      value.forEach((item) => visit(item, depth + 1));
      return;
    }
    if (typeof value.command === 'string' && typeof value.ok === 'boolean') {
      found.push({
        command: value.command,
        ok: value.ok,
        output: value.output,
        run,
        taskId: run.task_id,
        stale: run.freshness ? !run.freshness.current : false,
      });
      return;
    }
    for (const key of ['result', 'runs', 'baseline', 'broken_result']) visit(value[key], depth + 1);
  };
  visit(run.result);
  return found;
}

/** The result in full, without the pictures that are shown next to it. */
export const evidenceText = (value: unknown) =>
  JSON.stringify(
    value,
    (key, item) =>
      key === 'screenshot' && typeof item === 'string' ? '[Picture shown above]' : item,
    2,
  );

export function downloadText(name: string, content: string) {
  const url = URL.createObjectURL(new Blob([content], { type: 'text/plain;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
