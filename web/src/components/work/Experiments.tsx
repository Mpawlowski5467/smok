import { memo, useEffect, useRef } from 'react';
import { ArrowLeft, ChevronRight } from 'lucide-react';
import type { Data, WorkbenchSnapshot } from '@/lib/api';
import { asked, letter } from '@/lib/comparison';
import { experiments, isExperiment, lines, type ExperimentKind } from '@/lib/work';
import { useDraft, useStep, useWork } from '@/hooks/useProjectWork';
import { ConfirmButton } from '../SettingsField';
import { Button } from '../ui/button';
import { RunList } from './RunCard';
import { Needs, StepStatus, type WorkChat } from './WorkPage';

type Action = { action: string; selector: string; value: string };
const empty = {
  kind: '' as ExperimentKind | '',
  command: '',
  seconds: '30',
  explanations: [
    { title: '', exit: '0', output: '' },
    { title: '', exit: '1', output: '' },
  ],
  checkpoint: '',
  source: 'checkpoint',
  run: '',
  version: 0,
  paths: '',
  patch: '',
  dependents: [] as string[],
  scenario: 'failed_command',
  url: '',
  second: '',
  actions: [] as Action[],
};
type Draft = typeof empty;

/** What the server runs, from what was filled in. Undefined while something is missing. */
function request(draft: Draft, snapshot: WorkbenchSnapshot): Data | undefined {
  const seconds = Number(draft.seconds);
  const command = draft.command.trim();
  const paths = lines(draft.paths);
  const timed = Number.isInteger(seconds) && seconds >= 1 && seconds <= 300;
  const earlier = Number(draft.checkpoint);
  if (draft.kind === 'hypotheses') {
    const exits = draft.explanations.map((item) => Number(item.exit));
    if (
      !command ||
      !timed ||
      draft.explanations.some((item) => !item.title.trim() || !item.exit.trim()) ||
      !exits.every(Number.isInteger)
    )
      return;
    return {
      timeout_seconds: seconds,
      command,
      hypotheses: draft.explanations.map((item, index) => ({
        title: item.title.trim(),
        expect: { exit_code: exits[index], ...(item.output ? { contains: item.output } : {}) },
      })),
    };
  }
  if (draft.kind === 'compare') {
    if (!command || !timed || (draft.source === 'candidate' ? !draft.run : !earlier)) return;
    return {
      timeout_seconds: seconds,
      command,
      variants: [
        { label: 'Your files now', source: { type: 'current' } },
        draft.source === 'candidate'
          ? {
              label: `Version ${letter(draft.version)}`,
              source: {
                type: 'candidate',
                run: draft.run,
                candidate: `candidate-${draft.version}`,
              },
            }
          : {
              label: `Checkpoint ${earlier}`,
              source: { type: 'checkpoint', id: earlier, side: 'after' },
            },
      ],
    };
  }
  if (draft.kind === 'promise')
    return command && timed
      ? {
          timeout_seconds: seconds,
          command,
          ...(paths.length ? { paths } : {}),
          ...(draft.patch ? { broken_patch: draft.patch } : {}),
        }
      : undefined;
  if (draft.kind === 'undo')
    return earlier && paths.length
      ? { checkpoint: earlier, paths, ...(command ? { command } : {}) }
      : undefined;
  if (draft.kind === 'consumers') {
    const consumers = snapshot.consumers.filter((item) => draft.dependents.includes(item.id));
    return draft.patch.trim() && consumers.length && consumers.length <= 5 && timed
      ? { timeout_seconds: seconds, patch: draft.patch, consumers }
      : undefined;
  }
  if (draft.kind === 'failure') return { scenario: draft.scenario };
  if (draft.kind === 'browser') {
    if (
      !draft.url.trim() ||
      draft.actions.some(
        (item) => !item.selector.trim() || (item.action !== 'click' && !item.value.trim()),
      )
    )
      return;
    return {
      url: draft.url.trim(),
      ...(draft.second.trim() ? { compare_url: draft.second.trim() } : {}),
      actions: draft.actions.map(({ action, selector, value }) => ({
        action,
        selector,
        ...(action === 'press' ? { key: value } : action === 'click' ? {} : { value }),
      })),
      capture: true,
    };
  }
}

