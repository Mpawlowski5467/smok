import { expect, type Page, type WebSocketRoute } from '@playwright/test';

export type FixtureEvent = { type: string; data: Record<string, any> };

/**
 * Opens a new, owned chat whose event socket is driven by the test. HTTP requests still
 * reach the fixture server unless a test routes them.
 */
export async function liveSession(page: Page) {
  const channels = new Map<string, { socket: WebSocketRoute; snapshot: Record<string, any> }>();
  // The server numbers every view of a chat and the page drops one older than it has.
  // Scripted updates are numbered between the server's whole numbers: newer than every
  // reply read so far, older than the next.
  let revision = 0;
  const seen = (view: Record<string, any>) => (revision = Math.max(revision, view.revision || 0));
  const next = () => (revision += 0.0001);
  await page.routeWebSocket('**/api/sessions/*/events', async (socket) => {
    const id = new URL(socket.url()).pathname.split('/').at(-2)!;
    const response = await page.request.get(`/api/sessions/${id}`);
    expect(response.ok()).toBe(true);
    const snapshot = { ...(await response.json()), busy: false, pending: [], events: [] };
    channels.set(id, { socket, snapshot });
    seen(snapshot);
    socket.send(JSON.stringify({ type: 'snapshot', data: snapshot }));
  });
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New task', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  const id = (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
  await expect.poll(() => channels.has(id)).toBe(true);
  const emit = (type: string, data: Record<string, any> = {}, number?: number) => {
    if (type === 'metadata') data = { revision: next(), ...data };
    if (type === 'snapshot') seen(data);
    channels.get(id)!.socket.send(JSON.stringify({ type, data, number }));
  };
  // The test, not the fixture server, owns this chat's turn state. The page also
  // re-reads the chat over HTTP after sending a prompt; a slow request must not report
  // the scripted turn as idle after the test has already started it.
  let busy = false;
  let kept: Record<string, any> = {};
  let held: { read: () => void; released: Promise<void> } | undefined;
  await page.route(new RegExp(`/api/sessions/${id}(/context)?$`), async (route) => {
    if (route.request().method() === 'DELETE') return route.fallback();
    const response = await route.fetch();
    if (!response.ok()) return route.fulfill({ response });
    const view = await response.json();
    seen(view);
    const json = { ...view, busy, ...kept };
    held?.read();
    await held?.released;
    await route.fulfill({ response, json });
  });
  return {
    id,
    emit,
    /** Break the connection, as when Smok restarts. The page connects again by itself. */
    drop: () => channels.get(id)!.socket.close(),
    /** Say this about the chat now, and in every reply from here on. */
    keep(data: Record<string, any>) {
      kept = { ...kept, ...data };
      emit('metadata', { id, busy, ...kept });
    },
    /** Keep replies that have been read from reaching the page until `release()`. */
    holdReplies() {
      let release!: () => void;
      const released = new Promise<void>((resolve) => (release = resolve));
      const read = new Promise<void>((resolve) => (held = { read: resolve, released }));
      return {
        read,
        release() {
          held = undefined;
          release();
        },
      };
    },
    /** Begin a turn as the server would announce it. */
    start(prompt = 'Inspect the fixture.') {
      const startedAt = Date.now() / 1000;
      busy = true;
      emit('metadata', { id, busy: true });
      emit('turn_started', { prompt, started_at: startedAt });
      emit('model_started', { model: 'local/gui-test' });
      return startedAt;
    },
    /** Everything at once. Steps up to number `last_event` are in it. */
    snapshot(events: FixtureEvent[], running = false, last_event = 0) {
      busy = running;
      const snapshot = { ...channels.get(id)!.snapshot, revision: next() };
      emit('snapshot', { ...snapshot, events, busy: running, last_event });
    },
    finish(reason = 'complete') {
      busy = false;
      emit('turn_finished', { reason, finished_at: Date.now() / 1000, seconds: 7 });
      emit('idle');
      emit('metadata', { id, busy: false });
    },
  };
}

/**
 * Wait until no chat is working. The server refuses model and settings changes while any
 * chat in the project is, and one from an earlier scenario still is for a moment after
 * its answer appears, while its changes are verified. Call it once the page is signed in.
 */
export async function waitForIdleSessions(page: Page) {
  await expect
    .poll(
      async () => {
        const response = await page.request.get('/api/sessions');
        expect(response.ok()).toBe(true);
        const rows: Record<string, any>[] = await response.json();
        return rows.filter((row) => row.busy).map((row) => row.id);
      },
      { message: 'chats still working from an earlier scenario', timeout: 10_000 },
    )
    .toEqual([]);
}

/** Release sessions the scenario left owned so later specs stay under the ownership limit. */
export async function releaseIdleSessions(page: Page) {
  // A reply that is still being passed on when a scenario ends is no failure of it.
  await page.unrouteAll({ behavior: 'ignoreErrors' });
  const response = await page.request.get('/api/sessions');
  if (!response.ok()) return;
  for (const row of await response.json()) {
    if (row.owned && !row.busy)
      await page.request.delete(`/api/sessions/${row.id}`, {
        headers: { origin: 'http://127.0.0.1:38765' },
      });
  }
}
