import type { RequiredCheck, SmokEvent, VerificationReport } from './api';

export type GitCommit = { id: string; subject: string };
export type GitFile = {
  path: string;
  change: 'added' | 'deleted' | 'changed';
  /** Names the content that was shown. A file that can't be committed here has none. */
  id: string | null;
  partly_staged: boolean;
  /** Its name is one that usually holds a password or a key. */
  secret: boolean;
  /** Why it can't be committed here. */
  obstacle?: string;
};
export type GitRemote = {
  name: string | null;
  /** There are remotes, but none that Git would choose by itself. */
  several?: boolean;
  url?: string;
  addresses?: number;
  /** `owner/name`, for one on github.com. */
  repository?: string | null;
  /** The branch is there already. */
  exists?: boolean;
  ahead?: number;
  behind?: number;
  /** What a push would send, newest first. */
  commits?: GitCommit[];
  /** What the branch adds to the main one, newest first. */
  branch_commits?: GitCommit[];
};
export type GitReady = {
  state: 'ready';
  head: string | null;
  branch: string | null;
  default_branch: string | null;
  last_commit: GitCommit | null;
  author: string | null;
  unfinished: string | null;
  files: GitFile[];
  more_files: number;
  diff: string;
  diff_truncated: boolean;
  hooks: string[];
  remote: GitRemote;
};
export type GitView =
  GitReady | { state: 'none' | 'unreadable'; message: string; can_initialize: boolean };
export type PullRequest = { number: number; title: string; draft: boolean; url: string };
export type PullRequestPlace =
  | { state: 'unsupported' | 'unpushed' | 'default'; message: string }
  | { state: 'by_hand'; message: string; url: string }
  | { state: 'open'; repository: string; pull_request: PullRequest }
  | {
      state: 'ready';
      targets: { repository: string; base: string; private: boolean }[];
      url: string;
    };

const userTurn = (event: SmokEvent) =>
  event.type === 'turn_started' && !event.data.worker && !event.data.internal;

/** Where the last turn began. */
export const lastTurn = (events: SmokEvent[]) =>
  events.map((event) => event.type === 'turn_started' && !event.data.worker).lastIndexOf(true);

/** What a person did about the changes of a turn, which is after it: undo, commit, push. */
export const laterStep = (event: SmokEvent) =>
  event.type === 'git_step' || event.type === 'checkpoint_restored';

/** Those since the last turn, for below its result. */
export const laterSteps = (events: SmokEvent[]) =>
  events.slice(lastTurn(events) + 1).filter(laterStep);

/** Where a request can end earlier and still read as a whole. */
const breaks = [
  /[.!?](?=\s+[\p{Lu}`"'“(])/gu,
  /[,;:](?=\s)|\s(?=[–—(]|-\s)/gu,
  /\s(?=(?:and|or|but|because|when|while|where|which|if|with|without)\s)/gu,
];

/** The first line of a message: at most 72 characters, and not broken off in a phrase. */
export function subject(text: string): string {
  const line = text
    .trim()
    .split('\n')[0]
    .replace(/\s+/g, ' ')
    .replace(/[.:…]+$/, '');
  if (line.length <= 72) return line;
  const start = line.slice(0, 73);
  // Not inside of a name in backticks, and not after a word or two.
  const whole = (at: number) =>
    at >= 20 && at <= 72 && (line.slice(0, at).split('`').length - 1) % 2 === 0;
  for (const place of breaks) {
    const end = [...start.matchAll(place)].map((match) => match.index).filter(whole);
    if (end.length) return line.slice(0, end.at(-1)).replace(/(?:[,;:]?\s(?:and|or|but|so))+$/, '');
  }
  const cut = line.slice(0, 71);
  const words = cut.slice(0, cut.lastIndexOf(' ') > 30 ? cut.lastIndexOf(' ') : 71);
  return ((words.split('`').length - 1) % 2 ? words.replaceAll('`', '') : words) + '…';
}

/** A request as a message. One that is too long for the first line follows it in full. */
function requested(prompt: string): string {
  const line = subject(prompt);
  const whole = prompt.trim();
  const first = whole.split('\n')[0].replace(/\s+/g, ' ');
  if (first.replace(/[.:…]+$/, '') === line) return line;
  return line + '\n\n' + (whole.length > 2000 ? whole.slice(0, 1999) + '…' : whole);
}

/** The start of a commit message: what was asked for first since the last commit. */
export function draftMessage(events: SmokEvent[], title = ''): string {
  const last = events
    .map((event) => event.type === 'git_step' && event.data.step === 'commit')
    .lastIndexOf(true);
  const prompt = String(events.slice(last + 1).find(userTurn)?.data.prompt || '');
  if (last >= 0 || !title || title === 'New session') return requested(prompt);
  // The title is the start of the first message, which may not be loaded. It has no backticks.
  const plain = (text: string) => text.replaceAll('`', '').replace(/\s+/g, ' ').trim();
  const begins = plain(prompt).startsWith(plain(title).replace(/…$/, ''));
  return begins ? requested(prompt) : subject(title);
}

/** A branch name from the first line of the message. */
export function branchName(message: string): string {
  const name = message
    .split('\n')[0]
    .normalize('NFKD')
    .replace(/[\u0300-\u036f'’]/g, '')
    // Has no form without the stroke, so it would be lost.
    .replace(/ł/g, 'l')
    .replace(/Ł/g, 'L')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '');
  if (name.length <= 40) return name || 'smok-changes';
  const cut = name.slice(0, 40);
  return cut.slice(0, cut.lastIndexOf('-') > 15 ? cut.lastIndexOf('-') : 40);
}

/** Files that this task changed, from its last message and the ones before. */
export function taskFiles(report?: VerificationReport): Set<string> {
  const results = [report, report?.stands, ...(report?.standing || [])];
  return new Set(
    results.flatMap((result) =>
      !result || result.action === 'undo' ? [] : result.changed_files || [],
    ),
  );
}

/** The checks that the task still stands at. */
export const standingChecks = (report?: VerificationReport): RequiredCheck[] =>
  (report?.required_checks?.length ? report : report?.stands)?.required_checks || [];

const outcomes: Record<RequiredCheck['status'], string> = {
  passed: 'passed',
  failed: 'did not pass',
  denied: 'was not run',
  unanswered: 'was not run',
  missing: 'was not run',
  stale: 'was not run since the last change',
  unavailable: 'not confirmed',
  background_running: 'not confirmed',
};
const code = (text: string) => {
  const fence = '`'.repeat(Math.max(0, ...(text.match(/`+/g) || []).map((run) => run.length)) + 1);
  return fence.length > 1 ? `${fence} ${text} ${fence}` : fence + text + fence;
};

/**
 * The start of a description. It says of each check only what is known about the files in
 * the pull request, so with other changes in the folder a pass is not the whole truth.
 */
export function draftBody(
  commits: GitCommit[],
  checks: RequiredCheck[],
  /** Changed files in the folder that are not in any commit. */
  uncommitted: number,
): string {
  const parts = [];
  if (commits.length > 1)
    parts.push(
      '## Changes\n\n' +
        [...commits]
          .reverse()
          .map((commit) => `- ${commit.subject}`)
          .join('\n'),
    );
  if (checks.length)
    parts.push(
      '## Checks\n\n' +
        checks
          .map(
            ({ command, status }) =>
              `- ${code(command)}: ${outcomes[status] || 'not confirmed'}` +
              (status === 'passed' && uncommitted
                ? ', in a folder with other changes that are not in this pull request'
                : ''),
          )
          .join('\n'),
    );
  return parts.join('\n\n');
}
