import { expect, test, type Page } from '@playwright/test';
import { newTask, showPart } from './support/frame';

const origin = 'http://127.0.0.1:38765';

async function freshChat(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toHaveCount(1);
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await newTask(page);
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  return (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
}

test.afterEach(async ({ page }) => {
  const response = await page.request.get('/api/sessions');
  if (!response.ok()) return;
  for (const session of await response.json()) {
    if (session.owned)
      await page.request.delete(`/api/sessions/${session.id}`, { headers: { origin } });
  }
});

test('task previews work on hover and keyboard focus without generating a summary', async ({
  page,
}) => {
  const id = await freshChat(page);
  const actions: string[] = [];
  page.on('request', (request) => {
    if (request.method() === 'POST' && request.url().includes('/actions'))
      actions.push(request.url());
  });
  const prompt = 'Keep a small summary of this task.';
  await page.getByRole('textbox', { name: 'Message Smok', exact: true }).fill(prompt);
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
  await page.reload();
  const row = page.locator(`[data-session-id="${id}"]`);
  // Scrolling the list puts a preview away, so bring the row into view before pointing at it.
  await row.scrollIntoViewIfNeeded();
  await row.hover();
  await expect(page.getByRole('tooltip')).toContainText(prompt);
  await expect(page.getByRole('tooltip')).toContainText('The workspace is ready.');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('tooltip')).toHaveCount(0);
  await row.focus();
  await expect(row).toHaveAttribute('aria-describedby', 'chat-summary-preview');
  await expect(page.getByRole('tooltip')).toContainText('Answered');
  await page.keyboard.press('Escape');
  await expect(page.getByRole('tooltip')).toHaveCount(0);
  expect(actions).toHaveLength(1);
});

test('a preview is shown to its last line, also where the window is low', async ({ page }) => {
  const id = await freshChat(page);
  // The page knows the open task better than the list does, so point at another one.
  await freshChat(page);
  const long = 'The amounts are rounded up to whole packs, and the list is in order. ';
  const outcomes = ['write_file', 'run_shell', 'edit_file'].map((name) => ({ name, ok: true }));
  const summary = { request: long.repeat(4), reply: long.repeat(4), outcomes };
  const filled = (rows: Record<string, any>[]) =>
    rows.map((row) =>
      row.id === id ? { ...row, title: long.repeat(2).slice(0, 90), summary } : row,
    );
  await page.route(/\/api\/(bootstrap|sessions)$/, async (route) => {
    if (route.request().method() !== 'GET') return route.fallback();
    const response = await route.fetch();
    const found = await response.json();
    const json = Array.isArray(found)
      ? filled(found)
      : { ...found, sessions: filled(found.sessions) };
    await route.fulfill({ response, json });
  });
  for (const height of [900, 480]) {
    await page.setViewportSize({ width: 1280, height });
    await page.goto('/');
    const row = page.locator(`[data-session-id="${id}"]`);
    await row.scrollIntoViewIfNeeded();
    await expect(row).toContainText('The amounts are rounded');
    await row.hover();
    const preview = page.getByRole('tooltip');
    await expect(preview).toBeVisible();
    // The last line says how the task stands. It used to be cut off below 320 pixels.
    await expect(preview.locator('small')).toBeInViewport({ ratio: 1 });
    const [cut, bottom] = await preview.evaluate((element) => [
      element.scrollHeight - element.clientHeight,
      window.innerHeight - element.getBoundingClientRect().bottom,
    ]);
    expect(cut, `at ${height}`).toBeLessThanOrEqual(0);
    expect(bottom, `at ${height}`).toBeGreaterThanOrEqual(11);
    await page.mouse.move(700, 20);
  }
});

test('a launch link opened in the same tab connects without a reload', async ({ page }) => {
  const id = await freshChat(page);
  const open = (token: string) =>
    page.evaluate((token) => {
      Object.assign(window, { before: true });
      location.hash = `token=${token}`;
    }, token);
  const before = () => page.evaluate(() => 'before' in window);
  // A link from another start of Smok says so and takes nothing away.
  await open('from-yesterday');
  await expect(page.getByText('Invalid launch token.')).toBeVisible();
  await expect.poll(() => new URL(page.url()).hash).toBe('');
  expect(await before()).toBe(true);
  await expect(page.locator(`[data-session-id="${id}"]`)).toHaveClass(/selected/);

  // As after a restart of Smok: the browser is no longer signed in.
  await page.context().clearCookies();
  const loaded = page.waitForEvent('load');
  await open('browser-test');
  await loaded;
  expect(await before()).toBe(false);
  await expect(page.locator('.session-row.selected')).toHaveCount(1);
  await expect(page.getByText('Invalid launch token.')).toHaveCount(0);
  expect(new URL(page.url()).hash).toBe('');
});

