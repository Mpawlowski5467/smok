import { memo, useState } from 'react';
import type { WorkbenchSnapshot, WorkbenchTask } from '@/lib/api';
import { lines, mark, plural, successful, taskState, taskStates } from '@/lib/work';
import { useDraft, useStep, useWork } from '@/hooks/useProjectWork';
import { RequiredChecks, RequiredCommands } from '../RequiredChecks';
import { ConfirmButton, SettingRow } from '../SettingsField';
import { Button } from '../ui/button';
import { StepStatus, type WorkChat } from './WorkPage';

const over = (task: WorkbenchTask) => successful(task.status) || task.status === 'cancelled';

function TaskRow({
  task,
  snapshot,
  chat,
}: {
  task: WorkbenchTask;
  snapshot: WorkbenchSnapshot;
  chat: WorkChat;
}) {
  const { change } = useWork();
  const step = useStep();
  const before = task.dependencies.map((id) => snapshot.tasks.find((item) => item.id === id));
  const waiting = before.filter((item) => !successful(item?.status));
  const elsewhere =
    task.session_id !== chat.view.id &&
    chat.sessions.some((session) => session.id === task.session_id);
  const required = !!task.required_checks?.length;
  return (
    <SettingRow
      state={mark(task.status)}
      title={task.title}
      note={
        !over(task) &&
        waiting.length > 0 &&
        `Waits for ${waiting.map((item) => item?.title || 'a task that is gone').join(', ')}`
      }
      below={
        <>
          {!!task.steps?.length && (
            <ol className="task-steps">
              {task.steps.map((item) => (
                <li key={item.id}>
                  {item.title} <small>{taskState(item.status)}</small>
                </li>
              ))}
            </ol>
          )}
          {required && (
            <div className="settings-card">
              {task.receipt?.required_checks?.length ? (
                <>
                  <p>
                    From the last attempt
                    {task.verification_stale && '. Files changed since, so it no longer counts'}.
                  </p>
                  <RequiredChecks checks={task.receipt.required_checks} />
                </>
              ) : (
                <RequiredCommands commands={task.required_checks!} />
              )}
              {!over(task) && task.status !== 'running' && (
                <p>These have to pass again when you continue it in Build.</p>
              )}
            </div>
          )}
          {task.suggestions?.map((item, index) => (
            <p key={index}>{item.message}</p>
          ))}
          {!!task.activity?.length && (
            <details className="settings-advanced">
              <summary>What was done ({task.activity.length})</summary>
              <ul className="task-steps">
                {task.activity.map((item, index) => (
                  <li key={item.id || index}>
                    {item.name || item.command} <small>{taskState(item.status)}</small>
                    {item.summary && <p>{item.summary}</p>}
                  </li>
                ))}
              </ul>
            </details>
          )}
          <StepStatus step={step} />
        </>
      }
    >
      <select
        aria-label={`State of ${task.title}`}
        disabled={!!step.pending}
        value={task.status}
        onChange={(event) =>
          void step.perform('Saving', () =>
            change('update_task', { id: task.id, status: event.target.value }),
          )
        }
      >
        {Object.entries(taskStates)
          // "Checked" is earned by a check that passed, and a few states only an experiment has.
          .filter(
            ([status]) =>
              status === task.status ||
              ['planned', 'blocked', 'needs_review', 'completed', 'cancelled'].includes(status),
          )
          .map(([status, text]) => (
            <option key={status} value={status} disabled={status === 'verified'}>
              {text}
            </option>
          ))}
      </select>
      {!over(task) && (
        <Button
          variant="outline"
          disabled={!chat.idle || !!step.pending || waiting.length > 0 || task.status === 'running'}
          title={waiting.length ? 'It waits for another task' : undefined}
          aria-label={`Continue ${task.title} in the open task`}
          onClick={() =>
            void step.perform(
              'Starting',
              () =>
                chat.launch('/workbench/continue', {
                  session_id: chat.view.id,
                  task_id: task.id,
                  prompt: task.title,
                  engine: 'smok',
                }),
              'Smok is working on it now.',
            )
          }
        >
          Continue here
        </Button>
      )}
      {elsewhere && (
        <Button
          variant="ghost"
          aria-label={`Open the task of ${task.title}`}
          onClick={() => chat.select(task.session_id!)}
        >
          Open its task
        </Button>
      )}
      <ConfirmButton
        label="Remove"
        name={task.title}
        question="Remove it from the list?"
        confirm="Remove it"
        disabled={!!step.pending}
        onConfirm={() =>
          void step.perform('Removing', () =>
            change('delete_item', { collection: 'tasks', id: task.id }),
          )
        }
      />
    </SettingRow>
  );
}

