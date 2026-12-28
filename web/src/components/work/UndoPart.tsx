import type { WorkbenchRun } from '@/lib/api';
import { clock, plural, running, runState } from '@/lib/work';
import { useDraft, useStep, useWork } from '@/hooks/useProjectWork';
import { FileChanges } from '../DiffView';
import type { Checkpoint } from '../ReviewPanel';
import { Button } from '../ui/button';
import { Status, type ProjectActions } from './ProjectChecks';

/** What taking those files back would do, next to the command that was tried on it. */
function Proposal({ run }: { run: WorkbenchRun }) {
  const { result } = run;
  const check = result?.result;
  if (running(run)) return <p role="status">Working it out…</p>;
  return (
    <section aria-label="What would change" className="undo-proposal">
      <h4>What would change</h4>
      {run.error ? (
        <p role="alert" className="text-danger">
          {run.error}
        </p>
      ) : result?.conflicts?.length ? (
        <p>
          Later work touches the same lines, so this can’t be taken back by itself:{' '}
          {result.conflicts.join(', ')}
        </p>
      ) : !result?.patch ? (
        <p>{runState(run.status)}.</p>
      ) : (
        <>
          <p className="muted">This is a proposal. Your files are as they were.</p>
          {run.freshness && !run.freshness.current && (
            <p>
              <strong>Out of date.</strong> Your files changed after this was worked out.
            </p>
          )}
          <FileChanges diff={result.patch} paths={[]} />
          {check && (
            <details className="review-fold">
              <summary>
                <span className={check.ok ? 'state-passed' : 'text-danger'}>
                  {runState(check.status === 'passed' ? 'verified' : check.status)}
                </span>{' '}
                <code>{check.command}</code>
              </summary>
              <pre>{check.output || 'It printed nothing.'}</pre>
            </details>
          )}
        </>
      )}
    </section>
  );
}

const nothing = { checkpoint: 0, paths: [] as string[], command: '' };
/** Some files of one change, taken back to before it while later work stays. */
export function UndoPart({
  checkpoints,
  actions,
}: {
  checkpoints: Checkpoint[];
  actions: ProjectActions;
}) {
  const { snapshot } = useWork();
  const step = useStep();
  const [draft, set] = useDraft(`${actions.sessionId}:undo-part`, nothing);
  const changes = checkpoints
    .filter((item) => !item.undone && !item.abandoned && item.changes?.length)
    .reverse();
  const run = snapshot?.runs.find(
    (item) => item.kind === 'undo' && item.session_id === actions.sessionId,
  );
  if (!changes.length && !run) return null;
  const change = changes.find((item) => item.id === draft.checkpoint);
  const files = change?.changes || [];
  const paths = files.filter((path) => draft.paths.includes(path));
  const active = !!run && running(run);
  return (
    <details className="review-fold" open={!!draft.checkpoint || active || undefined}>
      <summary>Undo just one part</summary>
      <p className="muted">
        See what taking some files back would look like, with later work kept. Your files stay as
        they are.
      </p>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const command = draft.command.trim();
          void step.perform('Starting', () =>
            actions.launch('undo', {
              checkpoint: draft.checkpoint,
              paths,
              ...(command ? { command, timeout_seconds: 120 } : {}),
            }),
          );
        }}
      >
        <fieldset disabled={!!step.pending || active}>
          <label>
            Which change?
            <select
              aria-label="Which change?"
              value={change?.id || ''}
              onChange={(event) => {
                const id = Number(event.target.value);
                const found = changes.find((item) => item.id === id)?.changes || [];
                // There is nothing to choose between with one file.
                set({ checkpoint: id, paths: found.length === 1 ? found : [] });
              }}
            >
              <option value="">Choose a checkpoint</option>
              {changes.map((item) => (
                <option key={item.id} value={item.id}>
                  {[
                    `Checkpoint ${item.id}`,
                    item.at && clock(item.at),
                    plural(item.changes!.length, 'file'),
                  ]
                    .filter(Boolean)
                    .join(' · ')}
                </option>
              ))}
            </select>
          </label>
          {change && (
            <>
              <div role="group" aria-label="Which files?" className="undo-files">
                <span>Which files?</span>
                {files.map((path) => (
                  <label key={path}>
                    <input
                      type="checkbox"
                      checked={paths.includes(path)}
                      onChange={(event) =>
                        set({
                          paths: event.target.checked
                            ? [...paths, path]
                            : paths.filter((item) => item !== path),
                        })
                      }
                    />
                    <code>{path}</code>
                  </label>
                ))}
              </div>
              <label>
                Command to run on the result (optional)
                <input
                  aria-label="Command to run on the result (optional)"
                  value={draft.command}
                  spellCheck={false}
                  autoComplete="off"
                  onChange={(event) => set({ command: event.target.value })}
                  placeholder="python -m pytest tests/test_sessions.py"
                />
              </label>
            </>
          )}
          <div className="button-row">
            <Button
              variant="outline"
              disabled={!paths.length || !!actions.blocked}
              title={actions.blocked || undefined}
            >
              Show me the result
            </Button>
          </div>
        </fieldset>
      </form>
      {actions.blocked && !active && <p className="muted">{actions.blocked}</p>}
      <Status step={step} />
      {run && <Proposal run={run} />}
    </details>
  );
}
