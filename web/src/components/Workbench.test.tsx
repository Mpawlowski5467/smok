// @vitest-environment happy-dom
import { act, type ReactNode } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SessionView, WorkbenchSnapshot } from '@/lib/api';

const renders = vi.hoisted(() => ({ header: 0 }));
const snapshot: WorkbenchSnapshot = {
  revision: 1,
  scope: { level: 'small_repair', constraints: [] },
  tasks: [],
  decisions: [],
  promises: [],
  consumers: [],
  annotations: [],
  outcomes: [],
  experiments: [],
  runs: [],
};
vi.mock('@/lib/api', async (original) => ({
  ...(await original<typeof import('@/lib/api')>()),
  api: vi.fn(async () => snapshot),
}));
// The refresh icon sits in the panel header and renders whenever the panel does.
vi.mock('lucide-react', async (original) => ({
  ...(await original<typeof import('lucide-react')>()),
  RefreshCw: () => {
    renders.header++;
    return <svg />;
  },
}));
import { Workbench } from './Workbench';

let host: HTMLElement;
let root: Root;
const show = (node: ReactNode) => act(async () => root.render(node));
beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  renders.header = 0;
  host = document.body.appendChild(document.createElement('div'));
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

const session = {
  id: 's1',
  title: 'Fixture',
  owned: true,
  busy: true,
  state: null,
  events: [],
  pending: [],
} as SessionView;
const stable = {
  session,
  sessions: [],
  models: [],
  onClose: () => {},
  onRefresh: async () => {},
  onNavigate: () => {},
  onStop: async () => {},
  onVerification: () => {},
};

describe('Workbench', () => {
  it('distinguishes the last result from the checks required to continue a task', async () => {
    snapshot.tasks.push({
      id: 'checked',
      title: 'Update parser',
      status: 'needs_review',
      dependencies: [],
      steps: [],
      required_checks: ['pytest -q'],
      verification_stale: true,
      receipt: { required_checks: [{ command: 'pytest -q', status: 'passed' }] },
    });
    try {
      await show(<Workbench {...stable} activityKey="7:idle:" failed={false} />);
      const task = document.getElementById('wb-task-checked')?.textContent;
      expect(task).toContain('Last attempt');
      expect(task).toContain('pytest -q');
      expect(task).toContain('1 of 1 passed');
      expect(task).toContain('Evidence is stale');
      expect(task).toContain('Continue in Build to require these checks again');
    } finally {
      snapshot.tasks.pop();
    }
  });

  it('does not re-render when the workspace re-renders with the same props', async () => {
    await show(<Workbench {...stable} activityKey="5:text_delta:0" failed={false} />);
    expect(document.body.textContent).toContain('Working');
    const settled = renders.header;
    expect(settled).toBeGreaterThan(0);
    // What a streamed token looks like from here: the same props again.
    await show(<Workbench {...stable} activityKey="5:text_delta:0" failed={false} />);
    await show(<Workbench {...stable} activityKey="5:text_delta:0" failed={false} />);
    expect(renders.header).toBe(settled);
  });

  it('re-renders when the session advances or fails', async () => {
    await show(<Workbench {...stable} activityKey="5:text_delta:0" failed={false} />);
    const settled = renders.header;
    await show(<Workbench {...stable} activityKey="6:tool_call:" failed={false} />);
    expect(renders.header).toBeGreaterThan(settled);
    await show(
      <Workbench {...stable} session={{ ...session, busy: false }} activityKey="7:error:" failed />,
    );
    expect(document.body.textContent).toContain('Review a failure');
  });
});
