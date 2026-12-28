import { expect, test } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

test('a slow session refresh cannot mark a scripted turn idle', async ({ page }) => {
  const session = await liveSession(page);
  await page.route(`**/api/sessions/${session.id}/actions`, (route) =>
    route.fulfill({ json: { ok: true } }),
  );
  // Registered last, so it runs first: every refresh of this chat is slow.
  await page.route(`**/api/sessions/${session.id}`, async (route) => {
    await new Promise((resolve) => setTimeout(resolve, 900));
    await route.fallback();
  });
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const chip = page.getByRole('group', { name: 'Queued message' });
  session.start('First attempt.');
  await composer.fill('Follow-up after an error.');
  await page.getByRole('button', { name: 'Send next', exact: true }).click();
  session.emit('error', { message: 'Fixture provider disconnected.' });
  session.finish('error');
  await chip.getByRole('button', { name: 'Send now', exact: true }).click();
  await expect(chip).toHaveCount(0);
  // The refresh from "Send now" is still in flight when the next turn starts.
  session.start('Second attempt.');
  await composer.fill('Follow-up after a stop.');
  await page.getByRole('button', { name: 'Send next', exact: true }).click();
  await expect(chip).toContainText('Follow-up after a stop.');
  // After the slow refresh lands, the turn is still shown as running.
  await page.waitForTimeout(1200);
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toBeVisible();
});

test('a reply read before a turn started cannot mark it idle when it lands late', async ({
  page,
}) => {
  const session = await liveSession(page);
  await page.route(`**/api/sessions/${session.id}/actions`, (route) =>
    route.fulfill({ json: { ok: true } }),
  );
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const stop = page.getByRole('button', { name: 'Stop', exact: true });
  const reply = session.holdReplies();
  await composer.fill('First attempt.');
  await composer.press('Enter');
  await reply.read;
  session.start('First attempt.');
  await expect(stop).toBeVisible();
  const landed = page.waitForResponse((response) =>
    response.url().endsWith(`/api/sessions/${session.id}`),
  );
  reply.release();
  await (await landed).finished();
  await page.waitForTimeout(250);
  await expect(stop).toBeVisible();
  await composer.fill('Then run the tests.');
  await expect(page.getByRole('button', { name: 'Send next', exact: true })).toBeEnabled();
});

test('steps that were still on their way when everything was sent again show once', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const change = '--- a/stock.py\n+++ b/stock.py\n@@ -1 +1,2 @@\n pack\n+expiry\n';
  const steps = [
    { type: 'turn_started', data: { prompt: 'Add an expiry date.' } },
    { type: 'text_delta', data: { text: 'I add the field to the class.' } },
    {
      type: 'tool_call',
      data: { id: 'edit-1', name: 'edit_file', arguments: '{"path":"stock.py"}' },
    },
    { type: 'diff', data: { id: 'edit-1', path: 'stock.py', diff: change } },
    { type: 'tool_result', data: { id: 'edit-1', name: 'edit_file', content: 'Wrote it.' } },
  ];
  session.snapshot(steps, true, 9);
  // These are the last part of the text and what came after it, up to number 9.
  session.emit('text_delta', { text: 'field to the class.' }, 6);
  steps.slice(2).forEach(({ type, data }, index) => session.emit(type, data, 7 + index));
  session.emit('text_delta', { text: 'The date is in.' }, 10);
  const conversation = page.getByRole('log');
  await expect(conversation).toContainText('The date is in.');
  await expect(conversation.getByText('field to the class.')).toHaveCount(1);
  await expect(conversation.getByText('Changed', { exact: true })).toHaveCount(1);
  // Review opens by itself with the first change.
  await expect(page.locator('.edit-block')).toHaveCount(1);
  await page.screenshot({ path: testInfo.outputPath('once.png'), animations: 'disabled' });

  // The end of the turn counts, also when the step itself was sent before.
  session.snapshot([...steps, { type: 'turn_finished', data: { reason: 'complete' } }], true, 12);
  session.emit('turn_finished', { reason: 'complete' }, 11);
  session.emit('idle', {}, 12);
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
});

test('a request that gets no answer says so until Smok is back', async ({ page }) => {
  const session = await liveSession(page);
  await page.route('**/api/sessions/*/actions', (route) => route.abort());
  await page.getByRole('textbox', { name: 'Message Smok' }).fill('Are you there?');
  await page.keyboard.press('Enter');
  const notice = page.getByText(
    'Smok does not answer. If it is restarting, try again in a moment.',
  );
  await expect(notice).toBeVisible();
  await expect(page.locator('body')).not.toContainText('TypeError');
  // The message is not lost, and the notice goes once the page is connected again.
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue('Are you there?');
  await session.drop();
  await expect(notice).toHaveCount(0);
});
