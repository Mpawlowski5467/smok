import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

/** Record prompt submissions for one session without starting a real turn. */
async function capturePrompts(page: Page, id: string) {
  const bodies: Record<string, any>[] = [];
  await page.route(`**/api/sessions/${id}/actions`, async (route) => {
    bodies.push(route.request().postDataJSON());
    await route.fulfill({ json: { ok: true } });
  });
  return bodies;
}

test('a failed turn offers Retry, which resends the last prompt once', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const prompts = await capturePrompts(page, session.id);
  session.start('Summarise the fixture project.');
  session.emit('text_delta', { text: 'Reading the project…' });
  // While the turn is still running there is nothing to retry.
  await expect(page.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(0);
  session.emit('error', { message: 'Fixture provider disconnected.' });
  session.finish('error');

  const banner = page.getByRole('alert').filter({ hasText: 'Fixture provider disconnected.' });
  const retry = banner.getByRole('button', { name: 'Retry', exact: true });
  await expect(retry).toBeEnabled();
  // Only the banner carries the actions; the "Turn ended" line below it does not repeat them.
  await expect(page.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(1);
  await expect(page.locator('.turn-end')).toContainText('Turn ended · error');
  await page.screenshot({
    path: testInfo.outputPath('retry-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });

  await banner.getByRole('button', { name: 'Change model', exact: true }).click();
  await expect(page.getByLabel('Active model', { exact: true })).toBeFocused();
  expect(prompts).toEqual([]);

  await retry.click();
  await expect
    .poll(() => prompts)
    .toEqual([
      { action: 'prompt', data: { prompt: 'Summarise the fixture project.', images: [] } },
    ]);
  // The composer draft is untouched by a retry.
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue('');

  // The retried turn starts: the old banner stays as history but no longer offers actions.
  session.start('Summarise the fixture project.');
  await expect(page.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(0);
  session.emit('text_delta', { text: 'The project has one file.' });
  session.finish();
  await expect(page.locator('.chat-complete')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(0);
  expect(prompts).toHaveLength(1);
});

test('stopped and limited turns can be retried from the line that ended them', async ({ page }) => {
  const session = await liveSession(page);
  const prompts = await capturePrompts(page, session.id);
  session.start('Refactor the parser.');
  session.emit('tool_call', { id: 'r1', name: 'read_file', arguments: '{"path":"parser.py"}' });
  session.finish('cancelled');
  const ending = page.locator('.turn-end');
  await expect(ending).toContainText('Turn ended · cancelled');
  await ending.getByRole('button', { name: 'Retry', exact: true }).click();
  await expect.poll(() => prompts.length).toBe(1);
  expect(prompts[0].data.prompt).toBe('Refactor the parser.');

  session.start('Refactor the parser.');
  session.emit('budget_exhausted', { message: 'The run budget was reached.' });
  session.finish('budget_limit');
  const budget = page.getByRole('alert').filter({ hasText: 'The run budget was reached.' });
  await expect(budget.getByRole('button', { name: 'Retry', exact: true })).toBeEnabled();
  // Earlier endings keep their text but only the latest turn can be retried.
  await expect(page.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(1);

  session.start('Refactor the parser.');
  session.emit('turn_time_limit', { message: 'The turn reached its time limit.' });
  session.finish('time_limit');
  const limit = page.getByRole('alert').filter({ hasText: 'The turn reached its time limit.' });
  await expect(limit.getByRole('button', { name: 'Retry', exact: true })).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(1);
});

test('retry reports a rejected request and stays available', async ({ page }) => {
  const session = await liveSession(page);
  let attempts = 0;
  await page.route(`**/api/sessions/${session.id}/actions`, async (route) => {
    attempts += 1;
    await route.fulfill({ status: 409, json: { detail: 'The session is still finishing.' } });
  });
  session.start('Try again later.');
  session.emit('error', { message: 'Fixture provider disconnected.' });
  session.finish('error');
  const retry = page.getByRole('button', { name: 'Retry', exact: true });
  await retry.click();
  await expect(page.locator('.toast-error')).toContainText('The session is still finishing.');
  await expect(retry).toBeEnabled();
  expect(attempts).toBe(1);
});

test('recovery actions fit a phone screen and saved read-only sessions offer none', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: 'Close context panel', exact: true }).click();
  session.start('Explain the failure on a small screen.');
  session.emit('error', {
    message:
      'The model server at http://127.0.0.1:11434 did not answer within the configured timeout.',
  });
  session.finish('error');
  const banner = page.getByRole('alert').filter({ hasText: 'did not answer' });
  await expect(banner.getByRole('button', { name: 'Retry', exact: true })).toBeInViewport();
  await expect(banner.getByRole('button', { name: 'Change model', exact: true })).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true,
  );
  await page.screenshot({
    path: testInfo.outputPath('retry-mobile.png'),
    fullPage: true,
    animations: 'disabled',
  });
  // A session this page does not own is watched, not driven.
  session.emit('metadata', { id: session.id, owned: false });
  await expect(page.getByRole('button', { name: 'Retry', exact: true })).toHaveCount(0);
});
