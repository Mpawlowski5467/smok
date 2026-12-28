import { useLayoutEffect, useState } from 'react';
import { ListChecks, RotateCcw, TriangleAlert, Undo2 } from 'lucide-react';
import { Button } from './ui/button';
import { TaskStateIcon } from './TaskStateIcon';
import type { RequiredCheck, VerificationReport } from '@/lib/api';
import type { TaskState } from '@/lib/task-state';
import { plural } from '@/lib/work';
import { Names } from './Names';
import { UndoQuestion, type UndoTarget } from './UndoQuestion';
import './result-card.css';

const titles: Partial<Record<TaskState, string>> = {
  checked: 'Done and checked',
  unchecked: 'Done, not checked',
  stale: 'Done, but the check is out of date',
  failed: 'The check did not pass',
  declined: 'You turned the change down',
  undone: 'Undone',
  stopped: 'Stopped before it was done',
  interrupted: 'Not finished',
  error: 'Ended with an error',
};

/** Why the checks don't count. One the model never ran did not fail, so it isn't called that. */
export const notPassed = (checks: Pick<RequiredCheck, 'status'>[]) => {
  const has = (...statuses: RequiredCheck['status'][]) =>
    checks.some(({ status }) => statuses.includes(status));
  if (has('failed', 'denied')) return 'At least one check failed or was not allowed to run.';
  if (has('unanswered')) return 'Nobody answered in time, so at least one check did not run.';
  if (has('missing'))
    return `${checks.length === 1 ? 'The check' : 'At least one check'} was never run, so nothing shows yet that it works.`;
  if (has('stale')) return 'A file changed after the check ran, so its result does not count.';
  return 'The checks could not be confirmed on the files as they are now.';
};

/** Commands that say something about the work when they succeed. Listing files does not. */
const testing =
  /\b(tests?|unittest|pytest|tox|nox|jest|vitest|mocha|playwright|rspec|checks?|lint|eslint|ruff|mypy|tsc|clippy|build|compileall|verify)\b/i;

/** A test the model ran by itself, which succeeded on the files as they still are. */
export const ownTest = (checks: VerificationReport['checks']) =>
  [...checks]
    .reverse()
    .find(
      (check) =>
        check.ok &&
        check.matches_current_files &&
        check.source === 'shell' &&
        testing.test(check.command),
    )?.command;

/** Where such a test comes from: a check someone set before is not the model's own choice. */
export const testOrigin = (
  command: string,
  standing: VerificationReport['standing'] = [],
  kept: string[] = [],
) =>
  standing.some((earlier) => earlier.required_checks?.some((check) => check.command === command))
    ? 'You set it as a check earlier in this task.'
    : kept.includes(command)
      ? 'It is one of the checks this project keeps.'
      : 'Smok chose that test itself, so look at what it covers, or make it your check.';

