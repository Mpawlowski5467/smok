import { memo, useMemo, useState, type ReactNode } from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Check,
  ChevronRight,
  CircleAlert,
  CircleX,
  Clock,
  Columns2,
  Gauge,
  GitBranch,
  GitCommitHorizontal,
  GitPullRequest,
  History,
  LoaderCircle,
  Minus,
  Pause,
  Pencil,
  RotateCcw,
  Scissors,
  SlidersHorizontal,
  Undo2,
  Upload,
  Zap,
} from 'lucide-react';
import { Button } from './ui/button';
import { CodeBlock, CopyButton } from './CodeBlock';
import { Names } from './Names';
import { RequiredChecks } from './RequiredChecks';
import { number, type Data, type SmokEvent } from '@/lib/api';
import { asked, letter } from '@/lib/comparison';
import { partialAcceptance } from '@/lib/diff';
import { lastTurn, laterStep } from '@/lib/git';
import { repeatedStep, stepsSummary, stepWords, toolArguments } from '@/lib/steps';
import { endingWords, ranOut } from '@/lib/task-state';
import { recoveryRow } from '@/lib/turns';
import { plural } from '@/lib/work';
import './transcript-motion.css';

const proseComponents: Components = {
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noreferrer noopener">
      {children}
    </a>
  ),
  img: ({ alt, src }) => <span className="muted">[Image: {alt || src}]</span>,
  // Fenced and indented blocks get a language label, a copy button and lazy highlighting.
  pre: ({ node, children }) => {
    const code = node?.children[0];
    if (code?.type !== 'element' || code.tagName !== 'code') return <pre>{children}</pre>;
    const classes = Array.isArray(code.properties.className) ? code.properties.className : [];
    const language = classes.map(String).find((name) => name.startsWith('language-'));
    const text = code.children.map((child) => (child.type === 'text' ? child.value : '')).join('');
    return <CodeBlock code={text.replace(/\n$/, '')} language={language?.slice(9) || ''} />;
  },
};
const prosePlugins = [remarkGfm];

// Markdown parsing is the costliest part of a row. Memoized, a new token re-parses only
// the paragraph being streamed, and composer keystrokes re-parse nothing.
export const Prose = memo(function Prose({
  text,
  streaming = false,
}: {
  text: string;
  streaming?: boolean;
}) {
  return (
    <div className={'prose' + (streaming ? ' prose-streaming' : '')}>
      <Markdown remarkPlugins={prosePlugins} components={proseComponents}>
        {text}
      </Markdown>
      {streaming && <span className="stream-cursor" aria-hidden="true" />}
    </div>
  );
});
export function Diff({ diff }: { diff: string }) {
  return (
    <pre className="diff" aria-label="Proposed changes">
      {diff.split('\n').map((line, i) => (
        <span
          key={i}
          className={
            line.startsWith('+') && !line.startsWith('+++')
              ? 'added'
              : line.startsWith('-') && !line.startsWith('---')
                ? 'removed'
                : line.startsWith('@@')
                  ? 'hunk'
                  : ''
          }
        >
          {line || ' '}
        </span>
      ))}
    </pre>
  );
}
const toolStatus = {
  error: 'Failed',
  denied: 'Not allowed',
  unanswered: 'No answer in time',
  unasked: 'Not asked',
  done: 'Done',
  waiting: 'Waiting for you',
  working: 'Working',
  stopped: 'Stopped',
  interrupted: 'Interrupted',
  unknown: 'No result',
} as const;
type ToolState = keyof typeof toolStatus;

const stateIcons: Record<ToolState, typeof Check> = {
  error: CircleX,
  denied: Minus,
  unanswered: Clock,
  unasked: Clock,
  done: Check,
  waiting: Pause,
  working: LoaderCircle,
  stopped: Minus,
  interrupted: CircleAlert,
  unknown: Minus,
};
const resultNames: Record<string, string> = {
  action_result: 'Result',
  shadow_finished: 'Result of the trial run',
  replay_finished: 'Result of the replay',
  handoff_exported: 'Summary written',
};

