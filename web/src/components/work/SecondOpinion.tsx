import { useMemo } from 'react';
import type { Data, SmokEvent, WorkbenchSnapshot } from '@/lib/api';
import { toolArguments } from '@/lib/steps';
import { asked } from '@/lib/comparison';
import { useDraft, useStep } from '@/hooks/useProjectWork';
import { SettingRow } from '../SettingsField';
import { Button } from '../ui/button';
import {
  nothingOutgoing,
  OutgoingMessage,
  prepare,
  TaskChoice,
  type Outgoing,
} from './OutgoingMessage';
import { RunCard } from './RunCard';
import { StepStatus, type WorkChat } from './WorkPage';

type Answer = {
  id: string;
  question: string;
  model: string;
  text: string;
  state: 'busy' | 'ok' | 'bad';
};
/** Questions that were answered with a look at the project, from the chat's own events. */
function readAnswers(events: SmokEvent[], busy: boolean): Answer[] {
  const answers: Answer[] = [];
  const models = new Map<string, string>();
  for (const { type, data } of events) {
    if (type === 'tool_call' && data.name === 'oracle')
      answers.push({
        id: String(data.id),
        question: asked(toolArguments(data.arguments).question),
        model: '',
        text: '',
        state: 'busy',
      });
    const last = answers.at(-1);
    if (!last || last.state !== 'busy') continue;
    if (type === 'worker_started' && data.role === 'oracle') models.set(last.id, data.model);
    if (type === 'tool_result' && data.id === last.id) {
      let result: Data = {};
      try {
        result = JSON.parse(data.content);
      } catch {
        // A refusal or an error is plain text.
      }
      last.model = result.model || models.get(last.id) || '';
      last.text = data.is_error
        ? data.content
        : result.summary || result.errors?.[0] || 'It gave no answer.';
      last.state = data.is_error || !result.summary ? 'bad' : 'ok';
    }
    if (type === 'error' || type === 'idle')
      if (last.state === 'busy') {
        last.state = 'bad';
        last.text = String(data.message || 'It was stopped before it answered.');
      }
  }
  const last = answers.at(-1);
  if (last?.state === 'busy') {
    last.model = models.get(last.id) || '';
    if (!busy) {
      last.state = 'bad';
      last.text = 'It was stopped before it answered.';
    }
  }
  return answers.reverse();
}

type Draft = {
  how: 'reads' | 'text';
  text: string;
  paths: string;
  task: string;
  model: string;
  outgoing: Outgoing;
};
const empty: Draft = {
  how: 'reads',
  text: '',
  paths: '',
  task: '',
  model: '',
  outgoing: nothingOutgoing,
};

