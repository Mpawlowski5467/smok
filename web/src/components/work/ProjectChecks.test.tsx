// @vitest-environment happy-dom
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { expect, it, vi } from 'vitest';
import type { WorkbenchSnapshot } from '@/lib/api';
import { WorkContext } from '@/hooks/useProjectWork';
import { KeptChecks } from './ProjectChecks';

it('gives a kept check the longest time the server allows', async () => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  const host = document.body.appendChild(document.createElement('div'));
  const root = createRoot(host);
  const snapshot = {
    revision: 1,
    runs: [],
    promises: [{ id: 'kept', title: 'Tests pass', check: 'npm test', approved: true }],
  } as unknown as WorkbenchSnapshot;
  const launch = vi.fn().mockResolvedValue(undefined);
  const work = { snapshot, issue: '', refresh: vi.fn(), change: vi.fn() };
  const actions = { sessionId: 's', blocked: '', launch, openExperiment: vi.fn() };
  await act(async () =>
    root.render(
      <WorkContext value={work}>
        <KeptChecks snapshot={snapshot} actions={actions} />
      </WorkContext>,
    ),
  );
  await act(async () =>
    host.querySelector<HTMLElement>('[aria-label="Run Tests pass now"]')!.click(),
  );
  expect(launch).toHaveBeenCalledWith('promise', {
    promise_id: 'kept',
    command: 'npm test',
    timeout_seconds: 120,
  });
  await act(async () => root.unmount());
  host.remove();
});
