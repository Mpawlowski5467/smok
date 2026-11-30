import { expect, test } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

test('a past message can be rewritten on a branch from the checkpoint before it', async ({
  page,
}) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  const previous = await page.locator('.session-row.selected').getAttribute('data-session-id');
  await page.getByRole('button', { name: 'New session', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    previous!,
  );
  const source = (await page.locator('.session-row.selected').getAttribute('data-session-id'))!;
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const idle = async () => {
    // The fixture model may propose a file change on its second request.
    const accept = page.getByRole('button', { name: 'Accept change', exact: true });
    const stop = page.getByRole('button', { name: 'Stop turn', exact: true });
    await expect(async () => {
      if (await accept.isVisible()) await accept.click();
      await expect(stop).toHaveCount(0, { timeout: 500 });
    }).toPass({ timeout: 15_000 });
  };
  await composer.fill('Say hello first.');
  await composer.press('Enter');
  await expect(page.locator('.chat-complete')).toBeVisible();
  await composer.fill('Second question to rewrite.');
  await composer.press('Enter');
  await expect(page.locator('.user-message')).toHaveCount(2);
  await idle();

  // Only a message with a checkpoint before it can be branched.
  const messages = page.locator('.user-message');
  await expect(messages.nth(0).getByRole('button', { name: 'Edit and branch' })).toHaveCount(0);
  const edit = messages.nth(1).getByRole('button', { name: 'Edit and branch', exact: true });
  await messages.nth(1).hover();
  await expect(edit).toBeEnabled();
  await edit.click();

  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    source,
  );
  await expect(page.locator('.session-heading h1')).toContainText('Branch');
  // The branch holds the conversation up to the earlier turn; the message waits as a draft.
  await expect(composer).toHaveValue('Second question to rewrite.');
  await expect(page.locator('.chat-content')).toContainText('Say hello first.');
  await expect(page.locator('.user-text', { hasText: 'Second question to rewrite.' })).toHaveCount(
    0,
  );
  // The original chat keeps both of its messages.
  await page.locator(`[data-session-id="${source}"]`).click();
  await expect(page.locator(`[data-session-id="${source}"]`)).toHaveClass(/selected/);
  await expect(page.locator('.user-message')).toHaveCount(2);
});

test('Edit and branch is offered only for checkpoints that can still be branched', async ({
  page,
}) => {
  const session = await liveSession(page);
  const view = await page.request.get(`/api/sessions/${session.id}`).then((r) => r.json());
  const turn = (index: number, checkpoint?: number) => [
    { type: 'turn_started', data: { prompt: `Question ${index}`, started_at: 100 + index } },
    ...(checkpoint ? [{ type: 'checkpoint_created', data: { id: checkpoint } }] : []),
    { type: 'text_delta', data: { text: `Answer ${index}` } },
    { type: 'turn_finished', data: { reason: 'complete' } },
  ];
  session.emit('snapshot', {
    ...view,
    busy: false,
    pending: [],
    checkpoints: [
      { id: 1, changes: [], undone: false, abandoned: false },
      { id: 2, changes: [], undone: false, abandoned: true },
      { id: 3, changes: [], undone: true, abandoned: false },
    ],
    events: [...turn(1, 1), ...turn(2, 2), ...turn(3, 3), ...turn(4)],
  });
  const messages = page.locator('.user-message');
  await expect(messages).toHaveCount(4);
  const offered = async (index: number) =>
    messages.nth(index).getByRole('button', { name: 'Edit and branch', exact: true }).count();
  // Question 1 has nothing before it; question 3 follows an abandoned checkpoint.
  expect([await offered(0), await offered(1), await offered(2), await offered(3)]).toEqual([
    0, 1, 0, 1,
  ]);
  // While a turn runs the action is disabled.
  session.emit('metadata', { id: session.id, busy: true });
  await expect(
    messages.nth(1).getByRole('button', { name: 'Edit and branch', exact: true }),
  ).toBeDisabled();
  session.emit('metadata', { id: session.id, busy: false });
  await expect(
    messages.nth(1).getByRole('button', { name: 'Edit and branch', exact: true }),
  ).toBeEnabled();

  const branches: any[] = [];
  await page.route(`**/api/sessions/${session.id}/branch`, async (route) => {
    branches.push(route.request().postDataJSON());
    await route.fulfill({ status: 400, json: { detail: 'Fixture: branching is switched off.' } });
  });
  await messages.nth(3).hover();
  await messages.nth(3).getByRole('button', { name: 'Edit and branch', exact: true }).click();
  await expect.poll(() => branches).toEqual([{ checkpoint: 3 }]);
  // A refused branch leaves the chat selected and the composer as it was.
  await expect(page.locator('.toast-error')).toContainText('Fixture: branching is switched off.');
  await expect(page.locator('.session-row.selected')).toHaveAttribute(
    'data-session-id',
    session.id,
  );
  await expect(page.getByRole('textbox', { name: 'Message Smok' })).toHaveValue('');
});