test('continuing a saved task keeps its result in sight', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1440, height: 720 });
  const id = await freshChat(page);
  await page.route(`**/api/sessions/${id}/verification`, (route) =>
    route.fulfill({
      json: {
        action: 'prompt',
        checkpoint: null,
        changed_files: ['app.py'],
        unmade: ['tests/test_app.py'],
        diff: '',
        completion: 'complete',
        final_bytes_verified: false,
        checks: [],
        detail: '',
        busy: false,
      },
    }),
  );
  await page
    .getByRole('textbox', { name: 'Message Smok', exact: true })
    .fill('Look at this list.\n' + 'One more line.\n'.repeat(40));
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  const result = page.locator('.result-card');
  await expect(result).toBeInViewport({ ratio: 0.95, timeout: 15000 });
  await page.request.delete(`/api/sessions/${id}`, { headers: { origin } });
  await page.goto('/');
  await page.locator(`[data-session-id="${id}"]`).click();
  await expect(result).toBeInViewport({ ratio: 0.95 });
  // The result is gone while the task is being opened. When rows above it get shorter at the
  // moment it returns, the browser moves the conversation up and says so. No reader did that.
  await page.evaluate(() => {
    let gone = false;
    new MutationObserver(() => {
      const shown = !!document.querySelector('.result-card');
      if (shown && gone) {
        const area = document.querySelector('.chat-scroll')!;
        area.scrollTop -= 1;
        area.dispatchEvent(new Event('scroll'));
        Object.assign(window, { reported: true });
      }
      gone = !shown;
    }).observe(document.body, { childList: true, subtree: true });
  });
  await page.getByRole('button', { name: 'Continue here', exact: true }).click();
  await expect.poll(() => page.evaluate(() => 'reported' in window)).toBe(true);
  await expect(page.getByRole('button', { name: 'Continue here', exact: true })).toHaveCount(0);
  await expect(result).toBeInViewport({ ratio: 0.95 });
  await expect(page.getByRole('button', { name: 'Go to the newest' })).toHaveCount(0);
  await page.screenshot({ path: testInfo.outputPath('continued.png'), animations: 'disabled' });
});

test('a task that was never started opens ready to write in', async ({ page }) => {
  const id = await freshChat(page);
  // As after a restart: the task is only a saved one now.
  const released = await page.request.delete(`/api/sessions/${id}`, { headers: { origin } });
  expect(released.ok()).toBe(true);
  const message = page.getByRole('textbox', { name: 'Message Smok', exact: true });
  const row = page.locator(`[data-session-id="${id}"]`);
  await page.goto('/');
  await expect(page.locator('.session-row.selected')).toHaveCount(1);
  await row.click();
  await expect(row).toHaveAttribute('aria-current', 'page');
  await expect(message).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Continue here', exact: true })).toHaveCount(0);

  // Where it can't be opened, such as one that a terminal has open, the page still offers it.
  await page.request.delete(`/api/sessions/${id}`, { headers: { origin } });
  await page.route('**/api/sessions', (route) =>
    route.request().method() === 'POST'
      ? route.fulfill({ status: 400, json: { detail: 'This session is open elsewhere.' } })
      : route.fallback(),
  );
  await page.goto('/');
  await expect(page.locator('.session-row.selected')).toHaveCount(1);
  await row.click();
  await expect(page.getByRole('button', { name: 'Continue here', exact: true })).toBeVisible();
  await expect(page.getByText('This session is open elsewhere.')).toHaveCount(0);
});