type Fields = { draft: Draft; set: (patch: Partial<Draft>) => void };

function Command({ draft, set, label }: Fields & { label: string }) {
  return (
    <label>
      {label}
      <input
        aria-label={label}
        value={draft.command}
        spellCheck={false}
        autoComplete="off"
        onChange={(event) => set({ command: event.target.value })}
        placeholder="python -m pytest tests/test_sessions.py"
      />
    </label>
  );
}

function CheckpointChoice({ draft, set, chat }: Fields & { chat: WorkChat }) {
  const rows = (chat.view.checkpoints || []).filter((item: Data) => !item.abandoned);
  return (
    <div className="setting-field">
      <label>
        Go back to
        <select
          aria-label="Go back to"
          value={draft.checkpoint}
          onChange={(event) => set({ checkpoint: event.target.value })}
        >
          <option value="">Choose a checkpoint</option>
          {rows.map((item: Data) => (
            <option key={item.id} value={item.id}>
              Checkpoint {item.id}
              {item.undone ? ' · undone' : ''}
            </option>
          ))}
        </select>
      </label>
      <p className="setting-hint">
        {rows.length
          ? 'Smok makes a checkpoint for every task. They are listed under Changes in Review.'
          : 'There are no checkpoints yet. Smok makes one for every task.'}
      </p>
    </div>
  );
}

function Explanations({ draft, set }: Fields) {
  const update = (index: number, patch: Partial<Draft['explanations'][number]>) =>
    set({
      explanations: draft.explanations.map((item, i) =>
        i === index ? { ...item, ...patch } : item,
      ),
    });
  return (
    <div className="settings-grid">
      {draft.explanations.map((item, index) => {
        const name = letter(index);
        return (
          <div
            role="group"
            aria-label={`Explanation ${name}`}
            className="settings-card"
            key={index}
          >
            <strong>Explanation {name}</strong>
            <label>
              What could be going on?
              <input
                aria-label={`What could be going on, ${name}`}
                value={item.title}
                onChange={(event) => update(index, { title: event.target.value })}
              />
            </label>
            <label>
              Then the exit code is
              <input
                aria-label={`Exit code for ${name}`}
                type="number"
                value={item.exit}
                onChange={(event) => update(index, { exit: event.target.value })}
              />
            </label>
            <label>
              And it prints (optional)
              <input
                aria-label={`Printed text for ${name}`}
                value={item.output}
                onChange={(event) => update(index, { output: event.target.value })}
              />
            </label>
          </div>
        );
      })}
    </div>
  );
}