const some = 8;
function TaskList({
  tasks,
  label,
  ...rest
}: {
  tasks: WorkbenchTask[];
  label: string;
  snapshot: WorkbenchSnapshot;
  chat: WorkChat;
}) {
  const [all, setAll] = useState(false);
  return (
    <>
      <ul className="settings-list" aria-label={label}>
        {(all ? tasks : tasks.slice(0, some)).map((task) => (
          <TaskRow key={task.id} task={task} {...rest} />
        ))}
      </ul>
      {tasks.length > some && !all && (
        <div className="settings-buttons">
          <Button variant="ghost" onClick={() => setAll(true)}>
            Show all {tasks.length}
          </Button>
        </div>
      )}
    </>
  );
}

const newTask = { title: '', steps: '', after: [] as string[] };
function AddTask({ snapshot }: { snapshot: WorkbenchSnapshot }) {
  const { change } = useWork();
  const step = useStep();
  const [draft, set, clear] = useDraft('task', newTask);
  const open = snapshot.tasks.filter((task) => !over(task)).reverse();
  return (
    <form
      onSubmit={async (event) => {
        event.preventDefault();
        const saved = await step.perform(
          'Saving',
          () =>
            change('create_task', {
              title: draft.title.trim(),
              dependencies: draft.after.filter((id) =>
                snapshot.tasks.some((task) => task.id === id),
              ),
              steps: lines(draft.steps).map((title) => ({ title, status: 'planned' })),
            }),
          'Added.',
        );
        if (saved) clear(newTask);
      }}
    >
      <fieldset className="settings-fieldset" disabled={!!step.pending}>
        <label>
          What needs doing?
          <input
            aria-label="What needs doing?"
            value={draft.title}
            onChange={(event) => set({ title: event.target.value })}
            placeholder="Keep the cart after a restart"
          />
        </label>
        <label>
          Its steps, one per line (optional)
          <textarea
            aria-label="Its steps, one per line (optional)"
            rows={3}
            value={draft.steps}
            onChange={(event) => set({ steps: event.target.value })}
          />
        </label>
        {open.length > 0 && (
          <details className="settings-advanced" open={draft.after.length > 0 || undefined}>
            <summary>It has to wait for another task</summary>
            <fieldset className="work-choices work-choices-long">
              <legend className="screen-reader">Wait for</legend>
              {open.map((task) => (
                <label key={task.id}>
                  <input
                    type="checkbox"
                    checked={draft.after.includes(task.id)}
                    onChange={(event) =>
                      set({
                        after: event.target.checked
                          ? [...draft.after, task.id]
                          : draft.after.filter((id) => id !== task.id),
                      })
                    }
                  />
                  <span>{task.title}</span>
                </label>
              ))}
            </fieldset>
          </details>
        )}
        <div className="settings-buttons">
          <Button disabled={!draft.title.trim()}>Add task</Button>
        </div>
      </fieldset>
      <StepStatus step={step} />
    </form>
  );
}

