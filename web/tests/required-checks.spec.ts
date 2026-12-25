import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

const prompt = (page: Page) => page.getByRole('textbox', { name: 'Message Smok' });
const checks = (page: Page) =>
  page.getByRole('textbox', { name: 'Required checks for this message' });
const addChecks = async (page: Page, text: string) => {
  await page.getByRole('button', { name: 'Add required checks' }).click();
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
  await page.getByRole('button', { name: 'Close context panel', exact: true }).click();
  await expect(checks(page)).toBeInViewport();
  await expect(send).toBeInViewport();
  await page.screenshot({ path: testInfo.outputPath('required-checks-mobile.png') });
  await page.getByRole('button', { name: 'Clear required checks' }).click();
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
  await expect(page.getByRole('button', { name: 'Queue message' })).toBeVisible();
  await prompt(page).fill('Follow up');
  await addChecks(page, 'npm run lint');
  await prompt(page).press('Enter');
  const queued = page.getByRole('group', { name: 'Queued message' });
  await expect(queued).toContainText('1 required check');
  await addChecks(page, 'npm run build');
  session.finish('checks_unmet');
  await expect(queued.getByRole('status')).toContainText('Not sent');
  await page.getByRole('button', { name: 'Retry', exact: true }).click();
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
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  const run = async (commands: string) => {
    await prompt(page).fill('Run the required checks fixture.');
    await addChecks(page, commands);
    await prompt(page).press('Enter');
    const approval = page.getByRole('region', { name: 'Permission requested' });
    await expect(approval).toContainText('printf checked');
    await approval.getByRole('button', { name: 'Allow once', exact: true }).click();
    await expect(page.getByRole('button', { name: 'Stop turn', exact: true })).toHaveCount(0);
  };
  await run('printf checked\nprintf missing');
  await expect(page.locator('.turn-end')).toContainText('checks unmet');
  await expect(page.locator('.chat-complete')).toHaveCount(0);
  await expect(page.locator('.check-results').last()).toContainText('1 of 2 passed');
  await page.getByRole('button', { name: 'Changes and verification' }).click();
  const receipt = page.getByRole('dialog').locator('.check-results');
  await expect(receipt.locator('li').filter({ hasText: 'printf missing' })).toContainText(
    'Not run',
  );
  await page.screenshot({ path: testInfo.outputPath('required-checks-receipt.png') });
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await page.getByRole('button', { name: 'Open workbench' }).click();
  const task = page
    .locator('.wb-task')
    .filter({ hasText: 'Run the required checks fixture.' })
    .last();
  await expect(task).toContainText('Continue in Build to require these checks again');
  await expect(task.locator('.check-results')).toContainText('1 of 2 passed');
  const taskId = (await task.getAttribute('id'))!.replace('wb-task-', '');
  await page.getByRole('tab', { name: 'Review', exact: true }).click();
  await expect(
    page.getByRole('tabpanel', { name: 'Review' }).locator('.check-results'),
  ).toContainText('1 of 2 passed');
  await page.getByRole('tab', { name: 'Handoff', exact: true }).click();
  await page.getByLabel('Continue task (optional)').selectOption(taskId);
  await page.getByRole('button', { name: 'Preview exact payload' }).click();
  const handoff = page.getByRole('tabpanel', { name: 'Handoff' });
  await expect(handoff.locator('.check-results')).toContainText('printf missing');
  await expect(handoff).toContainText('Smok includes these commands in the model request');
  await page.getByRole('button', { name: 'Close dialog', exact: true }).click();
  await run('printf checked');
  await expect(page.locator('.chat-complete')).toBeVisible();
  await expect(page.locator('.check-results').last()).toContainText('1 of 1 passed');
  await page.getByRole('button', { name: 'Changes and verification' }).click();
  await expect(receipt).toContainText('1 of 1 passed');
});
