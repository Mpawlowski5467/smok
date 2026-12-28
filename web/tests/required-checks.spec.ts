import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';
import { openReview } from './support/review';
import { backToChat, openTasks, startFrom } from './support/work';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

const prompt = (page: Page) => page.getByRole('textbox', { name: 'Message Smok' });
const checks = (page: Page) =>
  page.getByRole('textbox', { name: 'Commands that have to pass, one per line' });
const addChecks = async (page: Page, text: string) => {
  await page.getByRole('button', { name: 'Add a check' }).click();
  await checks(page).fill(text);
};

test('invalid checks and Plan mode prevent submission, while rejected sends keep the draft', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const sent: unknown[] = [];
  await page.route(`**/api/sessions/${session.id}/actions`, async (route) => {
    sent.push(route.request().postDataJSON().data);
    await route.fulfill({ status: 409, json: { detail: 'Fixture busy.' } });
  });
  const send = page.getByRole('button', { name: 'Send message', exact: true });
  await prompt(page).fill('Fix parser');
  await addChecks(page, 'npm test\n npm test  ');
  await expect(send).toBeDisabled();
  await expect(page.getByRole('alert')).toContainText('duplicate');
  await prompt(page).press('Enter');
  await checks(page).fill('npm test\n  npm run lint  ');
  await page.getByRole('button', { name: 'Plan', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Switch to Build');
  await expect(send).toBeDisabled();
  await prompt(page).press('Enter');
  await page.getByRole('button', { name: 'Build', exact: true }).click();
  await expect(send).toBeEnabled();
  expect(sent).toEqual([]);
  await send.click();
  await expect(page.locator('.toast-error')).toContainText('Fixture busy.');
  expect(sent).toEqual([
    { prompt: 'Fix parser', images: [], required_checks: ['npm test', 'npm run lint'] },
  ]);
  await expect(checks(page)).toHaveValue('npm test\n  npm run lint  ');
  await expect(prompt(page)).toHaveValue('Fix parser');
  await page.setViewportSize({ width: 390, height: 844 });
  await expect(checks(page)).toBeInViewport();
  await expect(send).toBeInViewport();
  await page.screenshot({ path: testInfo.outputPath('required-checks-mobile.png') });
  await page.getByRole('button', { name: 'Remove the checks' }).click();
  await send.click();
  await expect.poll(() => sent.at(-1)).toEqual({ prompt: 'Fix parser', images: [] });
});

test('a queued check, retry and new draft stay separate after an unmet turn', async ({ page }) => {
  const session = await liveSession(page);
  const sent: unknown[] = [];
  await page.route(`**/api/sessions/${session.id}/actions`, async (route) => {
    sent.push(route.request().postDataJSON().data);
    await route.fulfill({ json: { ok: true } });
  });
  session.snapshot(
    [{ type: 'turn_started', data: { prompt: 'First', required_checks: ['npm test'] } }],
    true,
  );
  await prompt(page).fill('Follow up');
  await expect(page.getByRole('button', { name: 'Send next' })).toBeVisible();
  await addChecks(page, 'npm run lint');
  await prompt(page).press('Enter');
  const queued = page.getByRole('group', { name: 'Queued message' });
  await expect(queued).toContainText('1 check');
  await addChecks(page, 'npm run build');
  session.finish('checks_unmet');
  await expect(queued.getByRole('status')).toContainText('Not sent');
  await page.getByRole('button', { name: 'Try again', exact: true }).click();
  await expect
    .poll(() => sent)
    .toEqual([{ prompt: 'First', images: [], required_checks: ['npm test'] }]);
  await queued.getByRole('button', { name: 'Send now' }).click();
  await expect(queued).toHaveCount(0);
  expect(sent.at(-1)).toEqual({
    prompt: 'Follow up',
    images: [],
    required_checks: ['npm run lint'],
  });
  await expect(checks(page)).toHaveValue('npm run build');
});

test('real checks require shell approval and report unmet and passing turns separately', async ({
  page,
}, testInfo) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  await page.getByRole('button', { name: 'New task', exact: true }).click();
  const run = async (commands: string) => {
    await prompt(page).fill('Run the required checks fixture.');
    await addChecks(page, commands);
    await prompt(page).press('Enter');
    const approval = page.getByRole('region', { name: 'Permission requested' });
    await expect(approval).toContainText('printf checked');
    await approval.getByRole('button', { name: 'Run it', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
  };
  await run('printf checked\nprintf missing');
  await expect(page.locator('.turn-end')).toContainText('Finished, but a check did not pass.');
  await expect(page.locator('.task-state')).toHaveText('Check not passed');
  await expect(page.locator('.check-results').last()).toContainText('1 of 2 passed');
  const review = await openReview(page, 'Checks');
  const receipt = review.locator('.check-results');
  await expect(review.locator('.check-title')).toHaveText('Not run');
  await expect(receipt.locator('li').filter({ hasText: 'printf missing' })).toContainText(
    'Not run',
  );
  await page.screenshot({ path: testInfo.outputPath('required-checks-receipt.png') });
  const work = await openTasks(page);
  const task = work
    .locator('.setting-row')
    .filter({ hasText: 'Run the required checks fixture.' })
    .last();
  await expect(task).toContainText('From the last attempt');
  await expect(task).toContainText('These have to pass again when you continue it in Build.');
  await expect(task.locator('.check-results')).toContainText('1 of 2 passed');
  // Review stays beside the page and shows the same result.
  await expect(receipt).toContainText('1 of 2 passed');
  const snapshot = await page.request.get('/api/workbench').then((reply) => reply.json());
  const taskId = snapshot.tasks.findLast(
    (item: { title: string }) => item.title === 'Run the required checks fixture.',
  ).id;
  await backToChat(page);
  const handOff = await startFrom(page, 'Hand off');
  await page.getByRole('radio', { name: 'This task in Smok', exact: true }).check();
  await page.getByLabel('The task it belongs to (optional)', { exact: true }).selectOption(taskId);
  await page.getByRole('button', { name: 'Show me the message', exact: true }).click();
  await expect(handOff.locator('.work-outgoing')).toContainText('printf missing');
  await expect(handOff).toContainText('Smok adds these to your message.');
  await page.getByRole('radio', { name: 'Codex', exact: true }).check();
  await expect(handOff).toContainText('Only Smok itself, in Build, can meet the checks');
  await backToChat(page);
  await run('printf checked');
  await expect(page.locator('.task-state')).toHaveText('Checked');
  await expect(page.locator('.check-results').last()).toContainText('1 of 1 passed');
  await expect(receipt).toContainText('1 of 1 passed');
  await expect(review.locator('.check-title')).toHaveText('Checked');
});
