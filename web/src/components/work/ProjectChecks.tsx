import { useMemo, useState } from 'react';
import { Check, Circle, CircleAlert, CircleX, LoaderCircle, RotateCcw } from 'lucide-react';
import type { VerificationReport, WorkbenchSnapshot } from '@/lib/api';
import { parseDiff } from '@/lib/diff';
import { experimentChecks, isExperiment, lines, running, type CheckEvidence } from '@/lib/work';
import { useDraft, useStep, useWork, type Step } from '@/hooks/useProjectWork';
import { FileChanges } from '../DiffView';
import { Button } from '../ui/button';

type Promise_ = WorkbenchSnapshot['promises'][number];
type Outcome = WorkbenchSnapshot['outcomes'][number];

/** What the Review panel needs to run a kept check and to open what was found. */
export type ProjectActions = {
  sessionId: string;
  /** Why nothing can be run now, or empty. */
  blocked: string;
  launch: (kind: string, data: Record<string, unknown>) => Promise<unknown>;
  openExperiment: (id: string) => void;
};

function Status({ step }: { step: Step }) {
  return (
    <>
      {step.issue && (
        <p role="alert" className="text-danger">
          {step.issue}
        </p>
      )}
      <p role="status" className="work-step">
        {step.pending ? step.pending + '…' : step.notice}
      </p>
    </>
  );
}

const marks = {
  passed: Check,
  failed: CircleX,
  stale: CircleAlert,
  missing: Circle,
  working: LoaderCircle,
};
function Mark({ state, children }: { state: keyof typeof marks; children: string }) {
  const Icon = marks[state];
  return (
    <span className="kept-state">
      <Icon size={16} className={'check-state state-' + state} aria-hidden="true" />
      {children}
    </span>
  );
}

function promiseState(item: Promise_, active: boolean): [keyof typeof marks, string] {
  if (active) return ['working', 'Running'];
  if (!item.approved) return ['missing', 'Turned off'];
  if (!item.receipt) return ['missing', 'Not run yet'];
  if (item.receipt.result?.ok === false) return ['failed', 'Failed'];
  if (item.stale) return ['stale', 'Out of date'];
  return item.receipt.status === 'passed' ? ['passed', 'Passed'] : ['stale', 'Not confirmed'];
}

function Kept({
  item,
  active,
  actions,
}: {
  item: Promise_;
  active: boolean;
  actions: ProjectActions;
}) {
  const { change } = useWork();
  const step = useStep();
  const [removing, setRemoving] = useState(false);
  const [state, text] = promiseState(item, active);
  const output = item.receipt?.result?.output;
  return (
    <li className="kept-check">
      <div className="kept-heading">
        <strong>{item.title}</strong>
        <Mark state={state}>{text}</Mark>
      </div>
      <code>{item.check}</code>
      {item.receipt && (
        <details className="review-fold">
          <summary>What it printed</summary>
          <pre>{output || 'Nothing.'}</pre>
        </details>
      )}
      <div className="button-row">
        {item.approved ? (
          <Button
            size="sm"
            variant="outline"
            disabled={!!actions.blocked || active || !!step.pending}
            title={actions.blocked || undefined}
            aria-label={`Run ${item.title} ${item.receipt ? 'again' : 'now'}`}
            onClick={() =>
              void step.perform('Starting', () =>
                actions.launch('promise', {
                  promise_id: item.id,
                  command: item.check,
                  // The longest the server allows. Without it, a check gets 30 seconds.
                  timeout_seconds: 120,
                }),
              )
            }
          >
            <RotateCcw size={14} aria-hidden="true" />
            {item.receipt ? 'Run it again' : 'Run it'}
          </Button>
        ) : (
          <Button
            size="sm"
            variant="outline"
            disabled={!!step.pending}
            aria-label={`Turn on ${item.title}`}
            onClick={() =>
              void step.perform('Saving', () =>
                change('update_promise', { id: item.id, approved: true }),
              )
            }
          >
            Turn it on
          </Button>
        )}
        {removing ? (
          <>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setRemoving(false);
                void step.perform('Removing', () =>
                  change('delete_item', { collection: 'promises', id: item.id }),
                );
              }}
            >
              Remove it
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setRemoving(false)}>
              Keep it
            </Button>
          </>
        ) : (
          <Button
            size="sm"
            variant="ghost"
            disabled={!!step.pending}
            aria-label={`Remove ${item.title}`}
            onClick={() => setRemoving(true)}
          >
            Remove…
          </Button>
        )}
      </div>
      <Status step={step} />
    </li>
  );
}