const streamEvents = new Set([
  'turn_started',
  'turn_finished',
  'model_started',
  'text_delta',
  'reasoning_delta',
  'tool_call',
  'tool_result',
  'permission_requested',
  'model_retry',
  'required_checks',
  'error',
  'budget_exhausted',
  'turn_time_limit',
]);
const noPending: Data[] = [];

function RestoredHistory({ messages }: { messages: Data[] }) {
  const events = useMemo<SmokEvent[]>(
    () =>
      messages.flatMap((m: Data) =>
        m.content.map((b: Data) =>
          b.type === 'text'
            ? {
                type: m.role === 'user' ? 'turn_started' : 'text_delta',
                data: m.role === 'user' ? { prompt: b.text } : { text: b.text },
              }
            : b.type === 'tool_call'
              ? { type: 'tool_call', data: b }
              : b.type === 'tool_result'
                ? { type: 'tool_result', data: { ...b, id: b.tool_call_id } }
                : { type: 'omitted', data: {} },
        ),
      ),
    [messages],
  );
  return <Transcript events={events} pending={noPending} />;
}

/** Offered on the row that ended the latest turn badly; absent everywhere else. */
function RecoveryActions({
  onRetry,
  onRaiseLimit,
  onChooseModel,
  disabled,
}: {
  onRetry: () => void;
  /** Present where the turn ended at a limit that can be raised. */
  onRaiseLimit?: () => void;
  onChooseModel?: () => void;
  disabled: boolean;
}) {
  return (
    <span className="recovery-actions">
      <Button
        variant="outline"
        size="sm"
        disabled={disabled}
        title="Send your last message again"
        onClick={onRetry}
      >
        <RotateCcw size={16} aria-hidden="true" />
        Try again
      </Button>
      {onRaiseLimit && (
        <Button
          variant="ghost"
          size="sm"
          disabled={disabled}
          title="Set how many steps one message may take"
          onClick={onRaiseLimit}
        >
          <Gauge size={16} aria-hidden="true" />
          Raise the limit…
        </Button>
      )}
      {onChooseModel && (
        <Button
          variant="ghost"
          size="sm"
          disabled={disabled}
          title="Go to the list of models"
          onClick={onChooseModel}
        >
          <SlidersHorizontal size={16} aria-hidden="true" />
          Change the model
        </Button>
      )}
    </span>
  );
}

/** Files a checkpoint could not capture (too large, or special files). */
function Unrestorable({ paths, label }: { paths: unknown; label: string }) {
  if (!Array.isArray(paths) || !paths.length) return null;
  return (
    <div className="small muted unrestorable">
      {label} (too large or special files):{' '}
      {paths.slice(0, 20).map((path, index) => (
        <code key={index}>{String(path)}</code>
      ))}
      {paths.length > 20 && ` and ${paths.length - 20} more`}
    </div>
  );
}

const putBack = (paths: unknown) => {
  const count = Array.isArray(paths) ? paths.length : 0;
  return count === 1
    ? 'One file is back to how it was.'
    : count
      ? `${count} files are back to how they were.`
      : '';
};

type RowProps = {
  event: SmokEvent;
  streaming: boolean;
  toolState?: ToolState;
  result?: SmokEvent;
  diff?: Data;
  permission?: Data;
  /** For the row that ends a message: the step it was stuck on, if it was. */
  stuckOn?: Data;
  stuckTimes?: number;
  onRetry?: () => void;
  /** Steps one message may take now. */
  stepLimit?: number;
  onRaiseLimit?: () => void;
  onChooseModel?: () => void;
  /** Checkpoint to branch from to rewrite this user message, when one exists. */
  branchFrom?: number;
  onEditBranch?: (checkpoint: number, prompt: string, checks?: string[]) => void;
  actionsDisabled?: boolean;
  onOpenComparison?: (id: string) => void;
};

