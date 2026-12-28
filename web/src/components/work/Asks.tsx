import { useState } from 'react';
import type { WorkbenchRun, WorkbenchSnapshot } from '@/lib/api';
import { runName, runPage, runState, running, successful } from '@/lib/work';
import type { Attention } from '@/hooks/useAttention';
import { useStep, useWork } from '@/hooks/useProjectWork';
import { Button } from '../ui/button';
import type { WorkTarget } from './WorkPage';
import '../review.css';
import './work.css';

/** The question Smok wrote down for the person in this chat, if it still needs an answer. */
export const openQuestion = (
  snapshot: WorkbenchSnapshot | undefined,
  chat: string,
  put: ReadonlySet<string>,
) =>
  snapshot?.decisions.find(
    (item) =>
      !item.resolution &&
      item.source === 'model' &&
      !put.has(item.id) &&
      snapshot.tasks.find((task) => task.id === item.task_id)?.session_id === chat,
  );

export function QuestionCard({
  question,
  onLater,
}: {
  question: WorkbenchSnapshot['decisions'][number];
  onLater: () => void;
}) {
  const { change } = useWork();
  const step = useStep();
  return (
    <section className="approval-card" aria-label="Smok has a question">
      <div className="approval-request">
        <div className="approval-heading">
          <h2>{question.title}</h2>
        </div>
        <p>{question.reason || 'Smok needs you to decide this.'}</p>
      </div>
      <div className="approval-actions">
        {question.options.map((option) => (
          <Button
            key={option}
            variant="outline"
            disabled={!!step.pending}
            onClick={() =>
              void step.perform('Saving', () =>
                change('resolve_decision', { id: question.id, resolution: option }),
              )
            }
          >
            {option}
          </Button>
        ))}
        <Button variant="ghost" disabled={!!step.pending} onClick={onLater}>
          Not now
        </Button>
      </div>
      <p className="muted">Smok sees your answer with your next message.</p>
      {step.issue && (
        <p role="alert" className="text-danger">
          {step.issue}
        </p>
      )}
    </section>
  );
}

/** Something of this chat that runs, or has just finished, on a page that isn't open. */
export function RunNotice({
  run,
  name,
  onOpen,
  onHide,
}: {
  run: WorkbenchRun;
  /** What it was for, if that says more than what kind it is. */
  name?: string;
  onOpen: (target: WorkTarget) => void;
  onHide: () => void;
}) {
  const active = running(run);
  return (
    <div className="run-notice" role="status">
      <span>
        <strong>{name || runName(run)}</strong> {runState(run.status)}
        {active ? '…' : successful(run.status) || run.status === 'measured' ? '' : '. Have a look.'}
      </span>
      <Button
        size="sm"
        variant="outline"
        onClick={() => onOpen({ page: runPage(run), id: run.id })}
      >
        {active ? 'Watch it' : 'See the result'}
      </Button>
      {!active && (
        <Button size="sm" variant="ghost" onClick={onHide}>
          Dismiss
        </Button>
      )}
    </div>
  );
}

/** Asked once the person has missed something, so that they know what it is for. */
export function AwayOffer({ attention }: { attention: Attention }) {
  const [issue, setIssue] = useState('');
  const choose = (on: boolean) => {
    setIssue('');
    attention.choose(on).catch((error) => setIssue(String(error).replace(/^Error: /, '')));
  };
  return (
    <div className="run-notice" role="status">
      <span>
        Smok needed your answer while you were away. Do you want a notification next time?
        {issue && ' ' + issue}
      </span>
      <Button size="sm" variant="outline" onClick={() => choose(true)}>
        Notify me
      </Button>
      <Button size="sm" variant="ghost" onClick={() => choose(false)}>
        No, thanks
      </Button>
    </div>
  );
}