const newQuestion = { title: '', options: '' };
function Questions({ snapshot }: { snapshot: WorkbenchSnapshot }) {
  const { change } = useWork();
  const step = useStep();
  const [draft, set, clear] = useDraft('question', newQuestion);
  const open = snapshot.decisions.filter((item) => !item.resolution);
  const answered = snapshot.decisions.filter((item) => item.resolution);
  return (
    <section>
      <h2>Questions for you</h2>
      {open.length ? (
        <ul className="settings-list">
          {open.map((item) => (
            <SettingRow
              key={item.id}
              state="warn"
              title={item.title}
              note={item.reason || (item.source === 'model' ? 'Smok asked this' : undefined)}
              below={
                <div className="settings-buttons" role="group" aria-label={item.title}>
                  {item.options.map((option) => (
                    <Button
                      key={option}
                      variant="outline"
                      disabled={!!step.pending}
                      onClick={() =>
                        void step.perform(
                          'Saving',
                          () => change('resolve_decision', { id: item.id, resolution: option }),
                          'Saved. Smok sees it with your next message.',
                        )
                      }
                    >
                      {option}
                    </Button>
                  ))}
                </div>
              }
            />
          ))}
        </ul>
      ) : (
        <p>Nothing is waiting for an answer.</p>
      )}
      {answered.length > 0 && (
        <details className="settings-advanced">
          <summary>Answered ({answered.length})</summary>
          <ul className="settings-list">
            {[...answered].reverse().map((item) => (
              <SettingRow key={item.id} state="ok" title={item.title} note={item.resolution} />
            ))}
          </ul>
        </details>
      )}
      <details className="settings-advanced">
        <summary>Write down a question to settle later</summary>
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            const saved = await step.perform(
              'Saving',
              () =>
                change('add_decision', {
                  title: draft.title.trim(),
                  options: lines(draft.options),
                }),
              'Added.',
            );
            if (saved) clear(newQuestion);
          }}
        >
          <fieldset className="settings-fieldset settings-advanced-body" disabled={!!step.pending}>
            <label>
              The question
              <input
                aria-label="The question"
                value={draft.title}
                onChange={(event) => set({ title: event.target.value })}
              />
            </label>
            <label>
              Possible answers, one per line
              <textarea
                aria-label="Possible answers, one per line"
                rows={3}
                value={draft.options}
                onChange={(event) => set({ options: event.target.value })}
              />
            </label>
            <div className="settings-buttons">
              <Button
                variant="outline"
                disabled={!draft.title.trim() || lines(draft.options).length < 2}
              >
                Add question
              </Button>
              <span className="setting-hint">It needs at least two answers.</span>
            </div>
          </fieldset>
        </form>
      </details>
      <StepStatus step={step} />
    </section>
  );
}

const levels = [
  ['small_repair', 'Only what is needed', 'Fix the problem and leave the rest alone.'],
  ['cleanup', 'Tidy up around it', 'Fix the problem and improve the code next to it.'],
  ['redesign', 'Rethink it', 'Consider a different approach if that is better.'],
] as const;
function Scope({ snapshot }: { snapshot: WorkbenchSnapshot }) {
  const { change } = useWork();
  const step = useStep();
  const saved = { level: snapshot.scope.level, rules: snapshot.scope.constraints.join('\n') };
  const [draft, set, clear] = useDraft<{ edit?: typeof saved }>('scope', {});
  const { level, rules } = draft.edit || saved;
  const edit = (patch: Partial<typeof saved>) => set({ edit: { level, rules, ...patch } });
  const changed = level !== saved.level || rules !== saved.rules;
  return (
    <section>
      <h2>How far Smok should go</h2>
      <p>Smok reads this with every message. What it may actually do is set under Permissions.</p>
      <fieldset className="settings-fieldset" disabled={!!step.pending}>
        <fieldset className="work-choices work-choices-row">
          <legend className="screen-reader">How far Smok should go</legend>
          {levels.map(([value, title, note]) => (
            <label key={value}>
              <input
                type="radio"
                name="work-scope"
                checked={level === value}
                onChange={() => edit({ level: value })}
              />
              <span>
                {title}
                <small>{note}</small>
              </span>
            </label>
          ))}
        </fieldset>
        <label>
          Rules to keep, one per line
          <textarea
            aria-label="Rules to keep, one per line"
            rows={3}
            value={rules}
            onChange={(event) => edit({ rules: event.target.value })}
            placeholder={'Keep the public API\nUse what is already installed'}
          />
        </label>
        <div className="settings-buttons">
          <Button
            variant="outline"
            disabled={!changed}
            onClick={async () => {
              if (
                await step.perform(
                  'Saving',
                  () => change('set_scope', { level, constraints: lines(rules) }),
                  'Saved.',
                )
              )
                clear({ edit: undefined });
            }}
          >
            Save
          </Button>
          {changed && <span className="setting-hint">Not saved yet.</span>}
        </div>
      </fieldset>
      <StepStatus step={step} />
    </section>
  );
}