// Every prop is a primitive or an object whose identity survives a streamed token, so a
// new token re-renders only the row that is being written.
const Row = memo(function Row({
  event: e,
  streaming,
  toolState,
  result: resultEvent,
  diff,
  permission,
  stuckOn,
  stuckTimes = 0,
  onRetry,
  stepLimit,
  onRaiseLimit,
  onChooseModel,
  branchFrom,
  onEditBranch,
  actionsDisabled = false,
  onOpenComparison,
}: RowProps) {
  const entrance = e.live ? ' transcript-live-entry' : '';
  const recovery = onRetry && (
    <RecoveryActions
      onRetry={onRetry}
      onRaiseLimit={onRaiseLimit}
      onChooseModel={onChooseModel}
      disabled={actionsDisabled}
    />
  );
  if (e.type === 'history_restored') return <RestoredHistory messages={e.data.messages} />;
  if (e.type === 'turn_started' && !e.data.internal)
    return (
      <article className={'message user-message' + entrance}>
        <div className="message-body">
          <div className="screen-reader">You</div>
          <div className="user-text">{e.data.prompt}</div>
          {Array.isArray(e.data.required_checks) && e.data.required_checks.length > 0 && (
            <details className="small muted">
              <summary>{plural(e.data.required_checks.length, 'check')}</summary>
              <pre>{e.data.required_checks.join('\n')}</pre>
            </details>
          )}
          {onEditBranch && branchFrom !== undefined && (
            <button
              type="button"
              className="copy-button message-copy"
              disabled={actionsDisabled}
              title="Go back to before this message in a copy of the project, and change it there"
              onClick={() =>
                onEditBranch(branchFrom, String(e.data.prompt ?? ''), e.data.required_checks)
              }
            >
              <Pencil size={14} aria-hidden="true" />
              <span>Edit in a copy</span>
            </button>
          )}
          {e.data.images?.length > 0 && (
            <div className="sent-images">
              {e.data.images.map((image: Data, j: number) => (
                <img
                  key={j}
                  src={`data:${image.media_type};base64,${image.data}`}
                  alt={`Attached image ${j + 1}`}
                />
              ))}
            </div>
          )}
        </div>
      </article>
    );
  if (e.type === 'text_delta')
    return (
      <article className={'message assistant-message' + entrance}>
        <div className="message-body">
          <div className="screen-reader">Smok</div>
          <Prose text={e.data.text} streaming={streaming} />
          {!streaming && (
            <CopyButton text={e.data.text} label="Copy message" className="message-copy" />
          )}
        </div>
      </article>
    );
  if (e.type === 'tool_call') {
    const state = toolState || 'unknown';
    const result = resultEvent?.data;
    const { verb, detail } = stepWords(
      e.data,
      state === 'done' ? 'done' : state === 'working' ? 'now' : 'plan',
    );
    const partial = partialAcceptance(permission?.source);
    const Icon = stateIcons[state];
    const decision = permission && (
      <div className="small muted tool-permission">
        {permission.unanswered
          ? (permission.asked === false
              ? 'An earlier request got no answer, so Smok did not ask for this and did not do it.'
              : 'Nobody answered in time, so this was not done.') +
            ' Tell Smok if you still want it.'
          : `${permission.approved ? 'Allowed' : 'Not allowed'} · ${permission.source}`}
        {permission.reason && <div className="tool-said">You said: {permission.reason}</div>}
      </div>
    );
    const explains = permission?.reason || permission?.unanswered;
    return (
      <details className={'tool-call tool-motion tool-' + state + entrance}>
        <summary>
          <Icon size={18} className={'tool-state-icon tool-state-' + state} aria-hidden="true" />
          <span className="tool-name">{verb}</span>
          {detail && (
            <span className="tool-detail" title={detail}>
              {detail}
            </span>
          )}
          {partial && (
            <span className="tool-partial" title="Only some of the proposed edits were accepted">
              {partial} edits
            </span>
          )}
          <span
            className={
              'tool-status tool-state-' +
              state +
              // The icon and the words already say these.
              (['done', 'working'].includes(state) ? ' screen-reader' : '')
            }
          >
            {toolStatus[state]}
          </span>
          <ChevronRight size={16} className="tool-chevron" aria-hidden="true" />
        </summary>
        <div className="tool-body">
          {/* What someone said, or that nobody did, is why the step went as it did. */}
          {explains && decision}
          <p className="tool-raw">
            Tool: <code>{e.data.name}</code>
          </p>
          <pre>
            {typeof e.data.arguments === 'string'
              ? e.data.arguments
              : JSON.stringify(e.data.arguments ?? {}, null, 2)}
          </pre>
          {diff && <Diff diff={diff.diff} />}
          {!explains && decision}
          {result && <pre className={result.is_error ? 'text-danger' : ''}>{result.content}</pre>}
        </div>
      </details>
    );
  }
  if (e.type === 'escalation')
    return (
      <div className={'event-banner' + entrance}>
        <Zap size={16} />
        <div>
          Switched to <strong>{e.data.to}</strong>
          <div className="small muted">
            Because of: {e.data.reason?.replaceAll('_', ' ')}. It goes on with what was found so
            far.
          </div>
        </div>
      </div>
    );
  if (e.type === 'model_retry')
    return (
      <div role="status" className={'event-banner' + entrance}>
        <CircleAlert size={16} />
        {e.data.message}
      </div>
    );
  if (e.type === 'required_checks' && Array.isArray(e.data.checks))
    return (
      <div role="status" className={'event-banner' + entrance}>
        {e.data.passed ? <Check size={16} /> : <CircleAlert size={16} />}
        <div className="check-summary">
          <RequiredChecks checks={e.data.checks} />
          {e.data.retrying && <span>Smok is asking the model to fix what is left.</span>}
        </div>
      </div>
    );
  if (['error', 'budget_exhausted', 'turn_time_limit'].includes(e.type))
    return (
      <div role="alert" className={'event-banner error-banner' + entrance}>
        <CircleAlert size={16} />
        <span className="banner-message">{e.data.message}</span>
        {recovery}
      </div>
    );
  // A comparison without a passing version says so itself.
  if (e.type === 'turn_finished' && !['complete', 'no_candidate'].includes(e.data.reason)) {
    const stuck = stuckOn && stepWords(stuckOn, 'plan');
    return (
      <div className={'muted turn-end' + entrance}>
        <span>
          {endingWords(e.data.reason)}
          {onRaiseLimit && stepLimit && ` The limit is ${stepLimit} now.`}
          {stuck && (
            <>
              {' '}
              {e.data.reason === 'stalled'
                ? `It tried the same step ${stuckTimes} times and nothing came of it (`
                : `It was stuck: it tried the same step ${stuckTimes} times in a row (`}
              {stuck.verb.toLowerCase()} <code>{stuck.detail}</code>).
            </>
          )}
        </span>
        {recovery}
      </div>
    );
  }
  if (e.type === 'action_result' && e.data.action === 'oracle') {
    const { model, summary, errors } = toolArguments(e.data.content);
    return (
      <section className={'second-opinion' + entrance} aria-label="Second opinion">
        <strong>Second opinion{model ? ` from ${model}` : ''}</strong>
        <Prose text={summary || errors?.[0] || 'It gave no answer.'} />
      </section>
    );
  }
  if (e.type === 'council_started')
    return (
      <article className={'message user-message' + entrance}>
        <div className="message-body">
          <div className="message-label">You asked {e.data.models?.length || 'several'} models</div>
          <div className="user-text">{asked(e.data.task) || 'Compare their versions.'}</div>
        </div>
      </article>
    );
  if (e.type === 'council_finished') {
    const passed = (e.data.candidates || []).filter((item: Data) => item.check?.ok).length;
    return (
      <div className={'event-banner comparison-banner' + entrance}>
        <Columns2 size={16} aria-hidden="true" />
        <span>
          <strong>{e.data.candidates?.length || 'The'} versions are ready.</strong>{' '}
          {passed === 0
            ? 'None passed the check.'
            : passed === 1
              ? 'One passed the check.'
              : `${passed} passed the check. Pick one.`}
        </span>
        {onOpenComparison && (
          <Button variant="outline" size="sm" onClick={() => onOpenComparison(e.data.id)}>
            See the versions
          </Button>
        )}
      </div>
    );
  }
  if (e.type === 'candidate_accepted')
    return (
      <div className={'event-banner comparison-banner' + entrance}>
        <Columns2 size={16} aria-hidden="true" />
        <span>Version {letter(Number(e.data.candidate) || 0)} is in your files.</span>
      </div>
    );
  if (laterStep(e)) return <LaterStep event={e} entrance={entrance} />;
  if (e.type === 'checkpoint_finished' && e.data.unrestorable?.length)
    return (
      <div role="status" className={'event-notice' + entrance}>
        <History size={14} />
        <div>
          Some files can’t be put back by an undo.
          <Unrestorable paths={e.data.unrestorable} label="Undo will not restore" />
        </div>
      </div>
    );
  if (e.type === 'checkpoint_unavailable')
    return (
      <div role="status" className={'event-notice' + entrance}>
        <History size={14} />
        <div>
          <strong>This message can’t be undone.</strong> {e.data.message}
        </div>
      </div>
    );
  if (e.type === 'repo_map_unavailable')
    return (
      <div role="status" className={'event-notice' + entrance}>
        <CircleAlert size={14} />
        <div>{e.data.message}</div>
      </div>
    );
  if (e.type === 'context_pruned')
    return (
      <div role="status" className={'event-notice' + entrance}>
        <Scissors size={14} />
        <div>
          Made room: {plural(e.data.results, 'older result')} left out from now on (
          {number(e.data.before_estimated_tokens)} → {number(e.data.after_estimated_tokens)}{' '}
          tokens).
        </div>
      </div>
    );
  if (e.type === 'compaction_finished') return <Summary data={e.data} entrance={entrance} />;
  if (e.type === 'compaction_skipped')
    return (
      <div role="status" className={'event-notice' + entrance}>
        <Scissors size={14} />
        <div>There is nothing older to sum up yet.</div>
      </div>
    );
  if (e.type in resultNames)
    return (
      <details className={'tool-call tool-motion' + entrance}>
        <summary>
          <Check size={18} className="tool-state-icon" aria-hidden="true" />
          <span className="tool-name">{resultNames[e.type]}</span>
          <ChevronRight size={16} className="tool-chevron" aria-hidden="true" />
        </summary>
        <div className="tool-body">
          <pre>{e.data.content || JSON.stringify(e.data, null, 2)}</pre>
        </div>
      </details>
    );
  return null;
});

