import { expect, test, type Page, type WebSocketRoute } from '@playwright/test';

type Event = { type: string; data: Record<string, any> };

async function activityFixture(page: Page) {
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
  return {
    emit,
    start() {
      const startedAt = Date.now() / 1000;
      emit('metadata', { id, busy: true });
      emit('turn_started', {
        prompt: 'Inspect the activity fixture.',
        started_at: startedAt,
      });
      emit('model_started', { model: 'local/gui-test' });
      return startedAt;
    },
    snapshot(events: Event[], busy = false) {
      emit('snapshot', { ...channels.get(id)!.snapshot, events, busy });
    },
    finish(reason = 'complete') {
      emit('turn_finished', { reason, finished_at: Date.now() / 1000, seconds: 7 });
      emit('idle');
    },
  };
}

test.afterEach(async ({ page }) => {
  const response = await page.request.get('/api/sessions');
  if (!response.ok()) return;
  for (const row of await response.json()) {
    if (row.owned && !row.busy)
      await page.request.delete(`/api/sessions/${row.id}`, {
        headers: { origin: 'http://127.0.0.1:38765' },
      });
  }
});

test('live activity follows reasoning, tool execution, and the response without duplicating text', async ({
  page,
}, testInfo) => {
  const fixture = await activityFixture(page);
  const panel = page.getByLabel('Run activity', { exact: true });
  fixture.start();
  await expect(panel).toHaveAttribute('data-phase', 'waiting');
  await expect(panel.locator('.activity-track')).toBeVisible();
  fixture.emit('reasoning_delta', {
    text: 'I will inspect the entry point first.',
    kind: 'summary',
  });
  await expect(panel).toHaveAttribute('data-phase', 'thinking');
  await panel.locator('summary').first().click();
  await expect(panel.locator('.activity-notes')).toContainText(
    'I will inspect the entry point first.',
  );
  await expect(page.locator('.assistant-message')).toHaveCount(0);

  fixture.emit('tool_call', {
    id: 'read-activity',
    name: 'read_file',
    arguments: '{"path":"hello.py"}',
  });
  await expect(panel).toHaveAttribute('data-phase', 'working');
  await expect(panel.locator('.activity-timeline')).toContainText('hello.py');
  await expect(page.locator('.tool-call .tool-status')).toContainText('Working');
  await page.screenshot({
    path: testInfo.outputPath('activity-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });
  fixture.emit('tool_result', { id: 'read-activity', content: 'before\n', is_error: false });
  await expect(page.locator('.tool-call .tool-status')).toContainText('Done');
  fixture.emit('text_delta', { text: 'The entry point looks ready.' });
  await expect(panel).toHaveAttribute('data-phase', 'writing');
  await expect(page.locator('.assistant-message')).toContainText('The entry point looks ready.');
  await expect(page.locator('.assistant-message')).not.toContainText('I will inspect');
  fixture.finish();
  await expect(panel).toHaveAttribute('data-phase', 'complete');
  await expect(page.locator('.chat-complete')).toBeVisible();
  await panel.locator('summary').first().click();
  await expect(panel.locator('.activity-notes')).toBeHidden();
});

test('approval pauses activity and cancellation never celebrates or leaves a tool working', async ({
  page,
}) => {
  const fixture = await activityFixture(page);
  const panel = page.getByLabel('Run activity', { exact: true });
  fixture.start();
  fixture.emit('tool_call', {
    id: 'edit-activity',
    name: 'edit_file',
    arguments: '{"path":"hello.py"}',
  });
  fixture.emit('approval_pending', {
    request_id: 'approval-activity',
    name: 'edit_file',
    path: 'hello.py',
    arguments: { path: 'hello.py' },
  });
  await expect(panel).toHaveAttribute('data-phase', 'approval');
  fixture.emit('approval_closed', { request_id: 'approval-activity' });
  fixture.finish('cancelled');
  await expect(panel).toHaveAttribute('data-phase', 'stopped');
  await expect(page.locator('.chat-complete')).toHaveCount(0);
  await expect(page.locator('.tool-call .tool-status')).not.toContainText('Working');
});

test('restored snapshots preserve activity without replaying entrances or completion celebrations', async ({
  page,
}) => {
  const fixture = await activityFixture(page);
  const startedAt = Date.now() / 1000 - 30;
  fixture.snapshot([
    { type: 'turn_started', data: { prompt: 'A saved activity run.', started_at: startedAt } },
    { type: 'reasoning_delta', data: { text: 'Saved provider summary.', kind: 'summary' } },
    { type: 'text_delta', data: { text: 'A saved answer.' } },
    { type: 'turn_finished', data: { reason: 'complete', finished_at: startedAt + 5, seconds: 5 } },
  ]);
  await expect(page.locator('.assistant-message')).toContainText('A saved answer.');
  await expect(page.locator('.chat-complete')).toHaveCount(0);
  expect(
    await page
      .locator('.assistant-message')
      .evaluate((node) => getComputedStyle(node).animationName),
  ).toBe('none');
  const panel = page.getByLabel('Run activity', { exact: true });
  await expect(panel).toHaveAttribute('data-phase', 'complete');
  await panel.locator('summary').first().click();
  await expect(panel.locator('.activity-notes')).toContainText('Saved provider summary.');
});

test('an expanded tool stays open when a reconnect snapshot adds its result', async ({ page }) => {
  const fixture = await activityFixture(page);
  const startedAt = fixture.start();
  const call = { id: 'read-snapshot', name: 'read_file', arguments: '{"path":"hello.py"}' };
  fixture.emit('tool_call', call);
  const tool = page.locator('.tool-call').first();
  await tool.locator('summary').click();
  await expect(tool).toHaveJSProperty('open', true);
  const result = { id: 'read-snapshot', content: 'Snapshot file contents.', is_error: false };
  fixture.emit('tool_result', result);
  fixture.snapshot(
    [
      {
        type: 'turn_started',
        data: { prompt: 'Inspect the activity fixture.', started_at: startedAt },
      },
      { type: 'model_started', data: { model: 'local/gui-test' } },
      { type: 'tool_call', data: call },
      { type: 'tool_result', data: result },
    ],
    true,
  );
  await expect(tool).toHaveJSProperty('open', true);
  await expect(tool.getByText('Snapshot file contents.', { exact: true })).toBeVisible();
  expect(await tool.evaluate((node) => getComputedStyle(node).animationName)).toBe('none');
});

test('reduced motion keeps live activity still and readable on mobile', async ({
  page,
}, testInfo) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  const fixture = await activityFixture(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Close context panel', exact: true }).click();
  fixture.start();
  fixture.emit('reasoning_delta', {
    text: 'Inspecting src/a-very-long-directory-name/another-long-directory-name/the-entry-point.ts before checking its callers.',
    kind: 'summary',
  });
  const panel = page.getByLabel('Run activity', { exact: true });
  await expect(panel).toHaveAttribute('data-phase', 'thinking');
  await panel.locator('summary').first().click();
  await expect(panel.locator('.activity-notes')).toBeVisible();
  const dragon = panel.locator('.activity-dragon img');
  expect(await dragon.evaluate((node) => getComputedStyle(node).animationName)).toBe('none');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  await page.screenshot({
    path: testInfo.outputPath('activity-mobile-reduced-motion.png'),
    fullPage: true,
    animations: 'disabled',
  });
  fixture.finish();
  await expect(page.locator('.chat-complete')).toBeVisible();
  expect(
    await page.locator('.chat-complete').evaluate((node) => getComputedStyle(node).animationName),
  ).toBe('none');
});

test('a failed run retains its error state without a success celebration', async ({ page }) => {
  const fixture = await activityFixture(page);
  fixture.start();
  fixture.emit('error', { message: 'Fixture provider disconnected.' });
  fixture.finish('error');
  await expect(page.getByLabel('Run activity', { exact: true })).toHaveAttribute(
    'data-phase',
    'error',
  );
  await expect(page.locator('.chat-complete')).toHaveCount(0);
  await expect(page.getByRole('alert')).toContainText('Fixture provider disconnected.');
});