test('moving the selected task to the Trash keeps its journal and Undo restores it', async ({
  page,
}) => {
  const id = await freshChat(page);
  await page
    .getByRole('textbox', { name: 'Message Smok', exact: true })
    .fill('Retain this transcript.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
  const before = await page.request.get(`/api/sessions/${id}`).then((response) => response.json());
  await page.locator(`[data-session-id="${id}"]`).hover();
  await page.locator(`[data-trash-session-id="${id}"]`).click();
  await expect(page.locator(`[data-session-id="${id}"]`)).toHaveCount(0);
  await expect(page.locator('.session-row.selected')).toHaveCount(1);
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute('data-session-id', id);
  await expect(page.getByRole('status').filter({ hasText: 'Moved to the Trash.' })).toBeVisible();
  const trashed = await page.request.get('/api/sessions/trash').then((response) => response.json());
  expect(trashed.some((row: any) => row.id === id)).toBe(true);
  const retained = await page.request
    .get(`/api/sessions/${id}`)
    .then((response) => response.json());
  expect(retained.state.messages).toEqual(before.state.messages);
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(page.locator(`[data-session-id="${id}"]`)).toHaveCount(1);
  await page.locator(`[data-session-id="${id}"]`).click();
  await expect(page.getByText('Retain this transcript.', { exact: true }).last()).toBeVisible();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
});

test('Trash remains available after reload and restoring a task preserves its summary', async ({
  page,
}) => {
  const id = await freshChat(page);
  await page
    .getByRole('textbox', { name: 'Message Smok', exact: true })
    .fill('Restore me after reload.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
  await page.locator(`[data-session-id="${id}"]`).hover();
  await page.locator(`[data-trash-session-id="${id}"]`).click();
  await expect(page.locator(`[data-session-id="${id}"]`)).toHaveCount(0);
  await page.reload();
  await page.getByRole('button', { name: 'Trash', exact: true }).click();
  await expect(page.getByRole('dialog')).toContainText('Restore me after reload.');
  await expect(page.getByRole('dialog')).toContainText('The workspace is ready.');
  await page
    .getByRole('button', { name: 'Restore task: Restore me after reload.', exact: true })
    .click();
  await expect(
    page.getByRole('button', { name: 'Restore task: Restore me after reload.', exact: true }),
  ).toHaveCount(0);
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await expect(page.locator(`[data-session-id="${id}"]`)).toHaveCount(1);
});

test('a working task cannot be deleted and a rejected delete leaves the current task usable', async ({
  page,
}) => {
  const id = await freshChat(page);
  await page.route(`**/api/sessions/${id}/trash`, (route) =>
    route.fulfill({ status: 409, json: { detail: 'Chat is open in another Smok process.' } }),
  );
  await page.locator(`[data-session-id="${id}"]`).hover();
  await page.locator(`[data-trash-session-id="${id}"]`).click();
  await expect(page.getByRole('alert')).toContainText('Chat is open in another Smok process.');
  await expect(page.locator('.session-row.selected')).toHaveAttribute('data-session-id', id);
  await expect(page.getByRole('textbox', { name: 'Message Smok', exact: true })).toBeEnabled();
  await page
    .getByRole('textbox', { name: 'Message Smok', exact: true })
    .fill('Please edit hello.py from before to after.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Accept change', exact: true })).toBeVisible();
  await expect(page.locator(`[data-trash-session-id="${id}"]`)).toBeDisabled();
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  await expect(page.locator(`[data-trash-session-id="${id}"]`)).toBeEnabled();
});

test('mobile preview and Trash controls are reachable without horizontal overflow', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const id = await freshChat(page);
  await showPart(page, 'Tasks');
  const item = page
    .locator('.session-item')
    .filter({ has: page.locator(`[data-session-id="${id}"]`) });
  await item.getByRole('button', { name: 'Preview task: New task', exact: true }).click();
  await expect(page.getByRole('tooltip')).toBeInViewport();
  await expect(page.getByRole('tooltip')).toContainText('No messages yet.');
  await page.keyboard.press('Escape');
  await item.locator(`[data-trash-session-id="${id}"]`).click();
  await expect(page.getByRole('status').filter({ hasText: 'Moved to the Trash.' })).toBeVisible();
  await page.getByRole('button', { name: 'Trash', exact: true }).click();
  await expect(page.getByRole('dialog')).toBeInViewport();
  await expect(
    page.getByRole('button', { name: 'Restore task: New task', exact: true }),
  ).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({ path: test.info().outputPath('chat-trash-mobile.png'), fullPage: true });
});
