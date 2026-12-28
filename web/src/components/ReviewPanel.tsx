import { lazy, Suspense, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import {
  Check,
  Circle,
  CircleAlert,
  CircleX,
  GitBranch,
  GitCommitHorizontal,
  LoaderCircle,
  RefreshCw,
  RotateCcw,
  Undo2,
  X,
} from 'lucide-react';
import { Button } from './ui/button';
import { AcceptanceNotes } from './AcceptanceNotes';
import { ApprovalActions, PendingChange, type ApprovalReview, type Decide } from './Approval';
import { FileChanges } from './DiffView';
import { Names } from './Names';
import { RequiredChecks } from './RequiredChecks';
import { FileNames, UndoQuestion, type UndoTarget } from './UndoQuestion';
import { Goals, KeptChecks, type ProjectActions } from './work/ProjectChecks';
import { UndoPart } from './work/UndoPart';
import { useWork } from '@/hooks/useProjectWork';
import type { Verification } from '@/hooks/useVerification';
import { api, type SmokEvent, type VerificationReport } from '@/lib/api';
import { partialAcceptance } from '@/lib/diff';
import { overallCheck, type CheckState } from '@/lib/required-checks';
import { clock, plural } from '@/lib/work';
import './review.css';
import './work/work.css';

const GitSteps = lazy(() => import('./GitSteps').then((m) => ({ default: m.GitSteps })));

export type ReviewTab = 'changes' | 'checks' | 'context' | 'git';
export type Checkpoint = {
  id: number;
  undone?: boolean;
  abandoned?: boolean;
  changes?: string[];
  /** When it was made, in seconds. Older ones have no time. */
  at?: number;
  /** It was made by going back to this one. */
  restored_from?: number;
};

const tabs: [ReviewTab, string][] = [
  ['changes', 'Changes'],
  ['checks', 'Checks'],
  ['context', 'Context'],
  ['git', 'Git'],
];
type PanelState = CheckState | 'working' | 'loading';
const words: Record<PanelState, [string, string]> = {
  loading: ['Comparing with the files…', 'This takes a moment.'],
  working: ['Smok is working', 'The results appear here when it finishes.'],
  none: [
    'No checks set',
    'Use “Add a check” under the message to name a command that proves the work. Without one, a finished task stays unchecked.',
  ],
  passed: ['Checked', 'Every check passed on the files as they are now.'],
  failed: ['Not passed', 'At least one check failed or was not allowed to run.'],
  stale: [
    'Out of date',
    'The checks passed, then files or the environment changed. That result no longer counts.',
  ],
  missing: ['Not run', 'At least one check was never run, so the work is not checked.'],
  unknown: [
    'Not confirmed',
    'The files could not be compared with the ones that were checked, or background work is still running.',
  ],
};
function StateIcon({ state }: { state: PanelState }) {
  const Icon =
    state === 'passed'
      ? Check
      : state === 'failed'
        ? CircleX
        : state === 'working' || state === 'loading'
          ? LoaderCircle
          : state === 'none' || state === 'missing'
            ? Circle
            : CircleAlert;
  return <Icon size={16} className={'check-state state-' + state} aria-hidden="true" />;
}

/** Files written so far in the running turn, read from its own events. */
function writtenSoFar(events: SmokEvent[]) {
  let first = events.length;
  while (first && events[first - 1].type !== 'turn_started') first -= 1;
  const turn = events.slice(first).filter((event) => !event.data.worker);
  const done = new Set(
    turn
      .filter((event) => event.type === 'tool_result' && !event.data.is_error)
      .map((event) => event.data.id),
  );
  const answers = new Map(
    turn
      .filter((event) => event.type === 'permission_resolved')
      .map((event) => [event.data.id, event.data]),
  );
  return turn
    .filter(
      (event) =>
        event.type === 'diff' &&
        done.has(event.data.id) &&
        answers.get(event.data.id)?.approved !== false,
    )
    .map((event) => ({
      id: String(event.data.id),
      path: String(event.data.path),
      diff: String(event.data.diff),
      // The event holds the whole proposal, which is not what was written.
      partial: partialAcceptance(answers.get(event.data.id)?.source),
    }));
}

/**
 * The change that an undo would take back, if there is one left. The result can arrive
 * before the list that holds its checkpoint. Until both are here, this would be the change
 * before that one, so there is none.
 */
export function nextUndo(
  checkpoints: Checkpoint[],
  report?: Pick<VerificationReport, 'checkpoint' | 'checkpoints'>,
): UndoTarget | undefined {
  if (!report || (report.checkpoint && !checkpoints.some(({ id }) => id >= report.checkpoint!)))
    return;
  const change = [...checkpoints]
    .reverse()
    .find((item) => !item.undone && !item.abandoned && !!item.changes?.length);
  return (
    change && {
      change,
      place:
        report.checkpoint === change.id || report.checkpoints?.includes(change.id)
          ? 'latest'
          : report.checkpoint && change.id > report.checkpoint
            ? 'newer'
            : 'earlier',
    }
  );
}

function UndoChange({
  target,
  disabled,
  undo,
}: {
  target: UndoTarget;
  disabled: boolean;
  undo: () => Promise<void>;
}) {
  const [asking, setAsking] = useState<number>();
  const label = {
    latest: 'Undo latest changes',
    newer: 'Undo a newer change',
    earlier: 'Undo an earlier change',
  }[target.place];
  return asking === target.change.id ? (
    <UndoQuestion
      target={target}
      confirm={label}
      keep="Cancel"
      disabled={disabled}
      undo={undo}
      onClose={() => setAsking(undefined)}
    />
  ) : (
    <Button variant="outline" disabled={disabled} onClick={() => setAsking(target.change.id)}>
      <Undo2 size={15} aria-hidden="true" />
      {label}…
    </Button>
  );
}

/** What going back would change, read when it is asked and shown before it is done. */
function RestoreChange({
  session,
  id,
  disabled,
  restore,
  cancel,
}: {
  session: string;
  id: number;
  disabled: boolean;
  restore: () => Promise<void>;
  cancel: () => void;
}) {
  const [answer, setAnswer] = useState<{ changes?: string[]; error?: string }>();
  useEffect(() => {
    let open = true;
    api<{ changes: string[] }>(`/sessions/${session}/checkpoints/${id}`).then(
      (found) => open && setAnswer(found),
      (error) => open && setAnswer({ error: String(error).replace(/^Error: /, '') }),
    );
    return () => {
      open = false;
    };
  }, [session, id]);
  const paths = answer?.changes;
  return (
    <div className="undo-ask" role="group" aria-label={`Go back to checkpoint ${id}?`}>
      {answer?.error ? (
        <p role="alert" className="text-danger">
          {answer.error}
        </p>
      ) : !paths ? (
        <p role="status">Looking at what would change…</p>
      ) : paths.length ? (
        <>
          <p>
            {paths.length === 1
              ? 'This file goes back to how it was after checkpoint '
              : `These ${paths.length} files go back to how they were after checkpoint `}
            {id}:
          </p>
          <FileNames paths={paths} />
        </>
      ) : (
        <p>Nothing would change. Smok last left the files as they were after checkpoint {id}.</p>
      )}
      <div className="button-row">
        <Button size="sm" disabled={disabled || !paths?.length} onClick={() => void restore()}>
          Confirm restore checkpoint {id}
        </Button>
        <Button size="sm" variant="ghost" onClick={cancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function Checkpoints({
  session,
  items,
  asked,
  disabled,
  branchDisabled,
  restore,
  branch,
}: {
  session: string;
  items: Checkpoint[];
  /** Someone came here for this list, so open it. */
  asked: boolean;
  disabled: boolean;
  branchDisabled: boolean;
  restore: (id: number) => Promise<void>;
  branch: (id: number) => void;
}) {
  const [confirm, setConfirm] = useState<number>();
  const fold = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    if (!asked || !fold.current) return;
    fold.current.open = true;
    fold.current.scrollIntoView({ block: 'start' });
    fold.current.querySelector('summary')?.focus();
  }, [asked]);
  if (!items.length) return null;
  return (
    <details className="review-fold" ref={fold}>
      <summary>Go back to a checkpoint ({items.length})</summary>
      <p className="muted">
        Restoring changes the files in your project. It makes a new checkpoint, so you can undo it.
        Continuing in a copy leaves your project alone.
      </p>
      <ul className="checkpoint-list">
        {[...items].reverse().map((item) => (
          <li key={item.id}>
            <div className="checkpoint-about">
              <strong>Checkpoint {item.id}</strong>
              <span className="muted">
                {[
                  item.at && clock(item.at),
                  item.restored_from && `Went back to checkpoint ${item.restored_from}`,
                  item.undone && 'Undone',
                  item.abandoned ? 'Interrupted' : !item.changes?.length && 'No changes',
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            </div>
            {!!item.changes?.length && (
              <div className="checkpoint-files" title={item.changes.join('\n')}>
                <Names names={item.changes} />
              </div>
            )}
            {confirm === item.id ? (
              <RestoreChange
                session={session}
                id={item.id}
                disabled={disabled}
                cancel={() => setConfirm(undefined)}
                restore={async () => {
                  setConfirm(undefined);
                  await restore(item.id);
                }}
              />
            ) : (
              <div className="button-row">
                <Button
                  size="sm"
                  variant="outline"
                  disabled={disabled || item.abandoned}
                  onClick={() => setConfirm(item.id)}
                >
                  <RotateCcw size={14} aria-hidden="true" />
                  Restore
                </Button>
                <Button
                  size="sm"
                  variant="ghost"
                  disabled={branchDisabled || item.abandoned}
                  onClick={() => branch(item.id)}
                >
                  <GitBranch size={14} aria-hidden="true" />
                  In a copy
                </Button>
              </div>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

function Workers({ workers }: { workers: NonNullable<VerificationReport['workers']> }) {
  return (
    <section>
      <h3>Copies made by helpers</h3>
      <p className="muted">
        Helpers change their own copies. Nothing here reaches your project until you accept it.
      </p>
      {workers.map((worker) => (
        <details key={worker.id} className="review-fold">
          <summary>
            <code>{worker.workspace}</code> · {worker.changed_files?.length || 0} files
          </summary>
          <p className="muted">
            {worker.complete
              ? 'Every file in the copy was compared, including changes made by commands.'
              : 'Only edits made with file tools are listed. Changes made by commands may be missing.'}
            {worker.diff_truncated ? ' The preview is cut short.' : ''}
          </p>
          <FileChanges diff={worker.diff || ''} paths={worker.changed_files || []} />
        </details>
      ))}
    </section>
  );
}

function RecordedCommands({ checks }: { checks: VerificationReport['checks'] }) {
  return (
    <section>
      <h3>Commands that were run ({checks.length})</h3>
      <p className="muted">
        A command that succeeded shows only that. It does not say how much it tests.
      </p>
      {checks.map((check, index) => (
        <details className="review-fold verification-check" key={index}>
          <summary>
            <span className={check.ok ? 'state-passed' : 'text-danger'}>
              {check.ok ? 'Succeeded' : 'Failed'}
            </span>{' '}
            <code>{check.command}</code>
          </summary>
          {check.workspace && (
            <p className="muted">
              {check.source || 'Command'} · <code>{check.workspace}</code>
            </p>
          )}
          {check.attribution && <p className="muted">{check.attribution}</p>}
          <pre>{check.output || 'No output recorded.'}</pre>
        </details>
      ))}
    </section>
  );
}

export function ReviewPanel({
  id,
  title: task,
  busy,
  started,
  editable,
  workspace,
  connected,
  events,
  verification,
  checkpoints,
  checkpointsAsked,
  approval,
  decide,
  tab,
  onTab,
  onClose,
  undo,
  restore,
  branch,
  runChecks,
  project,
  context,
}: {
  id: string;
  /** What the task is called. */
  title: string;
  busy: boolean;
  /** Something was asked in this task. */
  started: boolean;
  editable: boolean;
  /** The project folder this chat works in. */
  workspace?: string;
  connected: boolean;
  events: SmokEvent[];
  verification: Verification;
  checkpoints: Checkpoint[];
  checkpointsAsked: boolean;
  approval: ApprovalReview;
  decide: Decide;
  tab: ReviewTab;
  onTab: (tab: ReviewTab) => void;
  onClose: () => void;
  undo: () => Promise<void>;
  restore: (checkpoint: number) => Promise<void>;
  branch: (checkpoint: number) => void;
  /** Ask the model to run these commands again. */
  runChecks: (commands: string[]) => void;
  /** For what runs from here: a partial undo, and the checks that belong to the project. */
  project: ProjectActions;
  context: ReactNode;
}) {
  const panel = useRef<HTMLElement>(null);
  const covering = () =>
    !!panel.current &&
    (getComputedStyle(panel.current).position === 'fixed' ||
      matchMedia('(max-width: 680px)').matches);
  // On a small window the panel takes the place of the conversation, so the keyboard moves into it.
  useEffect(() => {
    if (covering()) panel.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.focus();
  }, []);
  const { report, error, loading, refresh } = verification;
  const { snapshot, issue: projectIssue } = useWork();
  const written = useMemo(() => (busy ? writtenSoFar(events) : []), [busy, events]);
  const required = report?.required_checks;
  // Without a report nothing is known, which is not the same as having no checks.
  const state: PanelState = busy
    ? 'working'
    : report
      ? overallCheck(required)
      : error
        ? 'unknown'
        : 'loading';
  const pendingChange = !!approval.item?.diff;
  const files = report?.changed_files || [];
  // One that only reads works in the project itself, so it has no copy to look at.
  const copies = (report?.workers || []).filter((worker) => worker.workspace !== workspace);
  const undone = report?.action === 'undo';
  const undoTarget = nextUndo(checkpoints, report);
  const undoChange = undoTarget && report && !pendingChange && (
    <UndoChange target={undoTarget} disabled={!editable || loading || report.busy} undo={undo} />
  );
  const problem = error && (
    <p role="alert" className="text-danger">
      {error}
    </p>
  );
  const changes = (
    <>
      <PendingChange review={approval} disabled={!connected} />
      {busy ? (
        <>
          {written.map((change) => (
            <section key={change.id}>
              {change.partial ? (
                <>
                  <div className="pending-heading">
                    <code>{change.path}</code>
                    <span>Written</span>
                  </div>
                  <p className="muted">
                    {change.partial} edits were accepted. The file’s final changes appear here when
                    Smok finishes.
                  </p>
                </>
              ) : (
                <FileChanges diff={change.diff} paths={[change.path]} note="Written" />
              )}
            </section>
          ))}
          {!written.length && !pendingChange && (
            <p className="review-empty">
              <strong>No changes so far</strong>
              Smok is still working. Each edit appears here.
            </p>
          )}
        </>
      ) : (
        <>
          {problem}
          {report && !files.length && !pendingChange && (
            <section>
              <p className="review-empty">
                <strong>
                  {started ? 'Nothing changed since your last message' : 'No changes yet'}
                </strong>
                Every file Smok edits appears here, with what was added and removed.
              </p>
              {undoChange}
            </section>
          )}
          {report && files.length > 0 && (
            <section>
              <h3>
                {undone
                  ? 'Changes undone'
                  : `${files.length === 1 ? '1 file' : `${files.length} files`} changed ${
                      report.action === 'restore'
                        ? 'by going back to a checkpoint'
                        : 'since your last message'
                    }`}
              </h3>
              {undone ? (
                <>
                  <p className="muted">
                    {files.length === 1
                      ? 'This file is back to how it was before.'
                      : 'These files are back to how they were before.'}
                  </p>
                  <ul className="undone-files">
                    {files.map((path) => (
                      <li key={path}>
                        <code>{path}</code>
                      </li>
                    ))}
                  </ul>
                </>
              ) : (
                <FileChanges diff={report.diff} paths={files} />
              )}
              <div className="button-row">
                {!undone && (
                  <Button variant="outline" onClick={() => onTab('git')}>
                    <GitCommitHorizontal size={15} aria-hidden="true" />
                    Commit…
                  </Button>
                )}
                {undoChange}
              </div>
            </section>
          )}
          {copies.length > 0 && <Workers workers={copies} />}
        </>
      )}
      <Checkpoints
        session={id}
        items={checkpoints}
        asked={checkpointsAsked}
        disabled={!editable || busy}
        branchDisabled={!editable}
        restore={restore}
        branch={branch}
      />
      <UndoPart checkpoints={checkpoints} actions={project} />
    </>
  );
  const [title, explanation] = words[state];
  const checks = (
    <>
      <section className="check-overall">
        <div className="check-title" role="status">
          <StateIcon state={state} />
          <strong>{title}</strong>
        </div>
        <p className="muted">{explanation}</p>
        {!busy && !!required?.length && <RequiredChecks checks={required} />}
        {!busy && (
          <div className="button-row">
            {!!required?.length && state !== 'passed' && (
              <Button
                disabled={!editable || loading}
                onClick={() => runChecks(required.map((check) => check.command))}
              >
                <RotateCcw size={15} aria-hidden="true" />
                Ask Smok to run {required.length === 1 ? 'it' : 'them'} again
              </Button>
            )}
            <Button variant="outline" disabled={loading} onClick={() => void refresh()}>
              <RefreshCw size={15} aria-hidden="true" />
              Compare with the files now
            </Button>
          </div>
        )}
      </section>
      {!busy && problem}
      {!busy && report && (
        <>
          {report.checks.length > 0 && (
            <>
              <p role="status">
                {report.current_file_checks
                  ? `${plural(report.current_file_checks, 'command')} succeeded on the files as they are now. Look at what ${report.current_file_checks === 1 ? 'it tests' : 'they test'} before you rely on ${report.current_file_checks === 1 ? 'it' : 'them'}.`
                  : 'No command has succeeded on the files as they are now.'}
              </p>
              <RecordedCommands checks={report.checks} />
            </>
          )}
          <p className="muted">{report.detail}</p>
        </>
      )}
      {projectIssue && (
        <p role="alert" className="text-danger">
          {projectIssue}
        </p>
      )}
      {snapshot && (
        <>
          <KeptChecks snapshot={snapshot} actions={project} />
          <Goals snapshot={snapshot} report={busy ? undefined : report} actions={project} />
        </>
      )}
      <AcceptanceNotes id={id} />
    </>
  );
  const move = (step: number) => {
    const at = tabs.findIndex(([name]) => name === tab);
    const [next] = tabs[(at + step + tabs.length) % tabs.length];
    onTab(next);
    panel.current?.querySelector<HTMLElement>(`#review-tab-${next}`)?.focus();
  };
  return (
    <aside
      ref={panel}
      className="review-panel"
      aria-label="Review"
      onKeyDown={(event) => {
        if (event.key !== 'Escape' || event.defaultPrevented || !covering()) return;
        event.preventDefault();
        onClose();
      }}
    >
      <header>
        <div role="tablist" aria-label="Review">
          {tabs.map(([name, label]) => (
            <button
              key={name}
              type="button"
              role="tab"
              id={'review-tab-' + name}
              aria-controls="review-body"
              aria-selected={tab === name}
              tabIndex={tab === name ? 0 : -1}
              onClick={() => onTab(name)}
              onKeyDown={(event) => {
                if (event.key === 'ArrowRight') move(1);
                else if (event.key === 'ArrowLeft') move(-1);
                else return;
                event.preventDefault();
              }}
            >
              {label}
              {name === 'changes' && pendingChange && (
                <span className="review-waiting" role="img" aria-label="waiting for you" />
              )}
              {name === 'checks' && !['none', 'working', 'loading'].includes(state) && (
                <>
                  <StateIcon state={state} />
                  <span className="screen-reader">{title}</span>
                </>
              )}
            </button>
          ))}
        </div>
        <Button variant="ghost" size="icon" aria-label="Close review" onClick={onClose}>
          <X size={17} />
        </Button>
      </header>
      <div
        role="tabpanel"
        id="review-body"
        className={'review-body review-' + tab}
        aria-labelledby={'review-tab-' + tab}
        aria-busy={loading}
        // Each tab starts at its own top.
        key={tab}
      >
        {tab === 'changes' ? (
          changes
        ) : tab === 'checks' ? (
          checks
        ) : tab === 'context' ? (
          context
        ) : (
          <Suspense fallback={null}>
            <GitSteps
              id={id}
              title={task}
              busy={busy}
              editable={editable}
              events={events}
              report={report}
              onChanged={() => void refresh()}
            />
          </Suspense>
        )}
      </div>
      {pendingChange && tab === 'changes' && (
        // Only where the panel covers the card that has the same buttons.
        <div className="review-decide">
          <ApprovalActions review={approval} decide={decide} disabled={!connected} />
        </div>
      )}
    </aside>
  );
}