/** What stands in backticks, as code. */
const withCode = (text: string) =>
  text
    .split(/`([^`\n]+)`/)
    .map((part, index) => (index % 2 ? <code key={index}>{part}</code> : part));

const summaryParts = [
  ['decisions', 'What the model says was done and decided'],
  ['open_todos', 'Still to do'],
  ['notes', 'Notes'],
] as const;

/** From here on the model has this in place of the older messages, so it can be read. */
function Summary({ data, entrance }: { data: Data; entrance: string }) {
  const summary: Data = data.summary || {};
  // The first note is a record for the model; the same is said in words here.
  const lines = (key: string): string[] =>
    (Array.isArray(summary[key]) ? summary[key] : []).filter(
      (line: unknown) =>
        typeof line === 'string' && !line.startsWith('Program record of file edits:'),
    );
  const {
    changed = [],
    refused = [],
    turned_down = [],
  }: Record<string, string[]> = data.file_edits || {};
  return (
    <details className={'event-notice summary-notice' + entrance}>
      <summary>
        <Scissors size={14} aria-hidden="true" />
        <span>
          Made room: from here on the model has a summary of the older messages (
          {number(data.before_estimated_tokens)} → {number(data.after_estimated_tokens)} tokens).{' '}
          <span className="summary-open">Read it</span>
        </span>
      </summary>
      <div className="summary-text">
        {typeof summary.goal === 'string' && summary.goal && <p>{withCode(summary.goal)}</p>}
        {data.file_edits && (
          <p>
            <strong>Files, from Smok’s own record</strong>
            <br />
            {changed.length ? (
              <>
                Changed by edits: <Names names={changed} />.
              </>
            ) : (
              'No edit changed a file.'
            )}
            {!!refused.length && (
              <>
                {' '}
                Edits not made: <Names names={refused} />.
              </>
            )}
            {!!turned_down.length && (
              <>
                {' '}
                Turned down by you: <Names names={turned_down} />.
              </>
            )}
          </p>
        )}
        {summaryParts.map(
          ([key, title]) =>
            !!lines(key).length && (
              <div key={key}>
                <strong>{title}</strong>
                <ul>
                  {lines(key).map((line, index) => (
                    <li key={index}>{withCode(line)}</li>
                  ))}
                </ul>
              </div>
            ),
        )}
      </div>
    </details>
  );
}

/** What a person did about the changes: it stands among the messages or below the last one. */
export function LaterStep({
  event: { type, data },
  entrance = '',
}: {
  event: SmokEvent;
  entrance?: string;
}) {
  if (type === 'git_step') return <GitStepRow data={data} />;
  return (
    <div className={'event-banner' + entrance}>
      {data.undone ? <Undo2 size={16} /> : <GitBranch size={16} />}
      <div>
        {data.undone
          ? `Undid checkpoint ${data.id}. ${putBack(data.paths)}`
          : data.restored
            ? `Went back to checkpoint ${data.restored}. This is now checkpoint ${data.id}.`
            : // Saved before undoing and going back were told apart.
              `Files were put back to how they were earlier.`}
        <Unrestorable paths={data.unrestorable} label="Not restored" />
      </div>
    </div>
  );
}

/** A commit, a push or a pull request that the person made from Review. */
function GitStepRow({ data }: { data: Data }) {
  const { step, commit, differs } = data;
  return (
    <div className="event-banner git-step-row">
      {step === 'commit' ? (
        <GitCommitHorizontal size={16} aria-hidden="true" />
      ) : step === 'push' ? (
        <Upload size={16} aria-hidden="true" />
      ) : (
        <GitPullRequest size={16} aria-hidden="true" />
      )}
      <div>
        {step === 'commit' ? (
          <>
            You committed {plural(data.files, 'file')} to <code>{data.branch}</code>:{' '}
            <code>{String(commit).slice(0, 7)}</code> {data.subject}
            {!!differs?.length && (
              <p>
                What went in is not quite what you saw. A commit hook or another program changed{' '}
                <Names names={differs} />.
              </p>
            )}
          </>
        ) : step === 'push' ? (
          <>
            You pushed {plural(data.commits, 'commit')} to <code>{data.branch}</code> on{' '}
            {data.repository}.
          </>
        ) : (
          <>
            You opened{' '}
            <a href={data.url} target="_blank" rel="noreferrer">
              pull request #{data.number}
            </a>{' '}
            on {data.repository}: {data.title}
          </>
        )}
      </div>
    </div>
  );
}

/** Events that are only heard of through the rows around them. */
const shown = new Set([
  'history_restored',
  'escalation',
  'model_retry',
  'error',
  'budget_exhausted',
  'turn_time_limit',
  'council_started',
  'council_finished',
  'candidate_accepted',
  'checkpoint_restored',
  'git_step',
  'checkpoint_unavailable',
  'repo_map_unavailable',
  'context_pruned',
  'compaction_finished',
  ...Object.keys(resultNames),
]);
const draws = ({ type, data }: SmokEvent) =>
  type === 'text_delta'
    ? !!String(data.text || '').trim()
    : type === 'turn_started'
      ? !data.internal
      : type === 'turn_finished'
        ? !['complete', 'no_candidate'].includes(data.reason)
        : type === 'required_checks'
          ? Array.isArray(data.checks)
          : type === 'checkpoint_finished'
            ? !!data.unrestorable?.length
            : type === 'compaction_skipped'
              ? data.automatic === false
              : shown.has(type);

/**
 * Steps that follow each other, told in one line that opens into all of them. The rows
 * stay in place while the group grows, so one that is open stays open.
 */
function Steps({
  calls,
  states,
  children,
}: {
  calls: Data[];
  states: ToolState[];
  children: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const several = calls.length > 1;
  const count = (...wanted: ToolState[]) => states.filter((state) => wanted.includes(state)).length;
  const done = calls.filter((_, index) => states[index] === 'done');
  const notes = [
    [count('error', 'interrupted'), 'failed'],
    [count('denied'), 'not allowed'],
    [count('unanswered'), 'not answered in time'],
    [count('unasked'), 'not asked'],
    [count('stopped', 'unknown'), 'not finished'],
  ] as const;
  const Mark =
    done.length || count('working', 'waiting')
      ? Check
      : count('error', 'interrupted')
        ? CircleX
        : Minus;
  const repeated = repeatedStep(calls);
  return (
    <div
      className="step-group"
      onClick={(event) => {
        // Someone reading a step keeps it when the next ones join it.
        if (!several && (event.target as Element).closest('summary')) setOpen(true);
      }}
    >
      {several && (
        <button
          type="button"
          className="step-summary"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <Mark size={18} aria-hidden="true" />
          <span>
            {done.length ? stepsSummary(done) : plural(calls.length, 'step')}
            {notes.map(([number, words]) =>
              number ? (
                <span key={words} className={words === 'failed' ? 'text-danger' : 'muted'}>
                  {' '}
                  · {number} {words}
                </span>
              ) : null,
            )}
            {repeated && (
              <span className="muted"> · the same step {repeated.times} times in a row</span>
            )}
          </span>
          <ChevronRight size={16} className="tool-chevron" aria-hidden="true" />
        </button>
      )}
      <div className="step-rows" hidden={several && !open}>
        {children}
      </div>
    </div>
  );
}

export const Transcript = memo(function Transcript({
  events,
  pending,
  busy = false,
  onRetry,
  stepLimit,
  onRaiseLimit,
  onChooseModel,
  onEditBranch,
  branchable,
  actionsDisabled = false,
  onOpenComparison,
}: {
  events: SmokEvent[];
  pending: Data[];
  busy?: boolean;
  /** Resend the last user prompt. Omit while a turn runs or the session is read-only. */
  onRetry?: () => void;
  /** Steps one message may take now, and the place to change that. */
  stepLimit?: number;
  onRaiseLimit?: () => void;
  /** Move to the model picker, where the surrounding screen has one. */
  onChooseModel?: () => void;
  /** Branch at a checkpoint and continue there with the given prompt as a draft. */
  onEditBranch?: RowProps['onEditBranch'];
  /** Checkpoints a branch can start from. */
  branchable?: ReadonlySet<number>;
  actionsDisabled?: boolean;
  /** Shows the versions that several models made. */
  onOpenComparison?: (id: string) => void;
}) {
  // Derived once per change to the log, not once per composer keystroke.
  const { visible, results, diffs, perms, toolEndings, latestActivity, recovery, before } =
    useMemo(() => {
      const visible = events.filter((e) => !e.data.worker);
      const results = new Map(
        visible.filter((e) => e.type === 'tool_result').map((e) => [e.data.id, e]),
      );
      const diffs = new Map(
        visible.filter((e) => e.type === 'diff').map((e) => [e.data.id, e.data]),
      );
      const perms = new Map(
        visible.filter((e) => e.type === 'permission_resolved').map((e) => [e.data.id, e.data]),
      );
      // A later turn boundary closes unresolved tools even if their result was lost.
      const toolEndings = new Map<number, string>();
      let ending: string | undefined;
      for (let i = visible.length - 1; i >= 0; i--) {
        const event = visible[i];
        if (event.type === 'turn_finished') ending = event.data.reason || 'ended';
        else if (['error', 'budget_exhausted', 'turn_time_limit'].includes(event.type))
          ending = 'interrupted';
        else if (event.type === 'turn_started') ending = 'ended';
        else if (event.type === 'tool_call' && ending) toolEndings.set(i, ending);
      }
      const latestActivity = visible.filter((event) => streamEvents.has(event.type)).at(-1);
      const recovery = recoveryRow(visible);
      // For each user message, the checkpoint taken by the turn before it.
      const before = new Map<number, number>();
      let checkpoint: number | undefined;
      visible.forEach((event, i) => {
        if (event.type === 'turn_started' && !event.data.internal && checkpoint !== undefined)
          before.set(i, checkpoint);
        else if (event.type === 'checkpoint_created' && typeof event.data.id === 'number')
          checkpoint = event.data.id;
      });
      return { visible, results, diffs, perms, toolEndings, latestActivity, recovery, before };
    }, [events]);
  const waiting = new Set(pending.map((item) => item.id));
  const toolState = (e: SmokEvent, i: number): ToolState => {
    const result = results.get(e.data.id)?.data;
    const end = toolEndings.get(i);
    // A refusal reaches the model as an error, but nothing went wrong.
    const permission = perms.get(e.data.id);
    return permission?.approved === false
      ? permission.unanswered
        ? permission.asked === false
          ? 'unasked'
          : 'unanswered'
        : 'denied'
      : result?.is_error
        ? 'error'
        : result
          ? 'done'
          : busy && !end
            ? waiting.has(e.data.id)
              ? 'waiting'
              : 'working'
            : end === 'cancelled'
              ? 'stopped'
              : end && !['complete', 'ended'].includes(end)
                ? 'interrupted'
                : 'unknown';
  };
  const row = (
    e: SmokEvent,
    i: number,
    state?: ToolState,
    stuck?: ReturnType<typeof repeatedStep>,
  ) => {
    const recoverable = !!onRetry && !pending.length && i === recovery;
    // More of the same step would not have helped.
    const raisable = recoverable && e.data.reason === 'iteration_limit' && !stuck;
    const branchFrom = onEditBranch ? before.get(i) : undefined;
    const canBranch = branchFrom !== undefined && !!branchable?.has(branchFrom);
    return (
      <Row
        key={e.uiKey ?? i}
        event={e}
        streaming={e.type === 'text_delta' && busy && !pending.length && latestActivity === e}
        toolState={state}
        result={state && results.get(e.data.id)}
        diff={state && diffs.get(e.data.id)}
        permission={state && perms.get(e.data.id)}
        stuckOn={stuck?.call}
        stuckTimes={stuck?.times}
        onRetry={recoverable ? onRetry : undefined}
        stepLimit={raisable ? stepLimit : undefined}
        onRaiseLimit={raisable ? onRaiseLimit : undefined}
        onChooseModel={recoverable ? onChooseModel : undefined}
        branchFrom={canBranch ? branchFrom : undefined}
        onEditBranch={canBranch ? onEditBranch : undefined}
        actionsDisabled={(recoverable || canBranch) && actionsDisabled}
        onOpenComparison={e.type === 'council_finished' ? onOpenComparison : undefined}
      />
    );
  };
  const rows: ReactNode[] = [];
  let steps: { event: SmokEvent; index: number; state: ToolState }[] = [];
  const closeSteps = () => {
    if (!steps.length) return;
    const [{ event, index }] = steps;
    rows.push(
      <Steps
        key={`steps-${event.uiKey ?? index}`}
        calls={steps.map((step) => step.event.data)}
        states={steps.map((step) => step.state)}
      >
        {steps.map((step) => row(step.event, step.index, step.state))}
      </Steps>,
    );
    steps = [];
  };
  // A message that failed has said so already; how it ended adds nothing to that.
  let failed = false;
  let calls: Data[] = [];
  const later = lastTurn(visible);
  visible.forEach((event, index) => {
    // These come below the result of the last message, not between it and its answer.
    if (laterStep(event) && index > later) return;
    if (event.type === 'turn_started') {
      failed = false;
      calls = [];
    } else if (event.type === 'tool_call') calls.push(event.data);
    else if (['error', 'budget_exhausted', 'turn_time_limit'].includes(event.type)) failed = true;
    if (event.type === 'turn_finished' && failed && index !== recovery) return;
    if (event.type === 'tool_call') steps.push({ event, index, state: toolState(event, index) });
    else if (draws(event)) {
      closeSteps();
      const { reason, call, times } = event.type === 'turn_finished' ? event.data : {};
      // Smok ended this one itself and names the step. It need not be the last one.
      const named = reason === 'stalled' && calls.find((item) => item.id === call);
      const stuck = named
        ? { call: named, times }
        : ranOut(reason)
          ? repeatedStep(calls)
          : undefined;
      rows.push(row(event, index, undefined, stuck));
    }
  });
  closeSteps();
  return <>{rows}</>;
});
