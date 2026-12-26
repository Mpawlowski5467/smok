import { api, type Data, type HandoffPacket, type WorkbenchTask } from '@/lib/api';
import { copyText } from '@/lib/clipboard';
import { lines, plural, successful, taskState } from '@/lib/work';
import { useStep } from '@/hooks/useProjectWork';
import { RequiredCommands } from '../RequiredChecks';
import { Button } from '../ui/button';
import { StepStatus, type WorkChat } from './WorkPage';

export type Engine = 'smok' | 'codex' | 'claude-code' | 'consultation';
/** What the server put together, the text as it was edited, and whether it was read. */
export type Outgoing = {
  packet?: HandoffPacket;
  text: string;
  read: boolean;
  model: string;
  permission: string;
  seconds: string;
};
export const nothingOutgoing: Outgoing = {
  text: '',
  read: false,
  model: '',
  permission: 'read-only',
  seconds: '300',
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

/** Codex needs to be told which model; the first one this account has is a good start. */
export const usualModel = (chat: WorkChat, engine: Engine): string =>
  engine === 'codex' ? chat.models.find((item) => item.engine === engine)?.model || '' : '';

/** Puts the message together on this computer. Nothing is sent yet. */
export const prepare = (
  chat: WorkChat,
  request: { purpose: string; paths: string; text: string; task: string },
) =>
  api<HandoffPacket>('/workbench/handoff', 'POST', {
    session_id: chat.view.id,
    ...(request.task ? { task_id: request.task } : {}),
    paths: lines(request.paths),
    purpose: request.purpose,
    example: request.text,
  });

const destinations: Record<Engine, string> = {
  smok: 'this chat',
  codex: 'Codex',
  'claude-code': 'Claude Code',
  consultation: 'this model',
};
const consequences: Record<Engine, string> = {
  smok: 'This continues the current chat, with everything that is already in it.',
  codex:
    'Codex works in this project’s folder with its own tools and the permission you chose. Its provider receives the message.',
  'claude-code':
    'Claude Code works in this project’s folder with its own tools and the permission you chose. Its provider receives the message.',
  consultation:
    'The model receives exactly this text. It gets no tools, no files and nothing else from this chat.',
};

/** The exact text, where it goes and what may be done with it. It is sent only once it was read. */
export function OutgoingMessage({
  chat,
  engine,
  task,
  value,
  set,
  onSent,
}: {
  chat: WorkChat;
  engine: Engine;
  task?: WorkbenchTask;
  value: Outgoing;
  set: (patch: Partial<Outgoing>) => void;
  onSent: () => void;
}) {
  const step = useStep();
  const { packet, text, read, model, permission } = value;
  if (!packet) return null;
  const native = engine === 'codex' || engine === 'claude-code';
  const limit = native ? 16_000 : 100_000;
  const seconds = Number(value.seconds);
  const known: Data[] = chat.models.filter((item) => item.engine === engine);
  const missing =
    (engine === 'consultation' || engine === 'codex') && !model.trim() ? 'Choose a model.' : '';
  // Anything that changes where it goes, or what it may do, has to be looked at again.
  const change = (patch: Partial<Outgoing>) => set({ ...patch, read: false });
  const send = () =>
    step.perform('Sending', async () => {
      await chat.launch('/workbench/continue', {
        session_id: chat.view.id,
        ...(task ? { task_id: task.id } : {}),
        prompt: text,
        engine,
        ...(model.trim() ? { model: model.trim() } : {}),
        permission,
        seconds: native ? seconds : 300,
        allow_api_billing: false,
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
            {native ? (
              <>
                <input
                  aria-label="Model"
                  value={model}
                  list="outgoing-models"
                  maxLength={200}
                  spellCheck={false}
                  onChange={(event) => change({ model: event.target.value })}
                  placeholder={engine === 'codex' ? 'A model ID, such as gpt-6' : 'The one it uses'}
                />
                <datalist id="outgoing-models">
                  {known.map((item) => (
                    <option key={item.name} value={item.model}>
                      {item.label}
                    </option>
                  ))}
                </datalist>
              </>
            ) : (
              <select
                aria-label="Model"
                value={model}
                onChange={(event) => change({ model: event.target.value })}
              >
                <option value="">
                  {engine === 'consultation' ? 'Choose a model' : 'The one this chat uses'}
                </option>
                {chat.models.map((item) => (
                  <option key={item.name} value={item.name}>
                    {item.label || item.name}
                  </option>
                ))}
              </select>
            )}
          </label>
          {native && (
            <>
              <label>
                What it may do
                <select
                  aria-label="What it may do"
                  value={permission}
                  onChange={(event) => change({ permission: event.target.value })}
                >
                  <option value="read-only">Only read files</option>
                  <option value="workspace-write">Read and change files in this project</option>
                </select>
              </label>
              <label>
                Stop it after, in seconds
                <input
                  aria-label="Stop it after, in seconds"
                  type="number"
                  min={10}
                  max={900}
                  value={value.seconds}
                  onChange={(event) => change({ seconds: event.target.value })}
                />
              </label>
            </>
          )}
        </div>
        <p>{consequences[engine]}</p>
        {!!task?.required_checks?.length && (
          <div className="settings-card">
            <RequiredCommands commands={task.required_checks} />
            <p>
              {engine === 'smok'
                ? 'Smok adds these to your message. Running them still asks for permission as usual.'
                : 'Only Smok itself, in Build, can meet the checks this task needs.'}
            </p>
          </div>
        )}
        <label className="setting-tick">
          <input
            type="checkbox"
            checked={read}
            onChange={(event) => set({ read: event.target.checked })}
          />
          I have read this message, and it may go to {destinations[engine]}.
        </label>
        <div className="settings-buttons">
          <Button
            disabled={
              !read ||
              !text.trim() ||
              text.length > limit ||
              !!missing ||
              (!!task && !eligible(task)) ||
              (native && !(Number.isInteger(seconds) && seconds >= 10 && seconds <= 900)) ||
              !chat.idle
            }
            onClick={() => void send()}
          >
            {engine === 'smok'
              ? 'Continue in this chat'
              : engine === 'consultation'
                ? 'Ask'
                : `Send to ${destinations[engine]}`}
          </Button>
          <span className="setting-hint">
            {missing || (!chat.idle && chat.view.busy ? 'Something is running in this chat.' : '')}
          </span>
        </div>
      </fieldset>
      <StepStatus step={step} />
    </section>
  );
}