/** What came of the task, and the next thing to do about it. */
export function ResultCard({
  state,
  report,
  answered,
  kept,
  undoTarget,
  editable,
  onShown,
  onSee,
  onUndo,
  onRunChecks,
  onAddCheck,
}: {
  state: TaskState;
  report: VerificationReport;
  /** The last message ended with words of its own, which can claim more than was done. */
  answered: boolean;
  /** Commands of the checks this project keeps. */
  kept?: string[];
  /** What an undo would take back. It is only offered here if that is this change. */
  undoTarget?: UndoTarget;
  editable: boolean;
  /** Called when the card has come up or changed, so that it can be kept in sight. */
  onShown: () => void;
  onSee: () => void;
  onUndo: () => Promise<void>;
  onRunChecks: (commands: string[]) => void;
  /** Absent where a check can't be added now. */
  onAddCheck?: (command?: string) => void;
}) {
  const [asking, setAsking] = useState<number>();
  // Asking makes it longer, and the answer must not end up below the message box.
  // Before anything is drawn: a browser that moved the conversation meanwhile would otherwise
  // report that first, as if the reader had gone up.
  useLayoutEffect(onShown, [onShown, state, report, asking]);
  const files = report.changed_files.length;
  const checks = (report.required_checks || []).map((check) => check.command);
  const ran = report.required_checks?.some(
    ({ status }) => !['missing', 'denied', 'unanswered'].includes(status),
  );
  // A message can end at a limit after they passed: then running them again shows nothing new.
  const passing = report.required_checks?.every(({ status }) => status === 'passed');
  const own = checks.length ? undefined : ownTest(report.checks);
  const unmade = report.unmade || [];
  const declined = (state === 'declined' && report.turned_down) || [];
  const title = titles[state];
  // An unfinished task without changes has said so in the conversation already.
  if (!title || (!files && !checks.length && !unmade.length && !declined.length)) return null;
  const changed = files ? `${plural(files, 'file')} changed` : 'No files changed';
  const passed =
    checks.length === 1 ? (
      <>
        <code>{checks[0]}</code> passed
      </>
    ) : (
      `all ${checks.length} checks passed`
    );
  return (
    <section className={'result-card result-' + state} aria-label="Result">
      <h2>
        <TaskStateIcon state={state} size={22} />
        {title}
      </h2>
      <p>
        {state === 'checked' ? (
          <>
            {changed}, and {passed} on the files as they are now.
          </>
        ) : state === 'stale' ? (
          <>
            {changed}, and {passed}. Then something changed, so that result no longer counts.
          </>
        ) : state === 'undone' ? (
          `${plural(files, 'file')} ${files === 1 ? 'is' : 'are'} back to how ${files === 1 ? 'it was' : 'they were'} before.` +
          // Otherwise nothing explains why the task itself doesn't say Undone.
          (report.stands?.changed_files.length ? ' Earlier changes of this task still stand.' : '')
        ) : state === 'failed' ? (
          `${changed}. ${notPassed(report.required_checks || [])}`
        ) : state === 'unchecked' ? (
          checks.length ? (
            `${changed}. Not every check has run yet.`
          ) : own ? (
            <>
              {changed}. Smok also ran <code>{own}</code>, and it succeeded on the files as they are
              now. {testOrigin(own, report.standing, kept)}
            </>
          ) : (
            `${changed}. Nothing has shown yet that it works.`
          )
        ) : files ? (
          `${changed} so far. Look at ${files === 1 ? 'it' : 'them'} before you go on.`
        ) : (
          `${changed}.`
        )}
      </p>
      {!!unmade.length && (
        <p className="result-unmade">
          <TriangleAlert size={18} aria-hidden="true" />
          <span>
            {unmade.length === 1 ? 'Smok’s last change to ' : 'Smok’s last changes to '}
            <Names names={unmade} />
            {unmade.length === 1 ? ' was' : ' were'} never written
            {answered && ', whatever its answer says'}.
          </span>
        </p>
      )}
      {!!declined.length && (
        <p>
          You turned down {declined.length === 1 ? 'the last change to ' : 'the last changes to '}
          <Names names={declined} />, so {declined.length === 1 ? 'it was' : 'they were'} not made.
          Say in a message what you want instead.
        </p>
      )}
      {asking !== undefined && asking === undoTarget?.change.id ? (
        <UndoQuestion
          target={undoTarget}
          confirm="Yes, undo it"
          keep="Keep it"
          disabled={!editable}
          undo={onUndo}
          onClose={() => setAsking(undefined)}
        />
      ) : (
        <div className="button-row">
          {!!checks.length && !passing && state !== 'undone' && (
            <Button variant="outline" disabled={!editable} onClick={() => onRunChecks(checks)}>
              <RotateCcw size={18} aria-hidden="true" />
              Run the {checks.length === 1 ? 'check' : 'checks'} {ran ? 'again' : 'now'}
            </Button>
          )}
          {!!files && state !== 'undone' && (
            <Button variant="outline" onClick={onSee}>
              See the {files === 1 ? 'change' : 'changes'}
            </Button>
          )}
          {!checks.length && state === 'unchecked' && onAddCheck && (
            <Button variant="outline" disabled={!editable} onClick={() => onAddCheck(own)}>
              <ListChecks size={18} aria-hidden="true" />
              {own ? 'Make it a check' : 'Add a check'}
            </Button>
          )}
          {!!files && undoTarget?.place === 'latest' && state !== 'undone' && (
            <Button
              variant="outline"
              disabled={!editable}
              onClick={() => setAsking(undoTarget.change.id)}
            >
              <Undo2 size={18} aria-hidden="true" />
              Undo it…
            </Button>
          )}
        </div>
      )}
    </section>
  );
}
