import { memo, useMemo, useState } from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Check,
  ChevronRight,
  CircleAlert,
  GitBranch,
  History,
  Minus,
  Pause,
  Pencil,
  RotateCcw,
  Scissors,
  SlidersHorizontal,
  Terminal,
  User,
  X,
  Zap,
} from 'lucide-react';
import { Button } from './ui/button';
import { CodeBlock, CopyButton } from './CodeBlock';
import { RequiredChecks } from './RequiredChecks';
import { toolDetail } from '@/lib/activity';
import { number, type Data, type SmokEvent } from '@/lib/api';
import { partialAcceptance, reviewableHunks } from '@/lib/diff';
import { recoveryRow } from '@/lib/turns';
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
export type Decide = (id: string, decision: string, hunks?: number[]) => void;
export function Approval({
  item,
  decide,
  disabled,
}: {
  item: Data;
  decide: Decide;
  disabled: boolean;
}) {
  // A file change with several separate edits can be accepted in part.
  const hunks = useMemo(() => reviewableHunks(item.diff, item.hunks), [item.diff, item.hunks]);
  const [rejected, setRejected] = useState<ReadonlySet<number>>(new Set());
  const accepted = hunks ? hunks.map((_, index) => index).filter((i) => !rejected.has(i)) : [];
  return (
    <section className="approval" aria-label="Permission requested">
      <div className="approval-title">
        <CircleAlert size={17} />
        <strong>{item.diff ? 'Review this change' : 'Smok needs your permission'}</strong>
      </div>
      <code>{item.name || item.tool || 'Action'}</code>
      {item.path && <div className="file-path">{item.path}</div>}
      {item.workspace && <div className="muted small">Workspace: {item.workspace}</div>}
      {hunks ? (
        <div className="hunk-review" role="group" aria-label="Changes in this file">
          {hunks.map((hunk, index) => (
            <div className={'hunk-card' + (rejected.has(index) ? ' hunk-skipped' : '')} key={index}>
              <label className="hunk-choice">
                <input
                  type="checkbox"
                  checked={!rejected.has(index)}
                  disabled={disabled}
                  onChange={(event) =>
                    setRejected((previous) => {
                      const next = new Set(previous);
                      if (event.target.checked) next.delete(index);
                      else next.add(index);
                      return next;
                    })
                  }
                />
                Change {index + 1} of {hunks.length}
              </label>
              <Diff diff={hunk} />
            </div>
          ))}
        </div>
      ) : item.diff ? (
        <Diff diff={item.diff} />
      ) : (
        <pre className="arguments">{JSON.stringify(item.arguments || item, null, 2)}</pre>
      )}
      <details className="approval-details">
        <summary>Permission scope and execution details</summary>
        <pre>{JSON.stringify(item, null, 2)}</pre>
      </details>
      <div className="muted small">
        {item.backend === 'docker' ? 'Docker shell · ' + item.image : 'Shell backend: host'} ·
        Always allow saves this exact action or file scope.
      </div>
      <div className="button-row">
        <Button disabled={disabled} onClick={() => decide(item.request_id, 'allow')}>
          <Check size={15} />
          {item.diff ? 'Accept change' : 'Allow once'}
        </Button>
        {hunks && (
          <Button
            variant="outline"
            disabled={disabled || !accepted.length}
            title={
              accepted.length === hunks.length
                ? 'Every change is selected; this accepts the whole change'
                : 'Apply only the selected changes and reject the rest'
            }
            onClick={() =>
              // With everything selected this is the ordinary acceptance.
              accepted.length === hunks.length
                ? decide(item.request_id, 'allow')
                : decide(item.request_id, 'partial', accepted)
            }
          >
            Accept selected ({accepted.length} of {hunks.length})
          </Button>
        )}
        <Button
          variant="outline"
          disabled={disabled}
          onClick={() => decide(item.request_id, 'always')}
        >
          Always allow
        </Button>
        <Button variant="ghost" disabled={disabled} onClick={() => decide(item.request_id, 'deny')}>
          <X size={15} />
          {item.diff ? 'Reject change' : 'Deny'}
        </Button>
      </div>
    </section>
  );
}
const toolStatus = {
  error: 'Needs attention',
  denied: 'Denied',
  done: 'Done',
  waiting: 'Awaiting approval',
  working: 'Working',
  stopped: 'Stopped',
  interrupted: 'Interrupted',
  unknown: 'No result',
} as const;
type ToolState = keyof typeof toolStatus;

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
const noDecision = () => {};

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
  return <Transcript events={events} pending={noPending} decide={noDecision} />;
}

