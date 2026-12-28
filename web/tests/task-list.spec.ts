import { expect, test, type Page } from '@playwright/test';
import { fromTaskMenu, openSearch, showPart } from './support/frame';
import { liveSession, releaseIdleSessions } from './support/live-session';

test.afterEach(async ({ page }) => releaseIdleSessions(page));

const list = (page: Page) => page.getByRole('navigation', { name: 'Tasks', exact: true });
const group = (page: Page, name: string) => list(page).getByRole('region', { name, exact: true });
const state = (page: Page) => page.locator('.topbar .task-state');

test('the task moves through the groups as it works, asks and ends', async ({ page }) => {
  const session = await liveSession(page);
  const row = page.locator(`[data-session-id="${session.id}"]`);
  const within = (name: string) => group(page, name).locator(`[data-session-id="${session.id}"]`);
  await expect(within('Not started')).toContainText('New task');

  session.start('Tidy the parser.');
  await expect(within('Working')).toBeVisible();
  await expect(state(page)).toHaveText('Working');

  session.emit('approval_pending', {
    request_id: 'approval-1',
    name: 'run_shell',
    arguments: { command: 'pytest -q' },
  });
  // What waits for the person comes before everything else.
  await expect(within('Needs you')).toContainText('Waiting for you');
  await expect(list(page).getByRole('heading', { level: 2 }).first()).toHaveText('Needs you');
  await expect(state(page)).toHaveText('Waiting for you');

  session.emit('approval_closed', { request_id: 'approval-1' });
  await expect(within('Working')).toBeVisible();
  session.finish('cancelled');
  await expect(within('Not finished')).toContainText('Stopped');
  await expect(state(page)).toHaveText('Stopped');

  session.start('Tidy the parser.');
  session.emit('error', { message: 'Fixture provider disconnected.' });
  session.finish('error');
  await expect(within('Not finished')).toContainText('Ended with an error');

  session.start('Tidy the parser.');
  session.emit('text_delta', { text: 'It is tidy.' });
  session.finish();
  await expect(within('Done')).toContainText('Answered');
  await expect(row).toHaveAttribute('aria-current', 'page');
});

test('the menu beside the title shares, releases and deletes the task', async ({ page }) => {
  await liveSession(page);
  const id = await page.locator('.session-row.selected').getAttribute('data-session-id');
  const menu = page.getByRole('button', { name: 'More about this task', exact: true });
  // With the keyboard: it opens on its first entry that can be used, and Escape closes it.
  await menu.focus();
  await page.keyboard.press('Enter');
  const entries = page.getByRole('menu').getByRole('menuitem');
  await expect(entries).toHaveCount(4);
  await expect(page.locator('[role="menuitem"]:not(:disabled)').first()).toBeFocused();
  // Nothing has been said yet, so there is nothing to share or to go back to.
  await expect(
    page.getByRole('menuitem', { name: 'Share a read-only copy', exact: true }),
  ).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('menu')).toHaveCount(0);
  await expect(menu).toBeFocused();

  await fromTaskMenu(page, 'Move to Trash');
  await expect(page.locator(`[data-session-id="${id}"]`)).toHaveCount(0);
  await expect(page.getByRole('status').filter({ hasText: 'Moved to the Trash.' })).toBeVisible();
  await page.getByRole('button', { name: 'Undo', exact: true }).click();
  await expect(page.locator(`[data-session-id="${id}"]`)).toHaveCount(1);
});

test('typing / offers the tools, and keeps an ordinary path as it is', async ({ page }) => {
  await liveSession(page);
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const tools = page.getByRole('listbox', { name: 'Matching tools' });
  await composer.pressSequentially('/back');
  await expect(tools.getByRole('option')).toHaveCount(1);
  await composer.press('Enter');
  const dialog = page.getByRole('dialog');
  await expect(dialog.getByLabel('Command', { exact: true })).toBeVisible();
  await expect(composer).toHaveCount(0);
  await dialog.getByRole('button', { name: 'Cancel', exact: true }).click();
  await expect(composer).toHaveValue('');
  await composer.fill('Look at src/app/main.py');
  await expect(tools).toHaveCount(0);
});