export function SecondOpinion({
  chat,
  events,
  snapshot,
}: {
  chat: WorkChat;
  events: SmokEvent[];
  snapshot: WorkbenchSnapshot;
}) {
  const [draft, set] = useDraft<Draft>(`${chat.view.id}:opinion`, empty);
  const step = useStep();
  const { how, outgoing } = draft;
  const reads = how === 'reads';
  const label = (name: string) =>
    chat.models.find((model) => model.name === name)?.label || name || 'Another model';
  const usual: string = chat.view.team?.routes?.oracle || '';
  const current: string = chat.view.state?.model || '';
  const answers = useMemo(() => readAnswers(events, chat.view.busy), [events, chat.view.busy]);
  const consultations = snapshot.runs.filter(
    (run) => run.session_id === chat.view.id && run.kind === 'consultation',
  );
  const change = (patch: Partial<Draft>) =>
    set({ ...patch, outgoing: { ...outgoing, packet: undefined, read: false } });
  // Asking the model that is already answering here would not be a second opinion.
  const others = chat.models.filter((model) => model.name !== current);
  const model =
    draft.model || (usual && chat.models.some((item) => item.name === usual) ? usual : '');
  return (
    <>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (!draft.text.trim()) return;
          if (reads) {
            void step
              .perform(
                'Asking',
                () => chat.act('oracle', { question: draft.text, model }),
                'Asked. The answer appears here and in the conversation.',
              )
              .then((asked) => asked && set({ text: '' }));
          } else
            void step.perform('Putting it together', async () => {
              const packet = await prepare(chat, {
                purpose: 'consultation',
                paths: draft.paths,
                text: draft.text,
                task: draft.task,
              });
              set({ outgoing: { ...outgoing, packet, text: packet.text, read: false } });
            });
        }}
      >
        <fieldset className="settings-fieldset">
          <label>
            What do you want to know?
            <textarea
              aria-label="What do you want to know?"
              rows={4}
              value={draft.text}
              onChange={(event) => change({ text: event.target.value })}
              placeholder={
                reads
                  ? 'Is the way we save sessions safe if the app closes halfway?'
                  : 'Paste the smallest example that shows the problem, then ask one question.'
              }
            />
          </label>
          <fieldset className="work-choices work-choices-row">
            <legend>What may it see?</legend>
            <label>
              <input
                type="radio"
                name="opinion-sees"
                checked={reads}
                onChange={() => change({ how: 'reads' })}
              />
              <span>
                This project
                <small>It reads files and the last answer in this task.</small>
              </span>
            </label>
            <label>
              <input
                type="radio"
                name="opinion-sees"
                checked={!reads}
                onChange={() => change({ how: 'text' })}
              />
              <span>
                Only what I send
                <small>You read the exact text before it goes.</small>
              </span>
            </label>
          </fieldset>
          {reads ? (
            <label>
              Who should answer?
              <select
                aria-label="Who should answer?"
                value={model}
                onChange={(event) => set({ model: event.target.value })}
              >
                <option value="">Choose a model</option>
                {others.map((item) => (
                  <option key={item.name} value={item.name}>
                    {item.label || item.name}
                  </option>
                ))}
                {current && (
                  <option value={current}>{label(current)} · the one this task uses</option>
                )}
              </select>
            </label>
          ) : (
            <label>
              Files to include, one per line (optional)
              <textarea
                aria-label="Files to include, one per line (optional)"
                rows={3}
                value={draft.paths}
                spellCheck={false}
                onChange={(event) => change({ paths: event.target.value })}
                placeholder="src/sessions.py"
              />
            </label>
          )}
          {!reads && (
            <TaskChoice
              tasks={snapshot.tasks}
              value={draft.task}
              onChange={(task) => change({ task })}
            />
          )}
          <div className="settings-buttons">
            <Button
              variant={!reads && outgoing.packet ? 'outline' : 'default'}
              disabled={
                !draft.text.trim() ||
                !!step.pending ||
                (reads ? !chat.idle || !model : !chat.view.owned)
              }
            >
              {reads ? 'Ask' : 'Show me the message'}
            </Button>
            <span className="setting-hint">
              {!reads
                ? 'Nothing is sent yet.'
                : chat.view.busy && !step.pending
                  ? 'Something is running in this task.'
                  : ''}
            </span>
          </div>
          <StepStatus step={step} />
        </fieldset>
      </form>
      {!reads && (
        <OutgoingMessage
          chat={chat}
          engine="consultation"
          task={snapshot.tasks.find((item) => item.id === draft.task)}
          value={outgoing}
          set={(patch) => set({ outgoing: { ...draft.outgoing, ...patch } })}
          onSent={() => set({ outgoing: { ...outgoing, packet: undefined, read: false } })}
        />
      )}
      {(answers.length > 0 || consultations.length > 0) && (
        <section aria-label="Answers in this task">
          <h2>Answers in this task</h2>
          <ul className="settings-list">
            {answers.map((answer) => (
              <SettingRow
                key={answer.id}
                state={answer.state}
                title={answer.question}
                note={
                  answer.state === 'busy'
                    ? `${label(answer.model)} is looking at it`
                    : answer.model
                      ? label(answer.model)
                      : undefined
                }
                below={answer.text && <div className="run-text">{answer.text}</div>}
              />
            ))}
            {consultations.map((run) => (
              <RunCard key={run.id} run={run} chat={chat} />
            ))}
          </ul>
        </section>
      )}
    </>
  );
}
