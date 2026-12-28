import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Check,
  ChevronRight,
  Circle,
  CircleAlert,
  Clock,
  Cpu,
  LoaderCircle,
  Minus,
  Pause,
  Square,
} from 'lucide-react';
import type { Data, SmokEvent } from '../lib/api';
import { turnActivity } from '../lib/activity';
import { activityKey } from '../lib/polling';
import { stepWords } from '../lib/steps';
import './activity-panel.css';

function duration(seconds: number) {
  const whole = Math.max(0, Math.floor(seconds));
  return whole < 60 ? `${whole} s` : `${Math.floor(whole / 60)} min ${whole % 60} s`;
}

/** One quiet line: what happens now, or how long it took. The model's notes open under it. */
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
  const steps = activity.turn.filter((event) =>
    ['model_started', 'tool_call', 'model_retry'].includes(event.type),
  );
  return (
    <>
      <details
        className={'run-activity' + (activity.moving ? ' is-active' : '')}
        aria-label="Run activity"
        data-phase={activity.phase}
        open={open}
        onToggle={(event) => setOpen(event.currentTarget.open)}
      >
        <summary>
          {activity.moving || activity.phase === 'reconnecting' ? (
            <LoaderCircle size={18} className="activity-spinner" aria-hidden="true" />
          ) : activity.phase === 'approval' ? (
            <span className="state-icon mark-you" aria-hidden="true" />
          ) : activity.phase === 'complete' ? (
            <Check size={18} aria-hidden="true" />
          ) : activity.phase === 'error' ? (
            <CircleAlert size={18} aria-hidden="true" />
          ) : (
            <Square size={14} aria-hidden="true" />
          )}
          <span className="activity-copy">
            <span className="activity-title" role="status" aria-live="polite">
              {activity.label}
            </span>
            {activity.detail && (
              <span className="activity-detail" title={activity.detail}>
                {activity.detail}
              </span>
            )}
          </span>
          {elapsed !== undefined && (
            <span className="activity-time" aria-label="Elapsed time">
              · {duration(elapsed)}
            </span>
          )}
          <ChevronRight size={16} className="activity-chevron" aria-hidden="true" />
        </summary>
        <div className="activity-body">
          {activity.notes.length > 0 ? (
            <section className="activity-notes" aria-label="What the model was thinking">
              <h3>
                {activity.notes.every((event) => event.data.kind === 'summary')
                  ? 'What the model was thinking, in short'
                  : 'What the model was thinking'}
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
                ? 'What the model is thinking appears here, if it shares that.'
                : 'The model did not share what it was thinking.'}
            </p>
          )}
          {steps.length > 0 && (
            <ol className="activity-timeline" aria-label="Every step">
              {steps.map((event, index) => {
                const tool = event.type === 'tool_call';
                const result = tool ? activity.results.get(event.data.id) : undefined;
                const denied = tool && activity.denied.has(event.data.id);
                const unanswered = tool && activity.unanswered.has(event.data.id);
                const failed = !!result?.is_error && !denied && !unanswered;
                const unresolved = tool && !result && busy && !activity.finish;
                const item = tool
                  ? stepWords(
                      event.data,
                      result && !result.is_error ? 'done' : unresolved ? 'now' : 'plan',
                    )
                  : {
                      verb:
                        event.type === 'model_retry' ? 'Asked the model again' : 'Asked the model',
                      detail: event.data.message || event.data.model || '',
                    };
                const status = tool
                  ? result
                    ? denied
                      ? 'Not allowed'
                      : unanswered
                        ? activity.unasked.has(event.data.id)
                          ? 'Not asked'
                          : 'No answer in time'
                        : failed
                          ? 'Failed'
                          : 'Done'
                    : unresolved
                      ? activity.phase === 'reconnecting'
                        ? 'Connection lost'
                        : activity.phase === 'error'
                          ? 'Interrupted'
                          : activity.phase === 'approval'
                            ? 'Waiting for you'
                            : 'Working'
                      : 'No result'
                  : '';
                const Icon = result
                  ? failed
                    ? CircleAlert
                    : denied
                      ? Minus
                      : unanswered
                        ? Clock
                        : Check
                  : tool
                    ? unresolved && activity.moving
                      ? Circle
                      : Pause
                    : Cpu;
                return (
                  <li key={event.uiKey ?? index} className={failed ? 'has-error' : ''}>
                    <span className="activity-step-icon">
                      <Icon size={16} aria-hidden="true" />
                    </span>
                    <span className="activity-step-copy">
                      <strong>{item.verb}</strong>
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
      {silent >= 90 && (
        <p className="activity-silent" role="status">
          Nothing new for over {silent < 120 ? 'a minute' : `${Math.floor(silent / 60)} minutes`}.
          It may still be working; you can wait or stop it.
        </p>
      )}
    </>
  );
}