const newCheck = { title: '', check: '' };
/** Checks that belong to the project and stay after the task that needed them. */
export function KeptChecks({
  snapshot,
  actions,
}: {
  snapshot: WorkbenchSnapshot;
  actions: ProjectActions;
}) {
  const { change } = useWork();
  const step = useStep();
  const [draft, set, clear] = useDraft('kept-check', newCheck);
  const active = snapshot.runs.filter(running).map((run) => run.promise_id);
  const { promises } = snapshot;
  return (
    <section aria-label="Checks this project keeps">
      <h3>Checks this project keeps</h3>
      <p className="muted">
        Something that has to stay true, and the command that shows it. Run one whenever you want to
        know.
      </p>
      {promises.length > 0 && (
        <ul className="kept-checks">
          {promises.map((item) => (
            <Kept key={item.id} item={item} active={active.includes(item.id)} actions={actions} />
          ))}
        </ul>
      )}
      {promises.length > 0 && actions.blocked && <p className="muted">{actions.blocked}</p>}
      <details className="review-fold" open={!!(draft.title || draft.check) || undefined}>
        <summary>Add a check</summary>
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            // The person who types the command here has seen it, which is the approval.
            const saved = await step.perform('Saving', () =>
              change('add_promise', {
                title: draft.title.trim(),
                check: draft.check.trim(),
                approved: true,
              }),
            );
            if (saved) clear(newCheck);
          }}
        >
          <fieldset disabled={!!step.pending}>
            <label>
              What has to stay true?
              <input
                aria-label="What has to stay true?"
                value={draft.title}
                onChange={(event) => set({ title: event.target.value })}
                placeholder="The cart survives a restart"
              />
            </label>
            <label>
              Which command shows it?
              <input
                aria-label="Which command shows it?"
                value={draft.check}
                spellCheck={false}
                autoComplete="off"
                onChange={(event) => set({ check: event.target.value })}
                placeholder="python -m pytest tests/test_sessions.py"
              />
            </label>
            <div className="button-row">
              <Button variant="outline" disabled={!draft.title.trim() || !draft.check.trim()}>
                Keep this check
              </Button>
            </div>
          </fieldset>
        </form>
      </details>
      <Status step={step} />
    </section>
  );
}

function evidenceState(evidence: CheckEvidence[]): [keyof typeof marks, string] {
  if (!evidence.length) return ['missing', 'Not run'];
  if (!evidence.every((check) => check.ok)) return ['failed', 'Failed'];
  if (evidence.some((check) => check.stale)) return ['stale', 'Out of date'];
  return ['passed', 'Passed'];
}

function Goal({
  item,
  evidence,
  report,
  task,
  actions,
}: {
  item: Outcome;
  evidence: CheckEvidence[];
  report?: VerificationReport;
  task?: string;
  actions: ProjectActions;
}) {
  const { change } = useWork();
  const step = useStep();
  const [removing, setRemoving] = useState(false);
  const diff = useMemo(() => {
    const files = parseDiff(report?.diff || '');
    return item.paths.filter((path) => files.some((file) => file.path === path));
  }, [report, item.paths]);
  const proposed = item.attribution === 'model_proposed' || item.source === 'model';
  return (
    <li className="kept-check">
      <div className="kept-heading">
        <strong>{item.title}</strong>
        {proposed && <span className="muted">Suggested by Smok</span>}
      </div>
      <p className="muted">{task ? `For “${task}”` : 'For this task'}</p>
      {item.checks.map((command) => {
        const found = evidence.filter(
          (check) => check.command === command && (!item.task_id || check.taskId === item.task_id),
        );
        const [state, text] = evidenceState(found);
        return (
          <details className="review-fold" key={command}>
            <summary>
              <Mark state={state}>{text}</Mark> <code>{command}</code>
            </summary>
            {found.map((check, index) => (
              <div key={index}>
                <pre>{check.output || 'It printed nothing.'}</pre>
                {check.run && isExperiment(check.run) && (
                  <Button
                    size="sm"
                    variant="ghost"
                    onClick={() => actions.openExperiment(check.run!.id)}
                  >
                    Open the experiment
                  </Button>
                )}
              </div>
            ))}
            {!found.length && <p className="muted">It has not been run for this yet.</p>}
          </details>
        );
      })}
      {diff.length > 0 && (
        <details className="review-fold">
          <summary>
            Changes in {diff.length === 1 ? 'its file' : `its ${diff.length} files`}
          </summary>
          <FileChanges diff={report!.diff} paths={[]} only={diff} />
        </details>
      )}
      {!diff.length && item.paths.length > 0 && (
        <p className="muted">
          Not changed since your last message: {item.paths.map((path) => path).join(', ')}
        </p>
      )}
      <div className="button-row">
        {removing ? (
          <>
            <Button
              size="sm"
              variant="outline"
              onClick={() => {
                setRemoving(false);
                void step.perform('Removing', () =>
                  change('delete_item', { collection: 'outcomes', id: item.id }),
                );
              }}
            >
              Remove it
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setRemoving(false)}>
              Keep it
            </Button>
          </>
        ) : (
          <Button
            size="sm"
            variant="ghost"
            disabled={!!step.pending}
            aria-label={`Remove ${item.title}`}
            onClick={() => setRemoving(true)}
          >
            Remove…
          </Button>
        )}
      </div>
      <Status step={step} />
    </li>
  );
}

