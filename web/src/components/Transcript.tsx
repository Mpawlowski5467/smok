import { memo } from 'react';
import Markdown, { type Components } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Check,
  ChevronRight,
  CircleAlert,
  GitBranch,
  Minus,
  Pause,
  Terminal,
  User,
  X,
  Zap,
} from 'lucide-react';
import { Button } from './ui/button';
import type { Data, SmokEvent } from '@/lib/api';
import './transcript-motion.css';

const proseComponents: Components = {
  a: ({ href, children }) => (
    <a href={href} target="_blank" rel="noreferrer noopener">
      {children}
    </a>
  ),
  img: ({ alt, src }) => <span className="muted">[Image: {alt || src}]</span>,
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
export function Approval({
  item,
  decide,
  disabled,
}: {
  item: Data;
  decide: (id: string, decision: string) => void;
  disabled: boolean;
}) {
  return (
    <section className="approval" aria-label="Permission requested">
      <div className="approval-title">
        <CircleAlert size={17} />
        <strong>{item.diff ? 'Review this change' : 'Smok needs your permission'}</strong>
      </div>
      <code>{item.name || item.tool || 'Action'}</code>
      {item.path && <div className="file-path">{item.path}</div>}
      {item.workspace && <div className="muted small">Workspace: {item.workspace}</div>}
      {item.diff ? (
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
export function Transcript({
  events,
  pending,
  decide,
  disabled = false,
  busy = false,
}: {
  events: SmokEvent[];
  pending: Data[];
  decide: (id: string, d: string) => void;
  disabled?: boolean;
  busy?: boolean;
}) {
  const visible = events.filter((e) => !e.data.worker);
  const results = new Map(
    visible.filter((e) => e.type === 'tool_result').map((e) => [e.data.id, e]),
  );
  const diffs = new Map(visible.filter((e) => e.type === 'diff').map((e) => [e.data.id, e.data]));
  const perms = new Map(
    visible.filter((e) => e.type === 'permission_resolved').map((e) => [e.data.id, e.data]),
  );
  const waiting = new Set(pending.map((item) => item.id));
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
    'error',
    'budget_exhausted',
    'turn_time_limit',
  ]);
  const latestActivity = visible.filter((event) => streamEvents.has(event.type)).at(-1);
  return (
    <>
      {visible.map((e, i) => {
        const key = e.uiKey ?? i;
        const entrance = e.live ? ' transcript-live-entry' : '';
        if (e.type === 'history_restored')
          return (
            <Transcript
              key={key}
              events={e.data.messages.flatMap((m: Data) =>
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
              )}
              pending={[]}
              decide={decide}
            />
          );
        if (e.type === 'turn_started' && !e.data.internal)
          return (
            <article key={key} className={'message user-message' + entrance}>
              <div className="avatar user-avatar">
                <User size={16} />
              </div>
              <div className="message-body">
                <div className="message-label">You</div>
                <div className="user-text">{e.data.prompt}</div>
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
            <article key={key} className={'message assistant-message' + entrance}>
              <div className="avatar dragon-avatar">
                <img src="/brand/dragon_logo.png" alt="Smok" />
              </div>
              <div className="message-body">
                <div className="message-label">
                  Smok <span>CODING COMPANION</span>
                </div>
                <Prose
                  text={e.data.text}
                  streaming={busy && !pending.length && latestActivity === e}
                />
              </div>
            </article>
          );
        if (e.type === 'tool_call') {
          const resultEvent = results.get(e.data.id),
            result = resultEvent?.data,
            diff = diffs.get(e.data.id),
            permission = perms.get(e.data.id);
          const end = toolEndings.get(i);
          const state = result?.is_error
            ? 'error'
            : permission?.approved === false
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
          const status = {
            error: 'Needs attention',
            denied: 'Denied',
            done: 'Done',
            waiting: 'Awaiting approval',
            working: 'Working',
            stopped: 'Stopped',
            interrupted: 'Interrupted',
            unknown: 'No result',
          }[state];
          return (
            <details key={key} className={'tool-call tool-motion tool-' + state + entrance}>
              <summary>
                <ChevronRight size={14} className="tool-chevron" />
                <Terminal size={14} />
                <span>{e.data.name}</span>
                <span
                  key={state}
                  className={
                    'tool-status tool-state-' +
                    state +
                    (resultEvent?.live ? ' tool-status-live' : '')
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
                  {status}
                </span>
              </summary>
              <div className="tool-body">
                <pre>{e.data.arguments}</pre>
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
                {result && (
                  <pre className={result.is_error ? 'text-danger' : ''}>{result.content}</pre>
                )}
              </div>
            </details>
          );
        }
        if (e.type === 'escalation')
          return (
            <div key={key} className={'event-banner' + entrance}>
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
            <div role="status" key={key} className={'event-banner' + entrance}>
              <CircleAlert size={16} />
              {e.data.message}
            </div>
          );
        if (['error', 'budget_exhausted', 'turn_time_limit'].includes(e.type))
          return (
            <div role="alert" key={key} className={'event-banner error-banner' + entrance}>
              <CircleAlert size={16} />
              {e.data.message}
            </div>
          );
        if (e.type === 'turn_finished' && e.data.reason !== 'complete')
          return (
            <div key={key} className={'muted turn-end' + entrance}>
              Turn ended · {e.data.reason?.replaceAll('_', ' ')}
            </div>
          );
        if (e.type === 'checkpoint_restored')
          return (
            <div key={key} className={'event-banner' + entrance}>
              <GitBranch size={16} />
              Restored files · Checkpoint {e.data.id}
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
            <details key={key} className={'tool-call tool-motion' + entrance}>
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
      })}
      {pending.map((item) => (
        <Approval key={item.request_id} item={item} decide={decide} disabled={disabled} />
      ))}
    </>
  );
}
