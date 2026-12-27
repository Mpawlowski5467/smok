import { expect, test } from '@playwright/test';

// Driven end to end against the fixture server: a real proposal with three separate
// edits, a real partial decision, and the model told what was applied.
test('accepting two of three proposed changes writes only those two', async ({ page }) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  await page.getByRole('button', { name: 'New task', exact: true }).click();
  await page
    .getByRole('textbox', { name: 'Message Smok' })
    .fill('Apply the three-part tidy to notes.txt.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();

  const card = page.getByRole('region', { name: 'Permission requested' });
  const review = page.getByRole('complementary', { name: 'Review', exact: true });
  const changes = review.getByRole('group', { name: 'Changes in this file' });
  await expect(changes.getByRole('checkbox')).toHaveCount(3);
  await expect(changes.getByLabel('Proposed changes').nth(1)).toContainText('+note twenty');
  await changes.getByRole('checkbox', { name: /^Edit 2 of 3/ }).uncheck();
  await card.getByRole('button', { name: 'Accept 2 of 3 edits', exact: true }).click();

  await expect(page.getByText('Tidy applied as approved.', { exact: true }).last()).toBeVisible();
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);
  const tool = page.locator('.tool-call').filter({ hasText: 'write_file' }).last();
  await expect(tool.locator('.tool-partial')).toHaveText('2 of 3 edits');
  // It is one of several steps, which are told in one line.
  await page.locator('.step-group').filter({ has: tool }).locator('.step-summary').click();
  await tool.locator('summary').click();
  await expect(tool).toContainText('applied only 2 of your 3 proposed changes');

  // The panel then shows what was really written, and can undo it.
  await expect(review.locator('.file-change')).toContainText('notes.txt');
  await expect(review.locator('.edit-lines .added')).toHaveCount(2);
  await expect(review).not.toContainText('note twenty');
  await review.getByRole('button', { name: 'Undo latest changes…', exact: true }).click();
  await expect(review.locator('.undone-files')).toHaveText('notes.txt');
  await review.getByRole('button', { name: 'Undo latest changes', exact: true }).click();
  await expect(review.getByRole('heading', { name: 'Changes undone' })).toBeVisible();
  await expect(review.locator('.undone-files')).toHaveText('notes.txt');
  await expect(page.locator('.event-banner').last()).toHaveText(
    /^Undid checkpoint \d+\. One file is back to how it was\.$/,
  );

  // An undone change can be brought back in place, and undone once more.
  await review.getByText('Go back to a checkpoint', { exact: false }).click();
  const newest = review.locator('.checkpoint-list li').first();
  await expect(newest).toContainText('Undone');
  await expect(newest.locator('.checkpoint-files')).toHaveText('notes.txt');
  await newest.getByRole('button', { name: 'Restore', exact: true }).click();
  await expect(newest.locator('.undone-files')).toHaveText('notes.txt');
  await newest.getByRole('button', { name: /^Confirm restore checkpoint/ }).click();
  await expect(
    review.getByRole('heading', { name: '1 file changed by going back to a checkpoint' }),
  ).toBeVisible();
  await expect(review.locator('.edit-lines .added')).toHaveCount(2);
  await review.getByRole('button', { name: 'Undo latest changes…', exact: true }).click();
  await review.getByRole('button', { name: 'Undo latest changes', exact: true }).click();
  await expect(review.getByRole('heading', { name: 'Changes undone' })).toBeVisible();

  // The saved conversation holds the same result the model received.
  const id = await page.locator('.session-row.selected').getAttribute('data-session-id');
  const view = await (await page.request.get(`/api/sessions/${id}`)).json();
  const results = view.state.messages
    .flatMap((message: any) => message.content)
    .filter((block: any) => block.type === 'tool_result');
  expect(results.at(-1).content).toContain('rejected the rest');
});

test('what to do instead reaches the model, and the step says it was not allowed', async ({
  page,
}) => {
  await page.goto('/#token=browser-test');
  await expect(page.locator('.session-row.selected')).toBeVisible();
  await page.getByRole('button', { name: 'New task', exact: true }).click();
  await page
    .getByRole('textbox', { name: 'Message Smok' })
    .fill('Apply the three-part tidy to notes.txt.');
  await page.getByRole('button', { name: 'Send message', exact: true }).click();
  const card = page.getByRole('region', { name: 'Permission requested' });
  await card.getByRole('button', { name: 'Say what to do instead…', exact: true }).click();
  await card.getByRole('textbox').fill('Leave note one as it is.');
  await card.getByRole('button', { name: 'Turn it down and tell Smok', exact: true }).click();
  await expect(card).toHaveCount(0);
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toHaveCount(0);

  const tool = page.locator('.tool-call').filter({ hasText: 'write_file' }).last();
  await page.locator('.step-group').filter({ has: tool }).locator('.step-summary').click();
  await expect(tool).toContainText('Not allowed');
  await expect(tool).not.toContainText('Failed');
  await tool.locator('summary').click();
  await expect(tool.locator('.tool-body > :first-child')).toContainText(
    'You said: Leave note one as it is.',
  );

  const id = await page.locator('.session-row.selected').getAttribute('data-session-id');
  const view = await (await page.request.get(`/api/sessions/${id}`)).json();
  const results = view.state.messages
    .flatMap((message: any) => message.content)
    .filter((block: any) => block.type === 'tool_result');
  expect(results.at(-1).content).toMatch(/^Permission denied\.[^]*Leave note one as it is\.$/);
  // The preview says it in words, too.
  const row = page.locator(`[data-session-id="${id}"]`);
  await expect
    .poll(async () => {
      const rows = await (await page.request.get('/api/sessions')).json();
      return rows.find((item: any) => item.id === id).summary.outcomes.at(-1);
    })
    .toEqual({ tool: 'write_file', status: 'denied' });
  await page.reload();
  await row.scrollIntoViewIfNeeded();
  await row.hover();
  await expect(page.getByRole('tooltip')).toContainText('Changing a file was not allowed');
  await expect(page.getByRole('tooltip')).not.toContainText('write_file');
  // The new checkpoint, which every message gets, holds no change.
  expect(view.checkpoints.at(-1).changes || []).toEqual([]);
});
