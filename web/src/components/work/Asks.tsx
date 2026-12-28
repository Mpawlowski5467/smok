import { useEffect, useState } from 'react';
import { api, type Data, type WorkbenchRun, type WorkbenchSnapshot } from '@/lib/api';
import { agentName, runName, runPage, runState, running, successful } from '@/lib/work';
import type { Attention } from '@/hooks/useAttention';
import { useStep, useWork } from '@/hooks/useProjectWork';
import { Button } from '../ui/button';
import type { WorkTarget } from './WorkPage';
import '../review.css';
import './work.css';

/** Codex or Claude Code wants to do something. It waits for the answer, wherever you are. */
export function OtherAppAsks({ run, approval }: { run: WorkbenchRun; approval: Data }) {
  const { refresh } = useWork();
  const step = useStep();
  const [ready, setReady] = useState(false);
  // The next request takes this place; a second click must not answer it.
  useEffect(() => {
    setReady(false);
    const timer = setTimeout(() => setReady(true), 400);
    return () => clearTimeout(timer);
  }, [approval.id]);
  const name = agentName(run.engine);
  const command = typeof approval.command === 'string' ? approval.command : '';
  const answer = (decision: string) =>
    void step.perform('Sending your answer', async () => {
      await api(`/connections/runs/${run.native_id}/approvals`, 'POST', {
        approval_id: approval.id,
        decision,
      });
      await refresh();
    });
  return (
    <section className="approval-card" aria-label={`${name} asks for permission`}>
      <div className="approval-request">
        <div className="approval-heading">
          <h2>{command ? `Let ${name} run this command?` : `Let ${name} do this?`}</h2>
          <span>{name}</span>
        </div>
        {approval.reason && <p>{approval.reason}</p>}
        <pre className="approval-command" tabIndex={0}>
          {command || JSON.stringify(approval.details || approval, null, 2)}
        </pre>
        {approval.cwd && (
          <p>
            In <code>{approval.cwd}</code>
          </p>
        )}
      </div>
      <div className="approval-actions">
        <Button disabled={!ready || !!step.pending} onClick={() => answer('accept')}>
          {command ? 'Run it' : 'Allow once'}
        </Button>
        <Button
          variant="outline"
          disabled={!ready || !!step.pending}
          onClick={() => answer('decline')}
        >
          Don’t allow
        </Button>
      </div>
      {step.issue && (
        <p role="alert" className="text-danger">
          {step.issue}
        </p>
      )}
    </section>
  );
}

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
