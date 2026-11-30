import { expect, type Page, type WebSocketRoute } from '@playwright/test';

export type FixtureEvent = { type: string; data: Record<string, any> };

/**
 * Opens a new, owned chat whose event socket is driven by the test. HTTP requests still
 * reach the fixture server unless a test routes them.
 */
export async function liveSession(page: Page) {
  const channels = new Map<string, { socket: WebSocketRoute; snapshot: Record<string, any> }>();
  await page.routeWebSocket('**/api/sessions/*/events', async (socket) => {
    const id = new URL(socket.url()).pathname.split('/').at(-2)!;
    const response = await page.request.get(`/api/sessions/${id}`);
    expect(response.ok()).toBe(true);
    const snapshot = { ...(await response.json()), busy: false, pending: [], events: [] };
    channels.set(id, { socket, snapshot });
    socket.send(JSON.stringify({ type: 'snapshot', data: snapshot }));
  });
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  const id = (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
  await expect.poll(() => channels.has(id)).toBe(true);
  const emit = (type: string, data: Record<string, any> = {}) =>
    channels.get(id)!.socket.send(JSON.stringify({ type, data }));
  // The test, not the fixture server, owns this chat's turn state. The page also
  // re-reads the chat over HTTP after sending a prompt; a slow reply must not report
  // the scripted turn as idle after the test has already started it.
  let busy = false;
  await page.route(`**/api/sessions/${id}`, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const response = await route.fetch();
    await route.fulfill({ response, json: { ...(await response.json()), busy } });
  });
  return {
    id,
    emit,
    /** Begin a turn as the server would announce it. */
    start(prompt = 'Inspect the fixture.') {
      const startedAt = Date.now() / 1000;
      busy = true;
      emit('metadata', { id, busy: true });
      emit('turn_started', { prompt, started_at: startedAt });
      emit('model_started', { model: 'local/gui-test' });
      return startedAt;
    },
    snapshot(events: FixtureEvent[], running = false) {
      busy = running;
      emit('snapshot', { ...channels.get(id)!.snapshot, events, busy: running });
    },
    finish(reason = 'complete') {
      busy = false;
      emit('turn_finished', { reason, finished_at: Date.now() / 1000, seconds: 7 });
      emit('idle');
    },
  };
}

/** Release sessions the scenario left owned so later specs stay under the ownership limit. */
export async function releaseIdleSessions(page: Page) {
  const response = await page.request.get('/api/sessions');
  if (!response.ok()) return;
  for (const row of await response.json()) {
    if (row.owned && !row.busy)
      await page.request.delete(`/api/sessions/${row.id}`, {
        headers: { origin: 'http://127.0.0.1:38765' },
      });
  }
}
