import { expect, test } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';
import { closeReview, openReview } from './support/review';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

test('the transcript is a polite log that holds back a paragraph still being written', async ({
  page,
}) => {
  const session = await liveSession(page);
  session.start('Describe the project.');
  const log = page.getByRole('log', { name: 'Conversation' });
  await expect(log).toBeVisible();
  await expect(log).toHaveAttribute('aria-busy', 'false');
  session.emit('text_delta', { text: 'The project ' });
  await expect(log).toHaveAttribute('aria-busy', 'true');
  session.emit('text_delta', { text: 'has one file.' });
  await expect(log.locator('.assistant-message')).toContainText('The project has one file.');
  // The working indicator announces its state politely.
  await expect(page.getByLabel('Run activity', { exact: true }).getByRole('status')).toHaveText(
    'Writing the answer',
  );
  session.finish();
  await expect(log).toHaveAttribute('aria-busy', 'false');
  await expect(page.getByLabel('Run activity', { exact: true }).getByRole('status')).toHaveText(
    'Finished',
  );
});

test('mode buttons report their pressed state and the context meter its value', async ({
  page,
}) => {
  await liveSession(page);
  const mode = page.getByRole('group', { name: 'How Smok works' });
  const build = mode.getByRole('button', { name: 'Build', exact: true });
  const plan = mode.getByRole('button', { name: 'Plan', exact: true });
  await expect(build).toHaveAttribute('aria-pressed', 'true');
  await expect(plan).toHaveAttribute('aria-pressed', 'false');
  await plan.click();
  await expect(plan).toHaveAttribute('aria-pressed', 'true');
  await expect(build).toHaveAttribute('aria-pressed', 'false');

  await openReview(page, 'Context');
  const meter = page.getByRole('meter', { name: 'Working context used' });
  await expect(meter).toHaveAttribute('aria-valuemin', '0');
  await expect(meter).toHaveAttribute('aria-valuemax', '100');
  const value = Number(await meter.getAttribute('aria-valuenow'));
  expect(value).toBeGreaterThan(0);
  expect(value).toBeLessThanOrEqual(100);
  await expect(page.locator('.context-caption')).toContainText(
    `${value}% used, with room kept for the answer`,
  );
});

test('keyboard focus shows a ring on buttons and returns to the opener when a dialog closes', async ({
  page,
}) => {
  await liveSession(page);
  const ring = (label: string) =>
    page.getByRole('button', { name: label, exact: true }).evaluate((node) => {
      const style = getComputedStyle(node);
      return `${style.outlineStyle} ${style.outlineWidth}`;
    });
  const review = page.getByRole('button', { name: 'Review', exact: true });
  // A pointer click leaves no ring; reaching the button by keyboard draws one.
  const search = page.getByRole('button', { name: 'Search or jump to…', exact: true });
  await openReview(page, 'Changes');
  await closeReview(page);
  await search.click();
  await expect(page.getByRole('dialog')).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('dialog')).toHaveCount(0);
  await review.focus();
  await page.keyboard.press('Tab');
  await expect(page.getByRole('button', { name: 'More about this task' })).toBeFocused();
  expect(await ring('More about this task')).toBe('solid 2px');
  expect(await ring('Review')).not.toBe('solid 2px');
  for (const label of ['New task', 'Search or jump to…', 'Trash', 'Settings', 'Plans and notes']) {
    await page.getByRole('button', { name: label, exact: true }).focus();
    await page.keyboard.press('Shift+Tab');
    await page.keyboard.press('Tab');
    expect(await ring(label), label).toBe('solid 2px');
  }

  // A page over the conversation takes focus to its title and gives it back to what opened it.
  const tasks = page.getByRole('button', { name: 'Plans and notes', exact: true });
  await tasks.focus();
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { level: 1, name: 'Plans and notes' })).toBeFocused();
  await expect(page.getByRole('main')).toHaveCount(1);
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('heading', { level: 1, name: 'Plans and notes' })).toHaveCount(0);
  await expect(tasks).toBeFocused();

  // Settings has sections, and still returns to the control that opened it.
  const settings = page.getByRole('button', { name: 'Settings', exact: true });
  await settings.focus();
  await page.keyboard.press('Enter');
  const title = page.getByRole('heading', { level: 1 });
  await expect(title).toHaveText('Models');
  await expect(title).toBeFocused();
  await expect(settings).toHaveAttribute('aria-current', 'page');
  await page.getByRole('button', { name: 'Permissions', exact: true }).click();
  await expect(title).toHaveText('Permissions');
  await expect(title).toBeFocused();
  // The conversation behind it is out of reach until Settings closes.
  await expect(page.getByRole('main')).toHaveCount(1);
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveCount(0);
  await page.keyboard.press('Escape');
  await expect(page.getByRole('heading', { level: 1, name: 'Permissions' })).toHaveCount(0);
  await expect(settings).toBeFocused();
});
