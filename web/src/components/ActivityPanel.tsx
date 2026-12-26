import { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronRight, CircleAlert, Cpu, Pause, Terminal } from 'lucide-react';
import type { Data, SmokEvent } from '../lib/api';
import { toolActivity, turnActivity } from '../lib/activity';
import { activityKey } from '../lib/polling';
import './activity-panel.css';

function duration(seconds: number) {
  const whole = Math.max(0, Math.floor(seconds));
  return whole < 60 ? `${whole}s` : `${Math.floor(whole / 60)}m ${whole % 60}s`;
}

export function ActivityPanel({
  events,
  busy,
  pending,
  connection,
}: {
  events: SmokEvent[];
  busy: boolean;
  pending: Data[];
  connection: string;
}) {
  const activity = useMemo(
    () => turnActivity(events, busy, pending, connection === 'Connected'),
    [events, busy, pending, connection],
  );
  const [now, setNow] = useState(() => Date.now());
  const [open, setOpen] = useState(false);
  const notesElement = useRef<HTMLDivElement>(null);
  const followNotes = useRef(true);
  useEffect(() => {
    if (!busy) return;
    setNow(Date.now());
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [busy, activity.start?.data.started_at]);
  // Silence is worth saying, but only when nobody is being waited for.
  const moment = activityKey(events);
  const [movedAt, setMovedAt] = useState(() => Date.now());
  useEffect(() => setMovedAt(Date.now()), [moment, busy, pending.length]);
  const silent = busy && !pending.length ? (now - movedAt) / 1000 : 0;
  // A fresh turn begins compact; opening notes never moves focus or forces a scroll.
  useEffect(() => {
    setOpen(false);
    followNotes.current = true;
  }, [activity.start?.data.started_at]);
  useEffect(() => {
    if (open && followNotes.current && notesElement.current)
      notesElement.current.scrollTop = notesElement.current.scrollHeight;
  }, [events, open]);
  if (!activity.visible) return null;
  const startedAt = Number(activity.start?.data.started_at) * 1000;
  const finishedAt = Number(activity.finish?.data.finished_at) * 1000;
  const elapsed =
    typeof activity.finish?.data.seconds === 'number'
      ? activity.finish.data.seconds
      : Number.isFinite(startedAt) && (busy || Number.isFinite(finishedAt))
        ? ((busy ? now : finishedAt) - startedAt) / 1000
        : undefined;
  const celebrate = activity.phase === 'complete' && activity.finish?.live;
  const lastResult = [...activity.turn].reverse().find((event) => event.type === 'tool_result');
  const spark = lastResult?.live && !lastResult.data.is_error;
  const steps = activity.turn.filter((event) =>
    ['model_started', 'tool_call', 'model_retry'].includes(event.type),
  );
  return (
    <details
      className={'run-activity' + (activity.moving ? ' is-active' : '')}
      aria-label="Run activity"
      data-phase={activity.phase}
      open={open}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary>
        <span
          className={
            'activity-dragon' +
            (celebrate ? ' is-celebrating' : '') +
            (activity.moving && (elapsed || 0) >= 25 ? ' is-puffing' : '')
          }
          aria-hidden="true"
        >
          <span className="activity-dragon-halo" />
          <img src="/brand/dragon_mascot_512.png" alt="" />
          <i className="dragon-smoke" />
          <i className="dragon-smoke second" />
          {spark && <i className="activity-spark" key={lastResult.uiKey} />}
        </span>
        <span className="activity-copy">
          <span className="activity-eyebrow">{busy ? 'SMOK AT WORK' : 'LAST RUN'}</span>
          <span className="activity-title" role="status" aria-live="polite">
            {activity.label}
          </span>
          <span className="activity-detail" title={activity.detail}>
            {activity.detail}
          </span>
          {silent >= 90 && (
            <span className="activity-silent" role="status">
              Nothing new for over{' '}
              {silent < 120 ? 'a minute' : `${Math.floor(silent / 60)} minutes`}. It may still be
              working; you can wait or stop it.
            </span>
          )}
        </span>
        <span className="activity-meta">
          {elapsed !== undefined && (
            <span className="activity-time" aria-label="Elapsed time">
              {duration(elapsed)}
            </span>
          )}
          <span className="activity-disclosure">
            {open ? 'Hide' : 'Details'} <ChevronRight size={13} />
          </span>
        </span>
        <span className="activity-track" aria-hidden="true">
          <span />
        </span>
      </summary>
      <div className="activity-body">
        {activity.notes.length > 0 ? (
          <section className="activity-notes" aria-label="Model notes">
            <h3>
              {activity.notes.every((event) => event.data.kind === 'summary')
                ? 'Reasoning summary'
                : 'Model reasoning'}
            </h3>
            <div
              className="activity-notes-text"
              ref={notesElement}
              onScroll={(event) => {
                const node = event.currentTarget;
                followNotes.current = node.scrollHeight - node.scrollTop - node.clientHeight < 24;
              }}
            >
              {activity.notes.map((event, index) => (
                <p key={event.uiKey ?? index}>{event.data.text}</p>
              ))}
            </div>
          </section>
        ) : (
          <p className="activity-empty-notes">
            {busy
              ? 'Model notes appear here when shared by the provider.'
              : 'No model notes were shared for this run.'}
          </p>
        )}
        {steps.length > 0 && (
          <ol className="activity-timeline" aria-label="Observed activity">
            {steps.map((event, index) => {
              const tool = event.type === 'tool_call';
              const result = tool ? activity.results.get(event.data.id) : undefined;
              const unresolved = tool && !result && busy && !activity.finish;
              const item = tool
                ? toolActivity(event.data)
                : {
                    label:
                      event.type === 'model_retry'
                        ? 'Retrying the model'
                        : `Model request ${event.data.iteration || ''}`.trim(),
                    detail: event.data.message || event.data.model || '',
                  };
              const status = tool
                ? result
                  ? result.is_error
                    ? 'Needs attention'
                    : 'Done'
                  : unresolved
                    ? activity.phase === 'reconnecting'
                      ? 'Connection lost'
                      : activity.phase === 'error'
                        ? 'Interrupted'
                        : activity.phase === 'approval'
                          ? 'Awaiting approval'
                          : 'Working'
                    : 'No result recorded'
                : '';
              const Icon = result
                ? result.is_error
                  ? CircleAlert
                  : Check
                : tool
                  ? unresolved && activity.moving
                    ? Terminal
                    : Pause
                  : Cpu;
              return (
                <li key={event.uiKey ?? index} className={result?.is_error ? 'has-error' : ''}>
                  <span className="activity-step-icon">
                    <Icon size={13} />
                  </span>
                  <span className="activity-step-copy">
                    <strong>{item.label}</strong>
                    {item.detail && <small title={item.detail}>{item.detail}</small>}
                  </span>
                  {status && <span className="activity-step-status">{status}</span>}
                </li>
              );
            })}
          </ol>
        )}
      </div>
    </details>
  );
}