const newGoal = { title: '', paths: '', checks: '', task: '' };
/** What someone will notice when the work is right, with the files and commands behind it. */
export function Goals({
  snapshot,
  report,
  actions,
}: {
  snapshot: WorkbenchSnapshot;
  report?: VerificationReport;
  actions: ProjectActions;
}) {
  const { change } = useWork();
  const step = useStep();
  const [draft, set, clear] = useDraft('goal', newGoal);
  const evidence = useMemo<CheckEvidence[]>(
    () => [
      ...(report?.checks || []).map((check) => ({
        command: check.command,
        ok: check.ok,
        output: check.output,
        stale: check.matches_current_files === false,
        taskId: report?.task_id,
      })),
      ...snapshot.runs
        .filter((run) => run.session_id === actions.sessionId)
        .flatMap(experimentChecks),
    ],
    [report, snapshot.runs, actions.sessionId],
  );
  return (
    <section aria-label="What this work should do">
      <h3>What this work should do</h3>
      <p className="muted">
        Describe what someone will notice, and Smok shows the files and check results that belong to
        it.
      </p>
      {snapshot.outcomes.length > 0 && (
        <ul className="kept-checks">
          {snapshot.outcomes.map((item) => (
            <Goal
              key={item.id}
              item={item}
              evidence={evidence}
              report={report}
              task={snapshot.tasks.find((task) => task.id === item.task_id)?.title}
              actions={actions}
            />
          ))}
        </ul>
      )}
      <details className="review-fold" open={!!draft.title || undefined}>
        <summary>Describe something it should do</summary>
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            const saved = await step.perform('Saving', () =>
              change('add_outcome', {
                title: draft.title.trim(),
                paths: lines(draft.paths),
                checks: lines(draft.checks),
                ...(draft.task ? { task_id: draft.task } : {}),
              }),
            );
            if (saved) clear(newGoal);
          }}
        >
          <fieldset disabled={!!step.pending}>
            <label>
              What should it do?
              <input
                aria-label="What should it do?"
                value={draft.title}
                onChange={(event) => set({ title: event.target.value })}
                placeholder="The cart is still full after a restart"
              />
            </label>
            <label>
              Files that belong to it, one per line
              <textarea
                aria-label="Files that belong to it, one per line"
                rows={2}
                value={draft.paths}
                spellCheck={false}
                onChange={(event) => set({ paths: event.target.value })}
              />
            </label>
            <label>
              Commands that check it, one per line
              <textarea
                aria-label="Commands that check it, one per line"
                rows={2}
                value={draft.checks}
                spellCheck={false}
                onChange={(event) => set({ checks: event.target.value })}
              />
            </label>
            <label>
              The task it belongs to
              <select
                aria-label="The task it belongs to"
                value={draft.task}
                onChange={(event) => set({ task: event.target.value })}
              >
                <option value="">Anything in this task</option>
                {[...snapshot.tasks].reverse().map((task) => (
                  <option key={task.id} value={task.id}>
                    {task.title.slice(0, 120)}
                  </option>
                ))}
              </select>
            </label>
            <div className="button-row">
              <Button variant="outline" disabled={!draft.title.trim()}>
                Add it
              </Button>
            </div>
          </fieldset>
        </form>
      </details>
      <Status step={step} />
    </section>
  );
}
