// @vitest-environment happy-dom
import { act, useEffect } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => vi.fn());
vi.mock('@/lib/api', async (original) => ({
  ...(await original<typeof import('@/lib/api')>()),
  api,
}));
import { useProjectWork, type ProjectWork } from './useProjectWork';

let root: Root;
const seen: { work?: ProjectWork } = {};
function Reader({ show }: { show: (work: ProjectWork) => void }) {
  const work = useProjectWork(true, true, '');
  useEffect(() => show(work), [show, work]);
  return null;
}
const show = (work: ProjectWork) => void (seen.work = work);
const revision = () => seen.work?.snapshot?.revision;
const wait = (ms: number) => act(async () => void (await vi.advanceTimersByTimeAsync(ms)));
beforeEach(() => {
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  vi.useFakeTimers();
  api.mockReset();
  root = createRoot(document.createElement('div'));
});
afterEach(async () => {
  await act(async () => root.unmount());
  vi.useRealTimers();
});

it('shows answers that take longer than the time between two questions', async () => {
  let count = 0;
  api.mockImplementation(
    () => new Promise((answer) => setTimeout(() => answer({ revision: ++count, runs: [] }), 9000)),
  );
  await act(async () => root.render(<Reader show={show} />));
  await wait(8000);
  expect(api).toHaveBeenCalledTimes(1);
  expect(revision()).toBeUndefined();
  await wait(1000);
  expect(revision()).toBe(1);
  await wait(12_000);
  expect(revision()).toBe(2);
  // Asking on purpose still goes out at once.
  const before = api.mock.calls.length;
  await act(async () => void seen.work?.refresh());
  expect(api).toHaveBeenCalledTimes(before + 1);
});