test('a finished task shows its result, in view, with what to do next', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 640 });
  const session = await liveSession(page);
  await page.route(`**/api/sessions/${session.id}/verification`, (route) =>
    route.fulfill({
      json: {
        checkpoint: 1,
        checkpoints: [1],
        changed_files: ['app.py'],
        diff: '--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-before\n+after\n',
        completion: 'complete',
        final_bytes_verified: false,
        checks: [],
        detail: 'Matching observations do not establish correctness.',
        busy: false,
        required_checks: [],
      },
    }),
  );
  session.start('Change the greeting.');
  session.emit('text_delta', { text: 'A long answer.\n\n'.repeat(30) });
  session.finish();
  const result = page.locator('.result-card');
  // The answer is longer than the window; its result must not end up below the message box.
  await expect(result).toBeInViewport({ ratio: 0.95 });
  await expect(result).toContainText('Done, not checked');
  await expect(result).toContainText('1 file');
  await expect(state(page)).toHaveText('Done, not checked');
  await page.getByRole('button', { name: 'Close review', exact: true }).click();
  await result.getByRole('button', { name: 'See the change', exact: true }).click();
  await expect(
    page.getByRole('complementary', { name: 'Review', exact: true }).getByLabel('Proposed changes'),
  ).toContainText('+after');

  // Undoing from here names the files, as it does in Review.
  const undo = result.getByRole('button', { name: 'Undo it…', exact: true });
  await expect(undo).toHaveCount(0);
  session.keep({ checkpoints: [{ id: 1, changes: ['app.py', 'greeting.txt'] }] });
  await undo.click();
  const question = result.getByRole('group', { name: 'Undo these changes?' });
  await expect(question).toContainText(
    'These 2 files go back to how they were before checkpoint 1:',
  );
  await expect(question.locator('code')).toHaveText(['app.py', 'greeting.txt']);
  await expect(question.getByRole('button')).toHaveText(['Yes, undo it', 'Keep it']);
  await expect(question.getByRole('button').first()).toBeInViewport({ ratio: 1 });
  await question.getByRole('button', { name: 'Keep it', exact: true }).click();
  // A change made since by another task is not what this box is about.
  session.keep({
    checkpoints: [
      { id: 1, changes: ['app.py'] },
      { id: 2, changes: ['other.py'] },
    ],
  });
  await expect(undo).toHaveCount(0);
});

/** Lets the test say what came of the last message. */
async function results(page: Page, id: string) {
  let report: Record<string, any> = {};
  await page.route(`**/api/sessions/${id}/verification`, (route) =>
    route.fulfill({
      json: {
        action: 'prompt',
        checkpoint: null,
        changed_files: [],
        diff: '',
        completion: 'complete',
        final_bytes_verified: false,
        checks: [],
        detail: '',
        busy: false,
        required_checks: [],
        ...report,
      },
    }),
  );
  return (value: Record<string, any>) => (report = value);
}

test('a question or an undo leaves the task where an earlier message brought it', async ({
  page,
}) => {
  const session = await liveSession(page);
  const say = await results(page, session.id);
  const ask = async (report: Record<string, any>) => {
    say(report);
    session.start('Go on.');
    await expect(state(page)).toHaveText('Working');
    session.emit('text_delta', { text: 'All right.' });
    session.finish();
  };
  const result = page.locator('.result-card');
  const required_checks = [{ command: 'pytest -q', status: 'stale' }];

  await ask({ stands: { action: 'prompt', changed_files: ['app.py'], required_checks: [] } });
  await expect(state(page)).toHaveText('Done, not checked');
  // The card is about the last message, which changed nothing.
  await expect(result).toHaveCount(0);

  await ask({ stands: { action: 'prompt', changed_files: ['app.py'], required_checks } });
  await expect(state(page)).toHaveText('Check out of date');

  await ask({
    action: 'undo',
    changed_files: ['b.py'],
    stands: { action: 'prompt', changed_files: ['app.py'], required_checks: [] },
  });
  await expect(result).toContainText('Undone');
  await expect(result).toContainText('Earlier changes of this task still stand.');
  await expect(state(page)).toHaveText('Done, not checked');

  await ask({ action: 'undo', changed_files: ['app.py'] });
  await expect(state(page)).toHaveText('Undone');
  await expect(result).not.toContainText('still stand');
  await ask({});
  await expect(state(page)).toHaveText('Answered');
});

