import { api, type HandoffPacket, type WorkbenchTask } from '@/lib/api';
import { copyText } from '@/lib/clipboard';
import { lines, plural, successful, taskState } from '@/lib/work';
import { useStep } from '@/hooks/useProjectWork';
import { RequiredCommands } from '../RequiredChecks';
import { Button } from '../ui/button';
import { StepStatus, type WorkChat } from './WorkPage';

/** What the server put together, the text as it was edited, and whether it was read. */
export type Outgoing = {
  packet?: HandoffPacket;
  text: string;
  read: boolean;
  model: string;
};
export const nothingOutgoing: Outgoing = {
  text: '',
  read: false,
  model: '',
};

export const eligible = (task: WorkbenchTask) =>
  task.status !== 'running' && !successful(task.status);

export function TaskChoice({
  tasks,
  value,
  onChange,
}: {
  tasks: WorkbenchTask[];
  value: string;
  onChange: (id: string) => void;
}) {
  return (
    <label>
      The task it belongs to (optional)
      <select
        aria-label="The task it belongs to (optional)"
        value={value}
        onChange={(event) => onChange(event.target.value)}
      >
        <option value="">A new task</option>
        {tasks
          .filter((task) => eligible(task) || task.id === value)
          .reverse()
          .map((task) => (
            <option key={task.id} value={task.id} disabled={!eligible(task)}>
              {task.title.slice(0, 120)} · {taskState(task.status)}
            </option>
          ))}
      </select>
    </label>
  );
}

/** Puts the message together on this computer. Nothing is sent yet. */
export const prepare = (chat: WorkChat, request: { paths: string; text: string; task: string }) =>
  api<HandoffPacket>('/workbench/handoff', 'POST', {
    session_id: chat.view.id,
    ...(request.task ? { task_id: request.task } : {}),
    paths: lines(request.paths),
    purpose: 'consultation',
    example: request.text,
  });

/** The exact text and the model it goes to. It is sent only once it was read. */
export function OutgoingMessage({
  chat,
  task,
  value,
  set,
  onSent,
}: {
  chat: WorkChat;
  task?: WorkbenchTask;
  value: Outgoing;
  set: (patch: Partial<Outgoing>) => void;
  onSent: () => void;
}) {
  const step = useStep();
  const { packet, text, read, model } = value;
  if (!packet) return null;
  const limit = 100_000;
  const missing = model ? '' : 'Choose a model.';
  // Anything that changes what is sent, or where it goes, has to be looked at again.
  const change = (patch: Partial<Outgoing>) => set({ ...patch, read: false });
  const send = () =>
    step.perform('Sending', async () => {
      await chat.launch('/workbench/continue', {
        session_id: chat.view.id,
        ...(task ? { task_id: task.id } : {}),
        prompt: text,
        engine: 'consultation',
        model,
        // An edited message is no longer the one the server prepared.
        ...(packet.text === text ? { packet_digest: packet.digest } : {}),
      });
      set({ read: false });
      onSent();
    });
  return (
    <section className="work-outgoing" aria-label="Read it before it goes">
      <h2>Read it before it goes</h2>
      <p>
        {packet.files.length
          ? `It includes ${plural(packet.files.length, 'file')}: ${packet.files
              .map((file) => (typeof file === 'string' ? file : file.path))
              .join(', ')}.`
          : 'It includes no files.'}
      </p>
      {!!packet.excluded?.length && (
        <div className="settings-card">
          <strong>Left out</strong>
          <ul>
            {packet.excluded.map((file) => (
              <li key={file.path}>
                <code>{file.path}</code> {file.reason}
              </li>
            ))}
          </ul>
        </div>
      )}
      <label>
        The exact message
        <textarea
          aria-label="The exact message"
          className="work-code"
          rows={12}
          value={text}
          disabled={!!step.pending}
          onChange={(event) => change({ text: event.target.value })}
        />
      </label>
      <div className="setting-line">
        <p className={'setting-text ' + (text.length > limit ? 'setting-issue' : 'setting-hint')}>
          {text.length.toLocaleString()} of {limit.toLocaleString()} characters
          {text.length > limit && '. Shorten it before you send it.'}
        </p>
        <Button
          variant="outline"
          onClick={() =>
            void step.perform(
              'Copying',
              async () => {
                if (!(await copyText(text))) throw Error('This browser did not allow copying.');
              },
              'Copied.',
            )
          }
        >
          Copy it
        </Button>
      </div>
      <fieldset className="settings-fieldset" disabled={!!step.pending}>
        <div className="settings-grid">
          <label>
            Model
            <select
              aria-label="Model"
              value={model}
              onChange={(event) => change({ model: event.target.value })}
            >
              <option value="">Choose a model</option>
              {chat.models.map((item) => (
                <option key={item.name} value={item.name}>
                  {item.label || item.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <p>
          The model receives exactly this text. It gets no tools, no files and nothing else from
          this task.
        </p>
        {!!task?.required_checks?.length && (
          <div className="settings-card">
            <RequiredCommands commands={task.required_checks} />
            <p>Only Smok itself, in Build, can meet the checks this task needs.</p>
          </div>
        )}
        <label className="setting-tick">
          <input
            type="checkbox"
            checked={read}
            onChange={(event) => set({ read: event.target.checked })}
          />
          I have read this message, and it may go to this model.
        </label>
        <div className="settings-buttons">
          <Button
            disabled={
              !read ||
              !text.trim() ||
              text.length > limit ||
              !!missing ||
              (!!task && !eligible(task)) ||
              !chat.idle
            }
            onClick={() => void send()}
          >
            Ask
          </Button>
          <span className="setting-hint">
            {missing || (!chat.idle && chat.view.busy ? 'Something is running in this task.' : '')}
          </span>
        </div>
      </fieldset>
      <StepStatus step={step} />
    </section>
  );
}
