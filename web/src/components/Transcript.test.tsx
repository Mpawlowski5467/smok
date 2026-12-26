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