const kinds: Record<string, string> = {
  memory: 'About the project',
  note: 'About the work',
  budget: 'About cost and time',
};
const newNote = { text: '', kind: 'memory', task: '', path: '' };
function Notes({ snapshot }: { snapshot: WorkbenchSnapshot }) {
  const { change } = useWork();
  const step = useStep();
  const [draft, set, clear] = useDraft('note', newNote);
  const title = (id?: string) => snapshot.tasks.find((task) => task.id === id)?.title;
  return (
    <section>
      <h2>Notes for Smok</h2>
      <p>Kept on this computer, and given to Smok together with your messages in this project.</p>
      {snapshot.annotations.length > 0 && (
        <ul className="settings-list">
          {snapshot.annotations.map((item) => (
            <SettingRow
              key={item.id}
              title={<span className="note-text">{item.text}</span>}
              note={[kinds[item.kind] || item.kind, item.path, title(item.task_id)]
                .filter(Boolean)
                .join(' · ')}
            >
              <ConfirmButton
                label="Remove"
                name={`note ${item.text}`}
                question="Remove this note?"
                confirm="Remove it"
                disabled={!!step.pending}
                onConfirm={() =>
                  void step.perform('Removing', () =>
                    change('delete_item', { collection: 'annotations', id: item.id }),
                  )
                }
              />
            </SettingRow>
          ))}
        </ul>
      )}
      <details className="settings-advanced" open={!!draft.text || undefined}>
        <summary>Add a note</summary>
        <form
          onSubmit={async (event) => {
            event.preventDefault();
            const saved = await step.perform(
              'Saving',
              () =>
                change('add_annotation', {
                  text: draft.text,
                  kind: draft.kind,
                  ...(draft.task ? { task_id: draft.task } : {}),
                  ...(draft.path.trim() ? { path: draft.path.trim() } : {}),
                }),
              'Added.',
            );
            if (saved) clear(newNote);
          }}
        >
          <fieldset className="settings-fieldset settings-advanced-body" disabled={!!step.pending}>
            <label>
              What should Smok know?
              <textarea
                aria-label="What should Smok know?"
                rows={3}
                value={draft.text}
                onChange={(event) => set({ text: event.target.value })}
              />
            </label>
            <div className="settings-grid">
              <label>
                What it is about
                <select
                  aria-label="What it is about"
                  value={draft.kind}
                  onChange={(event) => set({ kind: event.target.value })}
                >
                  {Object.entries(kinds).map(([kind, text]) => (
                    <option key={kind} value={kind}>
                      {text}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Only for one task
                <select
                  aria-label="Only for one task"
                  value={draft.task}
                  onChange={(event) => set({ task: event.target.value })}
                >
                  <option value="">The whole project</option>
                  {[...snapshot.tasks].reverse().map((task) => (
                    <option key={task.id} value={task.id}>
                      {task.title.slice(0, 120)}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Only for one file
                <input
                  aria-label="Only for one file"
                  value={draft.path}
                  spellCheck={false}
                  onChange={(event) => set({ path: event.target.value })}
                  placeholder="Any file"
                />
              </label>
            </div>
            {draft.kind === 'budget' && (
              <p>This only advises Smok. The limits you set for a task are what stops it.</p>
            )}
            <div className="settings-buttons">
              <Button variant="outline" disabled={!draft.text.trim()}>
                Save note
              </Button>
            </div>
          </fieldset>
        </form>
      </details>
      <StepStatus step={step} />
    </section>
  );
}

export const Tasks = memo(function Tasks({
  snapshot,
  chat,
}: {
  snapshot: WorkbenchSnapshot;
  chat: WorkChat;
}) {
  const open = snapshot.tasks.filter((task) => !over(task)).reverse();
  const finished = snapshot.tasks.filter(over).reverse();
  const rest = { snapshot, chat };
  return (
    <>
      <Questions snapshot={snapshot} />
      <section>
        <h2>Planned tasks</h2>
        <p>
          {open.length
            ? `${plural(open.length, 'task')} still open.`
            : 'No open tasks. Every message you send also becomes one.'}
        </p>
        {open.length > 0 && <TaskList tasks={open} label="Open tasks" {...rest} />}
        {finished.length > 0 && (
          <details className="settings-advanced">
            <summary>Finished ({finished.length})</summary>
            <TaskList tasks={finished} label="Finished tasks" {...rest} />
          </details>
        )}
        <h3>Add a task</h3>
        <AddTask snapshot={snapshot} />
      </section>
      <Scope snapshot={snapshot} />
      <Notes snapshot={snapshot} />
    </>
  );
});
