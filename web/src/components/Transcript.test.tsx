// @vitest-environment happy-dom
import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { mergeEvent, type SmokEvent } from '@/lib/api';

// Count how often the costly parts of a row actually render.
const renders = vi.hoisted(() => ({ markdown: [] as string[], user: 0, tool: 0 }));
vi.mock('react-markdown', () => ({
  default: ({ children }: { children: string }) => {
    renders.markdown.push(children);
    return <p>{children}</p>;
  },
}));
vi.mock('@/lib/steps', async (original) => {
  const steps = await original<typeof import('@/lib/steps')>();
  return {
    ...steps,
    stepWords: (...args: Parameters<typeof steps.stepWords>) => {
      renders.tool++;
      return steps.stepWords(...args);
    },
  };
});
import { Transcript } from './Transcript';

let host: HTMLElement;
let root: Root;
const show = (node: ReactNode) => act(() => root.render(node));
beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  renders.markdown.length = 0;
  renders.user = renders.tool = 0;
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
});
afterEach(() => {
  act(() => root.unmount());
  host.remove();
});

const pending: never[] = [];
const turn: SmokEvent[] = [
  {
    type: 'turn_started',
    data: {
      prompt: 'Rename the helper.',
      // Only the row of the message itself looks at its pictures.
      get images() {
        renders.user++;
        return undefined;
      },
    },
    uiKey: 1,
  },
  { type: 'text_delta', data: { text: 'I will read the file first.' }, uiKey: 2 },
  {
    type: 'tool_call',
    data: { id: 'read', name: 'read_file', arguments: '{"path":"src/helper.py"}' },
    uiKey: 3,
  },
  { type: 'tool_result', data: { id: 'read', content: 'def helper(): ...' }, uiKey: 4 },
  { type: 'text_delta', data: { text: 'The helper' }, uiKey: 5 },
];

