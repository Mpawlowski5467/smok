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