test('a check that never ran is offered to run, not to run again', async ({ page }) => {
  const session = await liveSession(page);
  const say = await results(page, session.id);
  const buttons = page.locator('.result-card').getByRole('button', { name: /^Run the/ });
  const check = (command: string, status: string) => ({ command, status });
  const ends = async (...required_checks: Record<string, string>[]) => {
    say({ changed_files: ['stock.py'], required_checks });
    session.start('Go on.');
    await expect(state(page)).toHaveText('Working');
    session.emit('text_delta', { text: 'All right.' });
    session.finish('iteration_limit');
    await expect(state(page)).toHaveText('Not finished');
  };
  await ends(check('pytest -q', 'missing'));
  await expect(buttons).toHaveText('Run the check now');
  // It was turned down, so it has not run either.
  await ends(check('pytest -q', 'denied'), check('ruff check', 'missing'));
  await expect(buttons).toHaveText('Run the checks now');
  await ends(check('pytest -q', 'unanswered'));
  await expect(buttons).toHaveText('Run the check now');
  await ends(check('pytest -q', 'failed'), check('ruff check', 'missing'));
  await expect(buttons).toHaveText('Run the checks again');
  await ends(check('pytest -q', 'failed'));
  await expect(buttons).toHaveText('Run the check again');
  // It passed before the message ran out of steps, so there is nothing to run.
  await ends(check('pytest -q', 'passed'));
  await expect(buttons).toHaveCount(0);
});

test('a change that was never written is named in the result', async ({ page }) => {
  const session = await liveSession(page);
  const say = await results(page, session.id);
  const result = page.locator('.result-card');
  const passed = [{ command: 'pytest -q', status: 'passed' }];
  say({ changed_files: ['stock.py'], unmade: ['tests/test_stock.py'], required_checks: passed });
  session.start('Add an expiry date, with a test.');
  await expect(state(page)).toHaveText('Working');
  session.emit('text_delta', { text: 'I added the date and a test for it.' });
  session.finish();
  await expect(result).toContainText('Done and checked');
  await expect(result).toContainText(
    'Smok’s last change to tests/test_stock.py was never written, whatever its answer says.',
  );

  say({ unmade: ['a.py', 'b.py'] });
  session.start('Now the other two.');
  await expect(state(page)).toHaveText('Working');
  session.emit('text_delta', { text: 'Both are changed.' });
  session.finish();
  await expect(state(page)).toHaveText('Not finished');
  await expect(result).toContainText('No files changed.');
  await expect(result).toContainText('Smok’s last changes to a.py and b.py were never written');
  await expect(result.getByRole('button')).toHaveCount(0);

  // It stopped among its steps, so there is no answer that could say otherwise.
  session.start('Then only the first.');
  await expect(state(page)).toHaveText('Working');
  session.emit('text_delta', { text: 'I will change a.py.' });
  session.emit('tool_call', { id: 'edit-1', name: 'edit_file', arguments: '{"path":"a.py"}' });
  session.emit('tool_result', { id: 'edit-1', content: 'old_text was not found', is_error: true });
  session.finish('iteration_limit');
  await expect(state(page)).toHaveText('Not finished');
  await expect(result).toContainText('were never written.');
  await expect(result).not.toContainText('whatever its answer says');
});

test('a check from an earlier message is not called a choice of the model', async ({ page }) => {
  const session = await liveSession(page);
  const say = await results(page, session.id);
  const result = page.locator('.result-card');
  const checks = [{ command: 'pytest -q', ok: true, source: 'shell', matches_current_files: true }];
  const work = async (report: Record<string, any>) => {
    say({ changed_files: ['app.py'], checks, ...report });
    session.start('Go on.');
    await expect(state(page)).toHaveText('Working');
    session.emit('text_delta', { text: 'Done.' });
    session.finish();
  };
  await work({});
  await expect(result).toContainText('Smok chose that test itself');
  await work({
    standing: [
      {
        action: 'prompt',
        changed_files: ['app.py'],
        required_checks: [{ command: 'pytest -q', status: 'passed' }],
      },
    ],
  });
  await expect(result).toContainText('You set it as a check earlier in this task.');
  await expect(result).not.toContainText('Smok chose that test itself');
});

