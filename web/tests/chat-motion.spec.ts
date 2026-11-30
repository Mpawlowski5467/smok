import { expect, test, type Page } from '@playwright/test';

async function newChat(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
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

test('a live reply gets a completion moment; history and navigation do not replay it', async ({
  page,
}) => {
  await newChat(page);
  await expect(page.getByRole('heading', { name: 'Give your next idea a spark.' })).toBeVisible();
  await expect(page.getByText('Response complete', { exact: false })).toHaveCount(0);
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('Say hello for the motion check.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(page.locator('.chat-complete')).toBeVisible();
  await page.getByRole('button', { name: 'Dismiss completion' }).click();
  await expect(page.locator('.chat-complete')).toHaveCount(0);
  await page.reload();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(page.locator('.chat-complete')).toHaveCount(0);
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Give your next idea a spark.' })).toBeVisible();
  await expect(page.locator('.chat-complete')).toHaveCount(0);
});

test('reduced motion keeps new chats and completion feedback still', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await newChat(page);
  await expect(page.getByRole('heading', { name: 'Give your next idea a spark.' })).toBeVisible();
  expect(
    await page.locator('.chat-content').evaluate((node) => getComputedStyle(node).animationName),
  ).toBe('none');
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('A quiet completion.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.locator('.chat-complete')).toBeVisible();
  expect(
    await page.locator('.chat-complete').evaluate((node) => getComputedStyle(node).animationName),
  ).toBe('none');
  await expect(page.locator('.completion-mark i').first()).toBeHidden();
});

test('stopping a turn while awaiting approval does not celebrate completion', async ({ page }) => {
  await newChat(page);
  await page
    .getByRole('textbox', { name: 'Message Smok' })
    .fill('Please edit hello.py for this cancellation check.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Accept change', exact: true })).toBeVisible();
  await page.getByRole('button', { name: 'Stop turn', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Stop turn', exact: true })).toHaveCount(0);
  await expect(page.locator('.chat-complete')).toHaveCount(0);
});