function BrowserSteps({ draft, set }: Fields) {
  const { actions } = draft;
  const update = (index: number, patch: Partial<Action>) =>
    set({ actions: actions.map((item, i) => (i === index ? { ...item, ...patch } : item)) });
  return (
    <>
      <div className="settings-grid">
        <label>
          Address of your running app
          <input
            aria-label="Address of your running app"
            type="url"
            value={draft.url}
            onChange={(event) => set({ url: event.target.value })}
            placeholder="http://127.0.0.1:3000"
          />
        </label>
        <label>
          A second address to compare (optional)
          <input
            aria-label="A second address to compare (optional)"
            type="url"
            value={draft.second}
            onChange={(event) => set({ second: event.target.value })}
            placeholder="http://127.0.0.1:3001"
          />
        </label>
      </div>
      {actions.map((item, index) => (
        <div
          role="group"
          aria-label={`Step ${index + 1}`}
          className="settings-card browser-step"
          key={index}
        >
          <strong>Step {index + 1}</strong>
          <label>
            Do this
            <select
              aria-label={`Step ${index + 1}`}
              value={item.action}
              onChange={(event) => update(index, { action: event.target.value })}
            >
              <option value="click">Click</option>
              <option value="fill">Type into</option>
              <option value="press">Press a key in</option>
              <option value="expect_text">Expect text in</option>
            </select>
          </label>
          <label>
            Where (CSS selector)
            <input
              aria-label={`Where, step ${index + 1}`}
              value={item.selector}
              spellCheck={false}
              onChange={(event) => update(index, { selector: event.target.value })}
              placeholder="[data-testid=save]"
            />
          </label>
          {item.action !== 'click' && (
            <label>
              {item.action === 'press' ? 'Which key' : 'Which text'}
              <input
                aria-label={`${item.action === 'press' ? 'Which key' : 'Which text'}, step ${index + 1}`}
                value={item.value}
                onChange={(event) => update(index, { value: event.target.value })}
              />
            </label>
          )}
          <Button
            type="button"
            variant="ghost"
            aria-label={`Remove step ${index + 1}`}
            onClick={() => set({ actions: actions.filter((_, i) => i !== index) })}
          >
            Remove
          </Button>
        </div>
      ))}
      <div className="settings-buttons">
        <Button
          type="button"
          variant="outline"
          onClick={() =>
            set({ actions: [...actions, { action: 'click', selector: '', value: '' }] })
          }
        >
          Add a step
        </Button>
        {!actions.length && (
          <span className="setting-hint">Without steps, it takes a picture of the first page.</span>
        )}
      </div>
    </>
  );
}

/** Folders in this project whose own checks show whether a change breaks them. */
function Dependents({ draft, set, snapshot }: Fields & { snapshot: WorkbenchSnapshot }) {
  const { change } = useWork();
  const step = useStep();
  const blank = { name: '', path: '', check: '' };
  const [added, setAdded, clearAdded] = useDraft('dependents', blank);
  const save = async () => {
    const saved = await step.perform('Saving', () =>
      change('add_consumer', {
        name: added.name.trim(),
        path: added.path.trim(),
        check: added.check.trim(),
      }),
    );
    if (saved) clearAdded(blank);
  };
  return (
    <fieldset className="work-choices">
      <legend>Which folders depend on it? Up to five.</legend>
      <ul className="settings-list">
        {snapshot.consumers.map((item) => (
          <li className="setting-row" key={item.id}>
            <div className="setting-line">
              <label>
                <input
                  type="checkbox"
                  aria-label={item.name}
                  checked={draft.dependents.includes(item.id)}
                  onChange={(event) =>
                    set({
                      dependents: event.target.checked
                        ? [...draft.dependents, item.id]
                        : draft.dependents.filter((id) => id !== item.id),
                    })
                  }
                />
                <span>
                  {item.name}
                  <small>
                    <code>{item.path}</code> · <code>{item.check}</code>
                  </small>
                </span>
              </label>
              <ConfirmButton
                label="Remove"
                name={item.name}
                question={`Remove ${item.name} from this list?`}
                confirm="Remove it"
                disabled={!!step.pending}
                onConfirm={() =>
                  void step.perform('Removing', () =>
                    change('delete_item', { collection: 'consumers', id: item.id }),
                  )
                }
              />
            </div>
          </li>
        ))}
      </ul>
      <details className="settings-advanced" open={!snapshot.consumers.length || undefined}>
        <summary>Add a folder</summary>
        <div className="settings-advanced-body">
          <div className="settings-grid">
            <label>
              Name
              <input
                aria-label="Folder name"
                value={added.name}
                onChange={(event) => setAdded({ name: event.target.value })}
              />
            </label>
            <label>
              Folder in this project
              <input
                aria-label="Folder in this project"
                value={added.path}
                spellCheck={false}
                onChange={(event) => setAdded({ path: event.target.value })}
                placeholder="packages/client"
              />
            </label>
            <label>
              Its check command
              <input
                aria-label="Its check command"
                value={added.check}
                spellCheck={false}
                onChange={(event) => setAdded({ check: event.target.value })}
              />
            </label>
          </div>
          <div className="settings-buttons">
            <Button
              type="button"
              variant="outline"
              disabled={
                !!step.pending || !added.name.trim() || !added.path.trim() || !added.check.trim()
              }
              onClick={() => void save()}
            >
              Add it
            </Button>
          </div>
          <StepStatus step={step} />
        </div>
      </details>
    </fieldset>
  );
}

