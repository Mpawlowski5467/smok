import { expect, test, type Page } from '@playwright/test';
import { liveSession, releaseIdleSessions } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

/** Record prompt submissions for one session without starting a real turn. */
async function capturePrompts(page: Page, id: string) {
  const prompts: string[] = [];
  await page.route(`**/api/sessions/${id}/actions`, async (route) => {
    const body = route.request().postDataJSON();
    if (body.action === 'prompt')
      prompts.push(body.data.prompt + (body.automatic ? ' (sent by the page)' : ''));
    await route.fulfill({ json: { ok: true } });
  });
  return prompts;
}
const settle = (page: Page) =>
  page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 250)));

test('a follow-up typed during a turn is queued and sent when the turn completes', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const prompts = await capturePrompts(page, session.id);
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const chip = page.getByRole('group', { name: 'Queued message' });

  session.start('Refactor the parser.');
  await expect(page.getByRole('button', { name: 'Stop', exact: true })).toBeVisible();
  // With nothing typed there is nothing to send next.
  await expect(page.getByRole('button', { name: 'Send next', exact: true })).toHaveCount(0);
  await composer.fill('Then run the tests.');
  await composer.press('Enter');
  await expect(chip).toContainText('Then run the tests.');
  await expect(chip.getByRole('status')).toHaveText('Sent when Smok finishes');
  await expect(composer).toHaveValue('');
  // Only one follow-up can wait; a second stays in the composer as a draft.
  await composer.fill('And update the changelog.');
  await composer.press('Enter');
  await expect(composer).toHaveValue('And update the changelog.');
  await expect(chip).toContainText('Then run the tests.');
  await expect(page.getByRole('button', { name: 'Send next', exact: true })).toBeDisabled();
  await page.screenshot({
    path: testInfo.outputPath('queued-message-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });
  await settle(page);
  expect(prompts).toEqual([]);

  session.emit('text_delta', { text: 'The parser is refactored.' });
  session.finish();
  await expect.poll(() => prompts).toEqual(['Then run the tests. (sent by the page)']);
  await expect(chip).toHaveCount(0);
  await expect(composer).toHaveValue('And update the changelog.');
  await settle(page);
  expect(prompts).toHaveLength(1);
});

test('a queued follow-up is held after an error, a stop, or a pending approval', async ({
  page,
}) => {
  const session = await liveSession(page);
  const prompts = await capturePrompts(page, session.id);
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const chip = page.getByRole('group', { name: 'Queued message' });
  const queue = async (text: string) => {
    await composer.fill(text);
    await page.getByRole('button', { name: 'Send next', exact: true }).click();
    await expect(chip).toContainText(text);
  };

  // An error ends the turn: the follow-up stays visible and is not sent.
  session.start('First attempt.');
  await queue('Follow-up after an error.');
  session.emit('error', { message: 'Fixture provider disconnected.' });
  session.finish('error');
  await expect(chip.getByRole('status')).toHaveText('Not sent. Send it now, or remove it');
  await settle(page);
  expect(prompts).toEqual([]);
  // It can still be sent by hand.
  await chip.getByRole('button', { name: 'Send now', exact: true }).click();
  await expect.poll(() => prompts).toEqual(['Follow-up after an error.']);
  await expect(chip).toHaveCount(0);

  // A stopped turn holds it too; cancelling returns the text to the empty composer.
  session.start('Second attempt.');
  await queue('Follow-up after a stop.');
  session.finish('cancelled');
  await expect(chip.getByRole('status')).toHaveText('Not sent. Send it now, or remove it');
  await settle(page);
  expect(prompts).toHaveLength(1);
  await chip.getByRole('button', { name: 'Cancel queued message', exact: true }).click();
  await expect(chip).toHaveCount(0);
  await expect(composer).toHaveValue('Follow-up after a stop.');
  await expect(composer).toBeFocused();
  await composer.fill('');

  // While an approval is waiting nothing is sent, even if the turn reports an ending.
  session.start('Third attempt.');
  await queue('Follow-up behind an approval.');
  session.emit('approval_pending', {
    request_id: 'approval-queue',
    name: 'run_shell',
    arguments: { command: 'pytest' },
  });
  await expect(chip.getByRole('status')).toHaveText('Waiting for your answer above');
  session.finish();
  await settle(page);
  expect(prompts).toHaveLength(1);
  await expect(chip).toContainText('Follow-up behind an approval.');
});

test('the queue belongs to its session and survives switching sessions and reloading', async ({
  page,
}) => {
  const session = await liveSession(page);
  const prompts = await capturePrompts(page, session.id);
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const chip = page.getByRole('group', { name: 'Queued message' });
  session.start('Long running task.');
  await composer.fill('Follow-up for the first session.');
  await composer.press('Enter');
  await expect(chip).toContainText('Follow-up for the first session.');

  await page.getByRole('button', { name: 'New task', exact: true }).click();
  await expect(page.locator('.session-row.selected')).not.toHaveAttribute(
    'data-session-id',
    session.id,
  );
  await expect(chip).toHaveCount(0);
  await expect(composer).toHaveValue('');

  await page.locator(`[data-session-id="${session.id}"]`).click();
  await expect(page.locator(`[data-session-id="${session.id}"]`)).toHaveClass(/selected/);
  await expect(chip).toContainText('Follow-up for the first session.');

  // The same handoff that carries drafts across a project switch carries the queue.
  await page.reload();
  await expect(page.locator(`[data-session-id="${session.id}"]`)).toHaveClass(/selected/);
  await expect(chip).toContainText('Follow-up for the first session.');
  // Nothing was sent on its own: this page did not watch that turn finish.
  await settle(page);
  expect(prompts).toEqual([]);
  await chip.getByRole('button', { name: 'Send now', exact: true }).click();
  await expect.poll(() => prompts).toEqual(['Follow-up for the first session.']);
  await expect(chip).toHaveCount(0);
});

test('pressing Enter twice while a message is being sent does not queue a copy', async ({
  page,
}) => {
  const session = await liveSession(page);
  const prompts: string[] = [];
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route(`**/api/sessions/${session.id}/actions`, async (route) => {
    prompts.push(route.request().postDataJSON().data.prompt);
    await gate;
    await route.fulfill({ json: { ok: true } });
  });
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  await composer.fill('Only once, please.');
  await composer.press('Enter');
  await composer.press('Enter');
  await expect.poll(() => prompts).toEqual(['Only once, please.']);
  await expect(page.getByRole('group', { name: 'Queued message' })).toHaveCount(0);
  release();
  await expect(composer).toHaveValue('');
  await settle(page);
  expect(prompts).toHaveLength(1);
  await expect(page.getByRole('group', { name: 'Queued message' })).toHaveCount(0);
});

test('typing @ suggests workspace files; keys insert the path as plain text', async ({
  page,
}, testInfo) => {
  const session = await liveSession(page);
  const prompts = await capturePrompts(page, session.id);
  const queries: string[] = [];
  await page.route('**/api/files?*', async (route) => {
    const query = new URL(route.request().url()).searchParams.get('query')!;
    expect(new URL(route.request().url()).searchParams.get('limit')).toBe('20');
    queries.push(query);
    const all = ['src/app/main.py', 'src/app/models.py', 'tests/test_main.py', 'README.md'];
    await route.fulfill({
      json: {
        paths: all.filter((path) => path.toLowerCase().includes(query.toLowerCase())),
        more: query === 'm',
        incomplete: false,
      },
    });
  });
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const list = page.getByRole('listbox', { name: 'Matching files' });

  // A burst of keystrokes asks once, for the final fragment.
  await composer.pressSequentially('Open @main', { delay: 15 });
  await expect(list.getByRole('option')).toHaveCount(2);
  expect(queries).toEqual(['main']);
  await expect(list.getByRole('option').first()).toHaveAttribute('aria-selected', 'true');
  await expect(composer).toHaveAttribute(
    'aria-activedescendant',
    (await list.getByRole('option').first().getAttribute('id'))!,
  );
  await page.screenshot({
    path: testInfo.outputPath('file-mentions-desktop.png'),
    fullPage: true,
    animations: 'disabled',
  });
  await composer.press('ArrowDown');
  await expect(list.getByRole('option').nth(1)).toHaveAttribute('aria-selected', 'true');
  await composer.press('ArrowDown');
  await expect(list.getByRole('option').first()).toHaveAttribute('aria-selected', 'true');
  await composer.press('ArrowUp');
  await composer.press('Enter');
  await expect(list).toHaveCount(0);
  await expect(composer).toHaveValue('Open tests/test_main.py ');
  // Enter chose a file; it did not send the message.
  expect(prompts).toEqual([]);

  // Tab inserts too, and typing continues after the path.
  await composer.pressSequentially('and @read', { delay: 15 });
  await expect(list.getByRole('option')).toHaveCount(1);
  await composer.press('Tab');
  await expect(composer).toHaveValue('Open tests/test_main.py and README.md ');
  await expect(composer).toBeFocused();
  await composer.pressSequentially('too');
  await expect(composer).toHaveValue('Open tests/test_main.py and README.md too');

  // A mouse click chooses as well.
  await composer.pressSequentially(' @models', { delay: 15 });
  await list.getByRole('option', { name: /models\.py/ }).click();
  await expect(composer).toHaveValue(
    'Open tests/test_main.py and README.md too src/app/models.py ',
  );
  await expect(composer).toBeFocused();

  // No match says so; an address in the middle of a word asks for nothing.
  const before = queries.length;
  await composer.fill('Ask @zzz');
  await expect(page.locator('.mention-popup').getByRole('status')).toHaveText(
    'No files match “zzz”.',
  );
  await composer.fill('mail me@example');
  await settle(page);
  expect(queries.slice(before)).toEqual(['zzz']);
  await expect(page.locator('.mention-popup')).toHaveCount(0);
});

test('Esc closes file suggestions without stopping the turn, and stale answers are ignored', async ({
  page,
}) => {
  const session = await liveSession(page);
  let stops = 0;
  await page.route(`**/api/sessions/${session.id}/stop`, async (route) => {
    stops += 1;
    await route.fulfill({ json: { ok: true } });
  });
  await page.route('**/api/files?*', async (route) => {
    const query = new URL(route.request().url()).searchParams.get('query')!;
    // The first, shorter fragment answers late with different results.
    if (query === 'a') {
      await new Promise((resolve) => setTimeout(resolve, 700));
      return route.fulfill({ json: { paths: ['stale/a.txt'], more: false, incomplete: false } });
    }
    await route.fulfill({
      json: { paths: [`fresh/${query}.txt`], more: false, incomplete: true },
    });
  });
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const list = page.getByRole('listbox', { name: 'Matching files' });
  session.start('A running turn.');
  await composer.fill('@a');
  await page.waitForRequest((request) => request.url().includes('/api/files?query=a&'));
  await composer.pressSequentially('bc', { delay: 15 });
  await expect(list.getByRole('option')).toHaveText(['abc.txtfresh/']);
  await expect(page.locator('.mention-note')).toContainText('file list incomplete');
  await page.evaluate(() => new Promise((resolve) => setTimeout(resolve, 900)));
  await expect(list.getByRole('option')).toHaveText(['abc.txtfresh/']);

  await composer.press('Escape');
  await expect(list).toHaveCount(0);
  await expect(composer).toHaveValue('@abc');
  await settle(page);
  expect(stops).toBe(0);
  // With the list closed, Esc is the stop key again.
  await composer.press('Escape');
  await expect.poll(() => stops).toBe(1);
  session.finish('cancelled');
});

test('file suggestions come from the workspace', async ({ page }) => {
  await liveSession(page);
  const probe = await page.request.get('/api/files?query=hello&limit=20');
  test.skip(!probe.ok(), 'The fixture machine has no ripgrep for file listings.');
  expect((await probe.json()).paths).toContain('hello.py');
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  await composer.pressSequentially('Read @hell', { delay: 15 });
  await page
    .getByRole('listbox', { name: 'Matching files' })
    .getByRole('option', { name: 'hello.py' })
    .click();
  await expect(composer).toHaveValue('Read hello.py ');
});
