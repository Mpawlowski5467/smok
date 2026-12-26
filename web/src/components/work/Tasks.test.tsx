// @vitest-environment happy-dom
import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SessionView, SmokEvent, WorkbenchSnapshot, WorkbenchTask } from '@/lib/api';
import { WorkContext } from '@/hooks/useProjectWork';

const renders = vi.hoisted(() => ({ rows: 0 }));
vi.mock('../RequiredChecks', async (original) => {
  const actual = await original<typeof import('../RequiredChecks')>();
  return {
    ...actual,
    // It sits in a task's row, so it is drawn whenever the page is.
    RequiredChecks: (props: Parameters<typeof actual.RequiredChecks>[0]) => {
      renders.rows++;
      return <actual.RequiredChecks {...props} />;
    },
  };
});
import { WorkPage } from './WorkPage';

let host: HTMLElement;
let root: Root;
const show = (node: ReactNode) => act(async () => root.render(node));
beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  renders.rows = 0;
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

const task: WorkbenchTask = {
  id: 'checked',
  title: 'Update parser',
  status: 'needs_review',
  dependencies: [],
  steps: [],
  required_checks: ['pytest -q'],
  verification_stale: true,
  receipt: { required_checks: [{ command: 'pytest -q', status: 'passed' }] },
};
const snapshot: WorkbenchSnapshot = {
  revision: 1,
  scope: { level: 'small_repair', constraints: [] },
  tasks: [task],
  decisions: [],
  promises: [],
  consumers: [],
  annotations: [],
  outcomes: [],
  experiments: [],
  runs: [],
};
const nothing = () => {};
const work = { snapshot, issue: '', refresh: async () => {}, change: async () => {} };
const stable = {
  target: { page: 'tasks' as const },
  view: { id: 's1', owned: true, busy: true, state: null, events: [], pending: [] },
  models: [],
  sessions: [],
  idle: false,
  act: async () => {},
  launch: async () => ({}),
  open: nothing,
  select: nothing,
  back: nothing,
  notice: null,
  asks: null,
  reviewOpen: false,
  reviewButton: { current: null },
  onReview: nothing,
  onSessions: nothing,
  onResume: nothing,
  onStop: nothing,
};
const page = (events: SmokEvent[], value = work) => (
  <WorkContext.Provider value={value}>
    <WorkPage
      {...stable}
      view={stable.view as unknown as SessionView}
      events={events}
      // A new function each time, as the app gives it.
      onBuild={() => {}}
    />
  </WorkContext.Provider>
);

describe('Tasks and notes', () => {
  it('tells the last result from the checks that are still needed', async () => {
    await show(page([]));
    const text = host.textContent;
    expect(text).toContain('From the last attempt. Files changed since, so it no longer counts.');
    expect(text).toContain('pytest -q');
    expect(text).toContain('1 of 1 passed');
    expect(text).toContain('These have to pass again when you continue it in Build.');
  });

  it('is not drawn again for each word of an answer, only for what it shows', async () => {
    const drawn = (events: SmokEvent[], value = work) => show(page(events, value));
    await drawn([]);
    const settled = renders.rows;
    expect(settled).toBeGreaterThan(0);
    await drawn([{ type: 'text_delta', data: { text: 'one' } } as SmokEvent]);
    await drawn([{ type: 'text_delta', data: { text: 'one two' } } as SmokEvent]);
    expect(renders.rows).toBe(settled);
    const changed = { ...snapshot, revision: 2, tasks: [{ ...task, title: 'Update lexer' }] };
    await drawn([], { ...work, snapshot: changed });
    expect(renders.rows).toBeGreaterThan(settled);
    expect(host.textContent).toContain('Update lexer');
  });
});