/** Offered on the row that ended the latest turn badly; absent everywhere else. */
function RecoveryActions({
  onRetry,
  onChooseModel,
  disabled,
}: {
  onRetry: () => void;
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
        <RotateCcw size={12} />
        Retry
      </Button>
      {onChooseModel && (
        <Button
          variant="ghost"
          size="sm"
          disabled={disabled}
          title="Go to the model picker"
          onClick={onChooseModel}
        >
          <SlidersHorizontal size={12} />
          Change model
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

type RowProps = {
  event: SmokEvent;
  streaming: boolean;
  toolState?: ToolState;
  result?: SmokEvent;
  diff?: Data;
  permission?: Data;
  onRetry?: () => void;
  onChooseModel?: () => void;
  /** Checkpoint to branch from to rewrite this user message, when one exists. */
  branchFrom?: number;
  onEditBranch?: (checkpoint: number, prompt: string, checks?: string[]) => void;
  actionsDisabled?: boolean;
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
  onRetry,
  onChooseModel,
  branchFrom,
  onEditBranch,
  actionsDisabled = false,
}: RowProps) {
  const entrance = e.live ? ' transcript-live-entry' : '';
  const recovery = onRetry && (
    <RecoveryActions onRetry={onRetry} onChooseModel={onChooseModel} disabled={actionsDisabled} />
  );
  if (e.type === 'history_restored') return <RestoredHistory messages={e.data.messages} />;
  if (e.type === 'turn_started' && !e.data.internal)
    return (
      <article className={'message user-message' + entrance}>
        <div className="avatar user-avatar">
          <User size={16} />
        </div>
        <div className="message-body">
          <div className="message-label">You</div>
          <div className="user-text">{e.data.prompt}</div>
          {Array.isArray(e.data.required_checks) && e.data.required_checks.length > 0 && (
            <details className="small muted">
              <summary>Required checks ({e.data.required_checks.length})</summary>
              <pre>{e.data.required_checks.join('\n')}</pre>
            </details>
          )}
          {onEditBranch && branchFrom !== undefined && (
            <button
              type="button"
              className="copy-button message-copy"
              disabled={actionsDisabled}
              title="Branch from the checkpoint before this message and edit it there"
              onClick={() =>
                onEditBranch(branchFrom, String(e.data.prompt ?? ''), e.data.required_checks)
              }
            >
              <Pencil size={12} aria-hidden="true" />
              <span>Edit and branch</span>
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
        <div className="avatar dragon-avatar">
          <img src="/brand/dragon_logo.png" alt="Smok" />
        </div>
        <div className="message-body">
          <div className="message-label">
            Smok <span>CODING COMPANION</span>
          </div>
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
    const detail = toolDetail(e.data);
    const partial = partialAcceptance(permission?.source);
    return (
      <details className={'tool-call tool-motion tool-' + state + entrance}>
        <summary>
          <ChevronRight size={14} className="tool-chevron" />
          <Terminal size={14} />
          <span className="tool-name">{e.data.name}</span>
          {detail && (
            <span className="tool-detail" title={detail}>
              {detail}
            </span>
          )}
          {partial && (
            <span className="tool-partial" title="Only some of the proposed changes were accepted">
              {partial} changes
            </span>
          )}
          <span
            key={state}
            className={
              'tool-status tool-state-' + state + (resultEvent?.live ? ' tool-status-live' : '')
            }
          >
            {state === 'working' ? (
              <span className="tool-running-mark" aria-hidden="true" />
            ) : state === 'done' ? (
              <Check size={12} className="tool-state-icon" aria-hidden="true" />
            ) : state === 'waiting' ? (
              <Pause size={11} aria-hidden="true" />
            ) : state === 'error' || state === 'interrupted' ? (
              <CircleAlert size={12} className="tool-state-icon" aria-hidden="true" />
            ) : (
              <Minus size={12} aria-hidden="true" />
            )}
            {toolStatus[state]}
          </span>
        </summary>
        <div className="tool-body">
          <pre>
            {typeof e.data.arguments === 'string'
              ? e.data.arguments
              : JSON.stringify(e.data.arguments ?? {}, null, 2)}
          </pre>
          {diff && (
            <>
              <div className="file-path">{diff.path}</div>
              <Diff diff={diff.diff} />
            </>
          )}
          {permission && (
            <div className="small muted tool-permission">
              {permission.approved ? 'Approved' : 'Denied'} · {permission.source}
            </div>
          )}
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
          Escalating to <strong>{e.data.to}</strong>
          <div className="small muted">
            {e.data.reason?.replaceAll('_', ' ')} · Prior evidence carried forward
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
          {e.data.retrying && <span>Asking the model to address the outstanding checks.</span>}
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
  if (e.type === 'turn_finished' && e.data.reason !== 'complete')
    return (
      <div className={'muted turn-end' + entrance}>
        <span>Turn ended · {e.data.reason?.replaceAll('_', ' ')}</span>
        {recovery}
      </div>
    );
  if (e.type === 'checkpoint_restored')
    return (
      <div className={'event-banner' + entrance}>
        <GitBranch size={16} />
        <div>
          Restored files · Checkpoint {e.data.id}
          <Unrestorable paths={e.data.unrestorable} label="Not restored" />
        </div>
      </div>
    );
  if (e.type === 'checkpoint_finished' && e.data.unrestorable?.length)
    return (
      <div role="status" className={'event-notice' + entrance}>
        <History size={14} />
        <div>
          Checkpoint {e.data.id} cannot restore every file.
          <Unrestorable paths={e.data.unrestorable} label="Undo will not restore" />
        </div>
      </div>
    );
  if (e.type === 'checkpoint_unavailable')
    return (
      <div role="status" className={'event-notice' + entrance}>
        <History size={14} />
        <div>
          <strong>Undo is unavailable for this turn.</strong> {e.data.message}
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
          Cleared {e.data.results} older tool {e.data.results === 1 ? 'output' : 'outputs'} from
          context · {number(e.data.before_estimated_tokens)} →{' '}
          {number(e.data.after_estimated_tokens)} tokens
        </div>
      </div>
    );
  if (
    [
      'action_result',
      'council_finished',
      'shadow_finished',
      'replay_finished',
      'handoff_exported',
    ].includes(e.type)
  )
    return (
      <details className={'tool-call tool-motion' + entrance}>
        <summary>
          <ChevronRight size={14} className="tool-chevron" />
          {e.type.replaceAll('_', ' ')}
        </summary>
        <div className="tool-body">
          <pre>{e.data.content || JSON.stringify(e.data, null, 2)}</pre>
        </div>
      </details>
    );
  return null;
});

export const Transcript = memo(function Transcript({
  events,
  pending,
  decide,
  disabled = false,
  busy = false,
  onRetry,
  onChooseModel,
  onEditBranch,
  branchable,
  actionsDisabled = false,
}: {
  events: SmokEvent[];
  pending: Data[];
  decide: Decide;
  disabled?: boolean;
  busy?: boolean;
  /** Resend the last user prompt. Omit while a turn runs or the session is read-only. */
  onRetry?: () => void;
  /** Move to the model picker, where the surrounding screen has one. */
  onChooseModel?: () => void;
  /** Branch at a checkpoint and continue there with the given prompt as a draft. */
  onEditBranch?: RowProps['onEditBranch'];
  /** Checkpoints a branch can start from. */
  branchable?: ReadonlySet<number>;
  actionsDisabled?: boolean;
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
    return result?.is_error
      ? 'error'
      : perms.get(e.data.id)?.approved === false
        ? 'denied'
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
  return (
    <>
      {visible.map((e, i) => {
        const tool = e.type === 'tool_call';
        const recoverable = !!onRetry && !pending.length && i === recovery;
        const branchFrom = onEditBranch ? before.get(i) : undefined;
        const canBranch = branchFrom !== undefined && !!branchable?.has(branchFrom);
        return (
          <Row
            key={e.uiKey ?? i}
            event={e}
            streaming={e.type === 'text_delta' && busy && !pending.length && latestActivity === e}
            toolState={tool ? toolState(e, i) : undefined}
            result={tool ? results.get(e.data.id) : undefined}
            diff={tool ? diffs.get(e.data.id) : undefined}
            permission={tool ? perms.get(e.data.id) : undefined}
            onRetry={recoverable ? onRetry : undefined}
            onChooseModel={recoverable ? onChooseModel : undefined}
            branchFrom={canBranch ? branchFrom : undefined}
            onEditBranch={canBranch ? onEditBranch : undefined}
            actionsDisabled={(recoverable || canBranch) && actionsDisabled}
          />
        );
      })}
      {pending.map((item) => (
        <Approval key={item.request_id} item={item} decide={decide} disabled={disabled} />
      ))}
    </>
  );
});
