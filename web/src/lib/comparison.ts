import type { Data, SmokEvent } from './api';

/** One model's attempt, made in its own copy of the project. */
export type Version = {
  index: number;
  letter: string;
  model: string;
  /** Its own words about what it did. */
  summary: string;
  finished: boolean;
  check?: { ok: boolean; output: string };
  /** Why it did not finish, in the server's words. */
  problem: string;
  diff: string;
  files: string[];
  /** Only part of the diff is here; the whole patch is what gets used. */
  cut: boolean;
  /** It finished, passed the check and changed something. */
  usable: boolean;
};
export type Comparison = {
  id: string;
  task: string;
  state: 'running' | 'ready' | 'stopped';
  versions: Version[];
  /** The version that is in the project's files now. */
  used?: number;
  /** Nothing happened since it was put there, so one undo takes it out again. */
  undoable: boolean;
  /** What went wrong most recently. */
  issue: string;
};

/** What was asked, without the project's notes that are added for the models. */
export const asked = (task: unknown) => String(task || '').split('\n\nProject workbench')[0];

export const letter = (index: number) => String.fromCharCode(65 + index);

const reasons: Record<string, string> = {
  cancelled: 'It was stopped.',
  timeout: 'It ran out of time.',
  iteration_limit: 'It reached its limit of model calls.',
  stalled: 'It kept repeating the same step.',
  budget_limit: 'It reached the budget.',
};

/**
 * The newest comparison in a chat, or the one with the given id, put together from the
 * chat's own events. Those are saved, so it is the same after the app is reopened.
 */
export function readComparison(
  events: SmokEvent[],
  busy: boolean,
  id?: string,
): Comparison | undefined {
  let start = -1;
  for (let i = events.length - 1; i >= 0 && start < 0; i--) {
    const { type, data } = events[i];
    if (type === 'council_started' && (!id || data.id === id)) start = i;
  }
  let finished: SmokEvent | undefined;
  for (let i = events.length - 1; i > start && !finished; i--) {
    const { type, data } = events[i];
    if (type === 'council_finished' && (!id || data.id === id)) finished = events[i];
  }
  // A long chat may no longer hold the beginning; the report has all that is needed.
  if (start < 0 && !finished) return;
  const report: Data = finished?.data || {};
  const run: string = report.id || events[start].data.id;
  const models: string[] = events[start]?.data.models || [];
  const rows: Data[] = report.candidates || models.map((_, candidate) => ({ candidate }));
  const workers = new Map<string, Data>();
  const place = new RegExp(`/${run}/candidate-(\\d+)$`);
  let used: number | undefined;
  let undoable = false;
  let issue = '';
  let ended = false;
  let halted = false;
  for (const { type, data } of events.slice(Math.max(0, start))) {
    if (['worker_started', 'worker_evidence'].includes(type)) {
      const index = place.exec(data.workspace || '')?.[1];
      if (index) workers.set(index, { ...workers.get(index), ...data });
    }
    if (type === 'council_finished' && data.id === run) ended = true;
    // The chat went on without a result: it was stopped, or something went wrong.
    if (['turn_finished', 'turn_started', 'idle'].includes(type) && !data.worker) halted = !ended;
    if (type === 'council_started' && data.id !== run) undoable = false;
    if (type === 'candidate_accepted') {
      used = data.id === run ? data.candidate : used;
      undoable = data.id === run && !!data.checkpoint;
      issue = '';
    }
    if (type === 'checkpoint_restored') {
      if (undoable) used = undefined;
      undoable = false;
      issue = '';
    }
    if (type === 'turn_started' && !data.worker && !data.internal) {
      undoable = false;
      issue = '';
    }
    if (type === 'error' && !data.worker) issue = String(data.message || '');
  }
  const versions = rows.map((row, position): Version => {
    const index = typeof row.candidate === 'number' ? row.candidate : position;
    const worker = workers.get(String(index)) || {};
    const diff: string = worker.diff || '';
    const done = !!finished || !!row.reason;
    const complete = row.reason === 'complete' && !row.denied && !row.errors?.length;
    const problem = !done
      ? ''
      : row.denied
        ? row.unanswered
          ? 'It asked for something, and nobody answered in time.'
          : 'Something it asked for was not allowed.'
        : row.errors?.[0] ||
          row.patch_error ||
          (row.reason === 'complete' ? '' : reasons[row.reason] || 'It did not finish.');
    return {
      index,
      letter: letter(index),
      model: row.model || worker.model || models[index] || '',
      summary: row.summary || '',
      finished: done,
      ...(row.check ? { check: { ok: !!row.check.ok, output: row.check.output || '' } } : {}),
      problem,
      diff,
      files: worker.changed_files || [],
      cut: !!worker.diff_truncated,
      usable: complete && !!row.check?.ok && !row.patch_error && row.patch_chars !== 0,
    };
  });
  return {
    id: run,
    task: asked(report.task || events[start]?.data.task),
    state: ended ? 'ready' : busy && !halted ? 'running' : 'stopped',
    versions,
    used,
    undoable: undoable && used !== undefined,
    issue,
  };
}