describe('Transcript', () => {
  it('re-renders only the row being written when a token arrives', async () => {
    await show(<Transcript events={turn} pending={pending} busy />);
    expect(renders).toEqual({
      markdown: ['I will read the file first.', 'The helper'],
      user: 1,
      tool: 1,
    });
    const next = mergeEvent(turn, { type: 'text_delta', data: { text: ' is renamed.' } });
    await show(<Transcript events={next} pending={pending} busy />);
    expect(host.textContent).toContain('The helper is renamed.');
    expect(renders).toEqual({
      markdown: ['I will read the file first.', 'The helper', 'The helper is renamed.'],
      user: 1,
      tool: 1,
    });
  });

  it('renders nothing again when its parent re-renders with the same log', async () => {
    await show(<Transcript events={turn} pending={pending} />);
    await show(<Transcript events={turn} pending={pending} />);
    expect(renders).toEqual({
      markdown: ['I will read the file first.', 'The helper'],
      user: 1,
      tool: 1,
    });
  });

  it('updates a tool row when its result arrives and leaves the other rows alone', async () => {
    const waiting = turn.slice(0, 3);
    await show(<Transcript events={waiting} pending={pending} busy />);
    expect(host.querySelector('.tool-status')?.textContent).toBe('Working');
    await show(<Transcript events={turn.slice(0, 4)} pending={pending} busy />);
    expect(host.querySelector('.tool-status')?.textContent).toBe('Done');
    expect(renders).toEqual({ markdown: ['I will read the file first.'], user: 1, tool: 2 });
  });

  it('names the file or command beside the tool, and tolerates unreadable arguments', async () => {
    const events: SmokEvent[] = [
      { type: 'tool_call', data: { id: 'a', name: 'read_file', arguments: '{"path":"a.py"}' } },
      { type: 'tool_call', data: { id: 'b', name: 'run_shell', arguments: '{"command":"ls"}' } },
      { type: 'tool_call', data: { id: 'c', name: 'grep', arguments: '{"pattern":"TODO' } },
      { type: 'tool_call', data: { id: 'd', name: 'todo', arguments: { items: [] } } },
    ];
    await show(<Transcript events={events} pending={pending} />);
    const summaries = [...host.querySelectorAll('.tool-call summary')].map((summary) => [
      summary.querySelector('.tool-name')?.textContent,
      summary.querySelector('.tool-detail')?.textContent,
    ]);
    expect(summaries).toEqual([
      ['Read', 'a.py'],
      ['Run', 'ls'],
      ['Search for', 'something'],
      ['Use todo', undefined],
    ]);
    expect(host.querySelectorAll('.tool-body pre')[3].textContent).toBe('{\n  "items": []\n}');
  });

  it('calls a change you turned down not allowed, not failed, and keeps what you said', async () => {
    const events: SmokEvent[] = [
      { type: 'tool_call', data: { id: 'a', name: 'edit_file', arguments: '{"path":"a.py"}' } },
      {
        type: 'permission_resolved',
        data: { id: 'a', approved: false, source: 'user', reason: 'Keep the name.' },
      },
      { type: 'tool_result', data: { id: 'a', content: 'Permission denied.', is_error: true } },
    ];
    await show(<Transcript events={events} pending={pending} />);
    expect(host.querySelector('.tool-status')?.textContent).toBe('Not allowed');
    // It explains the step, so it comes before what the model sent and got.
    const body = host.querySelector('.tool-body')!;
    expect(body.firstElementChild?.textContent).toContain('You said: Keep the name.');
    expect(body.textContent?.split('You said:')).toHaveLength(2);
  });

  it('says that nobody answered in time, which is no refusal and no failure', async () => {
    const step = (id: string, permission: SmokEvent['data']): SmokEvent[] => [
      { type: 'tool_call', data: { id, name: 'run_shell', arguments: '{"command":"ls"}' } },
      { type: 'permission_resolved', data: { id, approved: false, ...permission } },
      { type: 'tool_result', data: { id, content: 'Permission denied.', is_error: true } },
    ];
    const missed = step('a', { source: 'no answer in time', unanswered: true });
    await show(<Transcript events={missed} pending={pending} />);
    expect(host.querySelector('.tool-status')?.textContent).toBe('No answer in time');
    expect(host.querySelector('.tool-body')!.firstElementChild?.textContent).toBe(
      'Nobody answered in time, so this was not done. Tell Smok if you still want it.',
    );
    await show(
      <Transcript events={[...missed, ...step('b', { source: 'user' })]} pending={pending} />,
    );
    expect(host.querySelector('.step-summary')?.textContent).toBe(
      '2 steps · 1 not allowed · 1 not answered in time',
    );
    await show(
      <Transcript events={step('c', { unanswered: true, asked: false })} pending={pending} />,
    );
    expect(host.querySelector('.tool-status')?.textContent).toBe('Not asked');
  });

  it('says that a message was stuck when it ended on the same step again and again', async () => {
    const read = (id: number, path = 'a.py'): SmokEvent[] => [
      { type: 'tool_call', data: { id, name: 'read_file', arguments: JSON.stringify({ path }) } },
      { type: 'tool_result', data: { id, content: 'unchanged' } },
    ];
    const end = (reason: string): SmokEvent => ({ type: 'turn_finished', data: { reason } });
    const start: SmokEvent = { type: 'turn_started', data: { prompt: 'Go on.' } };
    const stuck = [start, ...[1, 2, 3, 4].flatMap((id) => read(id))];
    await show(<Transcript events={[...stuck, end('iteration_limit')]} pending={pending} />);
    expect(host.querySelector('.step-summary')?.textContent).toBe(
      'Read 1 file · the same step 4 times in a row',
    );
    expect(host.querySelector('.turn-end')?.textContent).toBe(
      'Smok reached the limit of steps for one message. It was stuck: it tried the same step 4 times in a row (read a.py).',
    );
    // Only the steps of that message count, and only when it ran out.
    const next = [...stuck, end('complete'), start, ...read(5), end('iteration_limit')];
    await show(<Transcript events={next} pending={pending} />);
    expect(host.querySelector('.turn-end')?.textContent).toBe(
      'Smok reached the limit of steps for one message.',
    );
  });

  it('names the step that Smok ended a message over, below the answer', async () => {
    const step = (id: string, path: string): SmokEvent[] => [
      { type: 'tool_call', data: { id, name: 'edit_file', arguments: JSON.stringify({ path }) } },
      { type: 'tool_result', data: { id, content: 'No match.', is_error: true } },
    ];
    const events: SmokEvent[] = [
      { type: 'turn_started', data: { prompt: 'Go on.' } },
      ...step('1', 'a.py'),
      ...step('2', 'b.py'),
      { type: 'text_delta', data: { text: 'The change is not made.' } },
    ];
    const end = (data: SmokEvent['data']) => ({ type: 'turn_finished', data });
    const said = async (data: SmokEvent['data']) => {
      await show(<Transcript events={[...events, end(data)]} pending={pending} />);
      return host.querySelector('.turn-end')?.textContent;
    };
    expect(await said({ reason: 'stalled', call: '1', times: 5 })).toBe(
      'Smok stopped because it was repeating itself. It tried the same step 5 times and nothing came of it (change a.py).',
    );
    expect(host.textContent).toContain('The change is not made.');
    // Tasks from before this do not name it.
    expect(await said({ reason: 'stalled' })).toBe('Smok stopped because it was repeating itself.');
  });

  it('offers a higher limit where a message ran out of steps', async () => {
    const start: SmokEvent = { type: 'turn_started', data: { prompt: 'Go on.' } };
    const read = (id: number, path: string): SmokEvent[] => [
      { type: 'tool_call', data: { id, name: 'read_file', arguments: JSON.stringify({ path }) } },
      { type: 'tool_result', data: { id, content: 'text' } },
    ];
    const end = (reason: string): SmokEvent => ({ type: 'turn_finished', data: { reason } });
    const raise = vi.fn();
    const draw = (events: SmokEvent[]) =>
      show(
        <Transcript
          events={events}
          pending={pending}
          onRetry={vi.fn()}
          stepLimit={12}
          onRaiseLimit={raise}
        />,
      );
    const button = () =>
      [...host.querySelectorAll('button')].find((item) => item.textContent === 'Raise the limit…');
    await draw([start, ...read(1, 'a.py'), end('iteration_limit')]);
    expect(host.querySelector('.turn-end > span')?.textContent).toBe(
      'Smok reached the limit of steps for one message. The limit is 12 now.',
    );
    button()!.click();
    expect(raise).toHaveBeenCalledOnce();
    // It does not help one that was stuck, or that ended for another reason.
    const same = [1, 2, 3, 4].flatMap((id) => read(id, 'a.py'));
    await draw([start, ...same, end('iteration_limit')]);
    expect(button()).toBeUndefined();
    await draw([start, ...read(1, 'a.py'), end('cancelled')]);
    expect(button()).toBeUndefined();
  });

  it('tells an undo from going back to a checkpoint', async () => {
    const event = (data: SmokEvent['data']): SmokEvent => ({ type: 'checkpoint_restored', data });
    const events = [
      event({ id: 11, undone: true, paths: ['a.py', 'b.py'] }),
      event({ id: 12, restored: 3, paths: ['a.py'] }),
      event({ id: 4, paths: ['a.py'] }),
      // Those since the last message are drawn below its result instead.
      { type: 'turn_started', data: { prompt: 'Go on.' } },
      event({ id: 13, undone: true, paths: ['a.py'] }),
    ];
    await show(<Transcript events={events} pending={pending} />);
    expect([...host.querySelectorAll('.event-banner')].map((row) => row.textContent)).toEqual([
      'Undid checkpoint 11. 2 files are back to how they were.',
      'Went back to checkpoint 3. This is now checkpoint 12.',
      'Files were put back to how they were earlier.',
    ]);
  });

  it('folds several steps into one line that opens into all of them', async () => {
    const call = (id: string, path: string): SmokEvent => ({
      type: 'tool_call',
      data: { id, name: 'read_file', arguments: JSON.stringify({ path }) },
    });
    const result = (id: string): SmokEvent => ({ type: 'tool_result', data: { id, content: '' } });
    const summary = () => host.querySelector<HTMLElement>('.step-summary');
    const hidden = () => host.querySelector('.step-rows')?.hasAttribute('hidden');
    const one = [call('a', 'a.py'), result('a')];
    await show(<Transcript events={one} pending={pending} busy />);
    expect(summary()).toBeNull();
    expect(hidden()).toBe(false);
    const two = [...one, call('b', 'b.py')];
    await show(<Transcript events={two} pending={pending} busy />);
    expect(summary()?.textContent).toBe('Read 1 file');
    expect(hidden()).toBe(true);
    await show(<Transcript events={[...two, result('b')]} pending={pending} />);
    expect(summary()?.textContent).toBe('Read 2 files');
    act(() => summary()!.click());
    expect(hidden()).toBe(false);
  });

  it('offers to copy a finished answer but not one still being written', async () => {
    await show(<Transcript events={turn} pending={pending} busy />);
    const copyButtons = () =>
      [...host.querySelectorAll('.assistant-message')].map(
        (message) => !!message.querySelector('button[aria-label="Copy message"]'),
      );
    expect(copyButtons()).toEqual([true, false]);
    await show(<Transcript events={turn} pending={pending} />);
    expect(copyButtons()).toEqual([true, true]);
  });
});
