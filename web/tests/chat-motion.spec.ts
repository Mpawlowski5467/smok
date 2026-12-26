import { expect, test, type Page } from '@playwright/test';
import { newTask } from './support/frame';
import { releaseIdleSessions } from './support/live-session';

async function newChat(page: Page) {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await newTask(page);
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
}

const state = (page: Page) => page.locator('.task-state');

test.afterEach(async ({ page }) => releaseIdleSessions(page));

test('a finished task says how it ended, and still says so after a reload', async ({ page }) => {
  await newChat(page);
  await expect(page.getByRole('heading', { name: 'What should we work on?' })).toBeVisible();
  // Nothing has happened yet, so there is nothing to say about how it went.
  await expect(state(page)).toHaveCount(0);
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('Say hello for the motion check.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(state(page)).toHaveText('Answered');
  const id = await page.locator('.session-row.selected').getAttribute('data-session-id');
  const row = page.locator(`[data-session-id="${id}"]`);
  await expect(row).toContainText('Answered');
  await page.reload();
  await expect(page.getByText('The workspace is ready.', { exact: true }).last()).toBeVisible();
  await expect(state(page)).toHaveText('Answered');
  await newTask(page);
  await expect(page.getByRole('heading', { name: 'What should we work on?' })).toBeVisible();
  await expect(state(page)).toHaveCount(0);
  await expect(row).toContainText('Answered');
});

test('reduced motion keeps new tasks and their answers still', async ({ page }) => {
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await newChat(page);
  await expect(page.getByRole('heading', { name: 'What should we work on?' })).toBeVisible();
  const moves = (selector: string) =>
    page
      .locator(selector)
      .first()
      .evaluate((node) => getComputedStyle(node).animationName);
  expect(await moves('.chat-content')).toBe('none');
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('A quiet completion.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(state(page)).toHaveText('Answered');
  expect(await moves('.assistant-message')).toBe('none');
});

test('stopping while Smok waits for an answer says it was stopped', async ({ page }) => {
  await newChat(page);
  await page
    .getByRole('textbox', { name: 'Message Smok' })
    .fill('Please edit hello.py for this cancellation check.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Accept change', exact: true })).toBeVisible();
  await expect(state(page)).toHaveText('Waiting for you');
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
  await expect(state(page)).toHaveText('Stopped');
});
