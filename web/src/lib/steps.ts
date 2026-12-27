import type { Data } from './api';
import { plural } from './work';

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

type Kind = 'read' | 'look' | 'search' | 'run' | 'change' | 'web' | 'other';
const kinds: Record<string, Kind> = {
  read_file: 'read',
  file_read: 'read',
  list_dir: 'look',
  repo_map: 'look',
  glob: 'search',
  grep: 'search',
  search: 'search',
  run_shell: 'run',
  shell: 'run',
  edit_file: 'change',
  write_file: 'change',
  apply_patch: 'change',
  web_search: 'web',
  web_fetch: 'web',
};
const kindOf = (call: Data): Kind => kinds[call.name] || 'other';

/** The same step before it is done, while it runs and afterwards. */
const verbs: Record<Kind, Record<StepTense, string>> = {
  read: { plan: 'Read', now: 'Reading', done: 'Read' },
  look: { plan: 'Look through', now: 'Looking through', done: 'Looked through' },
  search: { plan: 'Search for', now: 'Searching for', done: 'Searched for' },
  run: { plan: 'Run', now: 'Running', done: 'Ran' },
  change: { plan: 'Change', now: 'Changing', done: 'Changed' },
  web: { plan: 'Look up', now: 'Looking up', done: 'Looked up' },
  other: { plan: 'Use', now: 'Using', done: 'Used' },
};
export type StepTense = 'plan' | 'now' | 'done';
const unnamed: Partial<Record<Kind, string>> = {
  read: 'a file',
  look: 'the project',
  change: 'a file',
  run: 'a command',
};

/** One step in words: what it does, and to what. */
export function stepWords(call: Data, tense: StepTense): { verb: string; detail: string } {
  const kind = kindOf(call);
  const verb = verbs[kind][tense];
  const detail = toolDetail(call);
  if (kind === 'other')
    return { verb: `${verb} ${String(call.name || 'a tool').replaceAll('_', ' ')}`, detail };
  return { verb, detail: detail === '.' ? 'the project' : detail || unnamed[kind] || 'something' };
}

/** A finished step where only its tool is known, such as "Changed a file" or "Running a command failed". */
export function stepOutcome({ tool, status }: Data): string {
  const { verb, detail } = stepWords({ name: tool }, status === 'completed' ? 'done' : 'now');
  const words = detail ? `${verb} ${detail}` : verb;
  if (status === 'completed') return words;
  if (status === 'unanswered') return `${words} got no answer in time`;
  return `${words} ${status === 'denied' ? 'was not allowed' : 'failed'}`;
}

/** Fewer than this many equal steps in a row is ordinary work, such as running a test again. */
const stuckAfter = 3;

/** The step the calls end with, and how often in a row, when it was repeated without a change. */
export function repeatedStep(calls: Data[]): { call: Data; times: number } | undefined {
  const same = (call: Data) =>
    call.name + JSON.stringify(Object.entries(toolArguments(call.arguments)).sort());
  const last = calls.at(-1);
  if (!last) return;
  let times = 0;
  while (times < calls.length && same(calls[calls.length - 1 - times]) === same(last)) times += 1;
  return times >= stuckAfter ? { call: last, times } : undefined;
}

/** Several finished steps in one line, such as "Read 4 files and ran 1 search". */
export function stepsSummary(calls: Data[]) {
  const seen = new Map<Kind, Set<string>>();
  calls.forEach((call, index) => {
    const kind = kindOf(call);
    const path = toolArguments(call.arguments).path;
    // Reading or changing the same file twice is still one file.
    const what = ['read', 'change'].includes(kind) && typeof path === 'string' ? path : `${index}`;
    seen.set(kind, (seen.get(kind) || new Set()).add(what));
  });
  const say: Record<Kind, (count: number) => string> = {
    read: (n) => `read ${plural(n, 'file')}`,
    look: (n) => `looked through ${plural(n, 'folder')}`,
    search: (n) => `ran ${plural(n, 'search', 'searches')}`,
    change: (n) => `changed ${plural(n, 'file')}`,
    run: (n) => `ran ${plural(n, 'command')}`,
    web: (n) => `looked up ${plural(n, 'page')}`,
    other: (n) => `used ${plural(n, 'other tool')}`,
  };
  const parts = (Object.keys(say) as Kind[])
    .filter((kind) => seen.has(kind))
    .map((kind) => say[kind](seen.get(kind)!.size));
  const text =
    parts.length > 1 ? `${parts.slice(0, -1).join(', ')} and ${parts.at(-1)}` : parts[0] || '';
  return text.charAt(0).toUpperCase() + text.slice(1);
}
