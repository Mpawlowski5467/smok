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
  await page.getByRole('button', { name: 'Queue message', exact: true }).click();
  session.emit('error', { message: 'Fixture provider disconnected.' });
  session.finish('error');
  await chip.getByRole('button', { name: 'Send now', exact: true }).click();
  await expect(chip).toHaveCount(0);
  // The refresh from "Send now" is still in flight when the next turn starts.
  session.start('Second attempt.');
  await composer.fill('Follow-up after a stop.');
  await page.getByRole('button', { name: 'Queue message', exact: true }).click();
  await expect(chip).toContainText('Follow-up after a stop.');
  // After the slow refresh lands, the turn is still shown as running.
  await page.waitForTimeout(1200);
  await expect(page.getByRole('button', { name: 'Stop turn', exact: true })).toBeVisible();
});

test('a reply read before a turn started cannot mark it idle when it lands late', async ({
  page,
}) => {
  const session = await liveSession(page);
  await page.route(`**/api/sessions/${session.id}/actions`, (route) =>
    route.fulfill({ json: { ok: true } }),
  );
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const stop = page.getByRole('button', { name: 'Stop turn', exact: true });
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
  await expect(page.getByRole('button', { name: 'Queue message', exact: true })).toBeEnabled();
});
