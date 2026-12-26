import { memo } from 'react';
import type { WorkbenchSnapshot } from '@/lib/api';
import { useDraft, useStep } from '@/hooks/useProjectWork';
import { Button } from '../ui/button';
import {
  nothingOutgoing,
  OutgoingMessage,
  prepare,
  TaskChoice,
  type Engine,
  type Outgoing,
  usualModel,
} from './OutgoingMessage';
import { RunList } from './RunCard';
import { StepStatus, type WorkChat } from './WorkPage';

type Draft = { engine: Engine; task: string; paths: string; text: string; outgoing: Outgoing };
const empty: Draft = { engine: 'codex', task: '', paths: '', text: '', outgoing: nothingOutgoing };

export const HandOff = memo(function HandOff({
  chat,
  snapshot,
}: {
  chat: WorkChat;
  snapshot: WorkbenchSnapshot;
}) {
  const [draft, set] = useDraft<Draft>(`${chat.view.id}:handoff`, empty);
  const step = useStep();
  const { engine, outgoing } = draft;
  const task = snapshot.tasks.find((item) => item.id === draft.task);
  // The message no longer says what the form says, so it has to be put together again.
  const change = (patch: Partial<Draft>) =>
    set({ ...patch, outgoing: { ...outgoing, packet: undefined, read: false } });
  return (
    <>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void step.perform('Putting it together', async () => {
            const packet = await prepare(chat, { purpose: 'handoff', ...draft });
            set({
              outgoing: {
                ...outgoing,
                model: outgoing.model || usualModel(chat, engine),
                packet,
                text: packet.text,
                read: false,
              },
            });
          });
        }}
      >
        <fieldset className="settings-fieldset">
          <fieldset className="work-choices work-choices-row">
            <legend>Where should it continue?</legend>
            {(
              [
                ['codex', 'Codex'],
                ['claude-code', 'Claude Code'],
                ['smok', 'This chat in Smok'],
              ] as const
            ).map(([value, label]) => (
              <label key={value}>
                <input
                  type="radio"
                  name="handoff-to"
                  value={value}
                  checked={engine === value}
                  onChange={() =>
                    set({
                      engine: value,
                      outgoing: { ...outgoing, model: usualModel(chat, value), read: false },
                    })
                  }
                />
                <span>{label}</span>
              </label>
            ))}
          </fieldset>
          <label>
            What should happen next?
            <textarea
              aria-label="What should happen next?"
              rows={4}
              value={draft.text}
              onChange={(event) => change({ text: event.target.value })}
            />
          </label>
          <label>
            Files to send along, one per line (optional)
            <textarea
              aria-label="Files to send along, one per line (optional)"
              rows={3}
              value={draft.paths}
              spellCheck={false}
              onChange={(event) => change({ paths: event.target.value })}
              placeholder={'src/sessions.py\ntests/test_sessions.py'}
            />
          </label>
          <TaskChoice
            tasks={snapshot.tasks}
            value={draft.task}
            onChange={(task) => change({ task })}
          />
          <div className="settings-buttons">
            <Button
              variant={outgoing.packet ? 'outline' : 'default'}
              disabled={!chat.view.owned || !!step.pending}
            >
              Show me the message
            </Button>
            <span className="setting-hint">Nothing is sent yet.</span>
          </div>
          <StepStatus step={step} />
        </fieldset>
      </form>
      <OutgoingMessage
        chat={chat}
        engine={engine}
        task={task}
        value={outgoing}
        set={(patch) => set({ outgoing: { ...draft.outgoing, ...patch } })}
        onSent={() => {
          set({ outgoing: { ...outgoing, packet: undefined, read: false } });
          // It goes on as an ordinary turn of this chat, so show the chat.
          if (engine === 'smok') chat.back();
        }}
      />
      <RunList
        title="Handed off from this chat"
        runs={snapshot.runs.filter(
          (run) => run.session_id === chat.view.id && run.kind === 'handoff',
        )}
        chat={chat}
      />
    </>
  );
});