function ExperimentForm({
  draft,
  set,
  chat,
  snapshot,
  onStarted,
}: Fields & { chat: WorkChat; snapshot: WorkbenchSnapshot; onStarted: () => void }) {
  const step = useStep();
  const { kind } = draft;
  const data = request(draft, snapshot);
  const build = chat.view.state?.mode === 'build';
  const comparisons: Data[] = (chat.view.team?.runs || []).filter(
    (row: Data) => row.kind === 'council',
  );
  const fields = { draft, set };
  const patch = (label: string) => (
    <label>
      {label}
      <textarea
        aria-label={label}
        className="work-code"
        rows={6}
        value={draft.patch}
        spellCheck={false}
        onChange={(event) => set({ patch: event.target.value })}
        placeholder={'--- a/file.py\n+++ b/file.py'}
      />
    </label>
  );
  const files = (label: string) => (
    <label>
      {label}
      <textarea
        aria-label={label}
        rows={2}
        value={draft.paths}
        spellCheck={false}
        onChange={(event) => set({ paths: event.target.value })}
        placeholder="src/sessions.py"
      />
    </label>
  );
  return (
    <form
      onSubmit={async (event) => {
        event.preventDefault();
        if (!data) return;
        const started = await step.perform('Starting', () =>
          chat.launch('/workbench/run', { kind, data, session_id: chat.view.id }),
        );
        if (started) onStarted();
      }}
    >
      <fieldset className="settings-fieldset">
        {kind === 'hypotheses' && (
          <>
            <Command {...fields} label="Which command tells them apart?" />
            <Explanations {...fields} />
          </>
        )}
        {kind === 'undo' && (
          <>
            <CheckpointChoice {...fields} chat={chat} />
            {files('Which files, one per line?')}
            <Command {...fields} label="Command to run on the result (optional)" />
          </>
        )}
        {kind === 'compare' && (
          <>
            <Command {...fields} label="Which command should run on both?" />
            <label>
              Compare your files with
              <select
                aria-label="Compare your files with"
                value={draft.source}
                onChange={(event) => set({ source: event.target.value })}
              >
                <option value="checkpoint">An earlier point in this project</option>
                <option value="candidate">A version from a comparison of models</option>
              </select>
            </label>
            {draft.source === 'checkpoint' ? (
              <CheckpointChoice {...fields} chat={chat} />
            ) : comparisons.length ? (
              <div className="settings-grid">
                <label>
                  Which comparison?
                  <select
                    aria-label="Which comparison?"
                    value={draft.run}
                    onChange={(event) => set({ run: event.target.value, version: 0 })}
                  >
                    <option value="">Choose one</option>
                    {comparisons.map((row) => (
                      <option key={row.id} value={row.id}>
                        {asked(row.task).split('\n')[0].slice(0, 80) || 'Comparison'} · {row.id}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Which version?
                  <select
                    aria-label="Which version?"
                    value={draft.version}
                    onChange={(event) => set({ version: Number(event.target.value) })}
                  >
                    {Array.from(
                      { length: comparisons.find((row) => row.id === draft.run)?.versions || 3 },
                      (_, index) => (
                        <option key={index} value={index}>
                          Version {letter(index)}
                        </option>
                      ),
                    )}
                  </select>
                </label>
              </div>
            ) : (
              <p>No models have been compared in this project yet.</p>
            )}
          </>
        )}
        {kind === 'promise' && (
          <>
            <Command {...fields} label="Which command?" />
            {files('Files it is about, one per line (optional)')}
            {patch('A change that breaks it on purpose (optional)')}
          </>
        )}
        {kind === 'consumers' && (
          <>
            {patch('The change to try')}
            <Dependents {...fields} snapshot={snapshot} />
          </>
        )}
        {kind === 'failure' && (
          <label>
            What should fail?
            <select
              aria-label="What should fail?"
              value={draft.scenario}
              onChange={(event) => set({ scenario: event.target.value })}
            >
              <option value="failed_command">A command returns an error</option>
              <option value="interrupted_process">A process is interrupted</option>
              <option value="server_exit">A server stops unexpectedly</option>
            </select>
          </label>
        )}
        {kind === 'browser' && <BrowserSteps {...fields} />}
        {!['failure', 'browser', 'undo'].includes(kind) && (
          <label className="work-short">
            Stop it after, in seconds
            <input
              aria-label="Stop it after, in seconds"
              type="number"
              min={1}
              max={300}
              value={draft.seconds}
              onChange={(event) => set({ seconds: event.target.value })}
            />
          </label>
        )}
        <div className="settings-buttons">
          <Button disabled={!data || !chat.idle || !build || !!step.pending}>
            {kind === 'undo' ? 'Show me the result' : 'Run it'}
          </Button>
          {chat.view.busy && !step.pending && (
            <span className="setting-hint">Something is running in this task.</span>
          )}
        </div>
        <StepStatus step={step} />
      </fieldset>
    </form>
  );
}

export const Experiments = memo(function Experiments({
  chat,
  snapshot,
  shown,
  onBuild,
}: {
  chat: WorkChat;
  snapshot: WorkbenchSnapshot;
  /** The experiment to have in view. */
  shown?: string;
  onBuild: () => void;
}) {
  const [draft, set] = useDraft<Draft>(`${chat.view.id}:experiment`, empty);
  const results = useRef<HTMLDivElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const runs = snapshot.runs.filter((run) => run.session_id === chat.view.id && isExperiment(run));
  const chosen = experiments.find((item) => item.kind === draft.kind);
  const ready = !!shown && runs.some((run) => run.id === shown);
  useEffect(() => {
    if (ready) document.getElementById('run-' + shown)?.scrollIntoView({ block: 'center' });
  }, [ready, shown]);
  return (
    <>
      <Needs chat={chat} build onBuild={onBuild} />
      {chosen ? (
        <section>
          <div className="settings-buttons">
            <button
              type="button"
              className="text-button work-other"
              onClick={() => set({ kind: '' })}
            >
              <ArrowLeft size={15} aria-hidden="true" />
              All experiments
            </button>
          </div>
          <h2 ref={heading} tabIndex={-1}>
            {chosen.title}
          </h2>
          <p>{chosen.note}</p>
          <ExperimentForm
            key={chosen.kind}
            draft={draft}
            set={set}
            chat={chat}
            snapshot={snapshot}
            onStarted={() =>
              requestAnimationFrame(() => results.current?.scrollIntoView({ block: 'nearest' }))
            }
          />
        </section>
      ) : (
        <ul className="work-list">
          {experiments.map((item) => (
            <li key={item.kind}>
              <button
                type="button"
                onClick={() => {
                  set({ kind: item.kind });
                  requestAnimationFrame(() => heading.current?.focus());
                }}
              >
                <span>
                  <strong>{item.title}</strong>
                  <small>{item.note}</small>
                </span>
                <ChevronRight size={18} aria-hidden="true" />
              </button>
            </li>
          ))}
        </ul>
      )}
      <div ref={results} className="work-results">
        <RunList
          runs={runs}
          chat={chat}
          title="Results in this task"
          empty="What you run here stays listed, with its command and what it printed."
        />
      </div>
    </>
  );
});