test('a message that ran out of steps leads to where the limit is set', async ({ page }) => {
  const session = await liveSession(page);
  session.start('Look at everything.');
  session.emit('text_delta', { text: 'I looked at some of it.' });
  session.finish('iteration_limit');
  const end = page.locator('.turn-end');
  await expect(end).toContainText('The limit is 30 now.');
  await end.getByRole('button', { name: 'Raise the limit…', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Limits for this task' });
  const steps = dialog.getByLabel('Steps for one message');
  await expect(steps).toHaveValue('30');
  // It is what the window was opened for, so typing replaces it at once.
  await expect(steps).toBeFocused();
  await page.keyboard.type('60');
  await expect(steps).toHaveValue('60');
  await page.keyboard.press('Enter');
  await expect(dialog).toHaveCount(0);
  await expect(end).toContainText('The limit is 60 now.');
});

test('on a phone the tasks, the conversation and Review take turns', async ({ page }) => {
  const session = await liveSession(page);
  await page.setViewportSize({ width: 390, height: 844 });
  const tabs = page.getByRole('navigation', { name: 'Parts of the app' });
  const tab = (name: string) => tabs.getByRole('button', { name: new RegExp('^' + name) });
  const composer = page.getByRole('textbox', { name: 'Message Smok' });
  const review = page.getByRole('complementary', { name: 'Review', exact: true });
  await expect(tab('Conversation')).toHaveAttribute('aria-current', 'page');
  await expect(list(page)).toBeHidden();

  await showPart(page, 'Tasks');
  await expect(list(page)).toBeVisible();
  await expect(composer).toBeHidden();
  // What needs an answer is marked on the tab where it is given.
  session.start('Run the tests.');
  session.emit('approval_pending', {
    request_id: 'approval-1',
    name: 'run_shell',
    arguments: { command: 'pytest -q' },
  });
  await expect(tab('Conversation').getByRole('img', { name: 'waiting for you' })).toBeVisible();
  await showPart(page, 'Conversation');
  await expect(page.getByRole('region', { name: 'Permission requested' })).toBeInViewport();
  await expect(tab('Conversation')).toHaveAttribute('aria-current', 'page');

  // Choosing a task shows its conversation.
  await showPart(page, 'Tasks');
  await page.locator(`[data-session-id="${session.id}"]`).click();
  await expect(tab('Conversation')).toHaveAttribute('aria-current', 'page');
  await expect(list(page)).toBeHidden();

  await showPart(page, 'Review');
  await expect(review).toBeInViewport();
  await expect(composer).toBeHidden();
  await expect(tab('Review')).toHaveAttribute('aria-current', 'page');
  await showPart(page, 'Conversation');
  await expect(review).toHaveCount(0);
  await expect(composer).toBeInViewport();
  for (const name of ['Tasks', 'Conversation', 'Review'])
    expect((await tab(name).boundingBox())!.height).toBeGreaterThanOrEqual(44);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

for (const colorScheme of ['light', 'dark'] as const)
  test(`the app follows the computer’s ${colorScheme} look`, async ({ page }) => {
    await page.emulateMedia({ colorScheme });
    const session = await liveSession(page);
    session.start('Describe the project.');
    session.emit('text_delta', { text: 'It has one file.' });
    session.finish();
    await expect(page.locator('.assistant-message')).toContainText('It has one file.');
    const brightness = (selector: string, property: 'color' | 'backgroundColor') =>
      page
        .locator(selector)
        .first()
        .evaluate((node, property) => {
          const context = document.createElement('canvas').getContext('2d')!;
          context.fillStyle = getComputedStyle(node)[property];
          context.fillRect(0, 0, 1, 1);
          const [red, green, blue] = context.getImageData(0, 0, 1, 1).data;
          return (red + green + blue) / 3;
        }, property);
    const paper = await brightness('html', 'backgroundColor');
    const words = await brightness('.assistant-message .prose', 'color');
    if (colorScheme === 'light') {
      expect(paper).toBeGreaterThan(220);
      expect(words).toBeLessThan(80);
    } else {
      expect(paper).toBeLessThan(60);
      expect(words).toBeGreaterThan(180);
    }
    const search = await openSearch(page);
    await expect(search).toBeVisible();
  });

test('a task that ends after you turned its change down is not done', async ({ page }) => {
  const session = await liveSession(page);
  const say = await results(page, session.id);
  const result = page.locator('.result-card');
  say({ turned_down: ['README.md'] });
  session.start('Take the line out of the README.');
  await expect(state(page)).toHaveText('Working');
  session.emit('text_delta', { text: 'I took the line out.' });
  session.finish();
  await expect(state(page)).toHaveText('Change turned down');
  await expect(
    group(page, 'Not finished').locator(`[data-session-id="${session.id}"]`),
  ).toContainText('Change turned down');
  await expect(result).toContainText('You turned the change down');
  await expect(result).toContainText(
    'You turned down the last change to README.md, so it was not made.',
  );
  await expect(result.getByRole('button')).toHaveCount(0);

  // Beside other changes that were made it is no news, and the check decides.
  const passed = [{ command: 'pytest -q', status: 'passed' }];
  say({ changed_files: ['a.py'], turned_down: ['README.md'], required_checks: passed });
  session.start('Then change only a.py.');
  await expect(state(page)).toHaveText('Working');
  session.emit('text_delta', { text: 'Done.' });
  session.finish();
  await expect(state(page)).toHaveText('Checked');
  await expect(result).not.toContainText('turned down');
});
